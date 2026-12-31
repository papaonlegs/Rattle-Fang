#define _GNU_SOURCE
#include "shim.h"

#include <fcntl.h>
#include <inttypes.h>
#include <linux/magic.h>
#include <linux/openat2.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/vfs.h>
#include <unistd.h>

/* No compatibility path when openat2 or any required resolution flag fails.
 * All caller-selected lookups are single generated components below root. */
#define UNDER_ROOT (RESOLVE_BENEATH | RESOLVE_NO_XDEV | RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS)
#define MAX_CHUNK 1048576u
#define NAME_BYTES 32

static int lookup(int dir, const char *path, uint64_t flags, uint64_t mode, uint64_t resolve) {
    struct open_how how = { .flags = flags | O_CLOEXEC, .mode = mode, .resolve = resolve };
    return (int)syscall(SYS_openat2, dir, path, &how, sizeof(how));
}

static int object_name(char *name, uint64_t id) {
    if (id == 0) return -1;
    int n = snprintf(name, NAME_BYTES, "object-%" PRIu64, id);
    return n > 0 && n < NAME_BYTES ? 0 : -1;
}

static int private_directory(int dir) {
    struct stat s;
    return fstat(dir, &s) == 0 && S_ISDIR(s.st_mode) && s.st_uid == geteuid()
        && (s.st_mode & 07777) == 0700;
}

int32_t fang_files_root(const uint8_t *path, size_t length) {
    char terminated[4096];
    if (!path || length < 2 || length >= sizeof(terminated) ||
        path[0] != '/' || memchr(path, 0, length)) return -1;
    memcpy(terminated, path, length);
    terminated[length] = 0;
    /* The operator selects the initial mount. Descendant crossings are forbidden. */
    int dir = lookup(AT_FDCWD, terminated, O_PATH | O_DIRECTORY, 0,
                     RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS);
    if (dir < 0) return -1;
    if (private_directory(dir)) return dir;
    close(dir);
    return -1;
}

/* Linux exposes the pinned open file description through trusted procfs.
 * Neither reopen nor publication evaluates the original object name again.
 * Process fd ownership and an authentic, stable procfs are prerequisites. */
static int proc_reference(int fd, char *name) {
    int n = snprintf(name, NAME_BYTES, "%d", fd);
    if (fd < 0 || n <= 0 || n >= NAME_BYTES) return -1;
    int dir = open("/proc/self/fd", O_PATH | O_DIRECTORY | O_CLOEXEC);
    if (dir < 0) return -1;
    struct statfs fs;
    if (fstatfs(dir, &fs) == 0 && fs.f_type == PROC_SUPER_MAGIC) return dir;
    close(dir);
    return -1;
}

static int published(const struct stat *s) {
    return S_ISREG(s->st_mode) && (s->st_mode & 07777) == 0400 &&
        s->st_uid == geteuid() && s->st_nlink == 1 && s->st_size >= 0;
}

int32_t fang_files_snapshot(int32_t root, uint64_t id, uint64_t *size) {
    char name[NAME_BYTES], ref[NAME_BYTES];
    if (!size || object_name(name, id) || !private_directory(root)) return -1;
    int path = lookup(root, name, O_PATH, 0, UNDER_ROOT);
    if (path < 0) return -1;
    struct stat before = {0}, after;
    int file = -1;
    /* O_PATH performs no device open or FIFO read. Reject before data access. */
    if (fstat(path, &before) == 0 && published(&before)) {
        int proc = proc_reference(path, ref);
        if (proc >= 0) {
            file = openat(proc, ref, O_RDONLY | O_CLOEXEC | O_NOCTTY | O_NONBLOCK);
            close(proc);
        }
    }
    close(path);
    if (file < 0) return -1;
    if (fstat(file, &after) != 0 || !published(&after) || after.st_dev != before.st_dev ||
        after.st_ino != before.st_ino || after.st_size != before.st_size) {
        close(file);
        return -1;
    }
    *size = (uint64_t)after.st_size;
    return file;
}

int32_t fang_files_read(int32_t file, uint64_t offset, uint8_t *out, size_t length) {
    if (!out || length == 0 || length > MAX_CHUNK || offset > INT64_MAX) return -1;
    struct stat s;
    /* An unlinked old version can complete an already admitted response. */
    if (fstat(file, &s) != 0 || !S_ISREG(s.st_mode) || s.st_uid != geteuid() ||
        (s.st_mode & 07777) != 0400 || s.st_nlink > 1) return -1;
    return (int32_t)pread(file, out, length, (off_t)offset);
}

int32_t fang_files_create(int32_t root) {
    if (!private_directory(root)) return -1;
    /* O_EXCL with O_TMPFILE would prohibit subsequent publication. */
    int file = lookup(root, ".", O_TMPFILE | O_WRONLY, 0600, UNDER_ROOT);
    if (file < 0) return -1;
    struct stat s;
    if (fstat(file, &s) == 0 && S_ISREG(s.st_mode) && s.st_uid == geteuid() &&
        s.st_nlink == 0 && (s.st_mode & 07777) == 0600) return file;
    close(file);
    return -1;
}

int32_t fang_files_write(int32_t file, const uint8_t *data, size_t length) {
    if (!data || length == 0 || length > MAX_CHUNK) return -1;
    return (int32_t)write(file, data, length);
}

int32_t fang_files_seal(int32_t file) {
    if (fchmod(file, 0400) != 0) return -1;
    return fsync(file);
}

int32_t fang_files_publish(int32_t root, int32_t file, uint64_t id) {
    char name[NAME_BYTES], ref[NAME_BYTES];
    struct stat s;
    if (object_name(name, id) || !private_directory(root) || fstat(file, &s) != 0 ||
        !S_ISREG(s.st_mode) || s.st_uid != geteuid() || s.st_nlink != 0 ||
        (s.st_mode & 07777) != 0400) return -1;
    int proc = proc_reference(file, ref);
    if (proc < 0) return -1;
    /* The trusted source is the still-open unnamed inode. The destination
     * has no parent components. linkat never replaces an existing name. */
    int result = linkat(proc, ref, root, name, AT_SYMLINK_FOLLOW);
    close(proc);
    return result;
}

void fang_files_close(int32_t file) {
    if (file >= 0) close(file);
}
