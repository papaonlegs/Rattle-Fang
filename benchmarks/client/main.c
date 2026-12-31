// Linux HTTP/1 loopback load generator. A socket and its samples belong to
// exactly one event loop. There is at most one outstanding request per socket.
#include "http.h"

#include <errno.h>
#include <inttypes.h>
#include <limits.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/timerfd.h>
#include <time.h>
#include <unistd.h>

#define SECOND INT64_C(1000000000)
#define TIMEOUT (8 * SECOND)
#define HEARTBEAT 100000
#define MAX_DRIFT 50000
#define EVENTS 64

struct phases {
    int64_t blocked, late, dial, wire, receive;
};

struct trace {
    int64_t start, dial_start, dial_end, exchange, first_byte, validated, closing, closed;
};

enum state { IDLE, CONNECTING, WRITING, READING, FINISHED };

struct client {
    int ordinal, fd, successes, connections, remaining;
    enum state state;
    const char *error;
    int64_t ready, released, started, completed;
    int64_t due, free_at, start, sent, deadline;
    const struct request *request;
    size_t written;
    struct response response;
    int64_t *latencies;
    struct phases *phases;
    struct trace *traces;
};

struct run {
    const struct config *cfg;
    struct sockaddr_in address;
    struct client *clients;
    int count;
    pthread_barrier_t barrier;
    int64_t begin, offset;
};

struct loop {
    struct run *run;
    pthread_t thread;
    int index, cpu, poll, timer, pending, queued;
    struct client **queue;
    bool preparing;
    int64_t earliest_timeout;
    uint64_t ticks;
};

static void fatal(const char *what) {
    perror(what);
    exit(EXIT_FAILURE);
}

static void *allocate(size_t count, size_t size) {
    void *p = calloc(count, size);
    if (!p) fatal("client allocation");
    return p;
}

static int64_t nanos(struct timespec t) {
    return t.tv_sec * SECOND + t.tv_nsec;
}

static int64_t clock_ns(clockid_t clock) {
    struct timespec t;
    if (clock_gettime(clock, &t)) fatal("clock_gettime");
    return nanos(t);
}

static int64_t now(void) {
    return clock_ns(CLOCK_MONOTONIC);
}

// SCM_TIMESTAMPNS uses CLOCK_REALTIME. Choose the tightest bracket to
// translate into the scheduling clock and check it again after the run.
static int64_t wall_offset(void) {
    int64_t best = INT64_MAX, offset = 0;
    for (int i = 0; i < 256; ++i) {
        int64_t before = now();
        int64_t wall = clock_ns(CLOCK_REALTIME);
        int64_t after = now();
        if (after - before < best) {
            best = after - before;
            offset = wall - before - best / 2;
        }
    }
    if (best > 5000) {
        fputs("cannot align timestamp clocks within 5 us\n", stderr);
        exit(EXIT_FAILURE);
    }
    return offset;
}

static int first_batch(const struct config *cfg, int worker) {
    int span = cfg->clients < cfg->batch ? cfg->clients : cfg->batch;
    return cfg->batch - (cfg->rate ? worker * cfg->batch / span % cfg->batch : 0);
}

// Only idle clients enter this heap. A slow response never moves any
// subsequent due time, even on the same connection.
static void enqueue(struct loop *loop, struct client *c) {
    const struct config *cfg = loop->run->cfg;
    int64_t number = (int64_t)c->successes * cfg->clients + c->ordinal;
    int64_t offset = cfg->rate ? number * SECOND / cfg->rate
        : (cfg->clients > 1 ? cfg->stagger_ns * c->ordinal / (cfg->clients - 1) : 0);
    c->due = loop->run->begin + offset;
    int pos = loop->queued++;
    while (pos && loop->queue[(pos - 1) / 2]->due > c->due) {
        loop->queue[pos] = loop->queue[(pos - 1) / 2];
        pos = (pos - 1) / 2;
    }
    loop->queue[pos] = c;
}

