#include "http.h"

#include <string.h>
#include <strings.h>

static bool field_name(const char *p, const char *end) {
    if (p == end) return false;
    for (; p < end; p++) {
        unsigned char ch = *p;
        if ((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') ||
            (ch >= '0' && ch <= '9')) continue;
        if (!ch || !strchr("!#$%&'*+-.^_`|~", ch)) return false;
    }
    return true;
}

static bool field_text(const char *p, const char *end) {
    for (; p < end; p++) {
        unsigned char ch = *p;
        if ((ch < 32 && ch != '\t') || ch == 127) return false;
    }
    return true;
}

static bool same(const char *p, const char *end, const char *token) {
    size_t count = (size_t)(end - p);
    return count == strlen(token) && strncasecmp(p, token, count) == 0;
}

static bool valid_length(const char *p, const char *end, size_t expected) {
    if (p == end) return false;
    size_t n = 0;
    for (; p < end; p++) {
        if (*p < '0' || *p > '9') return false;
        // The expected payload is at most 8 MiB, so each step fits in size_t.
        n = n * 10 + (*p - '0');
        if (n > expected) return false;
    }
    return n == expected;
}

// Accept the fixed-length HTTP/1.1 subset served by every benchmark arm.
// Header order and spelling may vary. Ambiguous framing must fail the sample.
static bool valid_head(const struct request *req, const char *p, const char *end) {
    static const char ok[] = "HTTP/1.1 200 ";
    const char *line = memchr(p, '\r', end - p);
    if (!line || line + 1 >= end || line[1] != '\n' || (size_t)(line - p) < sizeof(ok) - 1 ||
        memcmp(p, ok, sizeof(ok) - 1) || !field_text(p + sizeof(ok) - 1, line)) return false;
    bool length = false, media = false, connection = false, close_after = false;
    p = line + 2;
    while (p < end - 2) {
        line = memchr(p, '\r', end - p);
        if (!line || line + 1 >= end || line[1] != '\n') return false;
        const char *colon = memchr(p, ':', line - p);
        if (!colon || !field_name(p, colon)) return false;
        const char *value = colon + 1;
        const char *stop = line;
        if (!field_text(value, stop)) return false;
        while (value < stop && (*value == ' ' || *value == '\t')) value++;
        while (stop > value && (stop[-1] == ' ' || stop[-1] == '\t')) stop--;
        if (same(p, colon, "Content-Length")) {
            if (length || !valid_length(value, stop, req->expected_length)) return false;
            length = true;
        } else if (same(p, colon, "Content-Type")) {
            size_t n = (size_t)(stop - value);
            if (media || n != strlen(req->content_type) || memcmp(value, req->content_type, n)) return false;
            media = true;
        } else if (same(p, colon, "Connection")) {
            if (connection) return false;
            connection = true;
            close_after = same(value, stop, "close");
            if (!close_after && !same(value, stop, "keep-alive")) return false;
        } else if (same(p, colon, "Transfer-Encoding")) {
            return false;
        }
        p = line + 2;
    }
    return p == end - 2 && length && media && close_after == req->close_after;
}

int response_feed(struct response *r, const struct request *req, const void *data, size_t length) {
    const char *p = data;
    if (!r->header_done) {
        size_t used = r->header_length;
        size_t room = sizeof(r->header) - used;
        size_t count = length < room ? length : room;
        const char *head = p;
        if (used) {
            memcpy(r->header + used, p, count);
            head = r->header;
        }
        // A delimiter can span reads. Rescan at most three bytes of an old fragment.
        size_t skip = used > 3 ? used - 3 : 0;
        const char *delimiter = memmem(head + skip, used + count - skip, "\r\n\r\n", 4);
        if (!delimiter) {
            if (count == room) return -1;
            if (!used) memcpy(r->header, p, count);
            r->header_length += count;
            return 0;
        }
        const char *end = delimiter + 4;
        if (!valid_head(req, head, end)) return -1;
        size_t consumed = (size_t)(end - head) - used;
        p += consumed;
        length -= consumed;
        r->header_done = true;
    }
    if (length > req->expected_length - r->body_length ||
        memcmp(req->expected + r->body_length, p, length)) return -1;
    r->body_length += length;
    return r->body_length == req->expected_length;
}
