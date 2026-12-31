#define _GNU_SOURCE
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

uint32_t fang_secret_read_private(const uint8_t *, size_t, uint8_t *, size_t);

#define REQUIRE(expr) do { if (!(expr)) return __LINE__; } while (0)

static uint32_t load(const char *path, uint8_t *out, size_t cap) {
    return fang_secret_read_private((const uint8_t *)path, strlen(path), out, cap);
}

int main(void) {
    char dir[] = "/tmp/fang-secret-XXXXXX";
    REQUIRE(mkdtemp(dir) != NULL);
    char path[128], alt[128];
    snprintf(path, sizeof(path), "%s/fixture", dir);
    snprintf(alt, sizeof(alt), "%s/alias", dir);
    uint8_t out[4] = {0};
    int fd = open(path, O_CREAT | O_EXCL | O_WRONLY, 0600);
    REQUIRE(fd >= 0 && fchmod(fd, 0600) == 0);
    REQUIRE(load(path, out, 4) == 0);
    REQUIRE(write(fd, "a\0b", 3) == 3 && close(fd) == 0);
    REQUIRE(load(path, out, 4) == 3 && memcmp(out, "a\0b", 3) == 0);
    REQUIRE(load(path, out, 3) == 0);
    REQUIRE(chmod(path, 0640) == 0 && load(path, out, 4) == 0);
    REQUIRE(chmod(path, 0400) == 0 && load(path, out, 4) == 3);
    REQUIRE(link(path, alt) == 0 && load(path, out, 4) == 0 && unlink(alt) == 0);
    REQUIRE(symlink(path, alt) == 0 && load(alt, out, 4) == 0 && unlink(alt) == 0);
    REQUIRE(mkfifo(alt, 0600) == 0 && load(alt, out, 4) == 0 && unlink(alt) == 0);
    REQUIRE(load(dir, out, 4) == 0);
    REQUIRE(unlink(path) == 0 && rmdir(dir) == 0);
    return 0;
}
