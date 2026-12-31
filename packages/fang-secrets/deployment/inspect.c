#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>

// This fixture never reads the files. Report the effective policy inside
// the target namespace, then replace this process with the Rattle consumer.
static int metadata(const char *path, const char *role, struct stat *info) {
    struct statvfs fs;
    if (lstat(path, info) != 0 || statvfs(path, &fs) != 0)
        return -1;
    printf("META %s %u %u %04o %lu %s %s\n", role, (unsigned)geteuid(),
           (unsigned)info->st_uid, (unsigned)(info->st_mode & 07777),
           (unsigned long)info->st_nlink, S_ISREG(info->st_mode) ? "regular" : "other",
           (fs.f_flag & ST_RDONLY) ? "ro" : "rw");
    return (fs.f_flag & ST_RDONLY) && S_ISREG(info->st_mode) && info->st_nlink == 1 ? 0 : -1;
}

static int unsupported(const char *cause) {
    printf("UNAVAILABLE %s\n", cause);
    return 77;
}

int main(int argc, char **argv) {
    if (argc != 2 || getpid() != 1)
        return unsupported("namespace");
    const int docker = !strcmp(argv[1], "compose");
    const int root = !strcmp(argv[1], "service");
    if (!docker && !root && strcmp(argv[1], "dynamic"))
        return unsupported("profile");
    if ((geteuid() == 0) != root)
        return unsupported("user");

    const char *dir = docker ? "/run/secrets" : getenv("CREDENTIALS_DIRECTORY");
    if (!docker) {
        const char prefix[] = "/run/credentials/fang-secret-";
        if (!dir || strncmp(dir, prefix, sizeof(prefix) - 1) ||
            strchr(dir + sizeof(prefix) - 1, '/'))
            return unsupported("directory");
    }
    char path[512];
    int written = snprintf(path, sizeof(path), "%s/probe", dir);
    if (written < 0 || (size_t)written >= sizeof(path))
        return unsupported("path");
    struct stat first;
    if (metadata(path, "probe", &first) != 0)
        return unsupported("mount");
    unsigned mode = first.st_mode & 07777;
    int compatible = first.st_uid == geteuid() && (mode == 0400 || mode == 0600);
    if (docker) {
        struct stat second;
        if (!compatible || mode != 0400 ||
            metadata("/run/secrets/exposed", "exposed", &second) != 0 ||
            second.st_uid != geteuid() || (second.st_mode & 07777) != 0444)
            return unsupported("mapping");
    }
    if (fflush(stdout) != 0)
        return 1;
    // The operator provisions only these two executables, no shell or PATH.
    execl("/probe", "/probe", argv[1], compatible ? "allow" : "deny", (char *)NULL);
    return 1;
}
