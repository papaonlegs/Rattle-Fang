#!/usr/bin/env python3
"""Materialize an independent instrumented copy of the exact tracked Fang source.

Never edit the checked-out source. All anchors must match exactly once.
"""
import argparse
import re
from pathlib import Path
import subprocess
import tarfile

# The loop of `read_head` over one filled buffer: a run of line bytes through the checked scanner, then the byte
# that ends a line or decides the head. HEAD_BUFFER spans the whole loop from outside, so it times runs and
# delimiters together, and no clock runs inside the scanner.
HEAD_LOOP = (
    "        while input.next < input.end {\n"
    "            input.next += head.run(&input.bytes[input.next..input.end]);\n"
    "            if input.next == input.end { break; }\n"
    "            let byte = input.bytes[input.next];\n"
    "            input.next += 1;\n"
    "            match head.push(byte) {"
)

# Both decoder layouts meet at this production caller. The error mapping is
# deliberately outside the measured HPACK invocation.
HPACK_PUSH_ERROR = (".map_err(|error| Fatal(if matches!(error, hpack::Error::Limit) "
                    "{ ENHANCE } else { COMPRESSION }))?;")
HPACK_PUSH_CALL = "        let result = self.hpack.push(fragment, end)" + HPACK_PUSH_ERROR

# These spans intentionally overlap; each measures elapsed, not exclusive CPU.
INJECTIONS = {
    "src/lib.rt": [
        ("fn fill<T: BufferedHttpTransport>(&mut self, stream: &mut T, timeout: Duration) -> Option<()> {",
         "SOCKET_FILL", "0"),
        (HEAD_LOOP, "HEAD_BUFFER", "0"),
        ("config: &ServerConfig,\n    held: &mut Reservation, may_read: F, head: &Head, decision: Progress) -> Option<Progress> {",
         "BODY_READ", "0"),
        ("        let count = stream.read_with_timeout(&mut request.body[offset..], read_left(start, config)?).ok()?;", "SOCKET_BODY_READ", "0"),
        ("fn write_response<F: FnMut() -> Option<Duration>>(stream: &mut TcpStream, wire: &[u8], reuse: bool,\n    mut budget: F) -> Option<bool> {",
         "SOCKET_WRITE", "wire.len()"),
        # An ordinary buffered response has its own sender. Neither calls the other.
        ("fn send_response(stream: &mut TcpStream, wire: &[u8], reuse: bool, config: &ServerConfig) -> Option<bool> {",
         "SOCKET_WRITE", "wire.len()"),
    ],
    "src/routing.rt": [
        ("fn winner(&self, request: &Request) -> Option<&Entry> {", "ROUTE_LOOKUP", "0"),
        ("pub(super) fn dispatch(&self, request: &mut Request, body: &mut BodyReader, response_limit: usize) -> Result<Outcome, ApplicationError> {",
         "DISPATCH", "0"),
        ("posts: &mut Vec<ContextPostMiddleware>) -> Result<Option<Response>, ErrorClass> {",
         "PRE_MIDDLEWARE", "0"),
        # The start of a binary route has such a loop too, for an early response.
        ("        };\n        while let Some(post) = posts.pop() {", "POST_MIDDLEWARE", "0"),
        ("Handler::Context(f, pre) => {\n            for &callback in pre {",
         "CONTEXT_PRE", "0"),
    ],
    "src/protocol.rt": [
        ("fn serialize(version: Version, reason: &[u8], headers: &[(Vec<u8>, Vec<u8>)], body: &[u8], is_head: bool, reuse: bool) -> Option<Vec<u8>> {",
         "SERIALIZE", "body.len()"),
    ],
    "src/readiness.rt": [
        ("fn next(&self, timeout_ms: u32) -> io::Result<Option<(u32, u64)>> {", "READINESS", "0"),
        ("pub(super) fn receive(stream: &TcpStream, buffer: &mut [u8]) -> io::Result<usize> {",
         "SOCKET_RECEIVE", "0"),
        ("        let answer = linux::epoll_ctl_add(self.events.as_raw_fd() as u32, CONTROL_ADD, fd as u32, Some(&event));",
         "EPOLL_CTL_ADD", "0"),
        ("        let answer = linux::epoll_ctl_mod(self.events.as_raw_fd() as u32, CONTROL_MODIFY, fd as u32, Some(&event));",
         "EPOLL_CTL_MOD", "0"),
        ("        checked(linux::epoll_ctl_del(self.events.as_raw_fd() as u32, CONTROL_DELETE, fd as u32)).map(|_| ())",
         "EPOLL_CTL_DEL", "0"),
        ("fn peek(stream: &TcpStream) -> io::Result<usize> {", "SOCKET_PEEK", "1"),
        ("pub(super) fn send(stream: &TcpStream, bytes: &[u8]) -> io::Result<usize> {", "SOCKET_SEND", "bytes.len()"),
    ],
    "src/server.rt": [
        ("        let accepted = accept();", "ACCEPT_CALL", "0"),
    ],
    "src/pool.rt": [
        ("fn next_report(&self) -> io::Result<Option<u64>> {", "WORKER_WAIT", "0"),
        ("fn join_watch(&self, may_rest: bool) -> bool {", "WATCH_JOIN", "0"),
        ("fn leave_watch(&self) {", "WATCH_LEAVE", "0"),
        ("pub(super) fn admit(&self, stream: TcpStream, peer: Option<SocketAddr>, now: Instant) {",
         "ADMISSION", "0"),
        ("fn claim(&self, token: u64) -> Option<Lease> {", "SLOT_CLAIM", "0"),
        ("fn park(&self, lease: Lease) {", "PARK", "0"),
        ("fn release(&self, lease: Lease) {", "RELEASE", "0"),
        ("fn finish(&self, mut lease: Lease) {", "FINISH", "0"),
        ("fn suspend(&self, mut lease: Lease, input: &mut Input, reply: Box<crate::suspend::Reply>) {", "SUSPEND", "0"),
        ("        let source = active.fd();\n        let buffered = input.bytes[input.next..input.end].to_vec();", "DEFERRED_BUFFER_COPY", "0"),
        ("        input.end = buffered.len();\n        input.bytes[..input.end].copy_from_slice(&buffered);", "DEFERRED_BUFFER_RESTORE", "0"),
        ("fn resume_deferred(&self, mut lease: Lease, input: &mut Input) {", "RESUME", "0"),
        ("            let served = lease.connection.served;", "EXCHANGE", "0"),
    ],
    "src/websocket.rt": [
        ("pub(super) fn feed(&mut self, input: &[u8]) -> Result<(usize, Option<FrameEvent>), FrameError> {", "WS_DECODER_FEED", "input.len()"),
        ("fn flush(&mut self, stream: &TcpStream, config: &ServerConfig) -> Result<bool, WebSocketError> {", "WS_FLUSH", "self.pending.pending().len()"),
        ("fn frame_event(&mut self, event: FrameEvent) -> Result<(), WebSocketError> {", "WS_FRAME_DISPATCH", "0"),
        ("pub(super) fn abort(&mut self, stream: &TcpStream, error: &WebSocketError) {", "WS_ABORT", "0"),
        ("pub(super) fn enqueue(&mut self, opcode: u8, data: &[u8]) -> Result<(), WebSocketError> {", "WS_ENQUEUE", "data.len()"),
    ],
    "src/http2_server.rt": [],
    "src/http2_session.rt": [],
    "src/http2_state.rt": [
        ("pub(super) fn update_send_credit(&mut self, id: u32, increment: u32) -> Result<(), Error> {", "H2_WINDOW_UPDATE", "increment as usize"),
    ],
    "src/hpack.rt": [
        # Register at the original position; inject only in H2_SESSION.
        (HPACK_PUSH_CALL, "H2_HPACK_PUSH", "fragment.len()"),
        ("pub(crate) fn encode(fields: &[Header]) -> Result<Vec<u8>, Error> {", "H2_HPACK_ENCODE", "0"),
    ],
    "src/suspend.rt": [],
    "src/body_budget.rt": [
        ("pub(super) fn hold(&mut self, bytes: usize) -> bool {", "BODY_RESERVATION", "bytes"),
    ],
}

# A scope around the parsed-buffer loop, not around every parsed byte.
SPECIAL = {
    "DEFERRED_BUFFER_COPY": (
        "        let source = active.fd();\n"
        "        let buffered = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::DEFERRED_BUFFER_COPY, input.end - input.next);\n"
        "            input.bytes[input.next..input.end].to_vec()\n"
        "        };"
    ),
    "DEFERRED_BUFFER_RESTORE": (
        "        input.end = buffered.len();\n"
        "        {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::DEFERRED_BUFFER_RESTORE, buffered.len());\n"
        "            input.bytes[..input.end].copy_from_slice(&buffered);\n"
        "        }"
    ),
    "EPOLL_CTL_ADD": (
        "        let answer = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::EPOLL_CTL_ADD, 0);\n"
        "            linux::epoll_ctl_add(self.events.as_raw_fd() as u32, CONTROL_ADD, fd as u32, Some(&event))\n"
        "        };"
    ),
    "EPOLL_CTL_MOD": (
        "        let answer = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::EPOLL_CTL_MOD, 0);\n"
        "            linux::epoll_ctl_mod(self.events.as_raw_fd() as u32, CONTROL_MODIFY, fd as u32, Some(&event))\n"
        "        };"
    ),
    "EPOLL_CTL_DEL": (
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::EPOLL_CTL_DEL, 0);\n"
        "        checked(linux::epoll_ctl_del(self.events.as_raw_fd() as u32, CONTROL_DELETE, fd as u32)).map(|_| ())"
    ),
    "ACCEPT_CALL": (
        "        let accepted = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::ACCEPT_CALL, 0);\n"
        "            accept()\n"
        "        };"
    ),
    "EXCHANGE": (
        "            let served = lease.connection.served;\n"
        "            let _context = crate::profile_meter::enter(lease.index, lease.connection.profile_generation, served.saturating_add(1));\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::EXCHANGE, 0);"
    ),
    "RESUME": (
        "fn resume_deferred(&self, mut lease: Lease, input: &mut Input) {\n"
        "        let _context = crate::profile_meter::enter(lease.index, lease.connection.profile_generation, lease.connection.served.saturating_add(1));\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::RESUME, 0);"
    ),
    "HEAD_BUFFER": (
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::HEAD_BUFFER, input.end - input.next);\n"
        + HEAD_LOOP
    ),
    "SOCKET_BODY_READ": (
        "        let count = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::SOCKET_BODY_READ, request.body.len() - offset);\n"
        "            stream.read_with_timeout(&mut request.body[offset..], read_left(start, config)?).ok()?\n"
        "        };"
    ),
    "CONTEXT_PRE": (
        "Handler::Context(f, pre) => {\n            for &callback in pre {\n"
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::CONTEXT_PRE, 0);"
    ),
}

# Actual application callbacks only, excluding preceding legacy contextual middleware.
HANDLERS = {
    "Handler::Legacy(f) => f(request).map_err(|_| ErrorClass::Legacy),":
        "Handler::Legacy(f) => {\n            let _profile = crate::profile_meter::span(&crate::profile_meter::HANDLER, 0);\n            f(request).map_err(|_| ErrorClass::Legacy)\n        },",
    "            f(request, values).map_err(ErrorClass::Typed)\n        },\n        Handler::Reading(f, _) => f(request, values, body).map_err(ErrorClass::Typed),":
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::HANDLER, 0);\n            f(request, values).map_err(ErrorClass::Typed)\n        },\n        Handler::Reading(f, _) => {\n            let _profile = crate::profile_meter::span(&crate::profile_meter::HANDLER, 0);\n            f(request, values, body).map_err(ErrorClass::Typed)\n        },",
}


