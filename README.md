# Reflash Security Host

Reflash runs virtual appliances from a separate drive. The host boots from a read-only USB image and offers no remote login. Host maintenance uses the local console.

To update the host operating system and hypervisor, flash the new image to a spare boot USB, shut down, swap sticks and reboot. Your appliance and its data stay on their own drive. The UnoLock Federated Node uses Reflash so operators can apply host security updates independently of the node application. [Host update instructions](#update-the-host-os-and-hypervisor)

| Drive | What it carries |
| --- | --- |
| **Boot USB** | A read-only Debian Live system with KVM, QEMU and libvirt. Boot the PC from this drive to run appliances without installing software on its internal disk. |
| **Appliance drive** | The guest operating system, application and persistent data in writable virtual disks, plus an XML file describing the VM. UEFI guests also carry their firmware settings here. |

The same Reflash boot USB can run other compatible virtual appliances. If you replace the PC, shut down the guest and move both drives. The appliance boots on the new machine with its saved data and virtual hardware identity.

## Quick start

You'll need an x86-64 PC that can boot from USB, with Intel VT-x or AMD-V enabled and enough RAM for Debian Live and the guest. Have a spare USB stick for Reflash and a separate USB drive or external USB SSD for the appliance. For a first trial without an existing VM, use the [disposable Debian test appliance](#disposable-debian-test-appliance).

1. **Get the Reflash ISO.** [Build it from source](#build-from-source) on Debian 13, or [verify a signed ISO](#download-and-verify-the-signed-iso) if one is available. [Reflash releases](https://github.com/TechSologic/reflash/releases)
2. **Write the boot USB.** Disconnect the appliance drive first. Reflash requires a direct, byte-for-byte write of the ISO to the spare stick. In Rufus, select **Write in DD Image mode**. balenaEtcher writes directly by default. Flashing erases the selected drive. [USB writing instructions](#create-a-bootable-usb)
3. **Prepare the appliance drive.** With the guest shut down, copy its disks and any UEFI variables file to an ext4, NTFS, [exFAT](#exfat-appliance-drives) or [FAT32](#fat32-appliance-drives) partition. Place `portable-appliance-launcher.xml` at the partition root. Use the appliance's supplied XML or adapt the example to match your guest. [Example XML](examples/portable-appliance-launcher.xml) · [Supported disks and drive layout](#prepare-the-appliance-drive) · [UnoLock Flatcar appliance](#unolock-flatcar-appliance)
4. **Boot the appliance.** Plug in both drives, select the boot USB in the PC's boot menu and let the default entry start. Use Ethernet with a default route for a hands-free boot. If **Wi-Fi setup** appears, connect to a network or type **O** and press **Enter** to continue offline. The guest takes over the monitor and keyboard.
5. **Shut down before moving.** Shut down from inside the guest. Wait for **Safe to remove** before unplugging the appliance drive. To run it on another compatible PC, power down the host PC and repeat step 4 there with the same two drives.

Reflash is in alpha. The portability test moved a guest between two virtual hosts and verified its UUID, MAC address and a value written to its disk. Physical PC and Wi-Fi adapter coverage is still pending. [Validation results](docs/validation.md)

## Download and verify the signed ISO

Choose a signed Reflash release and download the following three files from its **Assets** into one folder. If a signed ISO is unavailable, build Reflash from source. [Reflash releases](https://github.com/TechSologic/reflash/releases) · [Source build instructions](#build-from-source)

- `reflash-amd64.hybrid.iso` — the bootable USB image.
- `reflash-amd64.hybrid.iso.asc` — the signature for that exact ISO.
- `release-key.asc` — the public signing key. A copy is also available in [the source repository](keys/release-key.asc).

With GnuPG installed, open a terminal in the download folder and run `gpg --show-keys --with-fingerprint release-key.asc`. Check that it shows one primary key and that its full fingerprint matches the project fingerprint below. On a first download, confirm this fingerprint through a trusted copy of the project documentation or with the maintainer.

```text
EFDA 60AD BAFB 1249 52D4  523A 2832 B3F4 5429 3693
```

```sh
iso=reflash-amd64.hybrid.iso
gpg --dearmor --output launcher-release.gpg release-key.asc
gpgv --keyring ./launcher-release.gpg "$iso.asc" "$iso"
```

For a release whose ISO carries the original filename, set `iso=portable-appliance-launcher-amd64.hybrid.iso` in the commands above. The project key displays its original user ID, **Portable Appliance Launcher Release Signing**. After `gpgv` reports **Good signature** for the verified key and exits successfully, continue to [Create a bootable USB](#create-a-bootable-usb). If verification fails, stop before flashing and download the files again.

## Create a bootable USB

**Direct (DD) writing is required.** Write the Reflash ISO byte-for-byte to the whole boot USB so it retains the ISO9660 filesystem Reflash needs at startup. Use a spare USB drive larger than the ISO and disconnect your appliance drive before writing. **Flashing erases the entire selected drive.**

1. Open balenaEtcher, choose **Flash from file** and select `reflash-amd64.hybrid.iso`. [Download balenaEtcher](https://etcher.balena.io/)
2. Choose **Select target** and identify the boot USB by its name and capacity. Choose **Flash!** and wait for writing and validation to finish.
3. If the operating system offers to format the drive afterward, cancel the prompt. Safely eject the boot USB.

**Rufus on Windows.** Select the spare boot USB under **Device**, select the ISO and click **Start**. At the ISOHybrid prompt, choose **Write in DD Image mode**. The **ISO Image mode** option extracts the files onto a new filesystem. A stick written that way can show the boot menu and then fail to find the live filesystem. When Rufus shows **READY** after the DD write, safely eject the USB. [Rufus FAQ](https://github.com/pbatard/rufus/wiki/FAQ)

## Update the host OS and hypervisor

1. Verify the updated Reflash ISO and write it directly to a spare boot USB on another computer using balenaEtcher or Rufus in **DD Image mode**. The node can keep running while you prepare the stick. [Verify the ISO](#download-and-verify-the-signed-iso) · [Write the boot USB](#create-a-bootable-usb)
2. Shut down the node from inside the guest. Wait for **Safe to remove**, then power off the host PC.
3. Swap the old boot USB for the updated one. Leave the existing appliance drive connected, boot from the new stick and confirm the node starts.

Keep the previous boot USB until you have checked the guest console and reached the service. To return to that host version, shut down cleanly and swap the boot sticks again. Check that the older image accepts the appliance's XML first, especially if you have enabled disk growth. Swapping boot sticks selects a host version. Restoring earlier guest data requires an appliance backup. Guest OS and UnoLock application updates are managed inside the appliance.

## Prepare the appliance drive

Reflash detects ext4, NTFS, exFAT and FAT32 appliance partitions automatically. All four use the same XML configuration. The example BIOS appliance has two files at the partition root.

```text
portable-appliance-launcher.xml
system.qcow2
```

Keep the exact filename `portable-appliance-launcher.xml` on new and existing drives so Reflash can discover the appliance. The definition can contain up to 64 KiB and uses a restricted subset of libvirt domain XML. Set each `<source file="…"/>` relative to the partition root. Paths may contain up to eight components. Each component starts with a letter or digit and contains up to 63 ASCII letters, digits, periods, underscores or hyphens in total. Use ordinary files with a single link on that filesystem. Use standalone QCOW2 images for new appliances. Existing VMDKs keep their original filenames and XML. Start with a backup made while the guest is shut down. [QCOW2 example](examples/portable-appliance-launcher.xml) · [VMDK example](examples/vmdk/portable-appliance-launcher.xml)

| Guest setting | What to put on the drive or in the XML |
| --- | --- |
| Disks | One to eight standalone QCOW2 or `monolithicSparse` VMDK files attached as VirtIO disks. Use `type="qcow2"` for QCOW2 and `type="vmdk"` for VMDK. Give each disk its own source file and VirtIO target (`vda` through `vdh`). Preserve the original disk order. The guest needs VirtIO disk support. |
| Identity and resources | Keep the existing guest UUID and virtual NIC MAC address when moving an appliance. Give new appliances distinct identifiers. Set 64–32768 MiB RAM and 1–16 vCPUs. Use fixed or automatic [guest RAM](#size-guest-ram-automatically). The host must have at least as many available logical CPUs as requested vCPUs. |
| Machine and boot mode | Match the guest's BIOS or UEFI boot mode and virtual machine type. Reflash supports `pc-i440fx-10.0` and `pc-q35-10.0`. The example uses BIOS and includes a serial console. |
| UEFI settings | Set `<os firmware="efi">` and include `<nvram>firmware-vars.fd</nvram>` inside it. Bring an existing guest's populated OVMF variables file from the matching 4 MiB layout. For a new guest, copy Debian's `/usr/share/OVMF/OVMF_VARS_4M.fd` to the drive as `firmware-vars.fd` once. Keep that file with the disks. |

Use one VirtIO interface on the `default` NAT network and one `<console type="pty"/>`. Reflash supplies the graphical display. Its local monitor shows the guest VGA console during normal boot. A guest serial login also requires the guest OS to enable its serial console.

The QCOW2 reader accepts clean standalone v2 and v3 images with standard 16-bit refcounts. Backing chains, external data files, encryption, internal snapshots and persistent bitmaps are outside the portable disk profile. Create new images using QEMU's default QCOW2 settings.

After an unexpected disconnect, plug the NTFS appliance drive back in and leave it connected during startup. If Windows left a recoverable journal, Reflash previews and replays the recorded filesystem updates automatically, even when Windows left the dirty flag clear. The screen shows when replay and the filesystem check are in progress. Once the checks pass, Reflash clears the dirty flag, mounts the drive for writing and starts the appliance. Existing NTFS-compressed appliance files are supported.

Safely ejecting the drive after copying is still the best way to finish a transfer. Recovery can restore recorded filesystem changes. Data that never reached the drive can still be lost.

If Reflash asks for a Windows check, connect the drive to Windows and run `chkdsk X: /f` in an Administrator terminal, replacing `X:` with the appliance drive’s letter. If Windows was hibernated with the drive attached, resume that Windows session first. Safely eject the drive before reconnecting it to the host.

### exFAT appliance drives

Use an exFAT data partition with a volume ID. Extract the appliance ZIP so that `portable-appliance-launcher.xml` is at the partition root. Match the spelling and case of every directory and filename in the XML. Reflash skips bootable and EFI system partitions.

exFAT supports disk files larger than 4 GiB. Reflash uses the standard [disk growth settings](#grow-an-appliance-disk-automatically) on exFAT. Wait for **Safe to remove** before disconnecting the drive. Reflash does not automatically repair exFAT volumes after an unexpected disconnect.

If an older Reflash image keeps waiting with an exFAT appliance connected, update the **boot USB** to a build that supports exFAT. You can keep the existing exFAT partition and appliance files.

### FAT32 appliance drives

Use a FAT32 data partition with a volume ID. Keep the exact spelling and case of the XML and the filenames it references. Reflash skips EFI system partitions and partitions marked bootable. FAT12 and FAT16 are unsupported. The boot USB still requires a direct ISO write.

**Each file must stay below 4 GiB** (4,294,967,295 bytes maximum). A sparse QCOW2 or VMDK can start small and grow as the guest writes. For example, the UnoLock appliance starts with a 20 GiB virtual disk. Use ext4, NTFS or exFAT for a long-running node so its disk file can grow past the FAT32 limit. On FAT32, a disk write error pauses the guest even if the partition has free space.

### UnoLock Flatcar appliance

For an UnoLock KVM bundle prepared for Reflash, verify the appliance files against the bundle's manifest before first boot. Copy `portable-appliance-launcher.xml`, `firmware-vars.fd` and the writable QCOW2 together to the appliance partition. The supplied definition already selects UEFI, the VirtIO disk and the virtual network interface. For an existing node, move its current files together after shutdown so you keep its identity and data.

If you are preparing a **fresh** UnoLock appliance from a standalone QCOW2, keep the verified download and put a writable copy on the appliance drive. Start with the example XML, give the VM its own UUID and MAC address, use 1 vCPU and 4096 MiB RAM, and set the disk source to the exact QCOW2 filename. Replace the example's BIOS `<os>` block with the following block and supply the new guest's OVMF variables file as described above.

```xml
<os firmware="efi">
  <type arch="x86_64" machine="pc-q35-10.0">hvm</type>
  <boot dev="hd"/>
  <nvram>firmware-vars.fd</nvram>
</os>
```

Connect the host to the internet for first registration. When the fresh node shows its invitation on the private guest screen, scan it with the UnoLock app. After a registered node restarts, sign in to the saved node and unlock it. [UnoLock appliance verification and first setup](https://docs.unolock.com/self-hosted/install.html)

### Size guest RAM automatically

The UnoLock appliance ZIP contains `<memory unit="MiB" size="auto">4096</memory>`. At each launch Reflash reads Linux’s `MemAvailable`, leaves 1024 MiB for QEMU and the running host, and assigns the rest to the guest up to 32768 MiB. The number in the element is the guest minimum. For example, 7556 MiB available gives the guest 6532 MiB. Reflash reports the selected size at startup. If the minimum and reserve will not fit, it reports how many more MiB it needs.

The setting travels with the appliance. Moving it to a smaller PC can reduce the RAM on its next boot. For a fixed 4 GiB guest, use `<memory unit="MiB">4096</memory>`. Fixed settings retain the 384 MiB host reserve. Use the matching boot ISO for an appliance that requests automatic RAM.

<a id="grow-a-vmdk-automatically"></a>

### Grow an appliance disk automatically

The UnoLock ZIP starts with a 20 GiB disk. To grow it, shut down the guest, back up the appliance drive and edit the `<disk>` in `portable-appliance-launcher.xml`. For example, add `size="64GiB"` for a fixed minimum or `size="auto"` to share the drive's capacity. Use the QCOW2-capable boot ISO from the same download set. [QCOW2 validation](docs/validation.md#qcow2-disk-sizing)

For a three-disk appliance, place the following entries inside `<devices>`.

```xml
<disk type="file" device="disk" size="30GiB">
  <driver name="qemu" type="qcow2"/>
  <source file="system.qcow2"/>
  <target dev="vda" bus="virtio"/>
</disk>
<disk type="file" device="disk" size="auto">
  <driver name="qemu" type="qcow2"/>
  <source file="data.qcow2"/>
  <target dev="vdb" bus="virtio"/>
</disk>
<disk type="file" device="disk" size="auto">
  <driver name="qemu" type="qcow2"/>
  <source file="archive.qcow2"/>
  <target dev="vdc" bus="virtio"/>
</disk>
```

Reflash grows fixed-size disks first. Fixed minima accept positive whole numbers in `MiB`, `GiB`, or `TiB`. Omitting a disk's size setting preserves its capacity. If you move a setting from an earlier XML definition, remove the old `<metadata><storage><disk>` entry for that target.

The appliance's shared budget for automatic growth is **90% of the total capacity of the filesystem holding its disks**. Reflash deducts the final virtual capacities of fixed and unsized disks. It divides the remainder among the `auto` disks in proportion to their current virtual capacities, rounding to 512-byte sectors. For example, on a 100 GiB filesystem with a 30 GiB fixed disk, 10 GiB and 20 GiB auto disks grow to **20 GiB and 40 GiB**. If the existing and fixed disks already consume the budget, automatic growth stops. Reflash supports QCOW2 virtual capacities up to 4 TiB. Each grown VMDK and its metadata must fit within the 2 TiB single-extent limit. Actual USB space is consumed as data is written and is shared with other files.

On FAT32, Reflash also limits new growth to 90% of the per-file maximum (about 3.6 GiB) to leave space for image metadata. It scales automatic targets together to preserve their proportions and rejects fixed increases beyond that limit. Existing larger virtual disks keep their capacity. The limit on actual file size still applies.

On the next launch, the host checks the current virtual capacity. For QCOW2, Reflash checks the disk, grows its virtual capacity in place with the guest stopped, and checks it again before launch. For VMDK, it makes a sparse copy on the same USB filesystem, compares the guest-visible contents, and replaces the VMDK at its original filename before starting the guest. Allow free space for a second copy of the disk's used data and its VMDK metadata. Keep the drive connected until startup finishes. If you applied special permissions or NTFS compression to the individual USB file, check those settings on the replacement. Later launches skip the copy once the target is met. Lowering or removing the setting never shrinks a disk.

If the drive fills during growth, free space on the appliance partition and retry with the same XML. On normal boot, reattach the safely released drive or reboot the host to trigger another attempt. For multi-disk automatic growth, keep the host’s `pal-growth-*.pending` file on the USB drive until the operation finishes. It records the original sizes so a retry or reboot preserves the ratio. After a power loss, check the USB filesystem and QCOW2 images offline before retrying. If a QCOW2 image is flagged dirty or corrupt, preserve a copy before attempting repair. An interrupted copy can leave a temporary file named `.pal-grow-…` beside the VMDK. Once you have verified the original VMDK and its backup, you can remove the abandoned temporary file.

To check a running guest from the Reflash maintenance console, run `virsh -c qemu:///system domblkinfo DOMAIN vda` with the guest's domain name and disk target. **Capacity** is the virtual disk size in bytes. Inside a Linux guest, `lsblk` shows disk and partition sizes, and `df -h` shows mounted filesystem capacity. Flatcar expands its root partition and filesystem at boot. Other guests may need their own partition and filesystem expansion tools. [Flatcar disk expansion](https://www.flatcar.org/docs/latest/os-config/storage/adding-disk-space/)

## Run appliances

You can connect the appliance drive before power-on or when **Waiting for an appliance drive** appears. Reflash shows when it finds the drive, checks a dirty NTFS volume and starts the appliance. A normal boot automatically runs the first eligible appliance, so connect only appliance media you trust. Guest sign-in and application unlock take place inside the guest.

Reflash runs one VM at a time. If several drives are present, it tries eligible partitions in Linux device-name order. To choose a particular guest, attach only its drive. Once the guest is on screen, use the local keyboard for its prompts or scan a QR code if the guest displays one.

Shut down through the guest's application or operating system. Reflash unmounts the data drive and displays **Safe to remove**. A stopped guest stays stopped until you reattach its drive or reboot the host. To switch guests, remove the released drive and boot Reflash with the next appliance drive attached.

## Networking

On normal boot, a wired default route starts the appliance hands-free. If Reflash finds a Wi-Fi adapter and has no default route after 12 seconds, the local screen shows **Wi-Fi setup** before any VM starts. Press **Enter**, select your network and enter its password. After connecting, press **Esc** to leave the network list and start the VM. To boot offline, type **O** at the setup prompt and press **Enter**. A host with no detected Wi-Fi adapter continues offline automatically. Wi-Fi credentials last for this boot only.

From the maintenance console, use `appliance-net status` to view interface state and default routes. Ethernet has the preferred route. Use `appliance-net wifi` to select a wireless network at the console. If settings fail following a hardware change, `appliance-net reset` clears the running Wi-Fi profiles and restarts network selection. The guest sees the same virtual Ethernet interface on wired and wireless hosts. Libvirt provides outbound connectivity through NAT. A detected default route allows startup even if the upstream network lacks internet access.

If Wi-Fi rejects a saved password, run `appliance-net reset`, reopen `appliance-net wifi` and enter the current password. If Ethernet has a link and a default route but its upstream connection fails, connect Wi-Fi first. Find the wired interface name with `appliance-net status`, then run `nmcli device disconnect WIRED_INTERFACE` to use Wi-Fi while the cable stays connected. Run `nmcli device connect WIRED_INTERFACE` to restore wired preference.

## Maintenance console

For local diagnostics or manual launch, edit the boot entry for one boot. In the UEFI GRUB menu press **e**, append `appliance.maintenance` to the line starting with `linux`, then press **Ctrl+X**. In the BIOS menu press **Tab**, append a space and `appliance.maintenance`, then press **Enter**. Set a temporary password when prompted and log in as `root`. Maintenance mode lists candidates and waits for manual launch. Anyone with physical access to edit the boot entry can select it. On a normal boot the local root password is freshly randomized and locked in RAM, and the login consoles are disabled.

```sh
appliance scan
appliance start FILESYSTEM_UUID DEFINITION_SHA256
appliance status
virsh -c qemu:///system console example-appliance
appliance stop FILESYSTEM_UUID
```

The scan is read-only. Its three columns are the device path, filesystem UUID and SHA-256 of the XML. Use the last two values from the same row. Replace `example-appliance` in the console command with the name in your XML. Maintenance mode uses the serial console and skips the automatic fullscreen viewer. The `start` command approves that definition for this launch. Run `appliance status` to see the active VM. Running `appliance stop` requests its shutdown.

Use **Ctrl+]** to leave the guest's serial console. Wait for the safe-removal message before disconnecting the drive. A guest that shuts itself down is also released by the lifecycle monitor. If the drive disconnects during use, run `appliance status`, inspect the disk offline and use `appliance acknowledge-fault FILESYSTEM_UUID` after recovery. Scan again before manually starting it.

## Troubleshooting startup

On a normal boot, record the on-screen error before rebooting because host logs are held in RAM. In the [maintenance console](#maintenance-console), run `appliance status` and `appliance scan`. For discovery and shutdown messages from the current boot, use `journalctl -b -u appliance-lifecycle.service -u appliance-maintain.service`.

To see the NTFS driver's reason on an older boot USB, edit its normal boot entry for one boot. In UEFI press **e**, append `systemd.journald.forward_to_console=1` to the line starting with `linux`, then press **Ctrl+X**. In BIOS press **Tab**, append the same option, then press **Enter**. Look for the `appliance[...]` lines immediately before **trying read-only**.

| What you see | What to check |
| --- | --- |
| **Waiting for an appliance drive** stays on screen | Confirm that the data drive is attached by USB and has an ext4, NTFS, exFAT or FAT32 **partition** with the XML at its root. For [exFAT](#exfat-appliance-drives), check that the boot image supports it. Check the scan output for a device-specific validation error. Reflash skips partitions that are already mounted. |
| **NTFS diagnostic complete** with `Volume Flags: 0x0080` | The diagnostic boot image stops after reading the drive. This flag means Windows disabled short filename creation. Write the updated normal Reflash image to the **boot USB** in **DD Image mode**, then boot with the existing appliance drive connected. [Tested image and checksum](docs/validation.md#windows-short-filename-setting-on-ntfs) |
| **Volume could not be mounted in the requested mode** after the drive was found | Earlier images show this message for several causes. The updated host displays the driver's reason. For **Windows hibernation** or **metadata cached by Windows**, reconnect the appliance drive to the Windows PC that last used it, resume the session if needed, and use **Safely Remove Hardware**. Wait for Windows to confirm removal before retrying. For **write-protected**, check the drive or adapter for a lock switch. [Tested image and checksum](docs/validation.md#read-only-appliance-drive-at-startup) |
| **The disk contains an unclean file system** on an older boot USB | Update the boot USB in **DD Image mode**. The updated host can replay an open Windows NTFS journal automatically. If it reports **NTFS journal recovery stopped**, follow the Windows check instructions above. [Tested image and checksum](docs/validation.md#windows-ntfs-journal-replay) |
| `expected exactly one eligible USB partition with that filesystem UUID` | Connect only the intended drive. A sector-for-sector clone carries the same filesystem UUID as its source. |
| `unexpected attribute on memory` on the Reflash boot screen | In maintenance, run `sha256sum /usr/local/lib/appliance_launcher/definition.py`. The **parser hash** starts with `15ff6f780e07` on the auto-RAM ISO and `6010db802c13` on the preceding QCOW2 build. If you see that older hash, flash the matching ISO to the **Reflash boot stick** and boot from it. Keep the appliance drive and its XML. |
| `Invalid attribute size for element memory` in an editor or libvirt tool | Put `size="auto"` on `<memory>` in `portable-appliance-launcher.xml` on the appliance drive. Use `appliance scan` in Reflash maintenance to check that file. Reflash writes the selected numeric RAM to `/run/appliance-launcher/<filesystem-uuid>/domain.xml` for libvirt at launch. |
| `unexpected attribute on disk` after adding `size="auto"` | Check the **boot** image. In maintenance run `sha256sum /usr/local/lib/appliance_launcher/definition.py` and compare it with the [tested parser hashes](docs/validation.md#disk-sizing-compatibility). If using an older image, flash a compatible boot USB and keep the appliance XML. If the parser matches, check every disk tag for extra attributes. |
| `hardware virtualization is unavailable`, `Insufficient host memory` or `insufficient host vCPUs` | Check the PC's firmware virtualization setting and the requested guest memory and vCPUs. If Reflash itself runs in a VM, that VM needs access to KVM through nested virtualization. |
| `definition changed after discovery` | Run `appliance scan` again and use the new digest for the intended filesystem. |
| `guest shutdown timed out; disk is still mounted` | Leave the drive connected. Finish shutdown from inside the guest, then check status and wait for **Safe to remove**. |

## Disposable Debian test appliance

To try Reflash with a disposable guest, download `debian-13-genericcloud-amd64.qcow2` and verify it against Debian's checksum. [Debian 13 cloud images and checksums](https://cloud.debian.org/images/cloud/trixie/latest/)

On Linux, install `qemu-utils`, `genisoimage`, `openssl` and `python3`. From the Reflash checkout, run the following commands with the downloaded image path. The script creates the appliance in the current directory, so allow room for the converted disk.

```sh
umask 077
openssl rand -hex 16 > test-password
./tests/make-test-appliance.sh /path/to/debian-13-genericcloud-amd64.qcow2 test-password
```

Copy the three files in the printed directory to the test appliance partition. Keep `test-password` on the test operator's machine. Log in to the guest serial console as `operator` with that password. Run `cat /var/lib/portable-test-marker` and record the value. After stopping the guest and moving its storage to another Reflash host, the same value and guest UUID should be present. The guest reports its marker and default route in `journalctl -bu test-appliance-marker`.

## Build from source

Use a dedicated Debian 13 amd64 VM with internet access and at least 20 GiB of free disk space. Clone the Reflash repository and run these commands from its root directory. [Reflash source](https://github.com/TechSologic/reflash)

```sh
sudo apt-get update
sudo apt-get install live-build debootstrap xorriso squashfs-tools dosfstools mtools isolinux syslinux-common grub-pc-bin grub-efi-amd64-bin ca-certificates git gcc libc6-dev ntfs-3g-dev librsvg2-bin fonts-dejavu-core
sudo ./build.sh
```

To customize the boot menu, replace `config/artwork/usb-modules.png` with a 4:3 image and edit the title in `config/artwork/boot-menu.svg`. The build renders the artwork at 800×600 for UEFI and 640×480 for legacy BIOS. Keep the lower half clear for the boot options and countdown.

The script prints the artifact directory under `dist/`. To choose a new directory, use `sudo ./build.sh --output PATH`. It contains the BIOS/UEFI hybrid ISO, installed package versions, build information and `SHA256SUMS`. Run `sha256sum -c SHA256SUMS` in that directory. A dedicated builder can reuse a root-owned live-build cache directory through `LIVE_BUILD_CACHE`. Maintainers can sign an existing tested build on a separate signing machine or select a build-time key with `SIGNING_KEY`. [Release instructions](docs/releases.md)

<a id="test-the-launcher"></a>

## Test Reflash

On Debian 13 with `qemu-utils`, `ovmf`, `python3-defusedxml`, `libvirt-clients` and `libxml2-utils` installed, run `python3 -m unittest discover -s tests -p 'test_*.py'` to check the portable XML contract against real QCOW2 and VMDK disks, the libvirt schema and transient-domain cleanup.

To boot the built ISO and test USB discovery, install `qemu-system-x86`, `qemu-utils`, `python3-pexpect`, `fdisk` and `e2fsprogs` on a Linux test host with access to `/dev/kvm`. Pass the path to your built ISO to the test script.

```sh
python3 tests/boot_image.py dist/BUILD_DIRECTORY/reflash-amd64.hybrid.iso
```

To check the UnoLock download pair, run `python3 tests/boot_memory.py PATH_TO_ISO PATH_TO_ZIP` on a host with nested KVM. The test boots an 8 GiB Reflash VM and compares the launcher's RAM calculation with the running appliance in libvirt. Repeat with `--host-mib 4096 --expect-shortfall` to check the low-memory message and drive release.

On a host with working nested KVM, install GNU binutils, NTFS-3G, `qrencode` and `zbar-tools` and run `python3 tests/boot_unattended.py PATH_TO_ISO` to exercise normal boot without keyboard input. The test decodes a disposable QR from the host monitor and checks that a second appliance disk stays byte-identical. Add `--both-at-boot` to attach both drives before power-on. The `--emulate-host` option simulates an AMD host with virtualization extensions on machines without working nested KVM.

The `boot_image.py` test boots the BIOS image in maintenance mode four times. It attaches an emulated USB SSD or removable flash drive at boot and after boot. It checks console authentication, rejects an unapproved digest, ignores alternate, nested and symlinked definitions on another USB drive, and compares the internal control disk byte-for-byte after shutdown.

With `ntfs-3g` installed on the test host, run `python3 tests/boot_ntfs.py PATH_TO_ISO` to check read-only discovery, recovery of a Windows-formatted USB disconnected during writes, recovery of a dirty compressed NTFS drive, and refusal of hibernated volumes, inconsistent allocation maps and damaged journals. Run `python3 tests/boot_network_startup.py PATH_TO_ISO ntfs-recovery` to check the local screen while waiting for a USB drive and automatically starting its appliance after recovery. The guest portability test below also accepts `--filesystem ntfs`.

For FAT32 tests, install `dosfstools` and `mtools` on the test host. Run `python3 tests/boot_network_startup.py PATH_TO_ISO fat32 --emulate-host` to hot-plug a FAT32 appliance and verify its guest QR on the local display. The discovery, UnoLock pair and guest portability tests accept `--filesystem fat32`. The pair test also accepts `--emulate-host` if nested KVM is unavailable.

For exFAT tests, install `exfatprogs` and `guestfish` on the test host. Run `python3 tests/boot_image.py PATH_TO_ISO --filesystem exfat` to check discovery and rejection of a differently capitalized XML filename. Run `python3 tests/boot_network_startup.py PATH_TO_ISO exfat --emulate-host` to verify automatic startup, guest display and a persistent guest write. The UnoLock pair and guest portability tests also accept `--filesystem exfat`.

With at least 7 GiB free in the temporary directory, run `python3 tests/boot_exfat.py PATH_TO_ISO` to check mount permissions, automatic growth, data beyond the 4 GiB boundary, repeat launch and directory name case.

Run `python3 tests/boot_disk_growth.py PATH_TO_ISO ext4` and repeat with `ntfs`, `fat32` and `exfat` to check a four-disk appliance on virtual USB storage. The test verifies read-only discovery, fixed-first growth, proportional auto sizes, an unsized disk, guest data and a repeat launch. The QCOW2 test restarts the host after interrupting a multi-disk resize. Add `--format vmdk` for the legacy format and its ext4 out-of-space recovery test.

To test network failover, run `python3 tests/boot_network.py PATH_TO_ISO` on the same test host. The disposable Reflash VM installs access-point tools into RAM from the Debian repositories and uses the interactive `appliance-net wifi` command with two simulated radios to establish WPA2, resolve a test hostname, switch routes on cable removal and reconnection, and clear its Wi-Fi profile.

To exercise the normal boot prompt, run `python3 tests/boot_network_startup.py PATH_TO_ISO MODE` with `wired`, `skip`, or `no-radio`. For `wifi` mode, prepare a test-tools ISO on Debian 13 amd64 with the commands below and pass `--ap-tools /path/to/ap-tools.iso`. The test connects through the boot console and checks DNS and routing before the VM starts. Add `--emulate-host` to verify that the guest QR appears on the local monitor.

```sh
mkdir ap-tools
(cd ap-tools && apt download hostapd iw)
xorriso -as mkisofs -R -o ap-tools.iso ap-tools
```

To exercise the guest lifecycle, run the following on a test host that supports nested KVM. Use the fixture directory and password file from the disposable appliance instructions.

```sh
python3 tests/boot_appliance.py dist/BUILD_DIRECTORY/reflash-amd64.hybrid.iso ./portable-test-appliance.FIXTURE ./test-password
```

The test boots two Reflash VMs with different chipsets and Ethernet MACs. It moves a temporary copy of the same appliance storage between them, checks its guest password, UUID, MAC and persistent marker, and requests a unique value from a loopback-only HTTP server through guest NAT. Each host must confirm safe removal. The original fixture stays available for another test.

Use disposable data for development testing. See the [VM validation record](docs/validation.md) for measured results and the [design specification](docs/design.md) for the production acceptance criteria.

## License

[GNU Affero General Public License v3.0 only](LICENSE) (`AGPL-3.0-only`).
