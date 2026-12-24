#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <openssl/opensslv.h>

uint32_t fang_password_argon2id_atuin(const uint8_t *, size_t,
                                     const uint8_t *, size_t, uint8_t *, size_t);

#define CHECK(condition) do { if (!(condition)) return __LINE__; } while (0)

static int zeroed(const uint8_t *bytes, size_t n) {
    for (size_t i = 0; i < n; ++i) if (bytes[i] != 0) return 0;
    return 1;
}

int main(void) {
    uint8_t salt[16] = {0};
    uint8_t password[1025] = {0};
    uint8_t first[34], second[32];
    memset(first, 0x7f, sizeof(first));
    CHECK(fang_password_argon2id_atuin(password, sizeof(password), salt, 16, first + 1, 32) == 1);
    CHECK(zeroed(first + 1, 32) && first[0] == 0x7f && first[33] == 0x7f);
    memset(first, 0x7f, sizeof(first));
    CHECK(fang_password_argon2id_atuin(password, 1, salt, 15, first + 1, 32) == 1);
    CHECK(zeroed(first + 1, 32) && first[0] == 0x7f && first[33] == 0x7f);
    memset(first, 0x7f, sizeof(first));
    CHECK(fang_password_argon2id_atuin(password, 1, salt, 16, first + 1, 31) == 1);
    for (size_t i = 0; i < sizeof(first); ++i) CHECK(first[i] == 0x7f);
    CHECK(fang_password_argon2id_atuin(NULL, 1, salt, 16, first + 1, 32) == 1);
    CHECK(zeroed(first + 1, 32));
    CHECK(fang_password_argon2id_atuin(password, 1, NULL, 16, first + 1, 32) == 1);
    CHECK(zeroed(first + 1, 32));

    uint32_t status = fang_password_argon2id_atuin(NULL, 0, salt, 16, first + 1, 32);
#if defined(FANG_OPENSSL_ISOLATED)
    CHECK(status == 0);
#elif OPENSSL_VERSION_NUMBER < 0x30200000L
    CHECK(status == 2);
#endif
    CHECK(first[0] == 0x7f && first[33] == 0x7f);
    if (status == 0) {
        CHECK(fang_password_argon2id_atuin(NULL, 0, salt, 16, second, 32) == 0);
        CHECK(memcmp(first + 1, second, 32) == 0);
        CHECK(fang_password_argon2id_atuin(password, 1, salt, 16, second, 32) == 0);
        CHECK(memcmp(first + 1, second, 32) != 0);
    } else {
        CHECK(status == 2 && zeroed(first + 1, 32));
    }
    return 0;
}
