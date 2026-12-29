"""Validate the portable subset before passing a reconstructed definition to libvirt."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat
import struct
import uuid
from xml.etree import ElementTree as ET

from defusedxml.ElementTree import fromstring

DISPLAY_SOCKET = "/run/portable-appliance-display/guest.sock"
MARKER = "portable-appliance-launcher.xml"
MAX_XML = 65536
MAX_MEMORY_MIB = 32768
NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}"
NS = "{urn:portable-appliance-launcher}"
MAX_DISK_BYTES = 4 * 1024**4
# Leave the same 10% margin for image metadata as for filesystem capacity.
FAT32_GROWTH_SECTORS = (2**32 - 1) * 9 // (10 * 512)
# A monolithicSparse grain table stores file offsets in 32-bit sectors.
MAX_EXTENT_BYTES = 2**32 * 512


def require(condition, message):
    if not condition:
        raise ValueError(message)


def open_exact(parent, name, flags):
    # exFAT lookups fold case. Match the spelling stored in the directory,
    # including intermediate directories, before opening relative to its fd.
    with os.scandir(parent) as entries:
        if not any(entry.name == name for entry in entries):
            raise FileNotFoundError(f"Missing file or incorrect filename case: {name}")
    return os.open(name, flags, dir_fd=parent)


def open_regular(root, relative):
    parts = relative.split("/")
    require(1 <= len(parts) <= 8 and all(re.fullmatch(NAME, p) for p in parts),
            "expected a relative path of simple file names")
    dir_flags = os.O_NOFOLLOW | os.O_DIRECTORY | os.O_RDONLY
    parent = os.open(root, dir_flags)
    try:
        device = os.fstat(parent).st_dev
        for part in parts[:-1]:
            child = open_exact(parent, part, dir_flags)
            os.close(parent)
            parent = child
            require(os.fstat(parent).st_dev == device, "unexpected nested mount")
        fd = open_exact(parent, parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    finally:
        os.close(parent)
    handle = os.fdopen(fd, "rb")
    info = os.fstat(fd)
    if not (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_dev == device):
        handle.close()
        raise ValueError("expected a regular file on the appliance volume")
    return handle


def definition_bytes(root):
    with open_regular(root, MARKER) as handle:
        data = handle.read(MAX_XML + 1)
    require(len(data) <= MAX_XML, "definition too large")
    return data, hashlib.sha256(data).hexdigest()


def check_vmdk(handle, basename):
    # Read only the fixed header and bounded embedded descriptor. Do not follow
    # paths embedded in media or invoke format autodetection on the host.
    header = handle.read(512)
    require(len(header) == 512 and header[:4] == b"KDMV", "expected sparse VMDK header")
    version, flags, capacity, grain, offset, count = struct.unpack_from("<IIQQQQ", header, 4)
    require(version == 1 and flags in (1, 3) and 0 < capacity <= MAX_DISK_BYTES // 512 and
            8 <= grain <= 2048 and grain & (grain - 1) == 0 and offset == 1 and
            1 <= count <= 128, "unsupported sparse VMDK geometry or flags")
    descriptor = handle.read(count * 512)
    require(len(descriptor) == count * 512, "incomplete VMDK descriptor")
    raw, _, padding = descriptor.partition(b"\0")
    require(not padding.strip(b"\0"), "unexpected descriptor padding")
    values = {}
    extents = []
    for rawline in raw.decode("ascii").splitlines():
        line = rawline.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("RW "):
            extents.append(line)
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        require(sep and key not in values, "unexpected VMDK descriptor entry")
        if key.startswith("ddb."):
            require(re.fullmatch(r'ddb\.[A-Za-z0-9.]+', key) and
                    re.fullmatch(r'"[A-Za-z0-9 .:_-]{0,160}"', value), "unsupported VMDK metadata")
        else:
            require(key in ("version", "CID", "parentCID", "createType", "encoding"),
                    "unknown VMDK descriptor key")
        values[key] = value
    # QEMU may omit leading zeroes when it updates the 32-bit CID on a write.
    require(values.get("version") == "1" and re.fullmatch("[0-9a-fA-F]{1,8}", values.get("CID", ""))
            and values.get("createType") == '"monolithicSparse"' and values.get("parentCID") == "ffffffff"
            and values.get("encoding", '"UTF-8"') == '"UTF-8"', "expected standalone monolithicSparse VMDK")
    require(len(extents) == 1 and re.fullmatch(
        rf'RW\s+{capacity}\s+SPARSE\s+"{re.escape(basename)}"', extents[0]),
        "expected a single sparse extent naming the disk itself")
    return capacity * 512


def check_qcow2(handle):
    # Inspect the first cluster only. No image-supplied path is ever opened.
    handle.seek(0)
    header = handle.read(104)
    require(len(header) == 104 and header[:4] == b"QFI\xfb", "expected QCOW2 header")
    version, backing, backing_len, cluster_bits, size, encryption = struct.unpack_from(">IQIIQI", header, 4)
    snapshots, snapshot_offset = struct.unpack_from(">IQ", header, 60)
    require(version in (2, 3) and 9 <= cluster_bits <= 21 and
            0 < size <= MAX_DISK_BYTES and size % 512 == 0, "unsupported QCOW2 geometry")
    require(not (backing or backing_len or encryption or snapshots or snapshot_offset),
            "expected standalone QCOW2 without encryption or snapshots")
    cluster_size = 1 << cluster_bits
    handle.seek(0)
    cluster = handle.read(cluster_size)
    require(len(cluster) == cluster_size, "truncated QCOW2 header cluster")
    end = 72
    if version == 3:
        incompatible, compatible, autoclear, order, end = struct.unpack_from(">QQQII", header, 72)
        require(incompatible == 0 and compatible in (0, 1) and autoclear == 0 and order == 4,
                "unsupported or unclean QCOW2 features")
        require(end in (104, 112) and not any(cluster[104:end]), "unsupported QCOW2 header extensions")
    while end + 8 <= cluster_size:
        kind, length = struct.unpack_from(">II", cluster, end)
        if kind == 0 and length == 0:
            return size
        # QEMU emits this descriptive feature-name table for standalone images.
        require(kind == 0x6803F857 and length % 48 == 0, "unsupported QCOW2 extension")
        end += 8 + length
    raise ValueError("unterminated QCOW2 header extensions")


def disk_capacity(handle, basename):
    if basename.endswith(".qcow2"):
        return check_qcow2(handle)
    return check_vmdk(handle, basename)


def layout(node, attributes=(), children=(), repeated=(), text=False):
    require(set(node.attrib) <= set(attributes), f"unexpected attribute on {node.tag}")
    require(text or not (node.text or "").strip(), f"unexpected text in {node.tag}")
    seen = set()
    for child in node:
        require(child.tag in children and (child.tag in repeated or child.tag not in seen)
                and not (child.tail or "").strip(), f"unexpected or duplicate child in {node.tag}")
        seen.add(child.tag)


def child(node, tag):
    item = node.find(tag)
    require(item is not None, f"missing {tag}")
    return item


def leaf(node, tag, attributes=(), text=False):
    item = child(node, tag)
    layout(item, attributes, text=text)
    return item


def legacy_disk_sizes(domain):
    metadata = domain.find("metadata")
    if metadata is None:
        return {}
    layout(metadata, children=(NS + "storage",))
    storage = child(metadata, NS + "storage")
    layout(storage, children=(NS + "disk",), repeated=(NS + "disk",))
    sizes = {}
    for disk in storage:
        layout(disk, ("target", "size"))
        target = disk.get("target", "")
        require(re.fullmatch("vd[a-h]", target) and target not in sizes, "invalid or duplicate storage target")
        sizes[target] = disk.get("size", "")
    domain.remove(metadata)
    return sizes


@dataclass
class GrowthPlan:
    targets: dict
    checkpoint: str | None = None
    save_weights: bytes | None = None


def proportional_targets(sizes, budget_sectors, *, fat32=False):
    total = sum(sizes.values())
    if fat32:
        # Limit the largest share while preserving the ratio, including on retry.
        budget_sectors = min(budget_sectors, FAT32_GROWTH_SECTORS * total // max(sizes.values()))
    if budget_sectors * 512 <= total:
        return sizes.copy()
    shares = {}
    remainders = {}
    for path, size in sizes.items():
        shares[path], remainders[path] = divmod(budget_sectors * size, total)
    # Award the remaining sectors to the largest fractional shares. XML disk
    # order breaks ties, so repeated calculations produce identical targets.
    extra = budget_sectors - sum(shares.values())
    for path in sorted(shares, key=remainders.get, reverse=True)[:extra]:
        shares[path] += 1
    return {path: sectors * 512 for path, sectors in shares.items()}


def read_growth_weights(root, name, auto):
    try:
        with open_regular(root, name) as handle:
            record = handle.read(257)
    except FileNotFoundError:
        # Never replace an existing checkpoint under a different spelling.
        require(not (root / name).exists(), f"incorrect disk growth checkpoint name: {name}")
        return {}
    entries = record.split()
    require(len(record) <= 256 and len(entries) == len(auto) and
            all(re.fullmatch(rb"[1-9][0-9]{0,12}", value) for value in entries),
            f"invalid disk growth checkpoint {name}")
    saved = dict(zip(auto, map(int, entries)))
    require(all(size <= MAX_DISK_BYTES and size % 512 == 0 for size in saved.values()),
            f"invalid disk growth checkpoint {name}")
    return saved


def disk_growth_plan(root, xml, disks, *, fat32=False):
    targets = {}
    auto = {}
    reserved = 0
    for path, (current, setting) in disks.items():
        if setting == "auto":
            auto[path] = current
            continue
        capacity = current
        if setting is not None:
            match = re.fullmatch(r"([1-9][0-9]{0,6})(MiB|GiB|TiB)", setting)
            require(match, "expected disk size auto or a positive size in MiB, GiB or TiB")
            unit = {"MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4}[match[2]]
            capacity = max(current, int(match[1]) * unit)
            if capacity > current:
                targets[path] = capacity
        reserved += capacity

    plan = GrowthPlan(targets)
    if auto:
        fs = os.statvfs(root)
        budget = max(0, fs.f_blocks * fs.f_frsize * 9 // (10 * 512) - reserved // 512)
        weights = auto
        if len(auto) > 1:
            # Bind the original ratio to this definition and post-fixed budget.
            # A reboot between disk replacements must finish the original split.
            key = hashlib.sha256(xml + b"\0" + str(budget).encode()).hexdigest()[:32]
            name = f"pal-growth-{key}.pending"
            saved = read_growth_weights(root, name, auto)
            if saved:
                expected = proportional_targets(saved, budget, fat32=fat32)
                plan.checkpoint = name
                if all(current in (saved[path], expected[path]) for path, current in auto.items()):
                    weights = saved
        shares = proportional_targets(weights, budget, fat32=fat32)
        if len(auto) > 1 and weights is auto and sum(shares.values()) > sum(auto.values()):
            plan.checkpoint = name
            plan.save_weights = (" ".join(map(str, auto.values())) + "\n").encode()
        for path, capacity in shares.items():
            if capacity > auto[path]:
                targets[path] = capacity
    for path, capacity in targets.items():
        if fat32:
            require(capacity <= FAT32_GROWTH_SECTORS * 512,
                    f"{path}: requested growth exceeds 90% of the FAT32 file limit. Use ext4, NTFS or exFAT.")
        if path.endswith(".qcow2"):
            require(capacity <= MAX_DISK_BYTES, f"{path}: QCOW2 capacity exceeds 4 TiB")
            continue
        require(capacity < MAX_EXTENT_BYTES, f"{path}: growth must fit in a single 2 TiB VMDK extent")
    return plan


@dataclass(frozen=True)
class GuestMemory:
    minimum_mib: int
    automatic: bool

    def select(self, available_mib):
        reserve = 1024 if self.automatic else 384
        shortfall = self.minimum_mib + reserve - available_mib
        require(shortfall <= 0,
                f"Insufficient host memory. Need {shortfall} MiB more for {self.minimum_mib} MiB "
                f"guest RAM and {reserve} MiB host reserve ({available_mib} MiB available).")
        if self.automatic:
            return min(available_mib - reserve, MAX_MEMORY_MIB)
        return self.minimum_mib


def compile_domain(root, xml, pinned, bind_file, *, fat32=False):
    """bind_file receives an open file and a host-owned destination, or does a dry run."""
    domain = fromstring(xml, forbid_dtd=True)
    require(domain.tag == "domain" and domain.attrib == {"type": "kvm"}, "expected KVM domain")
    layout(domain, ("type",), ("name", "uuid", "memory", "vcpu", "os", "devices", "metadata"))
    legacy_sizes = legacy_disk_sizes(domain)
    name = leaf(domain, "name", text=True).text or ""
    require(re.fullmatch(NAME, name), "invalid domain name")
    identity = str(uuid.UUID(leaf(domain, "uuid", text=True).text or ""))
    memory = leaf(domain, "memory", ("unit", "size"), text=True)
    size = memory.attrib.pop("size", None)
    require(size in (None, "auto"), 'expected size="auto" or no size attribute on memory')
    require(memory.attrib == {"unit": "MiB"}, "expected memory in MiB")
    ram = GuestMemory(int(memory.text or "0"), size == "auto")
    cpus = int(leaf(domain, "vcpu", text=True).text or "0")
    require(64 <= ram.minimum_mib <= MAX_MEMORY_MIB and 1 <= cpus <= 16, "unsupported memory or vCPU count")

    os_node = child(domain, "os")
    layout(os_node, ("firmware",), ("type", "boot", "nvram"))
    kind = leaf(os_node, "type", ("arch", "machine"), text=True)
    require(kind.get("arch") == "x86_64" and kind.text == "hvm", "expected x86-64 hvm")
    require(leaf(os_node, "boot", ("dev",)).attrib == {"dev": "hd"}, "expected disk boot")
    machine = kind.get("machine", "pc-i440fx-10.0")
    require(machine in ("pc-i440fx-10.0", "pc-q35-10.0"), "unsupported machine type")
    kind.set("machine", machine)
    firmware = os_node.attrib.pop("firmware", "bios")
    require(firmware in ("efi", "bios"), "unsupported firmware")
    if firmware == "efi":
        nvram = leaf(os_node, "nvram", text=True)
        require(nvram.text and nvram.text.endswith(".fd"), "expected a UEFI variables file")
        with open_regular(root, nvram.text) as handle:
            template = Path("/usr/share/OVMF/OVMF_VARS_4M.fd")
            require(os.fstat(handle.fileno()).st_size == template.stat().st_size,
                    "UEFI variables must match the host 4M firmware layout")
            dest = pinned / "firmware-vars.fd"
            bind_file(handle, dest)
            nvram.text = str(dest)
        ET.SubElement(os_node, "loader", readonly="yes", type="pflash").text = "/usr/share/OVMF/OVMF_CODE_4M.fd"
    else:
        require(os_node.find("nvram") is None, "unexpected NVRAM for BIOS")

    devices = child(domain, "devices")
    layout(devices, children=("disk", "interface", "console"), repeated=("disk",))
    disks = devices.findall("disk")
    require(1 <= len(disks) <= 8, "expected one to eight disks")
    targets = set()
    sizing = {}
    for index, disk in enumerate(disks):
        layout(disk, ("type", "device", "size"), ("driver", "source", "target"))
        size = disk.attrib.pop("size", None)
        require(disk.attrib == {"type": "file", "device": "disk"}, "expected a file disk")
        driver = leaf(disk, "driver", ("name", "type"))
        fmt = driver.get("type")
        require(driver.get("name") == "qemu" and fmt in ("qcow2", "vmdk"), "expected explicitly typed QCOW2 or VMDK")
        if fat32:
            # A growing sparse image can hit EFBIG even with ample free space.
            driver.set("error_policy", "stop")
        source = leaf(disk, "source", ("file",))
        relative = source.get("file", "")
        basename = relative.split("/")[-1]
        require(relative.endswith("." + fmt) and relative not in sizing, "invalid or duplicate disk path")
        target = leaf(disk, "target", ("dev", "bus"))
        dev = target.get("dev", "")
        require(target.get("bus") == "virtio" and re.fullmatch("vd[a-h]", dev) and dev not in targets,
                "expected a unique VirtIO disk target")
        targets.add(dev)
        if dev in legacy_sizes:
            require(size is None, f"{dev}: disk size specified twice")
            size = legacy_sizes.pop(dev)
        with open_regular(root, relative) as handle:
            sizing[relative] = (disk_capacity(handle, basename), size)
            dest = pinned / f"disk-{index}" / basename
            bind_file(handle, dest)
            source.set("file", str(dest))
        ET.SubElement(disk, "backingStore")
    require(not legacy_sizes, "storage target does not name a defined disk")

    nic = child(devices, "interface")
    layout(nic, ("type",), ("mac", "source", "model"))
    require(nic.attrib == {"type": "network"} and leaf(nic, "source", ("network",)).attrib ==
            {"network": "default"} and leaf(nic, "model", ("type",)).attrib == {"type": "virtio"},
            "expected VirtIO on the default NAT network")
    mac = leaf(nic, "mac", ("address",)).get("address", "")
    require(re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", mac) and
            not int(mac[:2],16) & 1 and mac != "00:00:00:00:00:00", "invalid MAC address")
    require(leaf(devices, "console", ("type",)).attrib == {"type": "pty"}, "expected a PTY console")
    # Only the launcher chooses the local display endpoint.
    graphics = ET.SubElement(devices, "graphics", type="spice")
    ET.SubElement(graphics, "listen", type="socket", socket=DISPLAY_SOCKET)
    ET.SubElement(graphics, "clipboard", copypaste="no")
    ET.SubElement(graphics, "filetransfer", enable="no")
    ET.SubElement(ET.SubElement(devices, "video"), "model", type="vga")
    ET.SubElement(ET.SubElement(domain, "features"), "acpi")
    cpu = ET.SubElement(domain, "cpu", mode="custom", match="exact")
    ET.SubElement(cpu, "model", fallback="forbid").text = "qemu64"
    return ET.tostring(domain), identity, ram, cpus, disk_growth_plan(root, xml, sizing, fat32=fat32)
