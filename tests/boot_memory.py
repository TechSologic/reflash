"""Check the packaged appliance's automatic RAM on a booted Reflash ISO."""
import argparse
from functools import partial
import hashlib
from pathlib import Path
import re
import tempfile
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from boot_image import MARKER, PARTITION_TYPES, appliance_disk, boot, guest_command


def check(vm, fsid, digest, *, expect_shortfall):
    command = f"appliance start {fsid} {digest}"
    if expect_shortfall:
        message = guest_command(vm, "! " + command)
        shortfall = re.search(r"Need (\d+) MiB more for 4096 MiB guest RAM and 1024 MiB host reserve "
                              r"\((\d+) MiB available\)", message)
        assert shortfall and int(shortfall[1]) == 5120 - int(shortfall[2]) > 0, message
        guest_command(vm, f'test -z "$(virsh list --uuid)" && ! mountpoint -q /run/appliance-launcher/{fsid}/volume')
        print(shortfall[0], flush=True)
        return

    message = guest_command(vm, command)
    chosen = re.search(r"Starting the appliance with (\d+) MiB RAM \((\d+) MiB available before launch\)", message)
    assert chosen, message
    ram, available = map(int, chosen.groups())
    assert ram == min(32768, available - 1024) and ram >= 4096, message
    guest_command(vm, 'test "$(virsh domstate unolock-flatcar)" = running')
    guest_command(vm, f"""test "$(virsh dominfo unolock-flatcar | awk '/Max memory/ {{print $3}}')" = {ram * 1024}""")
    guest_command(vm, f'echo "{digest}  /run/appliance-launcher/{fsid}/volume/{MARKER}" | sha256sum -c -')
    guest_command(vm, 'virsh destroy unolock-flatcar && appliance maintain && test -z "$(virsh list --uuid)"')
    print(chosen[0], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("appliance_zip", type=Path)
    parser.add_argument("--filesystem", choices=PARTITION_TYPES, default="ext4")
    parser.add_argument("--emulate-host", action="store_true", help="simulate AMD virtualization extensions")
    parser.add_argument("--host-mib", type=int, default=8192)
    parser.add_argument("--expect-shortfall", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        files = work / "files"
        with ZipFile(args.appliance_zip) as archive:
            assert sorted(archive.namelist()) == sorted([MARKER, "firmware-vars.fd", "unolock-flatcar-amd64.qcow2"])
            archive.extractall(files)
        xml = ET.parse(files / MARKER)
        assert xml.find("memory").attrib == {"unit": "MiB", "size": "auto"} and xml.findtext("memory") == "4096"
        media = appliance_disk(work, "packaged", files=files, filesystem=args.filesystem, extra_mib=384)
        if args.expect_shortfall:
            with media[0].open("rb") as image:
                original = hashlib.file_digest(image, "sha256").digest()
        boot(args.iso.resolve(), work, True, media, files / MARKER,
             partial(check, expect_shortfall=args.expect_shortfall), True,
             host_memory=args.host_mib, emulate_host=args.emulate_host)
        if args.expect_shortfall:
            with media[0].open("rb") as image:
                assert hashlib.file_digest(image, "sha256").digest() == original, "refused appliance drive changed"


if __name__ == "__main__":
    main()