# End the old request's span before handing ownership to another protocol or
# dispatching a buffered later request. The outer serve context may still exist
# during an upgrade, so suppress it before the separate session context.
TAIL_HANDOFFS = {
    "                    return self.upgrade(lease, input, head, handler);":
        "                    drop(_profile);\n"
        "                    drop(_context);\n"
        "                    let _uncorrelated = crate::profile_meter::enter(0, None, 0);\n"
        "                    return self.upgrade(lease, input, head, handler);",
    "            self.exchange_from(lease, input, true);":
        "            drop(_profile);\n"
        "            drop(_context);\n"
        "            self.exchange_from(lease, input, true);",
}


# The wait scope owns the sampled identity and remains attached to the same
# parked continuation across worker ownership changes. It never retains input,
# callback state or a second descriptor. Terminal is the default disposition.
DEFERRED_LIFECYCLE = {
    "struct Suspended {\n    active: crate::suspend::Active,":
        "struct Suspended {\n    profile_wait: Option<crate::profile_meter::Scope>,\n    active: crate::suspend::Active,",
    "Suspended { active, buffered, registered: false, permit }":
        "Suspended { active, buffered, registered: false, permit, profile_wait: None }",
    "        if armed && self.readiness.arm_cancel(lease.connection.stream.as_raw_fd(), token).is_ok() {\n"
    "            slot.parked = Some(lease.connection);":
        "        if armed && self.readiness.arm_cancel(lease.connection.stream.as_raw_fd(), token).is_ok() {\n"
        "            if let Some(pending) = &mut lease.connection.deferred {\n"
        "                let mut wait = crate::profile_meter::span(&crate::profile_meter::DEFERRED_WAIT, 0);\n"
        "                wait.set_completion(crate::profile_meter::Completion::Terminal);\n"
        "                pending.profile_wait = Some(wait);\n"
        "            }\n"
        "            slot.parked = Some(lease.connection);\n"
        "            crate::profile_meter::note_deferred_publication();",
    "        if !refunded { drop(pending); return self.release(lease); }":
        "        if !refunded { drop(pending); return self.release(lease); }\n"
        "        if let Some(mut wait) = pending.profile_wait.take() {\n"
        "            wait.set_completion(crate::profile_meter::Completion::Resumed);\n"
        "            drop(wait);\n"
        "        }",
    "        if let Some(pending) = &connection.deferred { self.remove_wait(pending); }":
        "        if let Some(pending) = &mut connection.deferred { drop(pending.profile_wait.take()); }\n"
        "        if let Some(pending) = &connection.deferred { self.remove_wait(pending); }",
}

# The completion-enabled source uses the same legacy Suspended owner in
# a distinct private Pending variant. Historical exact sources still use
# the untagged owner. Select the whole coherent layout, never a partial guess.
DEFERRED_PUBLISH_OLD = (
    "        if armed && self.readiness.arm_cancel(lease.connection.stream.as_raw_fd(), token).is_ok() {\n"
    "            slot.parked = Some(lease.connection);"
)
DEFERRED_RELEASE_OLD = "        if let Some(pending) = &connection.deferred { self.remove_wait(pending); }"
DEFERRED_RELEASE_NEW = "                Pending::Legacy(pending) => self.remove_wait(pending),"
DEFERRED_LAYOUT_NEW = "    deferred: Option<Box<Pending>>,"
DEFERRED_LAYOUT_OLD = "    deferred: Option<Box<Suspended>>,"
DEFERRED_COMPLETION_PUBLISH = (
    "        if armed && self.readiness.arm_cancel(lease.connection.stream.as_raw_fd(), token).is_ok() {\n"
    "            if let Some(pending) = &mut lease.connection.deferred {\n"
    "                if let Pending::Legacy(pending) = &mut **pending {\n"
    "                    let mut wait = crate::profile_meter::span(&crate::profile_meter::DEFERRED_WAIT, 0);\n"
    "                    wait.set_completion(crate::profile_meter::Completion::Terminal);\n"
    "                    pending.profile_wait = Some(wait);\n"
    "                }\n"
    "            }\n"
    "            slot.parked = Some(lease.connection);\n"
    "            crate::profile_meter::note_deferred_publication();"
)
DEFERRED_COMPLETION_RELEASE = (
    "                Pending::Legacy(pending) => {\n"
    "                    drop(pending.profile_wait.take());\n"
    "                    self.remove_wait(pending);\n"
    "                },"
)
DISPATCH_MODE = (
    "pub(super) fn dispatch_mode(&self, request: &mut Request, body: &mut BodyReader, response_limit: usize,\n"
    "        admission: Option<&CompletionAdmission<'_>>) -> Result<DispatchOutcome, ApplicationError> {"
)

def dispatch_anchor(text, original):
    # The formerly direct public(super) entry is now only the no-capability
    # adapter. Instrument its actual shared dispatch rather than miss HTTP/1.
    old, new = text.count(original), text.count(DISPATCH_MODE)
    if old != 1 or new > 1:
        raise ValueError("ambiguous dispatch source layout")
    if new == 1:
        adapter = "match self.dispatch_mode(request, body, response_limit, None)? {"
        if text.count(adapter) != 1:
            raise ValueError("incomplete completion dispatch adapter")
        return DISPATCH_MODE
    return original


def deferred_layout(text):
    old, new = text.count(DEFERRED_LAYOUT_OLD), text.count(DEFERRED_LAYOUT_NEW)
    if (old, new) == (1, 0) and text.count(DEFERRED_RELEASE_OLD) == 1 and not text.count(DEFERRED_RELEASE_NEW):
        return DEFERRED_LIFECYCLE
    if (old, new) == (0, 1) and not text.count(DEFERRED_RELEASE_OLD) and text.count(DEFERRED_RELEASE_NEW) == 1:
        return {key if key != DEFERRED_RELEASE_OLD else DEFERRED_RELEASE_NEW:
                DEFERRED_COMPLETION_PUBLISH if key == DEFERRED_PUBLISH_OLD else
                DEFERRED_COMPLETION_RELEASE if key == DEFERRED_RELEASE_OLD else value
                for key, value in DEFERRED_LIFECYCLE.items()}
    raise ValueError("ambiguous deferred owner layout")


# Keep the timer owner alive during the callback, as in the original match
# arm. Measure its normal drop separately from callback execution. Early
# returns and cancellation still use the original implicit destructor.
DEFERRED_CALLBACKS = {
    "                resume()":
        "                let result = {\n"
        "                    let _profile = crate::profile_meter::span(&crate::profile_meter::DEFERRED_CALLBACK, 0);\n"
        "                    resume()\n"
        "                };\n"
        "                {\n"
        "                    let _profile = crate::profile_meter::span(&crate::profile_meter::TIMER_RESUME_DROP, 0);\n"
        "                    drop(fd);\n"
        "                }\n"
        "                result",
    "            ActiveWait::Readable(stream, resume) => resume(stream),":
        "            ActiveWait::Readable(stream, resume) => {\n"
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::DEFERRED_CALLBACK, 0);\n"
        "                resume(stream)\n"
        "            },",
}


# These operations are nested in existing spans. The two timer helpers are
# shared with listener admission, so attribute only correlated HTTP events
# to a particular continuation. Scope guards must not span a condvar wait.
WAIT_OPERATIONS = {
    "src/suspend.rt": (
        ("TIMER_CREATE", "linux::timerfd_create(CLOCK_MONOTONIC, CLOSE_ON_EXEC | NONBLOCKING)"),
        ("TIMER_ARM", "linux::timerfd_settime(descriptor.as_raw_fd() as u32, 0, Some(&value), &mut old)"),
        ("TIMER_READ", "linux::read(fd.as_raw_fd() as u32, &mut expirations)"),
    ),
    "src/pool.rt": (
        ("CLAIM_SLOT_LOCK", "self.slots.get(index)?.lock().unwrap()"),
        ("TAKE_ROOM_LOCK", "self.room.lock().unwrap();\n        let index = room.free.pop()?"),
        ("JOIN_WATCH_LOCK", "self.watch.lock().unwrap();\n        if watch.watchers < WATCHERS"),
        ("LEAVE_WATCH_LOCK", "self.watch.lock().unwrap();\n        if watch.watchers > 1"),
        ("DEFERRED_RESERVE", "self.reserve_deferred()"),
        ("DEFERRED_REFUND", "pending.permit.is_kind(ExtraKind::Deferred) && pending.permit.return_charge()"),
    ),
}


def instrument_wait_operations(text, path):
    for name, anchor in WAIT_OPERATIONS.get(path, ()):
        expression, separator, suffix = anchor.partition(";\n")
        # Parentheses also disambiguate a block on the RHS of let-else.
        measured = ("({ let _profile = crate::profile_meter::span(&crate::profile_meter::"
                    + name + ", 0); " + expression + " })")
        text = replace_once(text, anchor, measured + separator + suffix)
    return text


# WS is a session, not a continuation of its HTTP upgrade request. This
# reserved ordinal is used only while the generated session owner is active.
WS_POOL = {
    "        let buffered = input.bytes[input.next..input.end].to_vec();\n        input.next = 0;":
        "        let _ws_context = crate::profile_meter::enter_ws(lease.index, lease.connection.profile_generation);\n"
        "        let lifetime = crate::profile_meter::span(&crate::profile_meter::WS_SESSION, 0);\n"
        "        let buffered = input.bytes[input.next..input.end].to_vec();\n        input.next = 0;",
    "        lease.connection.session = Some(Box::new(UpgradedSession { session: Session::new(handler, buffered, start), permit }));":
        "        let mut session = Session::new(handler, buffered, start);\n"
        "        session.profile_lifetime = Some(lifetime);\n"
        "        lease.connection.session = Some(Box::new(UpgradedSession { session, permit }));",
    "        if write_response(&mut lease.connection.stream, &head, true,\n"
    "            || remaining(start, self.config.write_timeout, self.config.write_timeout)) != Some(true) {":
        "        let written = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::WS_UPGRADE_WRITE, head.len());\n"
        "            write_response(&mut lease.connection.stream, &head, true,\n"
        "                || remaining(start, self.config.write_timeout, self.config.write_timeout))\n"
        "        };\n        if written != Some(true) {",
    "    fn serve_websocket(&self, mut lease: Lease, input: &mut Input) {":
        "    fn serve_websocket(&self, mut lease: Lease, input: &mut Input) {\n"
        "        let _ws_context = crate::profile_meter::enter_ws(lease.index, lease.connection.profile_generation);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::WS_TURN, 0);",
    "        let upgraded = connection.session.is_some();":
        "        let upgraded = connection.session.is_some();\n"
        "        let _ws_context = if upgraded { Some(crate::profile_meter::enter_ws(index, connection.profile_generation)) } else { None };\n"
        "        if let Some(session) = &mut connection.session { drop(session.session.profile_lifetime.take()); }\n"
        "        let _ws_release = if upgraded { Some(crate::profile_meter::span(&crate::profile_meter::WS_RELEASE, 0)) } else { None };",
    "        if let Some(session) = &mut lease.connection.session {\n            if !self.may_continue()":
        "        if let Some(session) = &mut lease.connection.session {\n"
        "            let _ws_context = crate::profile_meter::enter_ws(lease.index, lease.connection.profile_generation);\n"
        "            if !self.may_continue()",
    "            if let Some(session) = &mut connection.session {\n                session.session.abort":
        "            if let Some(session) = &mut connection.session {\n"
        "                let _ws_context = crate::profile_meter::enter_ws(index, connection.profile_generation);\n"
        "                session.session.abort",
}

