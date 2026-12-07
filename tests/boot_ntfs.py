"""Boot the ISO with disposable compressed NTFS partitions and check limited dirty-volume recovery."""
import argparse
import functools
import hashlib
import lzma
from pathlib import Path
import shutil
import subprocess
import tempfile

from boot_image import MARKER, appliance_disk, boot, guest_command


def check_media(vm, fsid, digest, *, original_hash, state, short_names_disabled=False):
    guest_command(vm, f'dev=/dev/disk/by-uuid/{fsid}; test -b "$dev" && '
                      f'test "$(sha256sum "$dev" | cut -d" " -f1)" = {original_hash}')
    guest_command(vm, 'ntfsinfo -F /system.qcow2 "$dev" | grep -F COMPRESSED')
    # These tools modify only the throwaway USB partition created by this test.
    if state not in ("clean", "hibernated", "write-protected"):
        guest_command(vm, 'ntfsfix "$dev" && ntfsinfo -f -m "$dev" | grep -F "0x0001"')
    if short_names_disabled:
        # Attribute 0x70 of $Volume (MFT record 3) holds the flags at offset 10.
        guest_command(vm, 'ntfscat -f -i 3 -a 112 "$dev" > /run/qa-volume-info && '
                          'python3 -c \'from pathlib import Path; p=Path("/run/qa-volume-info"); '
                          'b=bytearray(p.read_bytes()); assert len(b)==12; b[10] |= 0x80; p.write_bytes(b)\' && '
                          'ntfscp -f -i -a 112 "$dev" /run/qa-volume-info 3')
        initial_flags = "0x0081" if state == "dirty" else "0x0080"
        guest_command(vm, f'ntfsinfo -fm "$dev" | grep -F "Volume Flags: {initial_flags}"')
    if state in ("hibernated", "dirty-hibernated"):
        guest_command(vm, 'printf HIBR >/run/qa-hibernation && truncate -s 4096 /run/qa-hibernation && '
                          'ntfscp -f "$dev" /run/qa-hibernation /hiberfil.sys')
    if state in ("bad-bitmap", "bad-journal"):
        # Change an allocation bit or invalidate the journal restart pages.
        inode, mutation = ((6, "b[400] ^= 1") if state == "bad-bitmap" else (2, "b[:8192] = bytes(8192)"))
        guest_command(vm, f'ntfscat -f -i {inode} "$dev" > /run/qa-meta && '
                          f'python3 -c \'from pathlib import Path; p=Path("/run/qa-meta"); '
                          f'b=bytearray(p.read_bytes()); {mutation}; p.write_bytes(b)\' && '
                          f'ntfscp -f -i "$dev" /run/qa-meta {inode}')
    if state in ("blank-boot-copy", "conflicting-boot-copy"):
        guest_command(vm, 'offset=$(( $(blockdev --getsize64 "$dev") - 512 )); '
                          'dd if=/dev/zero of="$dev" bs=512 count=1 oflag=seek_bytes '
                          'seek="$offset" conv=notrunc status=none')
        if state == "conflicting-boot-copy":
            guest_command(vm, 'printf X | dd of="$dev" bs=1 seek="$offset" conv=notrunc status=none')
    if state == "write-protected":
        guest_command(vm, 'blockdev --setro "$dev" && test "$(blockdev --getro "$dev")" = 1')
    guest_command(vm, 'before=$(sha256sum "$dev")')
    guest_command(vm, f'appliance scan | grep -Fq {digest} && ! appliance start {fsid} ' + '0' * 64 +
                      ' && test "$(sha256sum "$dev")" = "$before"')

    if state in ("clean", "dirty", "blank-boot-copy"):
        # This fixture has no bootable guest OS to modify either file.
        guest_command(vm, 'disk_hash=$(ntfscat -f "$dev" /system.qcow2 | sha256sum)')
        result = guest_command(vm, f'appliance start {fsid} {digest}')
        if ("The dirty flag was cleared" in result) != (state != "clean"):
            raise RuntimeError("unexpected dirty-flag repair status")
        if state == "blank-boot-copy" and "Restored the blank NTFS backup boot sector" not in result:
            raise RuntimeError("missing boot sector repair message")
        guest_command(vm, 'virsh destroy example-appliance && appliance maintain')
        expected_flags = "0x0080" if short_names_disabled else "0x0000"
        guest_command(vm, f'ntfsinfo -m "$dev" | grep -F "Volume Flags: {expected_flags}" && '
                          'test "$(ntfscat "$dev" /system.qcow2 | sha256sum)" = "$disk_hash" && '
                          f'ntfscat "$dev" /portable-appliance-launcher.xml | sha256sum | grep -Fq {digest}')
        if state == "blank-boot-copy":
            guest_command(vm, 'cmp -n 512 -i "0:$offset" "$dev" "$dev"')
    else:
        result = guest_command(vm, f'! appliance start {fsid} {digest}')
        if state == "write-protected":
            if "drive reports it is write-protected" not in result or "chkdsk" in result.lower():
                raise RuntimeError("missing write-protection instructions")
        elif state == "hibernated":
            if "NTFS detected Windows hibernation" not in result:
                raise RuntimeError("missing hibernation instructions")
        elif not any(term in result.lower() for term in ("chkdsk", "shut down windows")):
            raise RuntimeError("missing recovery instructions")
        guest_command(vm, 'test "$(sha256sum "$dev")" = "$before"')
    guest_command(vm, f'test -z "$(virsh list --uuid)" && ! mountpoint -q /run/appliance-launcher/{fsid}/volume && '
                      f'test ! -f /run/appliance-launcher/{fsid}/session.json')