static struct client *dequeue(struct loop *loop) {
    struct client **q = loop->queue;
    struct client *first = q[0], *last = q[--loop->queued];
    int pos = 0;
    while (2 * pos + 1 < loop->queued) {
        int child = 2 * pos + 1;
        if (child + 1 < loop->queued && q[child + 1]->due < q[child]->due) ++child;
        if (last->due <= q[child]->due) break;
        q[pos] = q[child];
        pos = child;
    }
    q[pos] = last;
    return first;
}

static void finish(struct loop *loop, struct client *c, const char *error) {
    c->state = FINISHED;
    c->error = error;
    if (c->fd >= 0 && error) {
        close(c->fd);
        c->fd = -1;
    }
    c->completed = now();
    --loop->pending;
}

static void set_deadline(struct loop *loop, struct client *c, int64_t time) {
    c->deadline = time + TIMEOUT;
    if (c->deadline < loop->earliest_timeout) loop->earliest_timeout = c->deadline;
}

static void watch(struct loop *loop, struct client *c, int action, uint32_t events) {
    struct epoll_event event = {.events = events, .data.ptr = c};
    if (epoll_ctl(loop->poll, action, c->fd, &event)) fatal("epoll_ctl");
}

static void send_request(struct loop *loop, struct client *c) {
    const struct request *r = c->request;
    if (!c->sent) {
        c->sent = now();
        if (c->traces) c->traces[c->successes].exchange = c->sent;
    }
    ssize_t n = send(c->fd, r->data + c->written, r->length - c->written, MSG_NOSIGNAL);
    if (n > 0) c->written += (size_t)n;
    else if (!n || (errno != EAGAIN && errno != EINTR)) {
        finish(loop, c, "request write failed");
        return;
    }
    if (c->written == r->length) {
        if (c->state != IDLE) watch(loop, c, EPOLL_CTL_MOD, EPOLLIN);
        c->state = READING;
    } else {
        if (c->state == IDLE) watch(loop, c, EPOLL_CTL_MOD, EPOLLOUT);
        c->state = WRITING;
    }
}

static void connected(struct loop *loop, struct client *c) {
    int error;
    socklen_t len = sizeof(error);
    if (getsockopt(c->fd, SOL_SOCKET, SO_ERROR, &error, &len) || error) {
        finish(loop, c, "connect failed");
        return;
    }
    ++c->connections;
    if (loop->preparing) {
        c->state = IDLE;
        watch(loop, c, EPOLL_CTL_MOD, EPOLLIN);
        --loop->pending;
        return;
    }
    int64_t end = now();
    if (c->phases) c->phases[c->successes].dial = end - c->start;
    if (c->traces) c->traces[c->successes].dial_end = end;
    set_deadline(loop, c, end);
    send_request(loop, c);
}

static void dial(struct loop *loop, struct client *c) {
    c->fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (c->fd < 0) {
        finish(loop, c, "socket unavailable");
        return;
    }
    int enabled = 1;
    if (setsockopt(c->fd, IPPROTO_TCP, TCP_NODELAY, &enabled, sizeof(enabled)))
        fatal("TCP_NODELAY");
    if (c->phases && setsockopt(c->fd, SOL_SOCKET, SO_TIMESTAMPNS, &enabled, sizeof(enabled)))
        fatal("SO_TIMESTAMPNS");
    if (connect(c->fd, (struct sockaddr *)&loop->run->address, sizeof(loop->run->address))
        && errno != EINPROGRESS) {
        finish(loop, c, "connect failed");
        return;
    }
    c->state = CONNECTING;
    watch(loop, c, EPOLL_CTL_ADD, EPOLLOUT);
}

static void start_request(struct loop *loop, struct client *c, int64_t time) {
    const struct config *cfg = loop->run->cfg;
    int i = c->successes;
    if (!i) c->started = time;
    c->start = time;
    c->written = 0;
    c->sent = 0;
    response_reset(&c->response);
    bool close_after = c->remaining == 1 || (!cfg->rate && i + 1 == cfg->requests);
    c->request = request_for(cfg, c->ordinal, i, close_after);
    if (c->traces) {
        c->traces[i].start = time;
        if (c->fd < 0) c->traces[i].dial_start = time;
    }
    if (c->phases) {
        int64_t blocked = c->free_at > c->due ? c->free_at - c->due : 0;
        c->phases[i].blocked = blocked;
        c->phases[i].late = time - c->due - blocked;
    }
    set_deadline(loop, c, time);
    if (c->fd < 0) dial(loop, c);
    else send_request(loop, c);
}