WS_SESSION = {
    "pub(super) struct Session {\n    handler:":
        "pub(super) struct Session {\n    pub(super) profile_lifetime: Option<crate::profile_meter::Scope>,\n    handler:",
    "Self { handler, decoder: Decoder::new(), pending: PendingWrites::new(), buffered,":
        "Self { profile_lifetime: None, handler, decoder: Decoder::new(), pending: PendingWrites::new(), buffered,",
    "        (self.handler)(event, &mut WebSocketWriter { pending: &mut self.pending, closing: &mut self.closing })?;":
        "        {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::WS_CALLBACK, 0);\n"
        "            (self.handler)(event, &mut WebSocketWriter { pending: &mut self.pending, closing: &mut self.closing })?;\n"
        "        }",
    "        self.payload.extend_from_slice(&input[used..used + count]);":
        "        {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::WS_PAYLOAD_COPY, count);\n"
        "            self.payload.extend_from_slice(&input[used..used + count]);\n"
        "        }",
    "        if length > WRITE_QUEUE_LIMIT - self.pending().len() { return Err(WebSocketError::Backpressure); }":
        "        if length > WRITE_QUEUE_LIMIT - self.pending().len() {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::WS_QUEUE_REJECT, length);\n"
        "            return Err(WebSocketError::Backpressure);\n"
        "        }",
    "            next.extend_from_slice(self.pending());":
        "            {\n"
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::WS_QUEUE_COPY, self.pending().len());\n"
        "                next.extend_from_slice(self.pending());\n"
        "            }",
    "        self.bytes.extend_from_slice(&header[..count]);\n        self.bytes.extend_from_slice(data);":
        "        {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::WS_ENCODE_COPY, length);\n"
        "            self.bytes.extend_from_slice(&header[..count]);\n"
        "            self.bytes.extend_from_slice(data);\n"
        "        }",
    "                self.buffered = input[offset..].to_vec();":
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::WS_BACKPRESSURE_TAIL, input.len() - offset);\n"
        "                self.buffered = input[offset..].to_vec();",
    "            FrameEvent::Close(bytes) => {\n                if !self.closing":
        "            FrameEvent::Close(bytes) => {\n"
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::WS_CLOSE_FRAME, bytes.len());\n"
        "                if !self.closing",
    "            Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => Ok(false),":
        "            Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {\n"
        "                let _profile = crate::profile_meter::span(&crate::profile_meter::WS_SEND_WOULD_BLOCK, 0);\n"
        "                Ok(false)\n"
        "            },",
}

WS_POOL_STAGES = ["WS_SESSION", "WS_UPGRADE_WRITE", "WS_TURN", "WS_RELEASE"]
WS_SESSION_STAGES = ["WS_CALLBACK", "WS_PAYLOAD_COPY", "WS_QUEUE_REJECT", "WS_QUEUE_COPY",
                     "WS_ENCODE_COPY", "WS_BACKPRESSURE_TAIL", "WS_CLOSE_FRAME", "WS_SEND_WOULD_BLOCK"]


# Separate H2 owner/stream domains: preserve native Identity and its equality;
# only the generated Session owns a non-reused profiler generation.
H2_SERVER = {
    "    fn submit(&self, work: Work<'a>) -> bool {":
        "    fn submit(&self, mut work: Work<'a>) -> bool {",
    "        queue.outstanding += 1;\n        queue.waiting.push_back(work);":
        "        queue.outstanding += 1;\n"
        "        let _context = crate::profile_meter::enter_h2(work.identity.slot(), work.profile_generation, work.id);\n"
        "        let mut wait = crate::profile_meter::span(&crate::profile_meter::H2_QUEUE_WAIT, 0);\n"
        "        wait.set_completion(crate::profile_meter::Completion::Terminal);\n"
        "        work.profile_wait = Some(wait);\n"
        "        queue.waiting.push_back(work);",
    "                let Some(work) = queue.waiting.pop_front() else { return; };\n                work":
        "                let Some(mut work) = queue.waiting.pop_front() else { return; };\n"
        "                if let Some(mut wait) = work.profile_wait.take() {\n"
        "                    wait.set_completion(crate::profile_meter::Completion::Resumed);\n"
        "                    drop(wait);\n"
        "                }\n                work",
    "    fn read_turn(&mut self, time: u64) -> Result<(), PeerError> {":
        "    fn read_turn(&mut self, time: u64) -> Result<(), PeerError> {\n"
        "        let _context = self.session.profile_context(0);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_OWNER_READ, 0);",
    "                    self.input.extend_from_slice(&scratch[..received]);":
        "                    {\n"
        "                        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_INPUT_COPY, received);\n"
        "                        self.input.extend_from_slice(&scratch[..received]);\n"
        "                    }",
    "    fn write_turn(&mut self, time: u64) -> Result<(), PeerError> {":
        "    fn write_turn(&mut self, time: u64) -> Result<(), PeerError> {\n"
        "        let _context = self.session.profile_context(0);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_OWNER_WRITE, 0);",
    "    fn submit(&mut self, mailbox: &Mailbox<'a>, time: u64) -> Result<(), PeerError> {":
        "    fn submit(&mut self, mailbox: &Mailbox<'a>, time: u64) -> Result<(), PeerError> {\n"
        "        let _context = self.session.profile_context(0);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_OWNER_SUBMIT, 0);",
    "    fn tick(&mut self, time: u64) -> Result<(), PeerError> {":
        "    fn tick(&mut self, time: u64) -> Result<(), PeerError> {\n"
        "        let _context = self.session.profile_context(0);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_OWNER_TICK, 0);",
    "    fn handle(&mut self, error: PeerError) -> bool {":
        "    fn handle(&mut self, error: PeerError) -> bool {\n"
        "        let _context = self.session.profile_context(0);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_OWNER_ERROR, 0);",
    "    fn arm(&mut self, readiness: &Readiness, token: u64, time: u64) -> io::Result<bool> {":
        "    fn arm(&mut self, readiness: &Readiness, token: u64, time: u64) -> io::Result<bool> {\n"
        "        let _context = self.session.profile_context(0);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_OWNER_ARM, 0);",
    "    while let Some(completion) = mailbox.take() {":
        "    while let Some(completion) = mailbox.take() {\n"
        "        let _context = crate::profile_meter::enter_h2(completion.identity.slot(), completion.profile_generation, completion.id);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_COMPLETION, 0);",
}

