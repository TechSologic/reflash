import hashlib
import re
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "config/includes.chroot/usr/local/lib/appliance_launcher"))
from definition import MARKER, compile_domain, definition_bytes, disk_growth_plan, open_regular, proportional_targets
from growth import grow_disk, grow_disks


class PortableDefinitionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.volume = Path(temporary.name)
        self.xml = (ROOT / "examples" / "vmdk" / MARKER).read_bytes()
        (self.volume / MARKER).write_bytes(self.xml)
        subprocess.run(["qemu-img", "create", "-q", "-f", "vmdk", "-o", "subformat=monolithicSparse",
                        str(self.volume / "system.vmdk"), "16M"], check=True)

    def compile(self, xml):
        return compile_domain(self.volume, xml, Path("/var/lib/libvirt/images/test"),
                              lambda handle, destination: None)

    def test_guest_ram_at_launch(self):
        auto_xml = self.xml.replace(b'<memory unit="MiB">', b'<memory unit="MiB" size="auto">')
        runtime, _, automatic, _, _ = self.compile(auto_xml)
        self.assertEqual(ET.fromstring(runtime).find("memory").attrib, {"unit": "MiB"})
        self.assertEqual(automatic.select(5120), 4096)
        self.assertEqual(automatic.select(7556), 6532)
        self.assertEqual(automatic.select(65536), 32768)
        with self.assertRaisesRegex(ValueError, "Need 1 MiB more"):
            automatic.select(5119)
        fixed = self.compile(self.xml)[2]
        self.assertEqual(fixed.select(65536), 4096)
        with self.assertRaisesRegex(ValueError, "Need 1 MiB more"):
            fixed.select(4479)
        for invalid in (auto_xml.replace(b'="auto"', b'=""'), auto_xml.replace(b'="auto"', b'="50%"'),
                        auto_xml.replace(b'>4096<', b'>32769<'), auto_xml.replace(b'>4096<', b'>auto<')):
            with self.subTest(xml=invalid), self.assertRaises(ValueError):
                self.compile(invalid)

    def test_native_definition_and_schema(self):
        self.assertEqual(definition_bytes(self.volume), (self.xml, hashlib.sha256(self.xml).hexdigest()))
        runtime, identity, ram, cores, plan = self.compile(self.xml)
        self.assertEqual(plan.targets, {})
        self.assertEqual((identity, ram.select(4480), cores), ("82bed8d5-cc7b-47e2-af2b-ff209e1d10c1", 4096, 2))
        devices = ET.fromstring(runtime).find("devices")
        self.assertEqual(devices.find("video/model").get("type"), "vga")
        self.assertEqual(devices.find("graphics").attrib, {"type": "spice"})
        self.assertEqual(devices.find("graphics/listen").attrib,
                         {"type": "socket", "socket": "/run/portable-appliance-display/guest.sock"})
        out = self.volume / "runtime.xml"
        out.write_bytes(runtime)
        subprocess.run(["virt-xml-validate", str(out), "domain"], check=True)
        self.assertEqual(ET.fromstring(runtime).find("devices/disk/source").get("file"),
                         "/var/lib/libvirt/images/test/disk-0/system.vmdk")
        self.assertEqual((self.volume / MARKER).read_bytes(), self.xml)

    def test_standalone_qcow2_sizing(self):
        domain = ET.parse(ROOT / "examples" / MARKER)
        disk = domain.find("devices/disk")
        path = self.volume / "system.qcow2"
        fs = SimpleNamespace(f_blocks=100 * 1024**2 // 4096, f_frsize=4096)
        for compat in ("0.10", "1.1"):
            subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-o", "compat=" + compat,
                            path, "16M"], check=True)
            for size, target in ((None, None), ("8MiB", None), ("32MiB", 32 * 1024**2),
                                 ("auto", 90 * 1024**2), ("3TiB", 3 * 1024**4)):
                with self.subTest(compat=compat, size=size), patch("definition.os.statvfs", return_value=fs):
                    disk.attrib.pop("size", None)
                    if size is not None:
                        disk.set("size", size)
                    runtime, *_, plan = self.compile(ET.tostring(domain.getroot()))
                    self.assertEqual(plan.targets, {path.name: target} if target else {})
                    rdisk = ET.fromstring(runtime).find("devices/disk")
                    self.assertEqual(rdisk.find("driver").get("type"), "qcow2")
                    self.assertNotIn("size", rdisk.attrib)
        disk.set("size", "5TiB")
        with self.assertRaisesRegex(ValueError, "4 TiB"):
            self.compile(ET.tostring(domain.getroot()))

    def test_fat32_sparse_disk_and_growth_limit(self):
        xml = (ROOT / "examples" / MARKER).read_bytes()
        path = self.volume / "system.qcow2"
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", path, "20G"], check=True)
        runtime, *_, plan = compile_domain(self.volume, xml, self.volume, lambda *_: None, fat32=True)
        self.assertEqual(plan.targets, {})
        self.assertEqual(ET.fromstring(runtime).find("devices/disk/driver").get("error_policy"), "stop")
        self.assertIsNone(ET.fromstring(self.compile(xml)[0]).find("devices/disk/driver").get("error_policy"))
        with self.assertRaisesRegex(ValueError, "FAT32"):
            compile_domain(self.volume, xml.replace(b'<disk type=', b'<disk size="32GiB" type='),
                           self.volume, lambda *_: None, fat32=True)

    def test_fat32_growth_preserves_ratio_on_retry(self):
        gib = 1024**3
        disks = {"a.qcow2": (gib, "auto"), "b.vmdk": (2 * gib, "auto")}
        limit = (4 * gib - 1) * 9 // 5120 * 512
        half = limit // 1024 * 512  # Round down to a whole sector.
        fs = SimpleNamespace(f_blocks=64 * gib // 4096, f_frsize=4096)
        with patch("definition.os.statvfs", return_value=fs):
            plan = disk_growth_plan(self.volume, self.xml, disks, fat32=True)
            self.assertEqual(plan.targets, {"a.qcow2": half, "b.vmdk": limit})
            (self.volume / plan.checkpoint).write_bytes(plan.save_weights)
            disks["b.vmdk"] = (limit, "auto")
            retry = disk_growth_plan(self.volume, self.xml, disks, fat32=True)
            self.assertEqual(retry.targets, {"a.qcow2": half})
            (self.volume / plan.checkpoint).unlink()
            disks["a.qcow2"] = (half, "auto")
            done = disk_growth_plan(self.volume, self.xml, disks, fat32=True)
            self.assertEqual(done.targets, {})
            self.assertIsNone(done.checkpoint)

    def test_mixed_disks_and_legacy_auto_size(self):
        domain = ET.fromstring(self.xml)
        devices = domain.find("devices")
        qcow2 = ET.parse(ROOT / "examples" / MARKER).find("devices/disk")
        qcow2.find("target").set("dev", "vdb")
        devices.append(qcow2)
        storage = ET.SubElement(ET.SubElement(domain, "metadata"), "storage", xmlns="urn:portable-appliance-launcher")
        ET.SubElement(storage, "disk", target="vdb", size="auto")
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", self.volume / "system.qcow2", "8M"], check=True)
        fs = SimpleNamespace(f_blocks=100 * 1024**2 // 4096, f_frsize=4096)
        with patch("definition.os.statvfs", return_value=fs):
            runtime, *_, plan = self.compile(ET.tostring(domain))
        self.assertEqual(plan.targets, {"system.qcow2": (90 - 16) * 1024**2})
        self.assertEqual([d.get("type") for d in ET.fromstring(runtime).findall("devices/disk/driver")],
                         ["vmdk", "qcow2"])

    def test_standalone_qcow2_profile(self):
        xml = (ROOT / "examples" / MARKER).read_bytes()
        disk = self.volume / "system.qcow2"
        def create(*options):
            subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", *options, disk, "16M"], check=True)
        create("-b", "system.vmdk", "-F", "vmdk")
        with self.assertRaisesRegex(ValueError, "standalone"):
            self.compile(xml)
        create("-o", f"data_file={self.volume / 'external.raw'}")
        with self.assertRaisesRegex(ValueError, "QCOW2 features"):
            self.compile(xml)
        create()
        subprocess.run(["qemu-img", "snapshot", "-c", "before", disk], check=True)
        with self.assertRaisesRegex(ValueError, "standalone"):
            self.compile(xml)
        with self.assertRaisesRegex(ValueError, "disk path"):
            self.compile(xml.replace(b'type="qcow2"', b'type="vmdk"'))

    def test_uefi_firmware_and_variables(self):
        firmware = Path("/usr/share/OVMF/OVMF_VARS_4M.fd")
        variables = self.volume / "firmware-vars.fd"
        variables.write_bytes(firmware.read_bytes())
        xml = self.xml.replace(b"<os>", b'<os firmware="efi">').replace(
            b"</os>", b"<nvram>firmware-vars.fd</nvram></os>")
        runtime, *_ = self.compile(xml)
        parsed = ET.fromstring(runtime)
        self.assertEqual(parsed.findtext("os/nvram"), "/var/lib/libvirt/images/test/firmware-vars.fd")
        self.assertEqual(parsed.findtext("os/loader"), "/usr/share/OVMF/OVMF_CODE_4M.fd")
        result = self.volume / "runtime.xml"
        result.write_bytes(runtime)
        subprocess.run(["virt-xml-validate", str(result), "domain"], check=True)
        variables.write_bytes(b"incomplete")
        with self.assertRaisesRegex(ValueError, "UEFI variables"):
            self.compile(xml)

    def test_qemu_content_id_after_guest_write(self):
        disk = self.volume / "system.vmdk"
        with disk.open("r+b") as handle:
            handle.seek(512)
            descriptor = handle.read(512)
            for cid, allowed in ((b"816e9b5", True), (b"0", True), (b"100000000", False), (b"", False)):
                with self.subTest(cid=cid):
                    rewritten = re.sub(rb"(?m)^CID=[0-9a-fA-F]+$", b"CID=" + cid, descriptor)
                    handle.seek(512)
                    handle.write(rewritten[:512].ljust(512, b"\0"))
                    handle.flush()
                    if allowed:
                        self.compile(self.xml)
                    else:
                        with self.assertRaisesRegex(ValueError, "expected standalone"):
                            self.compile(self.xml)

    def test_disk_subdirectory(self):
        (self.volume / "disks").mkdir()
        (self.volume / "system.vmdk").rename(self.volume / "disks/system.vmdk")
        self.compile(self.xml.replace(b'file="system.vmdk"', b'file="disks/system.vmdk"'))

    def test_disk_size_plan(self):
        domain = ET.fromstring(self.xml)
        disk = domain.find("devices/disk")
        original = (self.volume / "system.vmdk").read_bytes()
        # Include a partial sector in 90% and vary available space independently.
        fs = SimpleNamespace(f_blocks=100003, f_frsize=4096, f_bavail=5)
        for value, expected in (("auto", (100003 * 4096 * 9 // 5120) * 512),
                                ("1GiB", 1024**3), ("16MiB", None), ("8MiB", None)):
            with self.subTest(value=value), patch("definition.os.statvfs", return_value=fs):
                disk.set("size", value)
                runtime, _, _, _, plan = self.compile(ET.tostring(domain))
                self.assertEqual(plan.targets, {"system.vmdk": expected} if expected else {})
                self.assertNotIn("size", ET.fromstring(runtime).find("devices/disk").attrib)
        self.assertEqual((self.volume / "system.vmdk").read_bytes(), original)

    def test_legacy_size_and_duplicate_setting(self):
        domain = ET.fromstring(self.xml)
        storage = ET.SubElement(ET.SubElement(domain, "metadata"), "storage", xmlns="urn:portable-appliance-launcher")
        ET.SubElement(storage, "disk", target="vda", size="auto")
        fs = SimpleNamespace(f_blocks=100 * 1024**2 // 4096, f_frsize=4096)
        with patch("definition.os.statvfs", return_value=fs):
            *_, plan = self.compile(ET.tostring(domain))
        self.assertEqual(plan.targets, {"system.vmdk": 90 * 1024**2})
        domain.find("devices/disk").set("size", "32GiB")
        with self.assertRaisesRegex(ValueError, "specified twice"):
            self.compile(ET.tostring(domain))

    def test_proportional_growth_and_retry(self):
        gib = 1024**3
        disks = {"a": (10 * gib, "auto"), "b": (20 * gib, "auto"),
                 "c": (5 * gib, "25GiB"), "d": (5 * gib, None)}
        fs = SimpleNamespace(f_blocks=100 * gib // 4096, f_frsize=4096)

        def apply_until_second_auto(path, name, target):
            if name == "b":
                raise OSError("drive full")
            disks[name] = (target, disks[name][1])

        with patch("definition.os.statvfs", return_value=fs):
            plan = disk_growth_plan(self.volume, self.xml, disks)
            self.assertEqual(list(plan.targets.items()), [("c", 25 * gib), ("a", 20 * gib), ("b", 40 * gib)])
            with patch("growth.grow_disk", side_effect=apply_until_second_auto), self.assertRaises(OSError):
                grow_disks(self.volume, plan)
            retry = disk_growth_plan(self.volume, self.xml, disks)
            self.assertEqual(retry.targets, {"b": 40 * gib})
            self.assertIsNone(retry.save_weights)
            with patch("growth.grow_disk") as grow:
                grow_disks(self.volume, retry)
                grow.assert_called_once_with(self.volume, "b", 40 * gib)
            self.assertFalse((self.volume / plan.checkpoint).exists())
            disks["b"] = (40 * gib, "auto")
            self.assertEqual(disk_growth_plan(self.volume, self.xml, disks).targets, {})
            disks["c"] = (50 * gib, "25GiB")
            self.assertEqual(disk_growth_plan(self.volume, self.xml, disks).targets, {})
            disks["c"] = (50 * gib, "55GiB")
            self.assertEqual(disk_growth_plan(self.volume, self.xml, disks).targets, {"c": 55 * gib})

    def test_stale_or_invalid_growth_checkpoint(self):
        mib = 1024**2
        fs = SimpleNamespace(f_blocks=100 * mib // 4096, f_frsize=4096)
        disks = {"a": (10 * mib, "auto"), "b": (20 * mib, "auto")}
        with patch("definition.os.statvfs", return_value=fs):
            plan = disk_growth_plan(self.volume, self.xml, disks)
            record = self.volume / plan.checkpoint
            record.write_bytes(plan.save_weights)
            disks["a"] = (20 * mib, "auto")  # Operator replaced one disk between launches.
            updated = disk_growth_plan(self.volume, self.xml, disks)
            self.assertEqual(updated.targets, {"a": 45 * mib, "b": 45 * mib})
            self.assertNotEqual(updated.save_weights, plan.save_weights)
            for invalid in (b"", b"0 512", b"511 512", b"512 " * 100):
                record.write_bytes(invalid)
                with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "invalid disk growth checkpoint"):
                    disk_growth_plan(self.volume, self.xml, disks)

    def test_proportional_rounding(self):
        self.assertEqual(proportional_targets({"a": 512, "b": 1024}, 5), {"a": 1024, "b": 1536})
        self.assertEqual(proportional_targets({"a": 512, "b": 512}, 3), {"a": 1024, "b": 512})

    def test_failed_copy_or_comparison_keeps_the_original(self):
        disk = self.volume / "system.vmdk"
        original = disk.read_bytes()
        inode = disk.stat().st_ino
        for step in ("create", "convert", "compare"):
            def fail_at_step(args, **kwargs):
                return subprocess.CompletedProcess(args, int(step in args))
            with self.subTest(step=step), patch("growth.subprocess.run", side_effect=fail_at_step):
                with self.assertRaisesRegex(ValueError, step):
                    grow_disk(self.volume, disk.name, 32 * 1024**2)
                self.assertEqual(disk.stat().st_ino, inode)
                self.assertEqual(disk.read_bytes(), original)
                self.assertFalse(list(self.volume.glob(".pal-grow-*")))

    def test_invalid_storage(self):
        domain = ET.fromstring(self.xml)
        storage = ET.SubElement(ET.SubElement(domain, "metadata"), "storage", xmlns="urn:portable-appliance-launcher")
        disk = ET.SubElement(storage, "disk", target="vda")
        for value in ("0GiB", "-8GiB", "80", "90%", "2TiB", "5TiB", "1.5GiB", "AUTO"):
            disk.set("size", value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.compile(ET.tostring(domain))
        disk.set("size", "1GiB")
        disk.set("target", "vdb")
        with self.assertRaisesRegex(ValueError, "does not name"):
            self.compile(ET.tostring(domain))
        disk.set("target", "vda")
        ET.SubElement(storage, "disk", target="vda", size="auto")
        with self.assertRaisesRegex(ValueError, "duplicate storage target"):
            self.compile(ET.tostring(domain))

    def test_unapproved_definition(self):
        for xml in (self.xml.replace(b'type="kvm"', b'type="qemu"'),
                    self.xml.replace(b'network="default"', b'network="other"'),
                    self.xml.replace(b'4096', b'999999'), self.xml.replace(b'</devices>', b'<extra/></devices>'),
                    self.xml.replace(b'</devices>', b'<graphics type="vnc" port="5900"/></devices>'),
                    self.xml.replace(b'<uuid>', b'<name>duplicate</name><uuid>')):
            with self.subTest(xml=xml), self.assertRaises(ValueError):
                self.compile(xml)

    def test_refuse_symlinks_and_parent_paths(self):
        (self.volume / "alias.vmdk").symlink_to(self.volume / "system.vmdk")
        for path in ("alias.vmdk", "../system.vmdk", "/system.vmdk"):
            with self.subTest(path=path), self.assertRaises((OSError, ValueError)):
                open_regular(self.volume, path)

    def test_refuse_distribution_disk(self):
        disk = self.volume / "system.vmdk"
        disk.unlink()
        subprocess.run(["qemu-img", "create", "-q", "-f", "vmdk", "-o", "subformat=streamOptimized",
                        str(disk), "16M"], check=True)
        with self.assertRaises(ValueError):
            self.compile(self.xml)


if __name__ == "__main__":
    unittest.main()
