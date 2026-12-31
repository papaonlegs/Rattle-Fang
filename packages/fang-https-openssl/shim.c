#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <openssl/err.h>
#include <openssl/pem.h>
#include <openssl/ssl.h>
#include <openssl/x509v3.h>
#include <fang_openssl_backend/tls_profile.h>

#if OPENSSL_VERSION_MAJOR != 3
#error OpenSSL 3 required
#endif

enum {
    INVALID = -1,
    TIMEOUT = -2,
    VERIFY = -3,
    PROTOCOL = -4,
    FAILURE = -5,
    RETRY_READ = -6,
    RETRY_WRITE = -7,
    MAX_PEM_BYTES = 1048576,
    MAX_KEY_BYTES = 65536,
    MAX_CHAIN = 16,
    MAX_CHUNK = 1048576
};
#define MAX_TIMEOUT_MS UINT64_C(86400000)

// Only the opt-in readiness owner passes zero. It checks an absolute budget
// outside the shim and asks for one OpenSSL attempt without a poll.
static bool deadline(uint64_t ms, uint64_t *end) {
    if (ms == 0) { *end = 0; return true; }
    struct timespec now;
    if (ms > MAX_TIMEOUT_MS || clock_gettime(CLOCK_MONOTONIC, &now) != 0) return false;
    const uint64_t start = (uint64_t)now.tv_sec * 1000 + (uint64_t)now.tv_nsec / 1000000;
    if (start > UINT64_MAX - ms) return false;
    *end = start + ms;
    return true;
}

static int remaining(uint64_t end) {
    if (!end) return 1;
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) return FAILURE;
    const uint64_t current = (uint64_t)now.tv_sec * 1000 + (uint64_t)now.tv_nsec / 1000000;
    if (current >= end) return TIMEOUT;
    const uint64_t left = end - current;
    return left > INT_MAX ? INT_MAX : (int)left;
}

static int wait_socket(int fd, int ssl_error, uint64_t end) {
    short events;
    if (ssl_error == SSL_ERROR_WANT_READ) events = POLLIN;
    else if (ssl_error == SSL_ERROR_WANT_WRITE) events = POLLOUT;
    else return PROTOCOL;
    if (!end) return events == POLLIN ? RETRY_READ : RETRY_WRITE;
    for (;;) {
        int left = remaining(end);
        if (left < 0) return left;
        struct pollfd p = {fd, events, 0};
        int r = poll(&p, 1, left);
        if (r > 0) return p.revents & POLLNVAL ? FAILURE : 1;
        if (!r) return TIMEOUT;
        if (errno != EINTR) return FAILURE;
    }
}

static bool connected_socket(int fd) {
    int flags = fcntl(fd, F_GETFL);
    int kind = 0;
    socklen_t len = sizeof kind;
    struct sockaddr_storage address;
    socklen_t addrlen = sizeof address;
    return flags >= 0 && (flags & O_NONBLOCK) &&
           getsockopt(fd, SOL_SOCKET, SO_TYPE, &kind, &len) == 0 &&
           kind == SOCK_STREAM &&
           getpeername(fd, (struct sockaddr *)&address, &addrlen) == 0 &&
           (address.ss_family == AF_INET || address.ss_family == AF_INET6);
}

// ALPN selection is exact. A nonempty incompatible list fails the handshake;
// without the extension OpenSSL does not call this callback, allowing HTTP/1.1.
static int select_http1(SSL *ssl, const unsigned char **out, unsigned char *outlen,
                        const unsigned char *in, unsigned int inlen, void *arg) {
    (void)ssl;
    (void)arg;
    const unsigned char *selected = NULL;
    unsigned int pos = 0;
    while (pos < inlen) {
        unsigned int n = in[pos++];
        if (!n || n > inlen - pos) return SSL_TLSEXT_ERR_ALERT_FATAL;
        if (n == 8 && memcmp(in + pos, "http/1.1", 8) == 0) selected = in + pos;
        pos += n;
    }
    if (!selected) return SSL_TLSEXT_ERR_ALERT_FATAL;
    *out = selected;
    *outlen = 8;
    return SSL_TLSEXT_ERR_OK;
}