H2_SESSION = {
    HPACK_PUSH_CALL:
        "        let result = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::H2_HPACK_PUSH, fragment.len());\n"
        "            self.hpack.push(fragment, end)\n"
        "        }" + HPACK_PUSH_ERROR,
    "pub(super) struct Work<'a> {\n    pub(super) identity: Identity,":
        "pub(super) struct Work<'a> {\n"
        "    pub(super) profile_generation: Option<u64>,\n"
        "    pub(super) profile_wait: Option<crate::profile_meter::Scope>,\n"
        "    pub(super) identity: Identity,",
    "pub(super) struct Completion<'a> {\n    pub(super) identity: Identity,":
        "pub(super) struct Completion<'a> {\n"
        "    pub(super) profile_generation: Option<u64>,\n"
        "    pub(super) identity: Identity,",
    "        let Work { identity, id, mut request, reservation, gate, deadline, admitted_at, header_bytes } = self;":
        "        let Work { identity, id, mut request, reservation, gate, deadline, admitted_at, header_bytes, profile_generation, profile_wait } = self;\n"
        "        drop(profile_wait);\n"
        "        let _context = crate::profile_meter::enter_h2(identity.slot(), profile_generation, id);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_WORKER_RUN, 0);",
    "        Completion { identity, id, method, result, reservation }":
        "        Completion { identity, id, method, result, reservation, profile_generation }",
    "pub(super) struct Session<'a> {\n    identity: Identity,":
        "pub(super) struct Session<'a> {\n"
        "    profile_generation: Option<u64>,\n"
        "    profile_lifetime: Option<crate::profile_meter::Scope>,\n"
        "    identity: Identity,",
    "let mut session = Self { identity, budget, peer, state: Connection::new(now), field_block: FieldBlock::new(),":
        "let mut session = Self { profile_generation: crate::profile_meter::next_generation(), profile_lifetime: None,\n"
        "            identity, budget, peer, state: Connection::new(now), field_block: FieldBlock::new(),",
    "        session.queue(Control::Settings)?;\n        Ok(session)":
        "        let _context = session.profile_context(0);\n"
        "        session.profile_lifetime = Some(crate::profile_meter::span(&crate::profile_meter::H2_CONNECTION, 0));\n"
        "        session.queue(Control::Settings)?;\n        Ok(session)",
    "    pub(super) fn preface(&mut self, input: &[u8]) -> Result<Option<usize>, Fatal> {":
        "    pub(super) fn profile_context(&self, stream: u32) -> crate::profile_meter::Context {\n"
        "        crate::profile_meter::enter_h2(self.identity.slot(), self.profile_generation, stream)\n"
        "    }\n\n"
        "    pub(super) fn preface(&mut self, input: &[u8]) -> Result<Option<usize>, Fatal> {\n"
        "        let _context = self.profile_context(0);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_PREFACE, input.len());",
    "    pub(super) fn frame_length(&self, input: &[u8]) -> Result<Option<usize>, Fatal> {":
        "    pub(super) fn frame_length(&self, input: &[u8]) -> Result<Option<usize>, Fatal> {\n"
        "        let _context = self.profile_context(0);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_FRAME_LENGTH, input.len());",
    "        self.state.require_first(header.kind()).map_err(|error| Fatal(error.code.wire()))?;":
        "        let _context = self.profile_context(header.stream());\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_FRAME_RECEIVE, input.len());\n"
        "        self.state.require_first(header.kind()).map_err(|error| Fatal(error.code.wire()))?;",
    "        let decoded = match self.field_block.decode(input, FrameLimit::initial(), Peer::Client) {":
        "        let decoded = {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::H2_FRAME_DECODE, input.len());\n"
        "            self.field_block.decode(input, FrameLimit::initial(), Peer::Client)\n"
        "        };\n        let decoded = match decoded {",
    "                body.extend_from_slice(bytes);":
        "                {\n"
        "                    let _profile = crate::profile_meter::span(&crate::profile_meter::H2_BODY_COPY, bytes.len());\n"
        "                    body.extend_from_slice(bytes);\n"
        "                }",
    "    fn ready(&mut self, id: u32) -> Result<(), Fatal> {":
        "    fn ready(&mut self, id: u32) -> Result<(), Fatal> {\n"
        "        let _context = self.profile_context(id);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_READY, 0);",
    "        let id = self.slots[index].id;\n        if now >= self.slots[index].deadline || !self.state.dispatch(id)":
        "        let id = self.slots[index].id;\n"
        "        let _context = self.profile_context(id);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_WORK_TAKE, 0);\n"
        "        if now >= self.slots[index].deadline || !self.state.dispatch(id)",
    "Some(Work { identity: self.identity, id, request, reservation, gate, deadline:":
        "Some(Work { profile_generation: self.profile_generation, profile_wait: None, identity: self.identity, id, request, reservation, gate, deadline:",
    "        let Completion { identity, id, method, result, reservation } = completion;":
        "        let Completion { identity, id, method, result, reservation, profile_generation } = completion;\n"
        "        let _context = crate::profile_meter::enter_h2(identity.slot(), profile_generation, id);",
    "    fn header_output(&mut self, id: u32) -> Result<bool, Fatal> {":
        "    fn header_output(&mut self, id: u32) -> Result<bool, Fatal> {\n"
        "        let _context = self.profile_context(id);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_HEADER_OUTPUT, 0);",
    "    fn data_output(&mut self, id: u32) -> Result<bool, Fatal> {":
        "    fn data_output(&mut self, id: u32) -> Result<bool, Fatal> {\n"
        "        let _context = self.profile_context(id);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_DATA_OUTPUT, 0);",
    "        if length == 0 { return Ok(false); }\n        let terminal = length == left":
        "        if length == 0 {\n"
        "            let _profile = crate::profile_meter::span(&crate::profile_meter::H2_ZERO_ALLOWANCE, left);\n"
        "            return Ok(false);\n"
        "        }\n        let terminal = length == left",
    "        let flags = (if last { END_HEADERS } else { 0 }) | (if start == 0 && terminal { END_STREAM } else { 0 });\n"
    "        let bytes = wire(kind, flags, id, &fields[start..start + length])?;":
        "        let flags = (if last { END_HEADERS } else { 0 }) | (if start == 0 && terminal { END_STREAM } else { 0 });\n"
        "        let _trailer = if trailing { Some(crate::profile_meter::span(&crate::profile_meter::H2_TRAILER_OUTPUT, length)) } else { None };\n"
        "        let bytes = wire(kind, flags, id, &fields[start..start + length])?;",
    "                    let bytes = control_wire(control)?;":
        "                    let id = match control { Control::Window(id, _) | Control::Reset(id, _) => id, _ => 0 };\n"
        "                    let _context = self.profile_context(id);\n"
        "                    let bytes = control_wire(control)?;",
    "    pub(super) fn wrote(&mut self, count: usize) -> Result<(), Fatal> {\n        let Some(current) = &mut self.current":
        "    pub(super) fn wrote(&mut self, count: usize) -> Result<(), Fatal> {\n"
        "        let id = match self.current.as_ref().map(|current| current.sent) {\n"
        "            Some(Sent::Header { id, .. }) | Some(Sent::Data { id, .. }) => id,\n"
        "            Some(Sent::Control(Control::Window(id, _))) | Some(Sent::Control(Control::Reset(id, _))) => id,\n"
        "            _ => 0,\n"
        "        };\n"
        "        let _context = self.profile_context(id);\n"
        "        let Some(current) = &mut self.current",
    "        if count == 0 || count > current.bytes.len() - current.offset { return Err(Fatal(INTERNAL)); }\n        if current.offset == 0 {":
        "        if count == 0 || count > current.bytes.len() - current.offset { return Err(Fatal(INTERNAL)); }\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_WRITE_PROGRESS, count);\n"
        "        if current.offset == 0 {",
    "                    Control::Window(0, bytes) => if !self.state.credit_connection(bytes as usize) { return Err(Fatal(INTERNAL)); },":
        "                    Control::Window(0, bytes) => {\n"
        "                        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_CREDIT_WRITTEN, bytes as usize);\n"
        "                        if !self.state.credit_connection(bytes as usize) { return Err(Fatal(INTERNAL)); }\n"
        "                    },",
    "                    Control::Window(id, bytes) => {":
        "                    Control::Window(id, bytes) => {\n"
        "                        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_CREDIT_WRITTEN, bytes as usize);",
    "    fn receive_credit(&mut self, id: u32, bytes: usize, stream: bool) -> Result<(), Fatal> {":
        "    fn receive_credit(&mut self, id: u32, bytes: usize, stream: bool) -> Result<(), Fatal> {\n"
        "        let _context = self.profile_context(id);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_RECEIVE_CREDIT, bytes);",
    "    fn reset_local(&mut self, id: u32, code: u32) -> Result<(), Fatal> {":
        "    fn reset_local(&mut self, id: u32, code: u32) -> Result<(), Fatal> {\n"
        "        let _context = self.profile_context(id);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_STREAM_RESET, 0);",
    "    fn discard(&mut self, id: u32) {":
        "    fn discard(&mut self, id: u32) {\n"
        "        let _context = self.profile_context(id);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_STREAM_DISCARD, 0);",
    "                if trailing { reply.trailer_pos += length; }\n                else { reply.header_pos += length; }\n                if last {":
        "                if trailing { reply.trailer_pos += length; }\n                else { reply.header_pos += length; }\n"
        "                if trailing && last && terminal {\n"
        "                    drop(crate::profile_meter::span(&crate::profile_meter::H2_TERMINAL_TRAILER_WRITTEN, 0));\n"
        "                }\n                if last {",
    "    fn finish_reply(&mut self, id: u32) -> Result<(), Fatal> {":
        "    fn finish_reply(&mut self, id: u32) -> Result<(), Fatal> {\n"
        "        let _context = self.profile_context(id);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_STREAM_FINISHED, 0);",
    "    pub(super) fn begin_drain(&mut self) -> Result<(), Fatal> {":
        "    pub(super) fn begin_drain(&mut self) -> Result<(), Fatal> {\n"
        "        let _context = self.profile_context(0);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_DRAIN, 0);",
    "    pub(super) fn fail(&mut self, code: u32) -> bool {":
        "    pub(super) fn fail(&mut self, code: u32) -> bool {\n"
        "        let _context = self.profile_context(0);\n"
        "        let _profile = crate::profile_meter::span(&crate::profile_meter::H2_CONNECTION_FAIL, 0);",
    "impl<'a> Drop for Session<'a> {\n    fn drop(&mut self) {":
        "impl<'a> Drop for Session<'a> {\n    fn drop(&mut self) {\n"
        "        drop(self.profile_lifetime.take());",
    "fn wire(kind: Kind, flags: u8, id: u32, payload: &[u8]) -> Result<Vec<u8>, Fatal> {":
        "fn wire(kind: Kind, flags: u8, id: u32, payload: &[u8]) -> Result<Vec<u8>, Fatal> {\n"
        "    let _profile = crate::profile_meter::span(&crate::profile_meter::H2_WIRE_ENCODE, payload.len());",
}

H2_SERVER_STAGES = ["H2_QUEUE_WAIT", "H2_OWNER_READ", "H2_OWNER_WRITE", "H2_OWNER_SUBMIT", "H2_OWNER_TICK",
                    "H2_OWNER_ARM", "H2_OWNER_ERROR", "H2_INPUT_COPY", "H2_COMPLETION"]
H2_SESSION_STAGES = ["H2_CONNECTION", "H2_WORKER_RUN", "H2_PREFACE", "H2_FRAME_LENGTH", "H2_FRAME_RECEIVE",
                     "H2_FRAME_DECODE", "H2_BODY_COPY", "H2_READY", "H2_WORK_TAKE", "H2_HEADER_OUTPUT",
                     "H2_DATA_OUTPUT", "H2_TRAILER_OUTPUT", "H2_ZERO_ALLOWANCE", "H2_WRITE_PROGRESS", "H2_CREDIT_WRITTEN",
                     "H2_RECEIVE_CREDIT", "H2_STREAM_RESET", "H2_STREAM_DISCARD", "H2_STREAM_FINISHED",
                     "H2_DRAIN", "H2_CONNECTION_FAIL", "H2_WIRE_ENCODE", "H2_TERMINAL_TRAILER_WRITTEN"]


# The optional TLS provider stays in its independent package. Only archived
# profiling copies receive this narrow bridge and provider wrapper scopes.
TLS_STAGES = [
    ("Reserve", "TLS_RESERVE"), ("ReserveRefused", "TLS_RESERVE_REFUSED"),
    ("PermitHold", "TLS_PERMIT_HOLD"), ("AcceptWait", "TLS_ACCEPT_WAIT"),
    ("AcceptCall", "TLS_ACCEPT_CALL"), ("AcceptPoll", "TLS_ACCEPT_POLL"),
    ("AcceptSleep", "TLS_ACCEPT_SLEEP"), ("Connection", "TLS_CONNECTION"),
    ("ContextNew", "TLS_CONTEXT_NEW"), ("ContextDispose", "TLS_CONTEXT_DISPOSE"),
    ("Reload", "TLS_RELOAD"), ("ContextLock", "TLS_CONTEXT_LOCK"),
    ("SessionCreate", "TLS_SESSION_CREATE"), ("HandshakeCall", "TLS_HANDSHAKE_CALL"),
    ("HandshakeOk", "TLS_HANDSHAKE_OK"), ("HandshakeError", "TLS_HANDSHAKE_ERROR"),
    ("ReadCall", "TLS_READ_CALL"), ("ReadEof", "TLS_READ_EOF"), ("ReadError", "TLS_READ_ERROR"),
    ("WriteCall", "TLS_WRITE_CALL"), ("WriteError", "TLS_WRITE_ERROR"),
    ("ShutdownCall", "TLS_SHUTDOWN_CALL"), ("ShutdownOk", "TLS_SHUTDOWN_OK"),
    ("ShutdownError", "TLS_SHUTDOWN_ERROR"), ("CloseFfi", "TLS_CLOSE_FFI"),
    ("SocketDrop", "TLS_SOCKET_DROP"), ("OutcomeServed", "TLS_OUTCOME_SERVED"),
    ("OutcomeRejected", "TLS_OUTCOME_REJECTED"), ("OutcomeExchangeFailed", "TLS_OUTCOME_EXCHANGE_FAILED"),
    ("OutcomeCancelled", "TLS_OUTCOME_CANCELLED"), ("Exchange", "TLS_EXCHANGE"),
    ("IdleRead", "TLS_IDLE_READ"), ("BodyCopy", "TLS_BODY_COPY"),
]

TLS_CORE = {
    "        if index != 0 && input.next == input.end {\n            let idle_start = Instant::try_now()?;\n"
    "            let got = transport.read_with_timeout(&mut input.bytes, config.idle_timeout)?;":
        "        if index != 0 && input.next == input.end {\n            let idle_start = Instant::try_now()?;\n"
        "            let got = {\n"
        "                let mut span = crate::profile_meter::tls_span_if_known(crate::profile_meter::TlsPhase::IdleRead, 0);\n"
        "                let got = transport.read_with_timeout(&mut input.bytes, config.idle_timeout)?;\n"
        "                if got <= input.bytes.len() {\n"
        "                    if let Some(span) = &mut span { span.set_bytes(got); }\n"
        "                }\n"
        "                got\n"
        "            };",
    "        let start = Instant::try_now()?;\n        let mut read_start = Some(start);\n"
    "        let (head, mut decision) = read_head(transport, &mut input, &mut read_start, true, config, || may_continue(), false)":
        "        let start = Instant::try_now()?;\n"
        "        let mut read_start = Some(start);\n"
        "        let _tls_context = crate::profile_meter::enter_tls_request(index + 1);\n"
        "        let _tls_exchange = crate::profile_meter::tls_span_if_known(crate::profile_meter::TlsPhase::Exchange, 0);\n"
        "        let (head, mut decision) = read_head(transport, &mut input, &mut read_start, true, config, || may_continue(), false)",
    "    let mut offset = buffered_body::copy_buffered(&input.bytes, &mut input.next, input.end, &mut request.body)?;":
        "    let mut offset = {\n"
        "        let mut span = crate::profile_meter::tls_span_if_known(crate::profile_meter::TlsPhase::BodyCopy, 0);\n"
        "        let copied = buffered_body::copy_buffered(&input.bytes, &mut input.next, input.end, &mut request.body)?;\n"
        "        if let Some(span) = &mut span { span.set_bytes(copied); }\n"
        "        copied\n"
        "    };",
}

