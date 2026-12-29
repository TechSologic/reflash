"""Check exFAT mount permissions, exact path spelling and a QCOW2 file larger than 4 GiB."""
import argparse
from pathlib import Path
import subprocess
import tempfile
from xml.etree import ElementTree as ET

from boot_image import MARKER, ROOT, appliance_disk, boot, guest_command


def exercise(vm, fsid, digest):
    vm.timeout = 300

    def cmd(command):
        return guest_command(vm, command)

    cmd(f'dev=/dev/disk/by-uuid/{fsid}; vol=/run/appliance-launcher/{fsid}/volume')
    cmd(f'appliance start {fsid} {digest}')
    cmd('findmnt -rn -t exfat -O rw,nodev,nosuid,noexec -M "$vol" && '
        'test "$(stat -c %U:%a "$vol/Disks/os.qcow2")" = libvirt-qemu:600 && '
        'test "$(stat -c %a "$vol/Disks")" = 700')
    cmd('budget=$(( $(stat -f -c %b "$vol") * $(stat -f -c %S "$vol") * 9 / 5120 * 512 )); '
        'test "$budget" -gt 4294967296 && '
        'test "$(virsh domblkinfo example-appliance vda | awk \'/Capacity/{print $2}\')" = "$budget"')

    # Fill the offline sparse image in small chunks. Both the underlying file
    # and the guest-visible data must cross the FAT32 boundary.
    cmd('virsh destroy example-appliance && appliance maintain && mount -t exfat "$dev" /mnt')
    print(cmd('f=/mnt/Disks/os.qcow2; for i in $(seq 0 64); do echo "write -P 0x47 $((i*64))M 64M"; done | '
              'qemu-io -f qcow2 "$f" >/run/write.log && stat -c "QCOW2 file size %s bytes" "$f" && '
              'test "$(stat -c %s "$f")" -gt 4294967296 && qemu-img check -q -f qcow2 "$f" && umount /mnt'),
          flush=True)
    second = cmd(f'appliance start {fsid} {digest}')
    assert "Growing " not in second, second
    cmd('virsh destroy example-appliance && appliance maintain && mount -t exfat -o ro "$dev" /mnt && '
        'qemu-io -r -f qcow2 -c "read -P 0x47 4096M 1M" /mnt/Disks/os.qcow2 && umount /mnt')

    cmd('mount -t exfat "$dev" /mnt && mv /mnt/Disks /mnt/temp && mv /mnt/temp /mnt/DISKS && umount /mnt')
    scan = cmd("appliance scan 2>&1")
    assert "incorrect filename case: Disks" in scan and digest not in scan, scan
    print("exFAT permissions, large disk, repeat launch and case checks passed.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="launcher-exfat-") as work:
        directory = Path(work)
        files = directory / "files"
        (files / "Disks").mkdir(parents=True)
        domain = ET.parse(ROOT / "examples" / MARKER)
        domain.find("memory").text = "128"
        domain.find("vcpu").text = "1"
        domain.find("devices/disk").set("size", "auto")
        domain.find("devices/disk/source").set("file", "Disks/os.qcow2")
        domain.write(files / MARKER)
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", files / "Disks/os.qcow2", "8M"], check=True)
        media = appliance_disk(directory, "large", files, filesystem="exfat", extra_mib=6144)
        boot(args.iso.resolve(strict=True), directory, True, media, files / MARKER, exercise=exercise)