static int64_t arrival_time(struct msghdr *msg) {
    if (msg->msg_flags & MSG_CTRUNC) return 0;
    for (struct cmsghdr *h = CMSG_FIRSTHDR(msg); h; h = CMSG_NXTHDR(msg, h)) {
        if (h->cmsg_level != SOL_SOCKET || h->cmsg_type != SCM_TIMESTAMPNS ||
            h->cmsg_len != CMSG_LEN(sizeof(struct timespec))) continue;
        struct timespec arrival;
        memcpy(&arrival, CMSG_DATA(h), sizeof(arrival));
        return nanos(arrival);
    }
    return 0;
}

static void validated(struct loop *loop, struct client *c, int64_t arrival) {
    const struct config *cfg = loop->run->cfg;
    int i = c->successes;
    int64_t end = now();
    if (c->phases) {
        arrival -= loop->run->offset;
        if (arrival < c->sent || arrival > end) {
            finish(loop, c, "missing or out-of-order receive timestamp");
            return;
        }
        c->phases[i].wire = arrival - c->sent;
        c->phases[i].receive = end - arrival;
    }
    c->latencies[i] = end - (cfg->rate ? c->due : c->start);
    if (c->traces) c->traces[i].validated = end;
    c->free_at = end;
    ++c->successes;
    --c->remaining;
    if (c->request->close_after) {
        if (c->traces) c->traces[i].closing = now();
        close(c->fd);
        c->fd = -1;
        if (c->traces) c->traces[i].closed = now();
        c->remaining = cfg->batch;
    }
    c->state = IDLE;
    if (c->successes == cfg->requests) {
        // Keep a partial last batch open until all loops finish measuring.
        finish(loop, c, NULL);
    } else if (cfg->rate) {
        enqueue(loop, c);
    } else {
        start_request(loop, c, now());
    }
}

static void receive_response(struct loop *loop, struct client *c) {
    char data[16384];
    union { struct cmsghdr align; char bytes[CMSG_SPACE(sizeof(struct timespec))]; } control;
    struct iovec vec = {.iov_base = data, .iov_len = sizeof(data)};
    struct msghdr msg = {.msg_iov = &vec, .msg_iovlen = 1,
                         .msg_control = control.bytes, .msg_controllen = sizeof(control.bytes)};
    ssize_t n = c->phases ? recvmsg(c->fd, &msg, 0) : recv(c->fd, data, sizeof(data), 0);
    if (n < 0 && (errno == EAGAIN || errno == EINTR)) return;
    if (n <= 0) {
        finish(loop, c, "truncated response or read failure");
        return;
    }
    if (c->traces && !c->traces[c->successes].first_byte)
        c->traces[c->successes].first_byte = now();
    int status = response_feed(&c->response, c->request, data, (size_t)n);
    if (status < 0) finish(loop, c, "unexpected HTTP response or connection policy");
    if (status > 0) validated(loop, c, c->phases ? arrival_time(&msg) : 0);
}

static void expire(struct loop *loop, int64_t time) {
    loop->earliest_timeout = INT64_MAX;
    for (int i = loop->index; i < loop->run->cfg->clients; i += loop->run->count) {
        struct client *c = &loop->run->clients[i];
        if (c->state == FINISHED || c->state == IDLE) continue;
        if (time >= c->deadline) finish(loop, c, "client timeout");
        else if (c->deadline < loop->earliest_timeout) loop->earliest_timeout = c->deadline;
    }
}

static void heartbeat(struct loop *loop) {
    uint64_t ticks;
    ssize_t n;
    do {
        n = read(loop->timer, &ticks, sizeof(ticks));
    } while (n < 0 && errno == EINTR);
    if (n < 0 && errno == EAGAIN) return;
    if (n != sizeof(ticks) || !ticks) fatal("timerfd read");
    loop->ticks += ticks;
}