static bool configure(SSL_CTX *ctx) {
    const uint64_t permissive = SSL_OP_IGNORE_UNEXPECTED_EOF |
        SSL_OP_ALLOW_UNSAFE_LEGACY_RENEGOTIATION | SSL_OP_LEGACY_SERVER_CONNECT |
        SSL_OP_NO_EXTENDED_MASTER_SECRET | SSL_OP_NO_ENCRYPT_THEN_MAC | SSL_OP_ALLOW_NO_DHE_KEX;
    const uint64_t required = SSL_OP_NO_RENEGOTIATION | SSL_OP_NO_COMPRESSION | SSL_OP_NO_TICKET;
    if (!fang_profile_server(ctx) ||
        SSL_CTX_set_max_early_data(ctx, 0) != 1 || SSL_CTX_set_num_tickets(ctx, 0) != 1) return false;
    SSL_CTX_set_verify(ctx, SSL_VERIFY_NONE, NULL); // No client certificate authentication in this slice.
    if (SSL_CTX_get_security_level(ctx) < 2) SSL_CTX_set_security_level(ctx, 2);
    SSL_CTX_clear_options(ctx, permissive);
    const uint64_t options = SSL_CTX_set_options(ctx, required);
    if ((options & permissive) || (options & required) != required) return false;
    SSL_CTX_set_session_cache_mode(ctx, SSL_SESS_CACHE_OFF);
    if (!fang_profile_limit_certificate_list(ctx, 262144)) return false;
    SSL_CTX_set_alpn_select_cb(ctx, select_http1, NULL);
    return true;
}

static bool white(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

// BIO_new_mem_buf borrows its caller's memory. These helpers never retain a BIO
// or a pointer to the supplied slices after the context creation call.
static bool skip_white(BIO *bio) {
    for (;;) {
        char *data = NULL;
        long n = BIO_get_mem_data(bio, &data);
        if (n < 0) return false;
        unsigned char discarded[256];
        int skip = 0;
        while (skip < n && skip < (int)sizeof discarded && white((unsigned char)data[skip])) ++skip;
        if (!skip) return true;
        if (BIO_read(bio, discarded, skip) != skip) return false;
    }
}

// Read exactly one bounded, headerless PEM block. OpenSSL's generic PEM reader
// can skip unrecognized prefixes, so identify and validate the framing first.
static bool pem_block(BIO *bio, const char *begin, const char *end,
                      unsigned char **der, long *der_len) {
    char *data = NULL;
    long pending = BIO_get_mem_data(bio, &data);
    if (pending <= 0) return false;
    size_t n = (size_t)pending, pos = 0, lines = 0;
    bool complete = false;
    while (pos < n) {
        size_t start = pos;
        while (pos < n && data[pos] != '\n') ++pos;
        size_t length = pos - start;
        if (length && data[start + length - 1] == '\r') --length;
        if (pos < n) ++pos;
        if (!lines) {
            if (length != strlen(begin) || memcmp(data + start, begin, length) != 0) return false;
        } else if (length == strlen(end) && memcmp(data + start, end, length) == 0) {
            if (lines < 2) return false;
            complete = true;
            break;
        } else {
            if (!length) return false;
            for (size_t i = 0; i < length; ++i) {
                unsigned char c = (unsigned char)data[start + i];
                if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
                      (c >= '0' && c <= '9') || c == '+' || c == '/' || c == '=')) return false;
            }
        }
        ++lines;
    }
    if (!complete) return false;
    BIO *block = BIO_new_mem_buf(data, (int)pos);
    if (!block) return false;
    char *name = NULL, *header = NULL;
    bool ok = PEM_read_bio(block, &name, &header, der, der_len) == 1 &&
              header && !*header && *der && *der_len > 0;
    BIO_free(block);
    OPENSSL_free(name);
    OPENSSL_free(header);
    if (ok) {
        unsigned char discard[256];
        size_t left = pos;
        while (left) {
            int take = left > sizeof discard ? (int)sizeof discard : (int)left;
            if (BIO_read(bio, discard, take) != take) { ok = false; break; }
            left -= (size_t)take;
        }
    }
    return ok;
}

static bool valid_dates(X509 *cert) {
    return X509_cmp_current_time(X509_get0_notBefore(cert)) < 0 &&
           X509_cmp_current_time(X509_get0_notAfter(cert)) > 0;
}

