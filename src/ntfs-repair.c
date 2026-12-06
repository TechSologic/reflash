// Limited recovery for a selected appliance volume after the allocation check.
#include <errno.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <ntfs-3g/volume.h>
#include <ntfs-3g/bootsect.h>
#include <ntfs-3g/logfile.h>

// Windows may disable 8.3 name creation independently of the dirty flag.
#define SHORT_NAMES_DISABLED const_cpu_to_le16(0x0080)

// For this layout NTFS stores a duplicate boot sector at the end of the
// partition. Restore only a blank duplicate with unambiguous geometry.
static int check_boot_copy(ntfs_volume *volume, int repair)
{
    unsigned char primary[4096], backup[4096], blank[4096] = {0};
    int size = volume->sector_size;
    if (size < (int)sizeof(NTFS_BOOT_SECTOR) || size > (int)sizeof(primary))
        return -1;

    s64 bytes = ntfs_device_size_get(volume->dev, 1);
    if (bytes <= size || bytes % size ||
        ntfs_pread(volume->dev, 0, size, primary) != size ||
        ntfs_pread(volume->dev, bytes - size, size, backup) != size)
        return -1;

    NTFS_BOOT_SECTOR *boot = (NTFS_BOOT_SECTOR *)primary;
    if (!ntfs_boot_sector_is_ntfs(boot) || le16_to_cpu(boot->bpb.bytes_per_sector) != size ||
        sle64_to_cpu(boot->number_of_sectors) != bytes / size - 1 ||
        le16_to_cpu(boot->end_of_sector_marker) != 0xaa55)
        return -1;
    if (!memcmp(primary, backup, size))
        return 0;
    if (memcmp(backup, blank, size))
        return -1;
    if (!repair)
        return 0;

    if (ntfs_pwrite(volume->dev, bytes - size, size, primary) != size ||
        ntfs_device_sync(volume->dev) ||
        ntfs_pread(volume->dev, bytes - size, size, backup) != size ||
        memcmp(primary, backup, size))
        return -1;
    puts("Restored the blank NTFS backup boot sector from the primary copy.");
    return 0;
}

static int journal_needs_replay(ntfs_volume *volume)
{
    // All other states go through the existing strict mount. In particular,
    // never replay a hibernated volume or a Windows fast-restart journal.
    if (volume->major_ver != 3 || ntfs_version_is_supported(volume) ||
        (volume->flags & ~(SHORT_NAMES_DISABLED | VOLUME_IS_DIRTY)) ||
        ntfs_volume_check_hiberfile(volume, 0))
        return 0;
    ntfs_inode *inode = ntfs_inode_open(volume, FILE_LogFile);
    if (!inode)
        return 0;
    ntfs_attr *log = ntfs_attr_open(inode, AT_DATA, AT_UNNAMED, 0);
    RESTART_PAGE_HEADER *page = NULL;
    int replay = log && ntfs_check_logfile(log, &page) && page &&
                 ntfs_is_rstr_record(page->magic) && sle16_to_cpu(page->major_ver) == 1 &&
                 sle16_to_cpu(page->minor_ver) == 1 && !ntfs_is_logfile_clean(log, page);
    free(page);
    if (log)
        ntfs_attr_close(log);
    return !ntfs_inode_close(inode) && replay && !check_boot_copy(volume, 0);
}

static int dirty_only(ntfs_volume *volume)
{
    return (volume->flags & ~SHORT_NAMES_DISABLED) == VOLUME_IS_DIRTY;
}

static int set_dirty(ntfs_volume *volume, int dirty)
{
    // ntfs_volume_write_flags masks out 0x0080. Update only the dirty bit of
    // the existing resident $VOLUME_INFORMATION attribute.
    ntfs_attr *attr = ntfs_attr_open(volume->vol_ni, AT_VOLUME_INFORMATION, AT_UNNAMED, 0);
    if (!attr)
        return -1;
    s64 offset = offsetof(VOLUME_INFORMATION, flags);
    le16 flags;
    int result = -1;
    if (ntfs_attr_pread(attr, offset, sizeof(flags), &flags) == sizeof(flags) && flags == volume->flags) {
        flags = dirty ? flags | VOLUME_IS_DIRTY : flags & ~VOLUME_IS_DIRTY;
        if (flags == volume->flags ||
            ntfs_attr_pwrite(attr, offset, sizeof(flags), &flags) == sizeof(flags)) {
            volume->flags = flags;
            result = 0;
        }
    }
    ntfs_attr_close(attr);
    return result;
}

int main(int argc, char **argv)
{
    int inspect = argc == 3 && !strcmp(argv[1], "--inspect");
    int begin = argc == 3 && !strcmp(argv[1], "--begin-replay");
    if (!inspect && !begin && argc != 2)
        return EXIT_FAILURE;

    const char *device = argv[argc - 1];
    // For the already simulated replay only, open without resetting the log.
    // Recheck eligibility on this handle before changing the dirty flag.
    ntfs_volume *volume = ntfs_mount(device, begin ? NTFS_MNT_FORENSIC : NTFS_MNT_RDONLY);
    if (!volume)
        return EXIT_FAILURE;
    if (inspect) {
        printf("%04x %s\n", (unsigned)le16_to_cpu(volume->flags),
               journal_needs_replay(volume) ? "replay" : "strict");
        return ntfs_umount(volume, FALSE) ? EXIT_FAILURE : EXIT_SUCCESS;
    }
    if (begin) {
        int ok = journal_needs_replay(volume) && !set_dirty(volume, 1) &&
                 !ntfs_inode_sync(volume->vol_ni) && !ntfs_device_sync(volume->dev);
        return !ntfs_umount(volume, FALSE) && ok ? EXIT_SUCCESS : EXIT_FAILURE;
    }
    int eligible = dirty_only(volume) && volume->major_ver == 3 &&
                   !ntfs_version_is_supported(volume) && !check_boot_copy(volume, 0);
    if (ntfs_umount(volume, FALSE) || !eligible)
        return EXIT_FAILURE;

    // No journal recovery, hibernation override or read-only fallback.
    volume = ntfs_mount(device, NTFS_MNT_NONE);
    if (!volume) {
        if (errno == EPERM)
            fputs("Windows may be hibernated. Resume Windows and safely eject the drive.\n", stderr);
        else
            perror("NTFS refused a writable open");
        return EXIT_FAILURE;
    }

    int result = EXIT_FAILURE;
    if (dirty_only(volume) && volume->major_ver == 3 &&
        !ntfs_version_is_supported(volume) && !check_boot_copy(volume, 1) &&
        !set_dirty(volume, 0))
        result = EXIT_SUCCESS;

    if (ntfs_umount(volume, FALSE))
        result = EXIT_FAILURE;
    return result;
}