static void service(struct loop *loop, struct client *c) {
    if (!c) {
        heartbeat(loop);
        return;
    }
    if (c->state == FINISHED || c->state == IDLE) {
        // No pipelining. An idle socket must not produce data or EOF.
        if (epoll_ctl(loop->poll, EPOLL_CTL_DEL, c->fd, NULL)) fatal("epoll delete");
        if (c->state == IDLE) {
            if (loop->preparing) ++loop->pending;
            finish(loop, c, "unexpected data or close while idle");
        }
        return;
    }
    if (now() >= c->deadline) finish(loop, c, "client timeout");
    else if (c->state == CONNECTING) connected(loop, c);
    else if (c->state == WRITING) send_request(loop, c);
    else receive_response(loop, c);
}

static void drive(struct loop *loop) {
    struct epoll_event events[EVENTS];
    while (loop->pending) {
        int64_t time = now();
        if (time >= loop->earliest_timeout) expire(loop, time);
        // Keep processing receives even when many sends are overdue.
        for (int i = 0; i < EVENTS && loop->queued && loop->queue[0]->due <= time; ++i) {
            struct client *c = dequeue(loop);
            if (c->state == IDLE) start_request(loop, c, time);
            time = now();
        }
        if (!loop->pending) break;
        int64_t wake = loop->earliest_timeout;
        if (loop->queued && loop->queue[0]->due < wake) wake = loop->queue[0]->due;
        // A spinning loop never sleeps. The server does not pay for its wake-up.
        int64_t wait = !loop->run->cfg->spin && wake > time ? wake - time : 0;
        struct timespec delay = {wait / SECOND, wait % SECOND};
        int n = epoll_pwait2(loop->poll, events, EVENTS, &delay, NULL);
        if (n < 0 && errno != EINTR) fatal("epoll_pwait2");
        for (int i = 0; i < n; ++i) service(loop, events[i].data.ptr);
    }
}

static void sync_loops(struct run *run) {
    int result = pthread_barrier_wait(&run->barrier);
    if (result && result != PTHREAD_BARRIER_SERIAL_THREAD) {
        errno = result;
        fatal("barrier");
    }
}

static void *worker(void *arg) {
    struct loop *loop = arg;
    struct run *run = loop->run;
    const struct config *cfg = run->cfg;
    cpu_set_t cpu;
    CPU_ZERO(&cpu);
    CPU_SET(loop->cpu, &cpu);
    if (sched_setaffinity(0, sizeof(cpu), &cpu)) fatal("client affinity");
    if (cfg->rate && prctl(PR_SET_TIMERSLACK, 1UL)) fatal("timer slack");
    loop->poll = epoll_create1(EPOLL_CLOEXEC);
    if (loop->poll < 0) fatal("epoll_create1");
    loop->queue = allocate((cfg->clients + run->count - 1) / run->count, sizeof(*loop->queue));
    loop->earliest_timeout = INT64_MAX;
    loop->preparing = true;
    for (int i = loop->index; i < cfg->clients; i += run->count) {
        struct client *c = &run->clients[i];
        c->ordinal = i;
        c->fd = -1;
        c->remaining = first_batch(cfg, i);
        c->latencies = allocate(cfg->requests, sizeof(*c->latencies));
        if (cfg->trace) c->traces = allocate(cfg->requests, sizeof(*c->traces));
        if (cfg->rate) c->phases = allocate(cfg->requests, sizeof(*c->phases));
        if (cfg->rate && cfg->batch > 1) {
            ++loop->pending;
            set_deadline(loop, c, now());
            dial(loop, c);
        }
        c->ready = now();
    }
    drive(loop);
    loop->preparing = false;
    loop->earliest_timeout = INT64_MAX;
    if (cfg->rate) {
        loop->timer = timerfd_create(CLOCK_MONOTONIC, TFD_CLOEXEC | TFD_NONBLOCK);
        if (loop->timer < 0) fatal("timerfd_create");
        struct epoll_event event = {.events = EPOLLIN};
        if (epoll_ctl(loop->poll, EPOLL_CTL_ADD, loop->timer, &event)) fatal("timerfd register");
    }
    sync_loops(run);
    sync_loops(run);
    if (cfg->rate) {
        int64_t first = run->begin + HEARTBEAT;
        struct itimerspec timer = {.it_interval = {0, HEARTBEAT},
                                   .it_value = {first / SECOND, first % SECOND}};
        if (timerfd_settime(loop->timer, TFD_TIMER_ABSTIME, &timer, NULL)) fatal("timerfd_settime");
    }
    for (int i = loop->index; i < cfg->clients; i += run->count) {
        struct client *c = &run->clients[i];
        if (c->state == FINISHED) continue;
        c->released = now();
        ++loop->pending;
        enqueue(loop, c);
    }
    drive(loop);
    sync_loops(run);
    return NULL;
}