static bool load_chain(SSL_CTX *ctx, const uint8_t *bytes, size_t len) {
    BIO *bio = BIO_new_mem_buf(bytes, (int)len);
    if (!bio) return false;
    X509 *previous = NULL;
    bool ok = false;
    unsigned int count = 0, subordinate_cas = 0;
    for (;;) {
        if (!skip_white(bio)) goto done;
        if (BIO_ctrl_pending(bio) == 0) { ok = count > 0; break; }
        if (count == MAX_CHAIN) goto done;
        unsigned char *der = NULL;
        long len_der = 0;
        bool pem_ok = pem_block(bio, "-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----", &der, &len_der);
        const unsigned char *cursor = der;
        X509 *cert = pem_ok ? d2i_X509(NULL, &cursor, len_der) : NULL;
        bool consumed = cert && cursor == der + len_der;
        OPENSSL_free(der);
        if (!consumed) { X509_free(cert); goto done; }
        bool accepted = valid_dates(cert) && !(X509_get_extension_flags(cert) & EXFLAG_INVALID);
        if (accepted && !count) {
            // All configured signing suites require a signing-capable leaf.
            accepted = X509_check_ca(cert) == 0 &&
                       X509_check_purpose(cert, X509_PURPOSE_SSL_SERVER, 0) == 1 &&
                       (X509_get_ext_by_NID(cert, NID_key_usage, -1) < 0 ||
                        (X509_get_key_usage(cert) & KU_DIGITAL_SIGNATURE)) &&
                       SSL_CTX_use_certificate(ctx, cert) == 1;
        } else if (accepted) {
            EVP_PKEY *pubkey = X509_get_pubkey(cert);
            BASIC_CONSTRAINTS *constraints = X509_get_ext_d2i(cert, NID_basic_constraints, NULL, NULL);
            long pathlen = X509_get_pathlen(cert);
            accepted = constraints && constraints->ca && X509_check_ca(cert) == 1 &&
                       X509_check_purpose(cert, X509_PURPOSE_SSL_SERVER, 1) == 1 &&
                       (pathlen < 0 || (unsigned long)pathlen >= subordinate_cas) &&
                       pubkey && X509_check_issued(cert, previous) == X509_V_OK &&
                       X509_verify(previous, pubkey) == 1 && SSL_CTX_add1_chain_cert(ctx, cert) == 1;
            BASIC_CONSTRAINTS_free(constraints);
            EVP_PKEY_free(pubkey);
            if (X509_NAME_cmp(X509_get_subject_name(cert), X509_get_issuer_name(cert)) != 0) ++subordinate_cas;
        }
        if (!accepted) { X509_free(cert); goto done; }
        X509_free(previous);
        previous = cert;
        ++count;
    }
done:
    X509_free(previous);
    BIO_free(bio);
    return ok;
}

static bool load_key(SSL_CTX *ctx, const uint8_t *bytes, size_t len) {
    BIO *bio = BIO_new_mem_buf(bytes, (int)len);
    if (!bio) return false;
    bool ok = false;
    EVP_PKEY *key = NULL;
    EVP_PKEY_CTX *check = NULL;
    PKCS8_PRIV_KEY_INFO *info = NULL;
    unsigned char *der = NULL;
    long der_len = 0;
    // Accept exactly one unencrypted PKCS#8 private key. No password callback,
    // implicit alternate key decoding, or foreign filesystem access.
    if (!skip_white(bio) || !pem_block(bio, "-----BEGIN PRIVATE KEY-----", "-----END PRIVATE KEY-----", &der, &der_len) ||
        !skip_white(bio) || BIO_ctrl_pending(bio) != 0) goto done;
    const unsigned char *cursor = der;
    info = d2i_PKCS8_PRIV_KEY_INFO(NULL, &cursor, der_len);
    if (!info || cursor != der + der_len) goto done;
    key = EVP_PKCS82PKEY(info);
    if (key) check = EVP_PKEY_CTX_new_from_pkey(NULL, key, NULL);
    ok = check && EVP_PKEY_pairwise_check(check) == 1 &&
         SSL_CTX_use_PrivateKey(ctx, key) == 1 && SSL_CTX_check_private_key(ctx) == 1;
done:
    EVP_PKEY_CTX_free(check);
    EVP_PKEY_free(key);
    PKCS8_PRIV_KEY_INFO_free(info);
    if (der_len > 0) OPENSSL_clear_free(der, (size_t)der_len);
    else OPENSSL_free(der);
    BIO_free(bio);
    return ok;
}

// Numeric context/session handles are never reused. The registry lock protects
// membership and a single borrow flag, never network I/O. SSL_new retains a
// reference to its immutable SSL_CTX, so releasing an older certificate generation
// cannot invalidate an admitted session.
typedef struct context {
    uint64_t id;
    SSL_CTX *ctx;
    struct context *next;
} context;