TLS_PROVIDER = {
    "mod ffi;\n":
        "mod ffi;\n\nuse fang::{profile_tls_connection_id, profile_tls_enter, profile_tls_span, TlsPhase};\n",
    "    fn new(chain: &[u8], key: &[u8]) -> io::Result<Self> {":
        "    fn new(chain: &[u8], key: &[u8]) -> io::Result<Self> {\n"
        "        let _profile = profile_tls_span(TlsPhase::ContextNew, 0);",
    "    fn drop(&mut self) { ffi::fang_https_context_close(self.handle); }":
        "    fn drop(&mut self) {\n"
        "        let _profile = profile_tls_span(TlsPhase::ContextDispose, 0);\n"
        "        ffi::fang_https_context_close(self.handle);\n"
        "    }",
    "    fn new(context: &Context, stream: TcpStream) -> io::Result<Self> {":
        "    fn new(context: &Context, stream: TcpStream) -> io::Result<Self> {\n"
        "        let _profile = profile_tls_span(TlsPhase::SessionCreate, 0);",
    "        let answer = ffi::fang_https_handshake(self.handle, milliseconds(timeout)?);\n"
    "        if answer != 0 {\n            self.close();\n            return Err(failure(answer));\n        }\n        Ok(())":
        "        let ms = milliseconds(timeout)?;\n"
        "        let answer = {\n"
        "            let _profile = profile_tls_span(TlsPhase::HandshakeCall, 0);\n"
        "            ffi::fang_https_handshake(self.handle, ms)\n"
        "        };\n"
        "        if answer != 0 {\n"
        "            drop(profile_tls_span(TlsPhase::HandshakeError, 0));\n"
        "            self.close();\n            return Err(failure(answer));\n        }\n"
        "        drop(profile_tls_span(TlsPhase::HandshakeOk, 0));\n        Ok(())",
    "            ffi::fang_https_session_close(self.handle);\n            self.handle = 0;":
        "            {\n"
        "                let _profile = profile_tls_span(TlsPhase::CloseFfi, 0);\n"
        "                ffi::fang_https_session_close(self.handle);\n"
        "            }\n            self.handle = 0;",
    "        let _ = self.stream.take();":
        "        if self.stream.is_some() {\n"
        "            let _profile = profile_tls_span(TlsPhase::SocketDrop, 0);\n"
        "            let _ = self.stream.take();\n"
        "        }",
    "        let answer = ffi::fang_https_shutdown(self.handle, milliseconds(timeout)?);\n"
    "        self.close();\n        if answer == 0 { Ok(()) } else { Err(failure(answer)) }":
        "        let ms = milliseconds(timeout)?;\n"
        "        let answer = {\n"
        "            let _profile = profile_tls_span(TlsPhase::ShutdownCall, 0);\n"
        "            ffi::fang_https_shutdown(self.handle, ms)\n"
        "        };\n        self.close();\n"
        "        if answer == 0 { drop(profile_tls_span(TlsPhase::ShutdownOk, 0)); Ok(()) }\n"
        "        else { drop(profile_tls_span(TlsPhase::ShutdownError, 0)); Err(failure(answer)) }",
    "        let answer = ffi::fang_https_read(self.handle, &mut data[..count], ms);":
        "        let answer = {\n"
        "            let mut span = profile_tls_span(TlsPhase::ReadCall, 0);\n"
        "            let answer = ffi::fang_https_read(self.handle, &mut data[..count], ms);\n"
        "            if answer >= 0 && answer as usize <= count { span.set_bytes(answer as usize); }\n"
        "            answer\n"
        "        };",
    "        if answer < 0 {\n            self.close();":
        "        if answer < 0 {\n            drop(profile_tls_span(TlsPhase::ReadError, 0));\n            self.close();",
    "        if got > count {\n            self.close();":
        "        if got > count {\n            drop(profile_tls_span(TlsPhase::ReadError, 0));\n            self.close();",
    "        if got == 0 { self.eof = true; }":
        "        if got == 0 { drop(profile_tls_span(TlsPhase::ReadEof, 0)); self.eof = true; }",
    "        let answer = ffi::fang_https_write(self.handle, &data[..count], ms);":
        "        let answer = {\n"
        "            let mut span = profile_tls_span(TlsPhase::WriteCall, 0);\n"
        "            let answer = ffi::fang_https_write(self.handle, &data[..count], ms);\n"
        "            if answer > 0 && answer as usize <= count { span.set_bytes(answer as usize); }\n"
        "            answer\n"
        "        };",
    "        if answer <= 0 {\n            self.close();":
        "        if answer <= 0 {\n            drop(profile_tls_span(TlsPhase::WriteError, 0));\n            self.close();",
    "        if sent > count {\n            self.close();":
        "        if sent > count {\n            drop(profile_tls_span(TlsPhase::WriteError, 0));\n            self.close();",
    "pub enum Outcome { Served, HandshakeRejected, ExchangeFailed, Cancelled }":
        "pub enum Outcome { Served, HandshakeRejected, ExchangeFailed, Cancelled }\n\n"
        "fn profile_outcome(outcome: Outcome) -> Outcome {\n"
        "    let phase = match outcome {\n"
        "        Outcome::Served => TlsPhase::OutcomeServed,\n"
        "        Outcome::HandshakeRejected => TlsPhase::OutcomeRejected,\n"
        "        Outcome::ExchangeFailed => TlsPhase::OutcomeExchangeFailed,\n"
        "        Outcome::Cancelled => TlsPhase::OutcomeCancelled,\n"
        "    };\n"
        "    drop(profile_tls_span(phase, 0));\n"
        "    outcome\n"
        "}",
    "fn reserve_slot(active: &Mutex<usize>, capacity: usize) -> io::Result<Permit<'_>> {":
        "fn reserve_slot(active: &Mutex<usize>, capacity: usize) -> io::Result<Permit<'_>> {\n"
        "    let _profile = profile_tls_span(TlsPhase::Reserve, 0);",
    "    if *held >= capacity { return Err(io::ErrorKind::WouldBlock.into()); }":
        "    if *held >= capacity {\n"
        "        drop(profile_tls_span(TlsPhase::ReserveRefused, 0));\n"
        "        return Err(io::ErrorKind::WouldBlock.into());\n"
        "    }",
    "    let answer = linux::poll(&mut entry, 1, wait_ms);":
        "    let _profile = profile_tls_span(TlsPhase::AcceptPoll, 0);\n"
        "    let answer = linux::poll(&mut entry, 1, wait_ms);",
    "    pub fn reload(&self, chain: &[u8], key: &[u8]) -> io::Result<()> {":
        "    pub fn reload(&self, chain: &[u8], key: &[u8]) -> io::Result<()> {\n"
        "        let _profile = profile_tls_span(TlsPhase::Reload, 0);",
    "    fn accept_connection(&self, stop: Stop<'_>) -> io::Result<Option<(TcpStream, SocketAddr)>> {":
        "    fn accept_connection(&self, stop: Stop<'_>) -> io::Result<Option<(TcpStream, SocketAddr)>> {\n"
        "        let _profile = profile_tls_span(TlsPhase::AcceptWait, 0);",
    "                    hinted = signal.wait(&self.listener)?;":
        "                    hinted = {\n"
        "                        let _profile = profile_tls_span(TlsPhase::AcceptPoll, 0);\n"
        "                        signal.wait(&self.listener)?\n"
        "                    };",
    "            match self.listener.accept() {":
        "            let accepted = {\n"
        "                let _profile = profile_tls_span(TlsPhase::AcceptCall, 0);\n"
        "                self.listener.accept()\n"
        "            };\n            match accepted {",
    "                thread::try_sleep(Duration::from_millis(ACCEPT_POLL_MILLIS as u64))?;":
        "                {\n"
        "                    let _profile = profile_tls_span(TlsPhase::AcceptSleep, 0);\n"
        "                    thread::try_sleep(Duration::from_millis(ACCEPT_POLL_MILLIS as u64))?;\n"
        "                }",
    "        let _permit = self.reserve()?;":
        "        let _permit = self.reserve()?;\n"
        "        let _permit_profile = profile_tls_span(TlsPhase::PermitHold, 0);",
    "        let Some((socket, peer)) = self.accept_connection(stop)? else { return Ok(Outcome::Cancelled); };\n"
    "        let start = Instant::try_now()?;":
        "        let Some((socket, peer)) = self.accept_connection(stop)? else { return Ok(Outcome::Cancelled); };\n"
        "        let _tls_context = profile_tls_enter(profile_tls_connection_id());\n"
        "        let _connection = profile_tls_span(TlsPhase::Connection, 0);\n"
        "        let start = Instant::try_now()?;",
    "        let session = {\n            let context = self.context.lock().map_err(|_| io::ErrorKind::Other)?;\n            Session::new(&context, socket)":
        "        let session = {\n"
        "            let context = {\n"
        "                let _profile = profile_tls_span(TlsPhase::ContextLock, 0);\n"
        "                self.context.lock().map_err(|_| io::ErrorKind::Other)?\n"
        "            };\n            Session::new(&context, socket)",
}

TLS_OUTCOMES = (
    ("Ok(Outcome::Cancelled)", "Ok(profile_outcome(Outcome::Cancelled))", 4),
    ("Ok(Outcome::HandshakeRejected)", "Ok(profile_outcome(Outcome::HandshakeRejected))", 1),
    ("Ok(Outcome::ExchangeFailed)", "Ok(profile_outcome(Outcome::ExchangeFailed))", 1),
    ("Ok(if session.shutdown(shutdown).is_ok() { Outcome::Served } else { Outcome::ExchangeFailed })",
     "Ok(profile_outcome(if session.shutdown(shutdown).is_ok() { Outcome::Served } else { Outcome::ExchangeFailed }))", 1),
    ("            return Ok(outcome);", "            return Ok(profile_outcome(outcome));", 1),
)


# Preserve independent pure wire/Protobuf packages. The existing optional
# server and canonical echo bridge alone get generated RPC scopes.
GRPC_STAGES = [
    ("Dispatch", "GRPC_DISPATCH"), ("HeaderCheck", "GRPC_HEADER_CHECK"),
    ("MethodLookup", "GRPC_METHOD_LOOKUP"), ("MethodReject", "GRPC_METHOD_REJECT"),
    ("MediaReject", "GRPC_MEDIA_REJECT"), ("HeaderBudgetReject", "GRPC_HEADER_BUDGET_REJECT"),
    ("Admission", "GRPC_ADMISSION"), ("AdmissionError", "GRPC_ADMISSION_ERROR"),
    ("TimeoutParse", "GRPC_TIMEOUT_PARSE"), ("Metadata", "GRPC_METADATA"),
    ("MetadataField", "GRPC_METADATA_FIELD"), ("Check", "GRPC_CHECK"),
    ("DeadlineObserved", "GRPC_DEADLINE_OBSERVED"), ("CancelObserved", "GRPC_CANCEL_OBSERVED"),
    ("ClockError", "GRPC_CLOCK_ERROR"), ("EnvelopeDecode", "GRPC_ENVELOPE_DECODE"),
    ("DecodeError", "GRPC_DECODE_ERROR"), ("PayloadBorrow", "GRPC_PAYLOAD_BORROW"),
    ("Handler", "GRPC_HANDLER"), ("EnvelopeEncode", "GRPC_ENVELOPE_ENCODE"),
    ("EncodeError", "GRPC_ENCODE_ERROR"), ("EnvelopeCopy", "GRPC_ENVELOPE_COPY"),
    ("Draft", "GRPC_DRAFT"), ("DraftOk", "GRPC_DRAFT_OK"), ("DraftDeadline", "GRPC_DRAFT_DEADLINE"),
    ("DraftCancelled", "GRPC_DRAFT_CANCELLED"), ("DraftError", "GRPC_DRAFT_ERROR"),
    ("ProtoDecode", "GRPC_PROTO_DECODE"), ("ProtoEncode", "GRPC_PROTO_ENCODE"),
]