static void print_trace(const struct run *run) {
    printf(",\"workers\":[");
    const int64_t begin = run->begin;
    for (int i = 0; i < run->cfg->clients; ++i) {
        const struct client *c = &run->clients[i];
        printf("%s{\"ready_ns\":%" PRId64 ",\"released_ns\":%" PRId64
               ",\"started_ns\":%" PRId64 ",\"completed_ns\":%" PRId64 ",\"requests\":[",
               i ? "," : "", c->ready - begin, c->released - begin,
               c->started - begin, c->completed - begin);
        for (int j = 0; j < c->successes; ++j) {
            const struct trace *t = &c->traces[j];
            printf("%s{\"start_ns\":%" PRId64 ",\"exchange_start_ns\":%" PRId64
                   ",\"first_response_byte_ns\":%" PRId64 ",\"validated_ns\":%" PRId64,
                   j ? "," : "", t->start - begin, t->exchange - begin,
                   t->first_byte - begin, t->validated - begin);
            if (t->dial_start)
                printf(",\"dial_start_ns\":%" PRId64 ",\"dial_end_ns\":%" PRId64,
                       t->dial_start - begin, t->dial_end - begin);
            if (t->closed)
                printf(",\"close_start_ns\":%" PRId64 ",\"close_end_ns\":%" PRId64,
                       t->closing - begin, t->closed - begin);
            putchar('}');
        }
        printf("]}");
    }
    putchar(']');
}

enum metric { LATENCY, FAST, WAIT, BLOCKED, LATE, DIAL, WIRE, RECEIVE };

static void array(const struct run *run, enum metric field) {
    static const char *const names[] = {"latency", "fast_latency", "wait_latency",
                                        "blocked", "late", "dial", "wire", "receive"};
    printf(",\"%s_ns\":[", names[field]);
    bool first = true;
    for (int i = 0; i < run->cfg->clients; ++i) {
        const struct client *c = &run->clients[i];
        for (int j = 0; j < c->successes; ++j) {
            if ((field == FAST && (i + j) % 2) || (field == WAIT && !((i + j) % 2))) continue;
            int64_t value;
            switch (field) {
                case BLOCKED: value = c->phases[j].blocked; break;
                case LATE: value = c->phases[j].late; break;
                case DIAL: value = c->phases[j].dial; break;
                case WIRE: value = c->phases[j].wire; break;
                case RECEIVE: value = c->phases[j].receive; break;
                default: value = c->latencies[j];
            }
            printf("%s%" PRId64, first ? "" : ",", value);
            first = false;
        }
    }
    putchar(']');
}

static int report(const struct run *run, int64_t elapsed, int64_t cpu, int64_t drift, uint64_t ticks) {
    int connections = 0;
    bool failed = false;
    printf("{\"errors\":[");
    for (int i = 0; i < run->cfg->clients; ++i) {
        const struct client *c = &run->clients[i];
        connections += c->connections;
        if (c->error) {
            printf("%s\"worker %d: %s\"", failed ? "," : "", i, c->error);
            failed = true;
        }
    }
    printf("],\"elapsed_ns\":%" PRId64 ",\"connections\":%d", elapsed, connections);
    array(run, LATENCY);
    if (run->cfg->mixed) {
        array(run, FAST);
        array(run, WAIT);
    }
    if (run->cfg->trace) print_trace(run);
    if (run->cfg->rate || run->cfg->profile) printf(",\"cpu_ns\":%" PRId64, cpu);
    if (run->cfg->rate) {
        for (int i = BLOCKED; i <= RECEIVE; ++i) array(run, i);
        printf(",\"event_loops\":%d,\"clock_drift_ns\":%" PRId64
               ",\"heartbeat_ns\":%d,\"heartbeat_expirations\":%" PRIu64,
               run->count, drift, HEARTBEAT, ticks);
        if (drift > MAX_DRIFT) {
            fputs("receive timestamp clock drift exceeds 50 us\n", stderr);
            failed = true;
        }
        if (2 * ticks * HEARTBEAT < (uint64_t)elapsed) {
            printf(",\"heartbeat_error\":\"timer did not cover schedule\"");
            failed = true;
        }
    }
    puts("}");
    return failed || fflush(stdout) || ferror(stdout);
}

