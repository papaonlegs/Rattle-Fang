#define _GNU_SOURCE
#ifdef NDEBUG
#undef NDEBUG
#endif
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/openat2.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

/* All knobs belong exclusively to this single-threaded test process. */
static int fail_lookup, fail_write, fail_seal, replace_before_read, data_opens;
static int substitute_file, resize_fd = -1;

static long checked_lookup(long nr, int dir, const char *path, struct open_how *how, size_t size) {
    assert(nr == SYS_openat2 && size == sizeof(*how));
    if (dir != AT_FDCWD) {
        assert(how->resolve == (RESOLVE_BENEATH | RESOLVE_NO_XDEV |
                                RESOLVE_NO_MAGICLINKS | RESOLVE_NO_SYMLINKS));
        assert((how->flags & O_PATH) != 0 || (how->flags & O_TMPFILE) == O_TMPFILE);
    }
    if (fail_lookup) { errno = fail_lookup; return -1; }
    return syscall(nr, dir, path, how, size);
}

static int counted_open(int dir, const char *name, int flags) {
    data_opens++;
    if (replace_before_read) {
        /* Swap the directory entry after the first fstat and before data open. */
        assert(rename("store/object-1", "store/saved") == 0);
        assert(symlink("../other", "store/object-1") == 0);
        replace_before_read = 0;
    }
    if (substitute_file) {
        /* Simulate a bad reopen. The second file passes every check except inode. */
        substitute_file = 0;
        return open("store/object-7", flags);
    }
    if (resize_fd >= 0) {
        /* Deliberately keep a writer across sealing to exercise size revalidation. */
        assert(ftruncate(resize_fd, 2) == 0);
        resize_fd = -1;
    }
    return openat(dir, name, flags);
}

static ssize_t checked_write(int fd, const void *bytes, size_t n) {
    if (fail_write) { errno = ENOSPC; return -1; }
    return write(fd, bytes, n);
}

static int checked_sync(int fd) {
    if (fail_seal) { errno = EIO; return -1; }
    return fsync(fd);
}

#define syscall checked_lookup
#define openat counted_open
#define write checked_write
#define fsync checked_sync
#include "shim.c"
#undef syscall
#undef openat
#undef write
#undef fsync

static int descriptors(void) {
    DIR *dir = opendir("/proc/self/fd");
    assert(dir);
    int count = 0;
    while (readdir(dir)) ++count;
    assert(closedir(dir) == 0);
    return count;
}

static int snapshot(int root, uint64_t id) {
    uint64_t size = 0;
    int fd = fang_files_snapshot(root, id, &size);
    if (fd >= 0) assert(size == 3);
    return fd;
}

static int draft(int root, const char *bytes) {
    int fd = fang_files_create(root);
    assert(fd >= 0);
    assert(fang_files_write(fd, (const uint8_t *)bytes, 3) == 3);
    assert(fang_files_seal(fd) == 0);
    return fd;
}

static void expect(int fd, const char *expected) {
    uint8_t out[4] = {0};
    assert(fd >= 0 && fang_files_read(fd, 0, out, sizeof(out)) == 3);
    assert(memcmp(out, expected, 3) == 0);
    fang_files_close(fd);
}

int main(void) {
    char dir[PATH_MAX];
    const char *temp = getenv("TEST_TMPDIR");
    assert(temp && chdir(temp) == 0 && mkdir("store", 0700) == 0);
    assert(realpath("store", dir));
    int before = descriptors();
    fail_lookup = ENOSYS;
    assert(fang_files_root((uint8_t *)dir, strlen(dir)) < 0);
    fail_lookup = 0;
    int root = fang_files_root((uint8_t *)dir, strlen(dir));
    assert(root >= 0 && snapshot(root, 1) < 0 && snapshot(root, 0) < 0);
    int other = open("other", O_WRONLY | O_CLOEXEC | O_CREAT | O_EXCL, 0400);
    assert(other >= 0 && write(other, "bad", 3) == 3 && close(other) == 0);
    assert(symlink("../other", "store/object-2") == 0);
    assert(mkfifo("store/object-3", 0400) == 0);
    assert(link("other", "store/object-4") == 0);
    assert(mkdir("store/object-5", 0700) == 0);
    int mutable = open("store/object-6", O_CREAT | O_EXCL | O_WRONLY, 0600);
    assert(mutable >= 0 && close(mutable) == 0);
    for (int id = 2; id <= 6; id++) assert(snapshot(root, id) < 0);
    assert(data_opens == 0);

    int first = draft(root, "one");
    assert(fang_files_publish(root, first, 1) == 0);
    fang_files_close(first);
    fail_lookup = EXDEV;
    assert(snapshot(root, 1) < 0 && fang_files_create(root) < 0);
    fail_lookup = 0;
    int second = draft(root, "two");
    assert(fang_files_publish(root, second, 1) < 0);
    assert(fang_files_publish(root, second, 2) < 0);
    assert(fang_files_publish(root, second, 3) < 0);
    fang_files_close(second);
    expect(snapshot(root, 1), "one");

    int writer = draft(root, "two");
    assert(fang_files_publish(root, writer, 7) == 0);
    int admitted = descriptors();
    uint64_t size = UINT64_MAX;
    substitute_file = 1;
    assert(fang_files_snapshot(root, 1, &size) < 0);
    assert(!substitute_file && size == UINT64_MAX && descriptors() == admitted);
    resize_fd = writer;
    assert(fang_files_snapshot(root, 7, &size) < 0);
    assert(resize_fd == -1 && size == UINT64_MAX && descriptors() == admitted);
    fang_files_close(writer);
    int resized = fang_files_snapshot(root, 7, &size);
    assert(resized >= 0 && size == 2);
    uint8_t bytes[3];
    assert(fang_files_read(resized, 0, bytes, sizeof(bytes)) == 2);
    assert(memcmp(bytes, "tw", 2) == 0);
    fang_files_close(resized);

    replace_before_read = 1;
    int held = snapshot(root, 1);
    assert(!replace_before_read && snapshot(root, 1) < 0);
    assert(unlink("store/saved") == 0);
    /* A new regular entry with a different size cannot change an admitted read. */
    assert(unlink("store/object-1") == 0);
    assert(rename("store/object-7", "store/object-1") == 0);
    expect(held, "one");
    assert(unlink("store/object-1") == 0);

    int failed = fang_files_create(root);
    assert(failed >= 0);
    fail_write = 1;
    assert(fang_files_write(failed, (const uint8_t *)"bad", 3) < 0);
    fail_write = 0;
    fang_files_close(failed);
    failed = fang_files_create(root);
    assert(failed >= 0);
    fail_seal = 1;
    assert(fang_files_seal(failed) < 0);
    fail_seal = 0;
    fang_files_close(failed);
    assert(snapshot(root, 1) < 0);

    /* Replacing the configured directory name cannot retarget the root fd. */
    assert(rename("store", "old") == 0 && symlink("old", "store") == 0);
    assert(fang_files_root((uint8_t *)dir, strlen(dir)) < 0);
    assert(unlink("store") == 0 && mkdir("store", 0700) == 0);
    int fresh = draft(root, "new");
    assert(fang_files_publish(root, fresh, 1) == 0);
    fang_files_close(fresh);
    assert(access("store/object-1", F_OK) < 0 && access("old/object-1", F_OK) == 0);
    expect(snapshot(root, 1), "new");
    fang_files_close(root);
    assert(descriptors() == before);
    return 0;
}