GRPC_SERVER = {
    "use std::str;\n":
        "use fang::{profile_grpc_enter, profile_grpc_span, GrpcPhase};\n"
        "use std::str;\n",
    "    fn check(&self) -> Result<(), Status> {\n"
    "        let now = Instant::try_now().map_err(|_| Status::Internal)?;\n"
    "        if now >= self.deadline { return Err(Status::DeadlineExceeded); }\n"
    "        if self.transport.is_cancelled() { return Err(Status::Cancelled); }":
        "    fn check(&self) -> Result<(), Status> {\n"
        "        let _profile = profile_grpc_span(GrpcPhase::Check, 0);\n"
        "        let now = match Instant::try_now() {\n"
        "            Ok(now) => now,\n"
        "            Err(_) => { drop(profile_grpc_span(GrpcPhase::ClockError, 0)); return Err(Status::Internal); }\n"
        "        };\n"
        "        if now >= self.deadline { drop(profile_grpc_span(GrpcPhase::DeadlineObserved, 0)); return Err(Status::DeadlineExceeded); }\n"
        "        if self.transport.is_cancelled() { drop(profile_grpc_span(GrpcPhase::CancelObserved, 0)); return Err(Status::Cancelled); }",
    "fn one_text<'a>(request: &'a Request, name: &[u8]) -> Result<Option<&'a str>, Status> {":
        "fn one_text<'a>(request: &'a Request, name: &[u8]) -> Result<Option<&'a str>, Status> {\n"
        "    let _profile = profile_grpc_span(GrpcPhase::HeaderCheck, 0);",
    "fn metadata(request: &Request, transport: &Http2Context) -> Result<Metadata, Status> {":
        "fn metadata(request: &Request, transport: &Http2Context) -> Result<Metadata, Status> {\n"
        "    let _profile = profile_grpc_span(GrpcPhase::Metadata, 0);",
    "        if custom_metadata_name(text) { result.add(text, value)?; }":
        "        if custom_metadata_name(text) {\n"
        "            let _profile = profile_grpc_span(GrpcPhase::MetadataField, 0);\n"
        "            result.add(text, value)?;\n"
        "        }",
    "fn grpc_reply(request: &Request, body: Vec<u8>, trailers: &StatusTrailers)\n"
    "    -> Result<Response, ApplicationError> {":
        "fn grpc_reply(request: &Request, body: Vec<u8>, trailers: &StatusTrailers)\n"
        "    -> Result<Response, ApplicationError> {\n"
        "    let _profile = profile_grpc_span(GrpcPhase::Draft, body.len());",
    "    Ok(response)\n}\n\nfn status_reply":
        "    let code = trailers.status();\n"
        "    let phase = if code == \"0\" { GrpcPhase::DraftOk }\n"
        "        else if code == \"4\" { GrpcPhase::DraftDeadline }\n"
        "        else if code == \"1\" { GrpcPhase::DraftCancelled }\n"
        "        else { GrpcPhase::DraftError };\n"
        "    drop(profile_grpc_span(phase, 0));\n"
        "    Ok(response)\n}\n\nfn status_reply",
    "fn unsupported_media() -> Result<Response, ApplicationError> {":
        "fn unsupported_media() -> Result<Response, ApplicationError> {\n"
        "    let _profile = profile_grpc_span(GrpcPhase::MediaReject, 0);",
    "fn call<'a>(request: &'a Request, transport: &'a Http2Context) -> Result<Call<'a>, Status> {":
        "fn call<'a>(request: &'a Request, transport: &'a Http2Context) -> Result<Call<'a>, Status> {\n"
        "    let _profile = profile_grpc_span(GrpcPhase::Admission, 0);",
    "    let budget = timeout_ns(one_text(request, b\"grpc-timeout\")?, SERVER_CAP_NS)?;":
        "    let timeout = one_text(request, b\"grpc-timeout\")?;\n"
        "    let budget = {\n"
        "        let _profile = profile_grpc_span(GrpcPhase::TimeoutParse, 0);\n"
        "        timeout_ns(timeout, SERVER_CAP_NS)?\n"
        "    };",
    "    let Some(transport) = request.http2_context() else { return unsupported_media(); };":
        "    let Some(transport) = request.http2_context() else { return unsupported_media(); };\n"
        "    let _grpc_context = profile_grpc_enter();\n"
        "    let _profile = profile_grpc_span(GrpcPhase::Dispatch, 0);",
    "        _ => return status_reply(request, Status::Unimplemented),":
        "        _ => { drop(profile_grpc_span(GrpcPhase::MethodReject, 0)); return status_reply(request, Status::Unimplemented); },",
    "    if transport.initial_header_bytes() > MAX_HEADER_BYTES {\n        return status_reply(request, Status::ResourceExhausted);\n    }":
        "    if transport.initial_header_bytes() > MAX_HEADER_BYTES {\n"
        "        drop(profile_grpc_span(GrpcPhase::HeaderBudgetReject, 0));\n"
        "        return status_reply(request, Status::ResourceExhausted);\n    }",
    "    let Some(entry) = methods.iter().find(|entry| entry.path == path) else {\n"
    "        return status_reply(request, Status::Unimplemented);\n    };":
        "    let entry = {\n"
        "        let _profile = profile_grpc_span(GrpcPhase::MethodLookup, 0);\n"
        "        methods.iter().find(|entry| entry.path == path)\n"
        "    };\n"
        "    let Some(entry) = entry else {\n"
        "        drop(profile_grpc_span(GrpcPhase::MethodReject, 0));\n"
        "        return status_reply(request, Status::Unimplemented);\n    };",
    "    let call = match call(request, transport) {\n        Ok(call) => call,\n        Err(status) => return status_reply(request, status),":
        "    let call = match call(request, transport) {\n        Ok(call) => call,\n"
        "        Err(status) => { drop(profile_grpc_span(GrpcPhase::AdmissionError, 0)); return status_reply(request, status); },",
    "    let payload = match decode_unary(request.body(), encoding) {\n        Ok(payload) => payload,\n        Err(status) => return status_reply(request, status),\n    };":
        "    let decoded = {\n"
        "        let _profile = profile_grpc_span(GrpcPhase::EnvelopeDecode, request.body().len());\n"
        "        decode_unary(request.body(), encoding)\n"
        "    };\n"
        "    let payload = match decoded {\n"
        "        Ok(payload) => { drop(profile_grpc_span(GrpcPhase::PayloadBorrow, payload.len())); payload },\n"
        "        Err(status) => { drop(profile_grpc_span(GrpcPhase::DecodeError, 0)); return status_reply(request, status); },\n"
        "    };",
    "    let result = (entry.handler)(&call, payload);":
        "    let result = {\n"
        "        let _profile = profile_grpc_span(GrpcPhase::Handler, 0);\n"
        "        (entry.handler)(&call, payload)\n"
        "    };",
    "        Ok(payload) => match encode_unary(&payload) {\n            Ok(body) => {\n":
        "        Ok(payload) => {\n"
        "            let encoded = {\n"
        "                let mut profile = profile_grpc_span(GrpcPhase::EnvelopeEncode, 0);\n"
        "                let encoded = encode_unary(&payload);\n"
        "                if let Ok(body) = &encoded { profile.set_bytes(body.len()); }\n"
        "                encoded\n"
        "            };\n"
        "            match encoded {\n"
        "            Ok(body) => {\n"
        "                drop(profile_grpc_span(GrpcPhase::EnvelopeCopy, payload.len()));\n",
    "            Err(status) => status_reply(request, status),\n        },":
        "            Err(status) => { drop(profile_grpc_span(GrpcPhase::EncodeError, 0)); status_reply(request, status) },\n            }\n        },",
}

GRPC_FIXTURE = {
    "use fang::{Http2Config, Http2Server};":
        "use fang::{Http2Config, Http2Server, profile_grpc_span, GrpcPhase};",
    "    let mut reader = Reader::new(payload).map_err(|_| Status::Internal)?;\n"
    "    let mut value = 0u32;\n"
    "    while let Some(field) = reader.next().map_err(|_| Status::Internal)? {\n"
    "        if field.number() == 1 { value = field.uint32().map_err(|_| Status::Internal)?; }\n"
    "    }\n"
    "    let mut writer = Writer::new();\n"
    "    writer.uint32(1, value).map_err(|_| Status::Internal)?;\n"
    "    Ok(writer.finish())":
        "    let value = {\n"
        "        let _profile = profile_grpc_span(GrpcPhase::ProtoDecode, payload.len());\n"
        "        let mut reader = Reader::new(payload).map_err(|_| Status::Internal)?;\n"
        "        let mut value = 0u32;\n"
        "        while let Some(field) = reader.next().map_err(|_| Status::Internal)? {\n"
        "            if field.number() == 1 { value = field.uint32().map_err(|_| Status::Internal)?; }\n"
        "        }\n        value\n"
        "    };\n"
        "    let mut profile = profile_grpc_span(GrpcPhase::ProtoEncode, 0);\n"
        "    let mut writer = Writer::new();\n"
        "    writer.uint32(1, value).map_err(|_| Status::Internal)?;\n"
        "    let encoded = writer.finish();\n"
        "    profile.set_bytes(encoded.len());\n"
        "    Ok(encoded)",
    "fn main() -> io::Result<()> {":
        "fn main() -> io::Result<()> {\n"
        "    let mut args = std::env::args();\n"
        "    let _ = args.next_bytes();\n"
        "    match args.next_bytes() {\n"
        "        None => fang::initialize_core_trace(),\n"
        '        Some(arg) if arg == b"--trace-all" => fang::initialize_core_trace_all(),\n'
        "        _ => return Err(io::ErrorKind::InvalidInput.into()),\n"
        "    }\n"
        "    if args.next_bytes().is_some() { return Err(io::ErrorKind::InvalidInput.into()); }",
    "        served\n    })\n}\n":
        "        served\n    })?;\n"
        "    fang::print_core_profile();\n"
        "    Ok(())\n}\n",
}


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"instrumentation anchor must match once: {old}")
    return text.replace(old, new)


MAX_TRACE_EVENTS = 65536
MAX_SAMPLE_RATE = 65536


def trace_config(sample_rate, capacity):
    if not 1 <= sample_rate <= MAX_SAMPLE_RATE or not 1 <= capacity <= MAX_TRACE_EVENTS:
        raise ValueError("trace rate and capacity must be in 1..65536")