typedef struct session {
    uint64_t id;
    SSL *ssl;
    int fd;
    bool busy;
    bool closing;
    bool established;
    struct session *next;
} session;

static pthread_mutex_t registry_lock = PTHREAD_MUTEX_INITIALIZER;
static uint64_t last_id = 0;
static context *contexts = NULL;
static session *sessions = NULL;

uint64_t fang_https_context(const uint8_t *chain, size_t chain_len,
                            const uint8_t *key, size_t key_len, int32_t *error) {
    *error = INVALID;
    if (!chain || !key || !chain_len || !key_len ||
        chain_len > MAX_PEM_BYTES || key_len > MAX_KEY_BYTES ||
        memchr(chain, 0, chain_len) || memchr(key, 0, key_len)) return 0;
    *error = FAILURE;
    SSL_CTX *ctx = SSL_CTX_new(TLS_server_method());
    if (!ctx) return 0;
    uint64_t id = 0;
    if (!configure(ctx)) goto done;
    *error = VERIFY;
    if (!load_chain(ctx, chain, chain_len) || !load_key(ctx, key, key_len)) goto done;
    *error = FAILURE;
    context *entry = calloc(1, sizeof *entry);
    if (!entry) goto done;
    entry->ctx = ctx;
    pthread_mutex_lock(&registry_lock);
    if (last_id != UINT64_MAX) {
        entry->id = ++last_id;
        entry->next = contexts;
        contexts = entry;
        id = entry->id;
    }
    pthread_mutex_unlock(&registry_lock);
    if (id) { ctx = NULL; *error = 0; }
    else free(entry);
done:
    SSL_CTX_free(ctx);
    ERR_clear_error();
    return id;
}

void fang_https_context_close(uint64_t id) {
    pthread_mutex_lock(&registry_lock);
    context **link = &contexts;
    while (*link && (*link)->id != id) link = &(*link)->next;
    context *entry = *link;
    if (entry) *link = entry->next;
    pthread_mutex_unlock(&registry_lock);
    if (entry) { SSL_CTX_free(entry->ctx); free(entry); }
}

uint64_t fang_https_session(uint64_t context_id, int32_t fd, int32_t *error) {
    *error = INVALID;
    if (!connected_socket(fd)) return 0;
    pthread_mutex_lock(&registry_lock);
    context *ctx = contexts;
    while (ctx && ctx->id != context_id) ctx = ctx->next;
    SSL *ssl = ctx ? SSL_new(ctx->ctx) : NULL;
    pthread_mutex_unlock(&registry_lock);
    if (!ssl) return 0;
    *error = FAILURE;
    // The fd stays Rattle-owned: SSL_set_fd creates a BIO_NOCLOSE socket BIO.
    if (SSL_set_fd(ssl, fd) != 1) { SSL_free(ssl); return 0; }
    SSL_set_mode(ssl, SSL_MODE_ENABLE_PARTIAL_WRITE);
    session *entry = calloc(1, sizeof *entry);
    if (!entry) { SSL_free(ssl); return 0; }
    entry->ssl = ssl;
    entry->fd = fd;
    uint64_t id = 0;
    pthread_mutex_lock(&registry_lock);
    if (last_id != UINT64_MAX) {
        entry->id = ++last_id;
        entry->next = sessions;
        sessions = entry;
        id = entry->id;
    }
    pthread_mutex_unlock(&registry_lock);
    if (!id) { SSL_free(ssl); free(entry); }
    else *error = 0;
    ERR_clear_error();
    return id;
}

static session *acquire(uint64_t id) {
    pthread_mutex_lock(&registry_lock);
    session *entry = sessions;
    while (entry && entry->id != id) entry = entry->next;
    if (entry && !entry->busy && !entry->closing) entry->busy = true;
    else entry = NULL;
    pthread_mutex_unlock(&registry_lock);
    return entry;
}

static void remove_locked(session *entry) {
    session **link = &sessions;
    while (*link && *link != entry) link = &(*link)->next;
    if (*link) *link = entry->next;
}

static void destroy(session *entry) {
    SSL_free(entry->ssl);
    free(entry);
}

static void release(session *entry, bool failed) {
    pthread_mutex_lock(&registry_lock);
    entry->busy = false;
    bool discard = entry->closing || failed;
    if (discard) remove_locked(entry);
    pthread_mutex_unlock(&registry_lock);
    if (discard) destroy(entry);
}

