#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/openat2.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

enum { MAX_PATH_BYTES = 4095, MAX_BUFFER = 1048576 + 2, MAX_INTERRUPTS = 16 };

// O_PATH pins an inode without opening a device or waiting for a FIFO writer.
static int pin(const char *path) {
    const struct open_how how = {
        .flags = O_PATH | O_CLOEXEC,
        .resolve = RESOLVE_NO_SYMLINKS,
    };
    return (int)syscall(SYS_openat2, AT_FDCWD, path, &how, sizeof(how));
}

static bool allowed(const struct stat *s, size_t cap) {
    mode_t mode = s->st_mode & 07777;
    return S_ISREG(s->st_mode) && s->st_nlink == 1 && s->st_uid == geteuid()
        && (mode == 0400 || mode == 0600) && s->st_size > 0
        && (uint64_t)s->st_size < cap;
}

static bool unchanged(int fd, const struct stat *first) {
    struct stat s;
    return fstat(fd, &s) == 0 && s.st_dev == first->st_dev && s.st_ino == first->st_ino
        && s.st_uid == first->st_uid && s.st_gid == first->st_gid
        && s.st_mode == first->st_mode && s.st_nlink == first->st_nlink
        && s.st_size == first->st_size
        && s.st_mtim.tv_sec == first->st_mtim.tv_sec && s.st_mtim.tv_nsec == first->st_mtim.tv_nsec
        && s.st_ctim.tv_sec == first->st_ctim.tv_sec && s.st_ctim.tv_nsec == first->st_ctim.tv_nsec;
}

// Borrow only for the duration of this call. Rattle owns the output allocation
// and wipes it even on partial read, metadata failure or a failed close.
uint32_t fang_secret_read_private(const uint8_t *name, size_t len, uint8_t *out, size_t cap) {
    if (!name || !out || !len || len > MAX_PATH_BYTES || name[0] != '/' ||
        memchr(name, 0, len) || cap < 2 || cap > MAX_BUFFER) return 0;
    char path[MAX_PATH_BYTES + 1], proc[64];
    memcpy(path, name, len);
    path[len] = 0;
    int original = pin(path);
    if (original < 0) return 0;
    struct stat first;
    int fd = -1, last = -1;
    uint32_t result = 0;
    if (fstat(original, &first) != 0 || !allowed(&first, cap)) goto done;

    int n = snprintf(proc, sizeof(proc), "/proc/self/fd/%d", original);
    if (n <= 0 || (size_t)n >= sizeof(proc)) goto done;
    fd = open(proc, O_RDONLY | O_CLOEXEC | O_NOCTTY | O_NONBLOCK);
    if (fd < 0 || !unchanged(fd, &first)) goto done;
    size_t used = 0;
    unsigned interrupts = 0;
    while (used < cap) {
        ssize_t got = read(fd, out + used, cap - used);
        if (got == 0) break;
        if (got < 0) {
            if (errno == EINTR && interrupts++ < MAX_INTERRUPTS) continue;
            goto done;
        }
        used += (size_t)got;
    }
    if (used != (size_t)first.st_size || !unchanged(fd, &first)) goto done;
    last = pin(path);
    if (last >= 0 && unchanged(last, &first)) result = (uint32_t)used;
done:
    if (last >= 0 && close(last) != 0) result = 0;
    if (fd >= 0 && close(fd) != 0) result = 0;
    if (close(original) != 0) result = 0;
    return result;
}
