#ifndef FANG_FILES_LINUX_H
#define FANG_FILES_LINUX_H

#include <stddef.h>
#include <stdint.h>

/* Private ABI. Nonnegative descriptors belong to the caller until close.
 * The only external path is a trusted absolute configuration directory. */
int32_t fang_files_root(const uint8_t *path, size_t length);
int32_t fang_files_snapshot(int32_t root, uint64_t id, uint64_t *size);
int32_t fang_files_read(int32_t file, uint64_t offset, uint8_t *out, size_t length);
int32_t fang_files_create(int32_t root);
int32_t fang_files_write(int32_t file, const uint8_t *data, size_t length);
int32_t fang_files_seal(int32_t file);
int32_t fang_files_publish(int32_t root, int32_t file, uint64_t id);
void fang_files_close(int32_t file);

#endif