void fang_https_session_close(uint64_t id) {
    pthread_mutex_lock(&registry_lock);
    session *entry = sessions;
    while (entry && entry->id != id) entry = entry->next;
    if (!entry) { pthread_mutex_unlock(&registry_lock); return; }
    if (entry->busy) {
        entry->closing = true;
        pthread_mutex_unlock(&registry_lock);
        return;
    }
    remove_locked(entry);
    pthread_mutex_unlock(&registry_lock);
    destroy(entry);
}

static bool retry(int32_t result) {
    return result == RETRY_READ || result == RETRY_WRITE;
}

int32_t fang_https_handshake(uint64_t id, uint64_t timeout_ms) {
    uint64_t end;
    if (!deadline(timeout_ms, &end)) return INVALID;
    session *entry = acquire(id);
    if (!entry) return INVALID;
    int32_t result = PROTOCOL;
    if (entry->established) goto done;
    for (;;) {
        int left = remaining(end);
        if (left < 0) { result = left; break; }
        ERR_clear_error();
        int n = SSL_accept(entry->ssl);
        if (n == 1) {
            left = remaining(end);
            if (left < 0) { result = left; break; }
            const unsigned char *protocol = NULL;
            unsigned int len = 0;
            SSL_get0_alpn_selected(entry->ssl, &protocol, &len);
            if (len && (len != 8 || memcmp(protocol, "http/1.1", 8) != 0)) break;
            entry->established = true;
            result = 0;
            break;
        }
        int how = SSL_get_error(entry->ssl, n);
        int waited = wait_socket(entry->fd, how, end);
        if (waited < 0) { result = waited; break; }
    }
done:
    ERR_clear_error();
    release(entry, result < 0 && !retry(result));
    return result;
}

static int32_t transfer(uint64_t id, uint8_t *out, const uint8_t *in,
                        size_t len, uint64_t timeout_ms) {
    uint64_t end;
    if (!deadline(timeout_ms, &end) || len > MAX_CHUNK || (!out && !in && len)) return INVALID;
    if (!len) return 0;
    session *entry = acquire(id);
    if (!entry) return INVALID;
    int32_t result = PROTOCOL;
    if (!entry->established) goto done;
    for (;;) {
        int left = remaining(end);
        if (left < 0) { result = left; break; }
        size_t count = 0;
        ERR_clear_error();
        int n = out ? SSL_read_ex(entry->ssl, out, len, &count)
                    : SSL_write_ex(entry->ssl, in, len, &count);
        if (n == 1) {
            int after = remaining(end);
            result = after < 0 ? after : (count > 0 && count <= len ? (int32_t)count : PROTOCOL);
            break;
        }
        int how = SSL_get_error(entry->ssl, n);
        if (out && how == SSL_ERROR_ZERO_RETURN) {
            int after = remaining(end);
            result = after < 0 ? after : 0;
            break;
        }
        int waited = wait_socket(entry->fd, how, end);
        if (waited < 0) { result = waited; break; }
    }
done:
    ERR_clear_error();
    release(entry, result < 0 && !retry(result));
    return result;
}

int32_t fang_https_read(uint64_t id, uint8_t *out, size_t len, uint64_t timeout_ms) {
    return transfer(id, out, NULL, len, timeout_ms);
}

int32_t fang_https_write(uint64_t id, const uint8_t *in, size_t len, uint64_t timeout_ms) {
    return transfer(id, NULL, in, len, timeout_ms);
}

// One-way close_notify: never wait for the peer after OpenSSL reports that
// the local notification was sent. The caller drops the session afterwards.
int32_t fang_https_shutdown(uint64_t id, uint64_t timeout_ms) {
    uint64_t end;
    if (!deadline(timeout_ms, &end)) return INVALID;
    session *entry = acquire(id);
    if (!entry) return INVALID;
    int32_t result = PROTOCOL;
    if (!entry->established) goto done;
    for (;;) {
        int left = remaining(end);
        if (left < 0) { result = left; break; }
        ERR_clear_error();
        int n = SSL_shutdown(entry->ssl);
        if (n == 0 || n == 1) {
            int after = remaining(end);
            result = after < 0 ? after : 0;
            break;
        }
        int how = SSL_get_error(entry->ssl, n);
        int waited = wait_socket(entry->fd, how, end);
        if (waited < 0) { result = waited; break; }
    }
done:
    ERR_clear_error();
    // A one-step WANT is the only nonterminal shutdown result.
    release(entry, !retry(result));
    return result;
}
