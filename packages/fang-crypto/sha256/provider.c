#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <pthread.h>
#include <fang_openssl_backend/selection.h>
#include <openssl/crypto.h>
#include <openssl/err.h>
#include <openssl/evp.h>

enum { SLOTS = 256, MAX_CHUNK = 1048576, DIGEST_BYTES = 32 };
#define MAX_TOTAL (UINT64_MAX / 8)

// Fixed registry with per-slot generations. A slot never wraps its generation.
// No provider pointer crosses the ABI. One borrower may update a live context.
struct slot {
    uint64_t id;
    uint64_t bytes;
    EVP_MD_CTX *ctx;
    bool busy;
    bool closing;
};

static struct slot slots[SLOTS];
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;

uint64_t fang_digest_begin(void) {
    pthread_mutex_lock(&lock);
    struct slot *s = NULL;
    uint64_t id = 0;
    for (size_t i = 0; i < SLOTS; ++i) {
        struct slot *p = &slots[i];
        if (!p->ctx && !p->busy && p->id <= UINT64_MAX - SLOTS) {
            s = p;
            id = p->id ? p->id + SLOTS : i + 1;
            s->busy = true;
            break;
        }
    }
    pthread_mutex_unlock(&lock);
    if (!s) return 0;
    EVP_MD_CTX *ctx = EVP_MD_CTX_new();
    if (!ctx || EVP_DigestInit_ex(ctx, EVP_sha256(), NULL) != 1) {
        EVP_MD_CTX_free(ctx);
        ERR_clear_error();
        ctx = NULL;
    }
    pthread_mutex_lock(&lock);
    s->ctx = ctx;
    s->id = id;
    s->bytes = 0;
    s->closing = false;
    s->busy = false;
    pthread_mutex_unlock(&lock);
    return ctx ? id : 0;
}

static struct slot *borrow(uint64_t id) {
    if (!id) return NULL;
    pthread_mutex_lock(&lock);
    struct slot *s = &slots[(id - 1) % SLOTS];
    if (s->id != id || !s->ctx || s->busy || s->closing) s = NULL;
    else s->busy = true;
    pthread_mutex_unlock(&lock);
    return s;
}

static void release(struct slot *s, bool terminal) {
    EVP_MD_CTX *old = NULL;
    pthread_mutex_lock(&lock);
    if (terminal || s->closing) {
        old = s->ctx;
        s->ctx = NULL;
    }
    s->busy = false;
    pthread_mutex_unlock(&lock);
    EVP_MD_CTX_free(old);
}

void fang_digest_cancel(uint64_t id) {
    if (!id) return;
    EVP_MD_CTX *old = NULL;
    pthread_mutex_lock(&lock);
    struct slot *s = &slots[(id - 1) % SLOTS];
    if (s->id == id && s->ctx) {
        if (s->busy) s->closing = true;
        else {
            old = s->ctx;
            s->ctx = NULL;
        }
    }
    pthread_mutex_unlock(&lock);
    EVP_MD_CTX_free(old);
}

bool fang_digest_update(uint64_t id, const uint8_t *input, size_t n) {
    struct slot *s = borrow(id);
    if (!s) return false;
    bool ok = n <= MAX_CHUNK && n <= MAX_TOTAL - s->bytes &&
        (!n || (input && EVP_DigestUpdate(s->ctx, input, n) == 1));
    if (ok) s->bytes += n;
    else ERR_clear_error();
    release(s, !ok);
    return ok;
}

bool fang_digest_finish(uint64_t id, uint8_t *output, size_t n) {
    struct slot *s = borrow(id);
    if (!s) return false;
    unsigned char digest[EVP_MAX_MD_SIZE];
    unsigned int written = 0;
    bool ok = output && n == DIGEST_BYTES &&
        EVP_DigestFinal_ex(s->ctx, digest, &written) == 1 && written == DIGEST_BYTES;
    if (ok) memcpy(output, digest, DIGEST_BYTES);
    else ERR_clear_error();
    OPENSSL_cleanse(digest, sizeof(digest));
    release(s, true);
    return ok;
}