def replace_mod_calls(text, original, replacement):
    # The reviewed lasting-registration variant adds exactly one additional MOD
    # callsite. Unexpected wrappers/anchors fail preparation instead of silently
    # creating incomplete call counters.
    lasting = "fn arm_lasting(&self, fd: RawFd, token: u64) -> io::Result<()> {" in text
    expected = 3 if lasting else 2
    if text.count(original) != expected:
        raise ValueError(f"expected {expected} exact epoll MOD callsites")
    return text.replace(original, replacement)


def readiness_anchor(text, original):
    # The lasting-registration implementation changes only the return type.
    legacy = "fn next(&self, timeout_ms: u32) -> io::Result<Option<u64>> {"
    lasting = "fn next(&self, timeout_ms: u32) -> io::Result<Option<(u32, u64)>> {"
    if original not in (legacy, lasting):
        raise ValueError("unsupported readiness instrumentation anchor")
    candidates = [anchor for anchor in (legacy, lasting) if anchor in text]
    if len(candidates) != 1 or text.count(candidates[0]) != 1:
        raise ValueError("expected exactly one supported readiness anchor")
    return candidates[0]


def number_spans(text):
    # Stage identifiers may contain a protocol number (H2). Always bind
    # every generated meter call to its fixed numeric vocabulary entry.
    return re.sub(r"profile_meter::span\(&crate::profile_meter::([A-Z][A-Z0-9_]*), ",
                  r"profile_meter::span(&crate::profile_meter::\1, crate::profile_meter::ID_\1, ", text)


# Fixed, all-event logical counters: no dynamic labels, no timestamps or heap
# accounting. These anchors are applied after existing TLS/HTTP transformations.
LOGICAL_NAMES = ("BUDGET_ACQUIRE", "BUDGET_REFUSE", "BUDGET_RELEASE",
                 "BUDGET_NOOP", "UNBUDGETED_NOOP", "UNBUDGETED_GROW",
                 "UNBUDGETED_DROP", "BODY_INITIAL_RESIZE", "BODY_GROW_RESIZE",
                 "CHUNK_GROWTH", "BODY_BUFFER_COPY", "SERIALIZED_OUTPUT", "SERIALIZED_BODY_COPY")

LOGICAL_COUNTERS = {
    "src/body_budget.rt": [
        ("        let mut left = self.left.lock().unwrap();\n"
         "        ledger::hold(&mut *left, held, bytes)",
         "        let mut left = self.left.lock().unwrap();\n"
         "        let (before, asked) = (*left, bytes - *held);\n"
         "        let taken = ledger::hold(&mut *left, held, bytes);\n"
         "        if taken { crate::profile_meter::LOGICAL_BUDGET_ACQUIRE.record(before, *left, asked); }\n"
         "        else { crate::profile_meter::LOGICAL_BUDGET_REFUSE.record(before, *left, asked); }\n"
         "        taken"),
        ("        if bytes <= self.bytes { return true; }\n"
         "        match self.budget {\n"
         "            Some(budget) => budget.take(&mut self.bytes, bytes),\n"
         "            None => { ledger::raise(&mut self.bytes, bytes); true }\n        }",
         "        let before = self.bytes;\n"
         "        if bytes <= self.bytes {\n"
         "            if self.budget.is_some() { crate::profile_meter::LOGICAL_BUDGET_NOOP.record(before, self.bytes, bytes); }\n"
         "            else { crate::profile_meter::LOGICAL_UNBUDGETED_NOOP.record(before, self.bytes, bytes); }\n"
         "            return true;\n        }\n"
         "        match self.budget {\n"
         "            Some(budget) => budget.take(&mut self.bytes, bytes),\n"
         "            None => {\n"
         "                ledger::raise(&mut self.bytes, bytes);\n"
         "                crate::profile_meter::LOGICAL_UNBUDGETED_GROW.record(before, self.bytes, self.bytes - before);\n"
         "                true\n            }\n        }"),
        ("        if let Some(budget) = self.budget {\n"
         "            let mut left = budget.left.lock().unwrap();\n"
         "            ledger::release(budget.capacity, &mut *left, &mut self.bytes);\n        }",
         "        if let Some(budget) = self.budget {\n"
         "            let mut left = budget.left.lock().unwrap();\n"
         "            let (before, held) = (*left, self.bytes);\n"
         "            ledger::release(budget.capacity, &mut *left, &mut self.bytes);\n"
         "            crate::profile_meter::LOGICAL_BUDGET_RELEASE.record(before, *left, held);\n"
         "        } else {\n"
         "            crate::profile_meter::LOGICAL_UNBUDGETED_DROP.record(self.bytes, 0, self.bytes);\n"
         "        }"),
    ],
    "src/lib.rt": [
        ("        if offset == request.body.len() { request.body.resize(length.min(2 * offset), 0); }",
         "        if offset == request.body.len() {\n"
         "            let before = request.body.len();\n"
         "            request.body.resize(length.min(2 * offset), 0);\n"
         "            let after = request.body.len();\n"
         "            crate::profile_meter::LOGICAL_BODY_GROW_RESIZE.record(before, after, after.saturating_sub(before));\n"
         "        }"),
        ("        let copied = buffered_body::copy_buffered(&input.bytes, &mut input.next, input.end, &mut request.body)?;\n",
         "        let copied = buffered_body::copy_buffered(&input.bytes, &mut input.next, input.end, &mut request.body)?;\n"
         "        crate::profile_meter::LOGICAL_BODY_BUFFER_COPY.record(0, copied, copied);\n"),
        ("    let mut chunks = protocol::Chunks::new(config.request_body_limit);",
         "    let mut chunks = protocol::Chunks::new(config.request_body_limit);\n"
         "    let mut logical_growth = crate::profile_meter::ChunkGrowth::new();"),
        ("                request.body.extend_from_bytes(&input.bytes[input.next..input.next + count]);",
         "                let before = request.body.len();\n"
         "                request.body.extend_from_bytes(&input.bytes[input.next..input.next + count]);\n"
         "                logical_growth.observe(before, request.body.len());"),
        ("            match chunks.push(byte, &mut request.body, config.request_body_limit) {",
         "            let before = request.body.len();\n"
         "            let decision = chunks.push(byte, &mut request.body, config.request_body_limit);\n"
         "            logical_growth.observe(before, request.body.len());\n"
         "            match decision {"),
    ],
    "src/protocol.rt": [
        ("        request.body.resize(length.min(BODY_LIMIT), 0);",
         "        let before = request.body.len();\n"
         "        request.body.resize(length.min(BODY_LIMIT), 0);\n"
         "        let after = request.body.len();\n"
         "        crate::profile_meter::LOGICAL_BODY_INITIAL_RESIZE.record(before, after, after.saturating_sub(before));"),
        ("    if payload { wire.extend_from_slice(body); }\n    Some(wire)",
         "    if payload {\n"
         "        let before = wire.len();\n"
         "        wire.extend_from_slice(body);\n"
         "        crate::profile_meter::LOGICAL_SERIALIZED_BODY_COPY.record(before, wire.len(), body.len());\n"
         "    }\n"
         "    crate::profile_meter::LOGICAL_SERIALIZED_OUTPUT.record(0, wire.len(), wire.len());\n    Some(wire)"),
    ],
}


def add_meter_proof_import(text):
    anchor = "from Rattle.core.specs.Lemmas.Auto use auto\n"
    return replace_once(text, anchor,
                        anchor + "pub from Rattle.core.specs.Lemmas.Auto use auto as profile_meter-accumulator-default_tactic\n")


def instrument_tls_provider(text):
    for old, new in TLS_PROVIDER.items():
        text = replace_once(text, old, new)
    for old, new, count in TLS_OUTCOMES:
        if text.count(old) != count:
            raise ValueError(f"expected exactly {count} TLS outcome anchors: {old}")
        text = text.replace(old, new)
    return text


