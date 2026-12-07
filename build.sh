#!/bin/bash
set -euo pipefail

repo=$(cd -- "$(dirname -- "$0")" && pwd -P)
destination=
if [[ $# == 2 && $1 == --output ]]; then
    destination=$(realpath -m -- "$2")
    if [[ -e $destination || -L $2 ]]; then
        echo "Output directory already exists: $2" >&2
        exit 1
    fi
elif [[ $# != 0 ]]; then
    echo "Usage: $0 [--output NEW_DIRECTORY]" >&2
    exit 2
fi
# shellcheck source=/dev/null
. /etc/os-release
if [[ $EUID != 0 || $ID != debian || ${VERSION_CODENAME:-} != trixie || $(dpkg --print-architecture) != amd64 ]]; then
    echo "Run as root in a dedicated Debian 13 amd64 build environment." >&2
    exit 1
fi
for tool in lb debootstrap xorriso unsquashfs git sha256sum cc rsvg-convert; do
    command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 1; }
done
git_source=(git -c "safe.directory=$repo" -C "$repo")
revision=$("${git_source[@]}" rev-parse HEAD)
if [[ -n $("${git_source[@]}" status --porcelain --untracked-files=normal) ]]; then
    revision="$revision (working tree modified)"
fi

workspace=$(mktemp -d /var/tmp/reflash-build.XXXXXXXX)
echo "Build workspace: $workspace"
cd "$workspace"
trap 'echo "Build failed. Inspect the workspace at $workspace" >&2' ERR
if [[ -n ${LIVE_BUILD_CACHE:-} ]]; then
    cache=$(realpath -e -- "$LIVE_BUILD_CACHE")
    [[ -d $cache && $(stat -c %u "$cache") == 0 && -z $(find "$cache" -maxdepth 0 -perm /022 -print) ]]
    exec 9>"$cache/.build-lock"
    flock 9
    ln -s "$cache" cache
fi
cmdline="boot=live noautologin quiet nopersistence noresume systemd.gpt_auto=0 systemd.swap=0"
lb config --ignore-system-defaults --distribution trixie --architecture amd64 \
    --binary-image iso-hybrid --bootloaders "syslinux grub-efi" \
    --image-name reflash --iso-volume PAL_LIVE --iso-application "Reflash Security Host" \
    --archive-areas "main non-free-firmware" --debian-installer none \
    --bootappend-live "$cmdline" --bootappend-live-failsafe "$cmdline" \
    --mirror-bootstrap https://deb.debian.org/debian \
    --mirror-chroot-security https://deb.debian.org/debian-security \
    --debootstrap-options "--include=ca-certificates" \
    --apt-recommends false --firmware-binary false --firmware-chroot false \
    --chroot-squashfs-compression-type zstd --memtest none
tar -C "$repo/config" --exclude=__pycache__ -cf - . | tar -C config -xf -
cc -O2 -Wall -Wextra -Werror -o config/includes.chroot/usr/local/lib/appliance_launcher/ntfs-repair \
    "$repo/src/ntfs-repair.c" -lntfs-3g
lb build 2>&1 | tee build.log
image=reflash-amd64.hybrid.iso
test -s "$image"
test -s chroot.packages.live
xorriso -indev "$image" -report_el_torito plain >boot-catalog 2>/dev/null
grep -q BIOS boot-catalog
grep -q UEFI boot-catalog
test -s binary/live/filesystem.squashfs
unsquashfs -s binary/live/filesystem.squashfs >/dev/null

release=${destination:-$repo/dist/$(basename "$workspace")}
mkdir -p -- "$(dirname -- "$release")"
stage=$(mktemp -d -- "$(dirname -- "$release")/.pending.XXXXXXXX")
mv "$image" "$stage/"
cp chroot.packages.live "$stage/packages.txt"
{
    echo "Source: $revision"
    echo "Distribution: trixie"
    echo "Appliance disk formats: qcow2 vmdk"
    echo "Appliance memory sizing: fixed auto"
    dpkg-query -W live-build debootstrap squashfs-tools xorriso
} > "$stage/build.txt"
(cd "$stage" && sha256sum "$image" packages.txt build.txt >SHA256SUMS && sha256sum --check SHA256SUMS)
if [[ -n ${SIGNING_KEY:-} ]]; then
    "$repo/scripts/sign-release.sh" "$stage" "$release"
    rm -r -- "$stage"
else
    chmod 755 "$stage"
    mv -T --no-clobber -- "$stage" "$release"
    [[ ! -d $stage ]] || { echo "Output directory already exists: $release" >&2; exit 1; }
fi
echo "Artifacts: $release"
