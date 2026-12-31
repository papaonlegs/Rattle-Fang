#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <fang_openssl_backend/selection.h>
#include <openssl/crypto.h>
#include <openssl/err.h>
#include <openssl/evp.h>

enum { KEY = 32, NONCE = 12, TAG = 16, MAX_BODY = 1024, MAX_AAD = 160 };

static bool lengths(size_t key, size_t nonce, size_t aad, size_t body, size_t tag, size_t out) {
    return key == KEY && nonce == NONCE && aad && aad <= MAX_AAD &&
        body && body <= MAX_BODY && tag == TAG && body == out;
}

// Each call has a private EVP context and staging area. No output bytes are
// copied to the caller until finalization and tag processing both succeed.
static bool record(bool seal, const uint8_t *key, const uint8_t *iv,
                   const uint8_t *aad, size_t aad_len, const uint8_t *src, size_t len,
                   const uint8_t *expected, uint8_t *generated, uint8_t *out) {
    uint8_t tmp[MAX_BODY + EVP_MAX_BLOCK_LENGTH], tag[TAG] = {0};
    int used = 0, tail = 0;
    EVP_CIPHER_CTX *ctx = EVP_CIPHER_CTX_new();
    bool ok = false;
    if (!ctx || EVP_CipherInit_ex2(ctx, EVP_aes_256_gcm(), NULL, NULL, seal, NULL) != 1 ||
        EVP_CIPHER_CTX_ctrl(ctx, EVP_CTRL_AEAD_SET_IVLEN, NONCE, NULL) != 1 ||
        EVP_CipherInit_ex2(ctx, NULL, key, iv, seal, NULL) != 1 ||
        EVP_CipherUpdate(ctx, NULL, &used, aad, (int)aad_len) != 1 ||
        EVP_CipherUpdate(ctx, tmp, &used, src, (int)len) != 1 || used != (int)len) goto done;
    if (!seal) {
        memcpy(tag, expected, TAG);
        if (EVP_CIPHER_CTX_ctrl(ctx, EVP_CTRL_AEAD_SET_TAG, TAG, tag) != 1) goto done;
    }
    if (EVP_CipherFinal_ex(ctx, tmp + used, &tail) != 1 || tail != 0) goto done;
    if (seal) {
        if (EVP_CIPHER_CTX_ctrl(ctx, EVP_CTRL_AEAD_GET_TAG, TAG, tag) != 1) goto done;
        memcpy(generated, tag, TAG);
    }
    memcpy(out, tmp, len);
    ok = true;
done:
    OPENSSL_cleanse(tmp, sizeof(tmp));
    OPENSSL_cleanse(tag, sizeof(tag));
    EVP_CIPHER_CTX_free(ctx);
    if (!ok) ERR_clear_error();
    return ok;
}

bool fang_aead_encrypt(const uint8_t *key, size_t k, const uint8_t *iv, size_t n,
                       const uint8_t *aad, size_t a, const uint8_t *plain, size_t len,
                       uint8_t *cipher, size_t cap, uint8_t *tag, size_t t) {
    if (!key || !iv || !aad || !plain || !cipher || !tag ||
        !lengths(k, n, a, len, t, cap)) return false;
    return record(true, key, iv, aad, a, plain, len, NULL, tag, cipher);
}

bool fang_aead_decrypt(const uint8_t *key, size_t k, const uint8_t *iv, size_t n,
                       const uint8_t *aad, size_t a, const uint8_t *cipher, size_t len,
                       const uint8_t *tag, size_t t, uint8_t *plain, size_t cap) {
    if (!key || !iv || !aad || !plain || !cipher || !tag ||
        !lengths(k, n, a, len, t, cap)) return false;
    return record(false, key, iv, aad, a, cipher, len, tag, NULL, plain);
}
