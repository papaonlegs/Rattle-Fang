#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <openssl/crypto.h>
#include <openssl/opensslv.h>
#include <openssl/kdf.h>
#include <openssl/core_names.h>
#include <openssl/params.h>

#define PASSWORD_MAX_BYTES 1024u
#define SALT_BYTES 16u
#define TAG_BYTES 32u
#define RESULT_OK 0u
#define RESULT_INVALID 1u
#define RESULT_UNAVAILABLE 2u
#define RESULT_BACKEND 3u

/* A system 3.0 build has no Argon2. Avoid referencing its newer header
 * macros on that build, and make unsupported capability explicit. */
#if OPENSSL_VERSION_NUMBER >= 0x30200000L && \
    defined(OSSL_KDF_PARAM_ARGON2_LANES) && \
    defined(OSSL_KDF_PARAM_ARGON2_MEMCOST) && \
    defined(OSSL_KDF_PARAM_ARGON2_VERSION) && \
    defined(OSSL_KDF_PARAM_EARLY_CLEAN) && defined(OSSL_KDF_PARAM_THREADS)
#define FANG_ARGON2_API 1
#endif

/* Exact byte lengths and fixed cost. In this interface no untrusted
 * PHC value can select a provider, algorithm, cost, or output length. */
uint32_t fang_password_argon2id_atuin(const uint8_t *password, size_t password_len,
                                     const uint8_t *salt, size_t salt_len,
                                     uint8_t *output, size_t output_len) {
    if (output_len != TAG_BYTES || output == NULL) return RESULT_INVALID;
    OPENSSL_cleanse(output, output_len);
    if (password_len > PASSWORD_MAX_BYTES ||
        (password_len != 0 && password == NULL) ||
        salt == NULL || salt_len != SALT_BYTES) return RESULT_INVALID;

#if defined(FANG_ARGON2_API)
    uint8_t password_copy[PASSWORD_MAX_BYTES] = {0};
    uint8_t salt_copy[SALT_BYTES] = {0};
    if (password_len != 0) memcpy(password_copy, password, password_len);
    memcpy(salt_copy, salt, salt_len);
    uint32_t memory = 19456, passes = 2, lanes = 1, threads = 1;
    uint32_t version = 0x13, early_clean = 1;
    OSSL_PARAM params[] = {
        OSSL_PARAM_construct_octet_string(OSSL_KDF_PARAM_PASSWORD, password_copy, password_len),
        OSSL_PARAM_construct_octet_string(OSSL_KDF_PARAM_SALT, salt_copy, SALT_BYTES),
        OSSL_PARAM_construct_uint32(OSSL_KDF_PARAM_ARGON2_MEMCOST, &memory),
        OSSL_PARAM_construct_uint32(OSSL_KDF_PARAM_ITER, &passes),
        OSSL_PARAM_construct_uint32(OSSL_KDF_PARAM_ARGON2_LANES, &lanes),
        OSSL_PARAM_construct_uint32(OSSL_KDF_PARAM_THREADS, &threads),
        OSSL_PARAM_construct_uint32(OSSL_KDF_PARAM_ARGON2_VERSION, &version),
        OSSL_PARAM_construct_uint32(OSSL_KDF_PARAM_EARLY_CLEAN, &early_clean),
        OSSL_PARAM_construct_end()
    };
    /* Use the selected library's default context and property query. Do
     * not load a provider, change defaults, enable global threads, or
     * substitute another KDF when this fetch fails. */
    EVP_KDF *kdf = EVP_KDF_fetch(NULL, "ARGON2ID", NULL);
    EVP_KDF_CTX *ctx = NULL;
    uint32_t result = RESULT_UNAVAILABLE;
    if (kdf == NULL) goto finish;
    result = RESULT_BACKEND;
    ctx = EVP_KDF_CTX_new(kdf);
    if (ctx == NULL) goto finish;
    /* Do not accept an implementation that silently ignores explicit
     * profile parameters. The standard provider exposes these names. */
    const OSSL_PARAM *supported = EVP_KDF_CTX_settable_params(ctx);
    if (supported == NULL) goto finish;
    for (size_t i = 0; params[i].key != NULL; ++i) {
        const OSSL_PARAM *entry = OSSL_PARAM_locate_const(supported, params[i].key);
        if (entry == NULL || entry->data_type != params[i].data_type) goto finish;
    }
    if (EVP_KDF_derive(ctx, output, TAG_BYTES, params) == 1) result = RESULT_OK;
finish:
    EVP_KDF_CTX_free(ctx);
    EVP_KDF_free(kdf);
    OPENSSL_cleanse(password_copy, sizeof(password_copy));
    OPENSSL_cleanse(salt_copy, sizeof(salt_copy));
    if (result != RESULT_OK) OPENSSL_cleanse(output, output_len);
    return result;
#else
    return RESULT_UNAVAILABLE;
#endif
}
