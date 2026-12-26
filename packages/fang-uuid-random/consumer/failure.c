/* CI-only in a fresh foreign consumer process, never in the provider or
 * production adapter. No new Rattle FFI declaration or runtime export. */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <openssl/crypto.h>
#include <openssl/err.h>
#include <openssl/rand.h>
#include <openssl/randerr.h>

/* Existing production shim declaration, exact ABI; no replacement/mock. */
extern bool fang_crypto_random_fill(uint8_t *out, size_t len);

static bool expected_drbg_fetch_error(void) {
    bool found = false;
    unsigned long error;
    while ((error = ERR_get_error()) != 0) {
        if (ERR_GET_LIB(error) == ERR_LIB_RAND &&
            ERR_GET_REASON(error) == RAND_R_UNABLE_TO_FETCH_DRBG) {
            found = true;
        }
    }
    return found;
}

static void failure_fixture_abort(const char *stage) {
    /* Only these static stage labels; never print OpenSSL diagnostics or bytes. */
    fputs(stage, stderr);
    fputc('\n', stderr);
    fflush(stderr);
    _Exit(EXIT_FAILURE);
}

/* OpenSSL 3.0 and 3.5 document RAND_set_DRBG_type before a context's
 * DRBG is created. This fault only belongs to this disposable process.
 * The two normal provider consumers run in different, unfaulted processes. */
__attribute__((constructor, used))
static void fang_uuid_random_failure_init(void) {
    ERR_clear_error();
    if (RAND_set_DRBG_type(NULL, "FANG-CI-NONEXISTENT-DRBG", NULL, NULL, NULL) != 1) {
        failure_fixture_abort("CI DRBG setup rejected");
    }

    /* A genuine provider request for ten valid bytes must fail with the
     * deliberate DRBG fetch error, not an invalid length or mock return. */
    uint8_t direct[10];
    memset(direct, 0x5a, sizeof(direct));
    ERR_clear_error();
    int result = RAND_bytes(direct, (int)sizeof(direct));
    bool fetch_error = expected_drbg_fetch_error();
    OPENSSL_cleanse(direct, sizeof(direct));
    if (result != 0 || !fetch_error) {
        failure_fixture_abort("CI valid ten-byte RAND_bytes failure not established");
    }

    /* Now call the unmodified production shim in the same faulted context.
     * The nonzero canary must become all zero, including any partial result. */
    uint8_t shim[10];
    memset(shim, 0x5a, sizeof(shim));
    ERR_clear_error();
    bool success = fang_crypto_random_fill(shim, sizeof(shim));
    fetch_error = expected_drbg_fetch_error();
    bool wiped = true;
    for (size_t i = 0; i < sizeof(shim); ++i) {
        if (shim[i] != 0) {
            wiped = false;
        }
    }
    OPENSSL_cleanse(shim, sizeof(shim));
    if (success || !fetch_error || !wiped) {
        failure_fixture_abort("CI real shim failure and cleanse not established");
    }
    if (fputs("CI real ten-byte DRBG fetch failure and production shim cleanse verified\n",
              stderr) == EOF || fflush(stderr) != 0) {
        _Exit(EXIT_FAILURE);
    }
    /* Leave this process faulted: the actual Rattle public generator must
     * fail next; no reconfiguration or restoration can mask that result. */
}