static void require_threads(int result) {
    if (result) {
        errno = result;
        fatal("client thread");
    }
}

static void ensure_descriptors(int clients, int loops) {
    struct rlimit lim;
    if (getrlimit(RLIMIT_NOFILE, &lim)) fatal("getrlimit");
    rlim_t needed = clients + 2 * loops + 8;
    if (lim.rlim_cur >= needed) return;
    lim.rlim_cur = needed;
    if (setrlimit(RLIMIT_NOFILE, &lim)) fatal("client file descriptor limit");
}

static int measure(const struct config *cfg) {
    cpu_set_t allowed;
    if (sched_getaffinity(0, sizeof(allowed), &allowed)) fatal("sched_getaffinity");
    int count = CPU_COUNT(&allowed);
    if (count > cfg->clients) count = cfg->clients;
    ensure_descriptors(cfg->clients, count);
    struct run run = {
        .cfg = cfg, .count = count,
        .clients = allocate(cfg->clients, sizeof(*run.clients)),
        .address = {.sin_family = AF_INET, .sin_port = htons(cfg->port),
                    .sin_addr.s_addr = htonl(INADDR_LOOPBACK)},
    };
    struct loop *loops = allocate(count, sizeof(*loops));
    require_threads(pthread_barrier_init(&run.barrier, NULL, count + 1));
    for (int i = 0, cpu = 0; i < count; ++i) {
        while (!CPU_ISSET(cpu, &allowed)) ++cpu;
        loops[i] = (struct loop){.run = &run, .index = i, .cpu = cpu++};
        require_threads(pthread_create(&loops[i].thread, NULL, worker, &loops[i]));
    }
    sync_loops(&run);
    if (cfg->rate) run.offset = wall_offset();
    int64_t cpu = clock_ns(CLOCK_PROCESS_CPUTIME_ID);
    run.begin = now();
    sync_loops(&run);
    sync_loops(&run);
    int64_t elapsed = now() - run.begin;
    cpu = clock_ns(CLOCK_PROCESS_CPUTIME_ID) - cpu;
    int64_t drift = cfg->rate ? llabs(wall_offset() - run.offset) : 0;
    uint64_t ticks = UINT64_MAX;
    for (int i = 0; i < count; ++i) {
        require_threads(pthread_join(loops[i].thread, NULL));
        if (cfg->rate) {
            heartbeat(&loops[i]);
            if (loops[i].ticks < ticks) ticks = loops[i].ticks;
            close(loops[i].timer);
        }
        close(loops[i].poll);
        free(loops[i].queue);
    }
    require_threads(pthread_barrier_destroy(&run.barrier));
    free(loops);
    for (int i = 0; i < cfg->clients; ++i) {
        if (run.clients[i].fd >= 0) close(run.clients[i].fd);
    }
    int result = report(&run, elapsed, cpu, drift, ticks);
    for (int i = 0; i < cfg->clients; ++i) {
        free(run.clients[i].traces);
        free(run.clients[i].phases);
        free(run.clients[i].latencies);
    }
    free(run.clients);
    return result;
}

int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--version")) {
        puts("fang-http-client 1 linux epoll " __VERSION__);
        return 0;
    }
    struct config cfg = {0};
    if (!parse_options(&cfg, argc, argv)) {
        fputs("invalid loopback benchmark workload\n", stderr);
        return EXIT_FAILURE;
    }
    int result = measure(&cfg);
    free_options(&cfg);
    return result;
}
