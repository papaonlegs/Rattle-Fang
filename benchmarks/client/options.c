#include "http.h"

#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { MAX_PROFILE_BYTES = 8 * 1024 * 1024, NS_PER_SECOND = 1000000000 };

struct inputs {
    const char *workload, *path, *request_file, *response_file;
};

static bool number(const char *text, int *out) {
    if (!*text) return false;
    int n = 0;
    for (; *text; text++) {
        int digit = *text - '0';
        if (digit < 0 || digit > 9 || n > (INT_MAX - digit) / 10) return false;
        n = n * 10 + digit;
    }
    *out = n;
    return true;
}

// Keep the harness's duration syntax, including fractional milliseconds.
static bool duration(const char *text, int64_t *out) {
    if (!strcmp(text, "0")) {
        *out = 0;
        return true;
    }
    if (!*text) return false;
    int64_t total = 0;
    while (*text) {
        const char *start = text;
        int64_t units = 0;
        while (*text >= '0' && *text <= '9') {
            units = units * 10 + (*text++ - '0');
            if (units > NS_PER_SECOND) return false;
        }
        bool digits = text != start;
        int64_t fraction = 0, scale = 1;
        if (*text == '.') {
            text++;
            while (*text >= '0' && *text <= '9') {
                if (scale < NS_PER_SECOND) {
                    fraction = fraction * 10 + (*text - '0');
                    scale *= 10;
                }
                digits = true;
                text++;
            }
        }
        if (!digits) return false;
        int64_t multiplier;
        if (!strncmp(text, "ns", 2)) multiplier = 1;
        else if (!strncmp(text, "us", 2)) multiplier = 1000;
        else if (!strncmp(text, "ms", 2)) multiplier = 1000000;
        else if (*text == 's') multiplier = NS_PER_SECOND;
        else return false;
        text += multiplier == NS_PER_SECOND ? 1 : 2;
        total += units * multiplier + fraction * multiplier / scale;
        if (total > NS_PER_SECOND) return false;
    }
    *out = total;
    return true;
}

static bool flags(struct config *cfg, int argc, char **argv, struct inputs *in) {
    for (int i = 1; i < argc; i++) {
        const char *arg = argv[i];
        if (*arg++ != '-') return false;
        if (*arg == '-') arg++;
        const char *equal = strchr(arg, '=');
        size_t size = equal ? (size_t)(equal - arg) : strlen(arg);
        char name[32];
        if (!size || size >= sizeof(name)) return false;
        memcpy(name, arg, size);
        name[size] = '\0';
        bool *flag = !strcmp(name, "trace") ? &cfg->trace : !strcmp(name, "spin") ? &cfg->spin : NULL;
        if (flag) {
            if (!equal || !strcmp(equal + 1, "true") || !strcmp(equal + 1, "1")) *flag = true;
            else if (!strcmp(equal + 1, "false") || !strcmp(equal + 1, "0")) *flag = false;
            else return false;
            continue;
        }
        const char *value = equal ? equal + 1 : argv[++i];
        if (!value || !*value) return false;
        if (!strcmp(name, "workload")) in->workload = value;
        else if (!strcmp(name, "profile-path")) in->path = value;
        else if (!strcmp(name, "profile-request")) in->request_file = value;
        else if (!strcmp(name, "profile-response")) in->response_file = value;
        else if (!strcmp(name, "stagger")) {
            if (!duration(value, &cfg->stagger_ns)) return false;
        } else {
            int n;
            if (!number(value, &n)) return false;
            if (!strcmp(name, "port")) cfg->port = n;
            else if (!strcmp(name, "clients")) cfg->clients = n;
            else if (!strcmp(name, "requests")) cfg->requests = n;
            else if (!strcmp(name, "batch")) cfg->batch = n;
            else if (!strcmp(name, "rate")) cfg->rate = n;
            else return false;
        }
    }
    return cfg->port > 0 && cfg->port <= 65535 && cfg->clients > 0 && cfg->clients <= 1024 &&
           cfg->requests > 0 && cfg->batch > 0 && cfg->batch <= 100 && cfg->rate <= 1000000 &&
           !(cfg->rate && (cfg->trace || cfg->stagger_ns));
}