def check_windows_unplug(iso, directory, state):
    # Windows formatted this virtual USB and was stopped while writing /activity.
    # The full $LogFile matters. Setting a dirty bit cannot reproduce this case.
    fixture = Path(__file__).parent / "fixtures" / "windows-unclean-usb.raw.xz"
    image = directory / "windows.raw"
    with lzma.open(fixture, "rb") as compressed, image.open("xb") as disk:
        shutil.copyfileobj(compressed, disk)
    with image.open("r+b") as disk:
        # The first MBR partition starts at sector 128 on this Windows image.
        offset = 128 * 512
        if state == "damaged journal":
            # Its $LogFile occupies 512 clusters beginning at LCN 15863.
            # Keep valid restart pages but make the transaction records unreadable.
            for page in range(2, 512):
                record = offset + (15863 + page) * 4096
                disk.seek(record)
                if disk.read(4) == b"RCRD":
                    disk.seek(record)
                    disk.write(b"BAD!")
        elif state == "bad allocation":
            # Flip an unused allocation bit outside the interrupted writes.
            pos = offset + 16375 * 4096 + 5200
            disk.seek(pos)
            assert disk.read(1) == b"\x00"
            disk.seek(pos)
            disk.write(b"\x01")
        disk.seek(offset)
        partition = directory / "windows.ntfs"
        with partition.open("xb") as out:
            shutil.copyfileobj(disk, out)
    with partition.open("rb") as volume:
        original = hashlib.file_digest(volume, "sha256").hexdigest()
    definition = directory / MARKER
    definition.write_bytes(subprocess.check_output(["ntfscat", "-f", partition, "/" + MARKER]))
    partition.unlink()

    def exercise(vm, fsid, digest):
        guest_command(vm, f'dev=/dev/disk/by-uuid/{fsid}; vol=/run/appliance-launcher/{fsid}/volume; '
                          f'test "$(sha256sum "$dev" | cut -d" " -f1)" = {original} && '
                          '! ntfscat -f "$dev" /activity/new117.txt')
        if state == "damaged journal":
            refusal = guest_command(vm, f'! appliance start {fsid} {digest}')
            assert "NTFS journal recovery stopped" in refusal, refusal
            guest_command(vm, f'test "$(sha256sum "$dev" | cut -d" " -f1)" = {original} && '
                              'test -z "$(virsh list --uuid)" && ! mountpoint -q "$vol"')
            return
        if state == "bad allocation":
            first = guest_command(vm, f'! appliance start {fsid} {digest}')
            assert "Journal replay finished" in first and "chkdsk" in first, first
            guest_command(vm, 'ntfsinfo -fm "$dev" | grep -F "Volume Flags: 0x0081" && before=$(sha256sum "$dev")')
            second = guest_command(vm, f'! appliance start {fsid} {digest}')
            assert "chkdsk" in second and "Replaying" not in second, second
            guest_command(vm, 'test "$before" = "$(sha256sum "$dev")" && '
                              'test -z "$(virsh list --uuid)" && ! mountpoint -q "$vol"')
            return
        first = guest_command(vm, f'appliance start {fsid} {digest}')
        assert "Replaying the NTFS journal" in first and "The dirty flag was cleared" in first, first
        guest_command(vm, 'virsh domid replaytest && tr -d "\\r" < "$vol/activity/new117.txt" | grep -Fxq 117 && '
                          'grep -Fq verified-before-disconnect "$vol/canary.txt" && '
                          f'sha256sum "$vol/{MARKER}" | grep -Fq {digest} && '
                          'virsh destroy replaytest && appliance maintain')
        guest_command(vm, 'ntfsinfo -m "$dev" | grep -F "Volume Flags: 0x0080"')
        again = guest_command(vm, f'appliance start {fsid} {digest}')
        assert "Replaying" not in again, again
        guest_command(vm, 'virsh destroy replaytest && appliance maintain')

    boot(iso, directory, True, (image, "B6D0095ED00925E9"), definition, exercise)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    iso = parser.parse_args().iso.resolve(strict=True)
    for state in ("recoverable journal", "damaged journal", "bad allocation"):
        with tempfile.TemporaryDirectory(prefix="launcher-unplug-") as work:
            check_windows_unplug(iso, Path(work), state)
        print(f"Windows unplugged USB with {state} passed.", flush=True)
    cases = [(True, "hibernated", False), (False, "dirty", False), (True, "dirty-hibernated", False),
             (False, "bad-bitmap", False), (True, "bad-journal", False), (False, "blank-boot-copy", False),
             (True, "conflicting-boot-copy", False), (True, "clean", True), (False, "hibernated", True),
             (True, "dirty", True), (False, "write-protected", True)]
    for cold, state, short_names_disabled in cases:
        with tempfile.TemporaryDirectory(prefix="launcher-ntfs-") as work:
            directory = Path(work)
            media = appliance_disk(directory, "windows", filesystem="ntfs")
            with media[0].open("rb") as disk:
                disk.seek(1024**2)
                original_hash = hashlib.file_digest(disk, "sha256").hexdigest()
            check = functools.partial(check_media, original_hash=original_hash, state=state,
                                      short_names_disabled=short_names_disabled)
            boot(iso, directory, cold, media, exercise=check, host_memory=6144)
        setting = " with 8.3 names disabled" if short_names_disabled else ""
        print(f"Read-only discovery and {state} NTFS launch checks{setting} passed.", flush=True)