def transform(root, sample_rate=16, capacity=16384):
    trace_config(sample_rate, capacity)
    stages = []
    for path, injections in INJECTIONS.items():
        source = root / path
        text = source.read_text()
        for anchor, stage, size in injections:
            if stage == "H2_HPACK_PUSH":
                # The single Rust-dialect caller has already been instrumented
                # by H2_SESSION. Preserve the historical numeric stage order
                # without inserting any effects into the checked decoder.
                stages.append(stage)
                continue
            if stage == "READINESS":
                anchor = readiness_anchor(text, anchor)
            if stage == "DISPATCH":
                anchor = dispatch_anchor(text, anchor)
            if stage in SPECIAL:
                replacement = SPECIAL[stage]
            else:
                indent = ("            " if stage == "POST_MIDDLEWARE" else "        " if path in
                          ("src/readiness.rt", "src/pool.rt", "src/body_budget.rt") or stage in
                          ("ROUTE_LOOKUP", "DISPATCH", "SOCKET_FILL") else "    ")
                replacement = anchor + f"\n{indent}let _profile = crate::profile_meter::span(&crate::profile_meter::{stage}, {size});"
            text = replace_mod_calls(text, anchor, replacement) if stage == "EPOLL_CTL_MOD" else replace_once(text, anchor, replacement)
            if stage not in stages:
                stages.append(stage)
        if path == "src/lib.rt":
            for old, new in TLS_CORE.items():
                text = replace_once(text, old, new)
        if path == "src/routing.rt":
            for old, new in HANDLERS.items():
                text = replace_once(text, old, new)
            stages.append("HANDLER")
        if path == "src/suspend.rt":
            for old, new in DEFERRED_CALLBACKS.items():
                text = replace_once(text, old, new)
            stages.append("DEFERRED_CALLBACK")
        if path == "src/http2_server.rt":
            for old, new in H2_SERVER.items():
                text = replace_once(text, old, new)
            stages.extend(H2_SERVER_STAGES)
        if path == "src/http2_session.rt":
            for old, new in H2_SESSION.items():
                text = replace_once(text, old, new)
            stages.extend(H2_SESSION_STAGES)
        if path == "src/websocket.rt":
            for old, new in WS_SESSION.items():
                text = replace_once(text, old, new)
            stages.extend(WS_SESSION_STAGES)
        if path == "src/pool.rt":
            for old, new in deferred_layout(text).items():
                text = replace_once(text, old, new)
            stages.append("DEFERRED_WAIT")
            for old, new in WS_POOL.items():
                text = replace_once(text, old, new)
            stages.extend(WS_POOL_STAGES)
            for old, new in TAIL_HANDOFFS.items():
                text = replace_once(text, old, new)
            # A registration turn can change for one live connection. Keep a
            # distinct process-local generation only in this instrumented copy.
            text = replace_once(text, "    served: usize,\n    registered: bool,",
                                "    served: usize,\n    registered: bool,\n    profile_generation: Option<u64>,")
            text = replace_once(text, "Connection { stream, peer, since: now, served: 0, registered: false,",
                                "Connection { stream, peer, since: now, served: 0, registered: false, "
                                "profile_generation: crate::profile_meter::next_generation(),")
            text = replace_once(text, "if lease.connection.session.is_some() { return self.serve_websocket(lease, input); }",
                                "if lease.connection.session.is_some() { return self.serve_websocket(lease, input); }\n"
                                "        let _context = crate::profile_meter::enter(lease.index, lease.connection.profile_generation, "
                                "lease.connection.served.saturating_add(1));")
        for old, new in LOGICAL_COUNTERS.get(path, []):
            text = replace_once(text, old, new)
        text = instrument_wait_operations(text, path)
        # Every span has a fixed numeric vocabulary entry in the isolated copy.
        text = number_spans(text)
        source.write_text(text)

    stages.extend(name for _, name in TLS_STAGES)
    stages.extend(name for _, name in GRPC_STAGES)
    # Append only. Existing stage IDs are part of the stored trace format.
    stages.extend(name for operations in WAIT_OPERATIONS.values() for name, _ in operations)
    stages.append("TIMER_RESUME_DROP")
    provider = root / "packages/fang-https-openssl/src/lib.rt"
    provider.write_text(instrument_tls_provider(provider.read_text()))

    grpc = root / "packages/fang-grpc/server/src/lib.rt"
    text = grpc.read_text()
    for old, new in GRPC_SERVER.items():
        text = replace_once(text, old, new)
    grpc.write_text(text)
    grpc_fixture = root / "packages/fang-grpc/server/tests/fixture.rt"
    text = grpc_fixture.read_text()
    for old, new in GRPC_FIXTURE.items():
        text = replace_once(text, old, new)
    grpc_fixture.write_text(text)

    # Static meters evaluate Mutex::new from the pinned standard library.
    # This requests dependency codegen interfaces for constant evaluation only.
    # The ordinary BUILD and all proof checks stay unchanged.
    build = root / "BUILD.bazel"
    build.write_text(replace_once(build.read_text(), '    name = "fang",\n',
                                  '    name = "fang",\n    const_eval = True,\n'))

    # Reuse the canonical meter implementation in the isolated Fang module.
    native = root / "tools/fang-prof"
    meter_source = (native / "src/lib.rt").read_text()
    steps = root / "src/profile_meter/accumulator.rt"
    steps.parent.mkdir()
    steps.write_bytes((native / "src/accumulator.rt").read_bytes())
    proofs = root / "proofs/Lib.antt"
    # AnTT imports must precede declarations, including proof definitions.
    proofs.write_text(add_meter_proof_import(proofs.read_text()))
    meter_source = replace_once(meter_source, "#![dialect(Rust)]\n\n", "")
    meter_source += "\n" + "\n".join(f"pub(super) static {name}: Meter = Meter::new();" for name in stages)
    meter_source += "\n" + "\n".join(f"pub(super) const ID_{name}: usize = {index};" for index, name in enumerate(stages))
    meter_source += f"\nconst TRACE_RATE: usize = {sample_rate};\nconst TRACE_CAPACITY: usize = {capacity};\n"
    meter_source += (root / "tools/fang-prof/core_trace.rt").read_text()
    meter_source += "\n" + "\n".join(f"pub(super) static LOGICAL_{name}: LogicalCounter = LogicalCounter::new();" for name in LOGICAL_NAMES) + "\n"
    meter_source += (root / "tools/fang-prof/logical_counts.rt").read_text()
    meter_source += "\npub enum TlsPhase {\n" + "\n".join(f"    {variant}," for variant, _ in TLS_STAGES) + "\n}\n"
    meter_source += """
// Exported only by the generated archive; no production Fang API change.
pub struct TlsScope { scope: Scope }

impl TlsScope {
    pub fn set_bytes(&mut self, bytes: usize) { self.scope.bytes = bytes; }
}

pub fn profile_tls_span(phase: TlsPhase, bytes: usize) -> TlsScope {
    let scope = match phase {
"""
    meter_source += "\n".join(f"        TlsPhase::{variant} => span(&{name}, ID_{name}, bytes)," for variant, name in TLS_STAGES)
    meter_source += "\n    };\n    TlsScope { scope }\n}\n"
    meter_source += "\npub enum GrpcPhase {\n" + "\n".join(f"    {variant}," for variant, _ in GRPC_STAGES) + "\n}\n"
    meter_source += """
// No RPC measurement is attributed outside a known, generated H2 call context.
pub struct GrpcScope { scope: Option<Scope> }

impl GrpcScope {
    pub fn set_bytes(&mut self, bytes: usize) {
        if let Some(scope) = &mut self.scope { scope.bytes = bytes; }
    }
}

pub fn profile_grpc_span(phase: GrpcPhase, bytes: usize) -> GrpcScope {
    if !in_grpc_context() { return GrpcScope { scope: None }; }
    let scope = match phase {
"""
    meter_source += "\n".join(f"        GrpcPhase::{variant} => span(&{name}, ID_{name}, bytes)," for variant, name in GRPC_STAGES)
    meter_source += "\n    };\n    GrpcScope { scope: Some(scope) }\n}\n"


    meter_source += """
pub(super) struct Scope {
    meter: &'static Meter,
    sample: Option<Sample<'static>>,
    bytes: usize,
    stage: usize,
    trace: Option<TraceStart>,
    completion: Completion,
}

pub(super) fn span(meter: &'static Meter, stage: usize, bytes: usize) -> Scope {
    let sample = meter.begin();
    let trace = begin_trace(sample.ticket);
    Scope { meter, sample: Some(sample), bytes, stage, trace, completion: Completion::Unspecified }
}

impl Scope {
    pub(super) fn set_completion(&mut self, completion: Completion) { self.completion = completion; }
}

impl Drop for Scope {
    fn drop(&mut self) {
        let selected = self.sample.as_ref().map_or(false, |sample| sample.selected);
        let end = if selected || self.trace.is_some() { Instant::try_now().ok() } else { None };
        if let Some(sample) = self.sample.take() { self.meter.finish_at(sample, self.bytes, end); }
        if let Some(trace) = self.trace.take() { finish_trace(self.stage, trace, end, self.bytes, self.completion); }
    }
}

fn print_meter(name: &str, meter: &Meter) {
    let v = meter.totals();
    println!("CORE_STAGE {} {} {} {} {} {} {} {}", name, v.calls, v.selected,
        v.measured, v.missing_clock, v.total_ns, v.max_ns, v.observed_bytes);
}

pub fn profile_deferred_publications() -> usize { DEFERRED_PUBLICATIONS.load(Ordering::Acquire) }

pub fn print_core_profile() {
"""
    meter_source += "\n".join(f'    print_meter("{name.lower()}", &{name});' for name in stages) + "\n"
    meter_source += "\n".join(f'    println!("TRACE_STAGE {index} {name.lower()}");' for index, name in enumerate(stages))
    meter_source += "\n" + "\n".join(f'    LOGICAL_{name}.report("{name.lower()}");' for name in LOGICAL_NAMES)
    meter_source += "\n    print_trace();\n}\n"
    (root / "src/profile_meter.rt").write_text(meter_source)
    lib = root / "src/lib.rt"
    lib.write_text(replace_once(lib.read_text(), "mod pool;\n", "mod pool;\nmod profile_meter;\npub use crate::profile_meter::{initialize_core_trace, initialize_core_trace_all, profile_deferred_publications, profile_budget_totals, print_core_profile, profile_tls_connection_id, profile_tls_enter, profile_tls_span, TlsPhase, TlsScope, TlsContext, profile_grpc_enter, profile_grpc_span, GrpcPhase, GrpcScope, GrpcContext};\n"))
    fixture = root / "tools/fang-prof/fixture.rt"
    fixture_text = replace_once(fixture.read_text(), "    let instrument = match args.next_bytes() {",
                                "    let mut trace_all = false;\n    let instrument = match args.next_bytes() {")
    fixture_text = replace_once(fixture_text, '        Some(arg) if arg == b"--instrument" => true,',
                                '        Some(arg) if arg == b"--instrument" => true,\n'
                                '        Some(arg) if arg == b"--trace-all" => { trace_all = true; false },')
    fixture_text = replace_once(fixture_text, "    if args.next_bytes().is_some() { return Err(io::ErrorKind::InvalidInput.into()); }",
                                "    if args.next_bytes().is_some() { return Err(io::ErrorKind::InvalidInput.into()); }\n"
                                "    if trace_all { fang::initialize_core_trace_all(); } else { fang::initialize_core_trace(); }")
    fixture_text = replace_once(fixture_text, "0usize.to_le_bytes().to_vec()", "fang::profile_deferred_publications().to_le_bytes().to_vec()")
    fixture_text = replace_once(fixture_text, "let (acquired, released) = (0usize, 0usize);", "let (acquired, released) = fang::profile_budget_totals();")
    fixture.write_text(replace_once(fixture_text, '    Ok(())\n}\n', '    fang::print_core_profile();\n    Ok(())\n}\n'))
    # Use the canonical independent H2 consumer fixture. Only the archived
    # instrumented copy gains a trace selector/export; baseline is unmodified.
    h2 = root / "tests/consumer/http2_fixture.rt"
    h2_text = replace_once(h2.read_text(), "fn main() -> io::Result<()> {",
                           "fn main() -> io::Result<()> {\n"
                           "    let mut args = std::env::args();\n"
                           "    let _ = args.next_bytes();\n"
                           "    match args.next_bytes() {\n"
                           "        None => fang::initialize_core_trace(),\n"
                           '        Some(arg) if arg == b"--trace-all" => fang::initialize_core_trace_all(),\n'
                           "        _ => return Err(io::ErrorKind::InvalidInput.into()),\n"
                           "    }\n"
                           "    if args.next_bytes().is_some() { return Err(io::ErrorKind::InvalidInput.into()); }")
    h2.write_text(replace_once(h2_text, "        served\n    })\n}\n",
                               "        served\n    })?;\n    fang::print_core_profile();\n    Ok(())\n}\n"))
    # The canonical TLS fixture gets only a trace selector/export in the archive.
    tls = root / "packages/fang-https-openssl/tests/fixture.rt"
    tls_text = replace_once(tls.read_text(),
                            "    if count == 0 || count > 100 || args.next_bytes().is_some()",
                            "    let trace_all = match args.next_bytes() {\n"
                            "        None => false,\n"
                            '        Some(arg) if arg == b"--trace-all" => true,\n'
                            "        _ => return Err(io::ErrorKind::InvalidInput.into()),\n"
                            "    };\n"
                            "    if trace_all { fang::initialize_core_trace_all(); } else { fang::initialize_core_trace(); }\n"
                            "    if count == 0 || count > 100 || args.next_bytes().is_some()")
    tls_text = replace_once(tls_text, "        return thread::scope(|scope| {",
                            "        let result = thread::scope(|scope| {")
    tls_text = replace_once(tls_text, "            Ok(())\n        });\n    }\n    thread::scope(|scope| {",
                            "            Ok(())\n        });\n"
                            "        drop(router);\n        drop(server);\n"
                            "        fang::print_core_profile();\n"
                            "        return result;\n"
                            "    }\n    let result = thread::scope(|scope| {")
    tls.write_text(replace_once(tls_text, "        b.join().unwrap()\n    })?;\n",
                                "        b.join().unwrap()\n    });\n"
                                "    drop(router);\n    drop(server);\n"
                                "    fang::print_core_profile();\n"
                                "    result?;\n"))




def materialize(source, destination, sample_rate=16, capacity=16384):
    trace_config(sample_rate, capacity)
    destination.mkdir(parents=False, exist_ok=False)
    with subprocess.Popen(["git", "-C", str(source), "archive", "--format=tar", "HEAD"],
                          stdout=subprocess.PIPE) as archive:
        with tarfile.open(fileobj=archive.stdout, mode="r|") as tar:
            tar.extractall(destination, filter="data")
        if archive.wait():
            raise RuntimeError("git archive failed")
    transform(destination, sample_rate, capacity)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--sample-rate", type=int, default=16)
    parser.add_argument("--trace-capacity", type=int, default=16384)
    args = parser.parse_args()
    materialize(args.source.resolve(), args.destination.resolve(), args.sample_rate, args.trace_capacity)


if __name__ == "__main__":
    main()
