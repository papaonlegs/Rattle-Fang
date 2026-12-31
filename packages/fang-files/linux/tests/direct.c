/* Independent application loop over the same file operations and immutable
 * memory workload. The measurement includes the C/Rattle language boundary. */
#define _POSIX_C_SOURCE 200809L
#include "shim.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define CHUNK 1048576u

static uint64_t now(void) {
    struct timespec value;
    if (clock_gettime(CLOCK_MONOTONIC, &value) != 0) exit(1);
    return (uint64_t)value.tv_sec * 1000000000 + (uint64_t)value.tv_nsec;
}

int main(int argc, char **argv) {
    if (argc != 3) return 1;
    int memory = !strcmp(argv[1], "memory");
    size_t chunks = !strcmp(argv[2], "1") ? 1 : !strcmp(argv[2], "100") ? 100 :
                    !memory && !strcmp(argv[2], "5120") ? 5120 : 0;
    if (!chunks) return 1;
    size_t bytes = chunks * CHUNK;
    uint8_t *pattern = malloc(CHUNK);
    uint8_t *scratch = calloc(CHUNK, 1);
    if (!pattern || !scratch) return 1;
    memset(pattern, 1, CHUNK);
    uint64_t start = now();
    int root = -1, fd = -1;
    uint8_t *data = NULL;
    if (memory) {
        data = malloc(bytes);
        if (!data) return 1;
    } else {
        root = fang_files_root((const uint8_t *)argv[1], strlen(argv[1]));
        if (root < 0 || (fd = fang_files_create(root)) < 0) return 1;
    }
    for (size_t i = 0; i < chunks; ++i) {
        pattern[0] = (uint8_t)(i % 251);
        if (memory) {
            memcpy(data + i * CHUNK, pattern, CHUNK);
        } else {
            for (size_t used = 0; used < CHUNK;) {
                int n = fang_files_write(fd, pattern + used, CHUNK - used);
                if (n <= 0) return 1;
                used += (size_t)n;
            }
        }
    }
    if (!memory) {
        if (fang_files_seal(fd) || fang_files_publish(root, fd, 1)) return 1;
        fang_files_close(fd);
    }
    uint64_t write_ns = now() - start;
    start = now();
    if (!memory) {
        uint64_t length = 0;
        fd = fang_files_snapshot(root, 1, &length);
        if (fd < 0 || length != bytes) return 1;
    }
    for (size_t i = 0; i < chunks; ++i) {
        pattern[0] = (uint8_t)(i % 251);
        if (memory) {
            memcpy(scratch, data + i * CHUNK, CHUNK);
        } else {
            for (size_t used = 0; used < CHUNK;) {
                int n = fang_files_read(fd, i * CHUNK + used, scratch + used, CHUNK - used);
                if (n <= 0) return 1;
                used += (size_t)n;
            }
        }
        if (memcmp(pattern, scratch, CHUNK)) return 1;
    }
    if (!memory) {
        fang_files_close(fd);
        fang_files_close(root);
    }
    free(data);
    uint64_t read_ns = now() - start;
    free(scratch);
    free(pattern);
    printf("bytes=%zu write_ns=%" PRIu64 " read_ns=%" PRIu64 "\n", bytes, write_ns, read_ns);
    return 0;
}
