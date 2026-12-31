#ifndef FANG_BENCHMARK_HTTP_H
#define FANG_BENCHMARK_HTTP_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// The configuration owns all payloads and wire images until every worker exits.
struct request {
    const char *data;
    size_t length;
    const char *content_type;
    const char *expected;
    size_t expected_length;
    bool close_after;
};

struct config {
    int port, clients, requests, batch, rate;
    int64_t stagger_ns;
    bool trace, spin, mixed, profile;
    struct request variants[2][2];  // workload, close_after
    char *profile_response;
};

bool parse_options(struct config *cfg, int argc, char **argv);
void free_options(struct config *cfg);

static inline const struct request *request_for(const struct config *cfg, int worker,
                                                int index, bool close_after) {
    return &cfg->variants[cfg->mixed && ((worker + index) & 1)][close_after];
}

// Only a fragmented head needs storage. Compare the body as it arrives, even
// for large JSON payloads, without allocating per-request or per-body buffers.
struct response {
    size_t header_length, body_length;
    bool header_done;
    char header[8192];
};

static inline void response_reset(struct response *r) {
    r->header_length = r->body_length = 0;
    r->header_done = false;
}

// Returns -1 on invalid input, 0 for an incomplete reply and 1 on success.
int response_feed(struct response *r, const struct request *req, const void *data, size_t length);

#endif