static char *fixture(const char *path, size_t *length) {
    int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return NULL;
    struct stat st;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size <= 0 || st.st_size > MAX_PROFILE_BYTES) {
        close(fd);
        return NULL;
    }
    FILE *file = fdopen(fd, "rb");
    if (!file) {
        close(fd);
        return NULL;
    }
    size_t size = (size_t)st.st_size;
    char *data = malloc(size);
    bool ok = data && fread(data, 1, size, file) == size && fgetc(file) == EOF && !ferror(file);
    if (fclose(file) || !ok) {
        free(data);
        return NULL;
    }
    *length = size;
    return data;
}

// Build both keep-alive and close requests once, outside the measurement.
static bool prepare(struct config *cfg, int route, const char *path, const char *media,
                    const char *expected, size_t expected_size, const char *body, size_t size) {
    char post[128] = "";
    if (body) {
        int n = snprintf(post, sizeof(post), "Content-Type: application/json\r\nContent-Length: %zu\r\n", size);
        if (n < 0 || (size_t)n >= sizeof(post)) return false;
    }
    for (int close = 0; close < 2; close++) {
        char head[256];
        int n = snprintf(head, sizeof(head), "%s %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n%s%s\r\n",
                         body ? "POST" : "GET", path, cfg->port, post, close ? "Connection: close\r\n" : "");
        if (n < 0 || (size_t)n >= sizeof(head)) return false;
        char *data = malloc(n + size);
        if (!data) return false;
        memcpy(data, head, n);
        if (body) memcpy(data + n, body, size);
        cfg->variants[route][close] = (struct request){
            .data = data, .length = n + size, .content_type = media,
            .expected = expected, .expected_length = expected_size, .close_after = close,
        };
    }
    return true;
}

static bool workloads(struct config *cfg, const struct inputs *in) {
    static const char text[] = "text/plain; charset=utf-8";
    static const char json[] = "application/json";
    static const char plain_body[] = "Hello, World!";
    static const char json_body[] = "{\"message\":\"Hello, World!\"}";
    cfg->mixed = !strcmp(in->workload, "mixed");
    cfg->profile = !strcmp(in->workload, "json-profile");
    if (cfg->profile) {
        if (cfg->trace || cfg->stagger_ns || cfg->rate || cfg->requests > 16384 ||
            !in->path || !in->request_file || !in->response_file) return false;
        bool nodes = !strcmp(in->path, "/nodes");
        if (!nodes && strcmp(in->path, "/record") && strcmp(in->path, "/string")) return false;
        size_t size, expected_size;
        cfg->profile_response = fixture(in->response_file, &expected_size);
        if (!cfg->profile_response) return false;
        char *body = fixture(in->request_file, &size);
        if (!body) return false;
        bool ok = prepare(cfg, 0, in->path, nodes ? text : json, cfg->profile_response,
                          expected_size, body, size);
        free(body);
        return ok;
    }
    if (cfg->requests > 4096 || in->path || in->request_file || in->response_file) return false;
    if (cfg->mixed || !strcmp(in->workload, "plaintext")) {
        if (!prepare(cfg, 0, "/plaintext", text, plain_body, sizeof(plain_body) - 1, NULL, 0)) return false;
        if (!cfg->mixed) return true;
    }
    return (cfg->mixed || !strcmp(in->workload, "json")) &&
           prepare(cfg, cfg->mixed, "/json", json, json_body, sizeof(json_body) - 1, NULL, 0);
}

void free_options(struct config *cfg) {
    for (int i = 0; i < 2; i++) {
        for (int j = 0; j < 2; j++) free((void *)cfg->variants[i][j].data);
    }
    free(cfg->profile_response);
    *cfg = (struct config){0};
}

bool parse_options(struct config *cfg, int argc, char **argv) {
    *cfg = (struct config){.clients = 1, .requests = 1, .batch = 1};
    struct inputs in = {.workload = "plaintext"};
    if (flags(cfg, argc, argv, &in) && workloads(cfg, &in)) return true;
    free_options(cfg);
    return false;
}
