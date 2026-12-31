# Authenticate a Fang route

Use this optional, experimental module to parse one Authorization field,
call an application verifier and pass a typed identity to a contextual
handler. Fang core does not depend on the adapter. There is no password
hashing, secret comparison, JWT validation, database or cryptography in
the library.

## Wire a protected route

The [complete application](example/roles.rt) uses separate Bearer and
Basic route groups. A reader can see their profile. An editor can also
submit an edit. The example uses only public fixture labels with
`fang::testing::exchange` and never starts a listener. Replace its entire
`check` function before connecting to real clients.

```rust
use fang::{ApplicationError, Request, RequestValues, Response};
use fang_auth::{Scheme, authenticate, identity, require};

fn bearer(request: &Request, values: &mut RequestValues)
    -> Result<Option<Response>, ApplicationError> {
    authenticate(request, values, Scheme::Bearer, check)
}

fn profile(_: &Request, values: &mut RequestValues) -> Result<Response, ApplicationError> {
    let user = identity::<User>(values)?;
    Response::text(&format!("user {}", user.id))
}

fn edit(_: &Request, values: &mut RequestValues) -> Result<Response, ApplicationError> {
    let editor = require::<User>(values, can_edit)?;
    Response::text(&format!("editor {}", editor.id))
}
```

Install `bearer` as a `ContextLayer` pre-handler on the protected group.
Return its result directly and propagate role checks with `?`. Middleware
applies to matched contextual routes. Keep route misses, CORS preflight
and public routes under explicit application policy.

The application implements
`fn check(Credentials<'_>) -> Result<Option<User>, Unavailable>` and
`fn can_edit(&User) -> bool`. Use a small owned user type meeting
`Any + Drop + 'static`. Store a verified identifier and roles, never
credentials. The library stores one boxed principal in a private request
slot. A second gate fails before invoking its verifier, even if it uses
a different type. Use one application type for related claims.
An ordinary value of the same user type cannot substitute for that wrapper.

| Condition | Default Fang response |
| --- | --- |
| Missing, duplicate, malformed, wrong scheme or rejected with `Ok(None)` | 401 and the selected scheme's `WWW-Authenticate` challenge with fixed realm `application` |
| Verifier returns `Err(Unavailable)` | 503, handler skipped |
| Verifier returns `Ok(Some(user))` | Continue with that identity |
| `require` rejects the authenticated user | 403, no challenge |
| Missing or wrong identity type, repeated gate or full context | 500, access denied |

These outcomes use [HTTP challenge semantics](https://www.rfc-editor.org/rfc/rfc9110#section-11.3).
Fang can reject malformed HTTP earlier. Custom error handlers and post-handlers
must preserve denial and the required challenge. The adapter does not log,
does not format credential objects and never includes verifier diagnostics in
a response. The application owns the behavior of its callbacks.

## Accepted credentials

* Select exactly one scheme per gate. Match the scheme case-insensitively
  followed by 1–8 ASCII spaces. Fang supplies field values after HTTP
  whitespace processing. Reject multiple fields, comma lists, embedded tabs
  and wrong schemes. No query, body or cookie fallback.
* [Bearer](https://www.rfc-editor.org/rfc/rfc6750#section-2.1) accepts 1–1,024
  bytes including any final equals signs. At least one ASCII letter, digit
  or character from `-._~+/` must precede padding. The verifier receives
  the literal token bytes. Parsing does not establish token validity.
* [Basic](https://www.rfc-editor.org/rfc/rfc7617#section-2) supports a
  printable-ASCII subset. Require canonical standard
  [Base64](https://www.rfc-editor.org/rfc/rfc4648#section-3.5) up to 516
  bytes with required padding and zero unused bits. Split the decoded bytes
  at the first colon. The username is 1–128 bytes and the password is
  1–256 bytes. Additional colons and spaces belong to the password. Reject
  controls, non-ASCII input and empty parts. There is no normalization.
* Credentials are borrowed for one synchronous check. The original
  Authorization field remains in the request throughout its lifetime.

## Extract Basic credentials before a transfer

`with_basic` accepts a complete Fang request without a context slot.
The [application example](example/roles.rt) uses the same verifier in
`authenticate` and a standalone callback. Pass an owned decision out of
the callback and choose the response in the application.

```rust
use fang_auth::{BasicProfile, Credentials, GIT_BASIC_BYTES, with_basic};

let mut scratch = [0; GIT_BASIC_BYTES];
let decision = with_basic(request, BasicProfile::Git, &mut scratch, |username, password| {
    check(Credentials::Basic { username, password })
});
```

The application profile uses `BASIC_BYTES` (385) and the existing Basic
limits. The Git profile uses `GIT_BASIC_BYTES` (96), one ASCII space and
at most 128 encoded bytes. Both require the printable credentials described
above. The outer result distinguishes `Missing`, `Repeated`, `Malformed`
and `ScratchTooSmall`. The latter signals an application configuration
error. An `Ok` contains the verifier's own decision, including refusals
and outages. The extractor sets no challenge and grants no permissions.

Use fresh scratch for each check. Only the profile-sized prefix is used.
The extractor overwrites that prefix with zeros on ordinary return,
including partial decoding, verification failure and short storage (in
which case it clears the available bytes). This is an observable buffer
postcondition. It provides no guarantee about compiler temporaries,
registers or process termination. The caller can apply its own approved
cleansing primitive immediately after the call. Avoid copying credentials
or retaining them while waiting for an upload.

The [Git consumer](../fang-git-http/tests/fixture.rt) checks the request
before staging and checks it again before starting Git. It selects a
Git-specific 401 challenge for invalid credentials, 403 for insufficient
rights and 503 for verifier outages. Its role labels are synthetic. The
[Debian measurements](../../benchmarks/optional/http-components.md#headers-and-basic-authentication)
compare CPU and heap requests for both Basic profiles on valid and rejected
headers. The [fixture](../../benchmarks/request-input/README.md) starts
after HTTP parsing and excludes account lookup and challenge generation.

## Deployment boundary

Protect credentials with TLS and restrict direct backend access when a
trusted proxy terminates TLS. Ensure every intermediary preserves or rejects
duplicate Authorization fields. Keep request headers, decoded passwords,
tokens and verifier errors out of logs, traces and diagnostics. Bound
verification work and implement rate limits, expiry, revocation and role
assignment in the application.

The [pinned Rattle byte comparison](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/core/src/slice/comparing.rt)
specifies equality without a timing guarantee. Never use ordinary slice
equality to verify real secrets or rely on a hand-written loop surviving
optimization. Delegate checks to an approved provider for the selected
credential format. The existing [opaque API token module](../fang-api-auth/README.md)
is one separate profile. No dependency on that module is required.

## Run on hosted Linux

Use Bazel 9.3.1 and the pinned Rattle checkout in `MODULE.bazel`. From this
directory with `RATTLE_WORKSPACE` set to the compiler's Bazel module, run

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:fang_auth //:roles
bazel test --override_module="rattle=$RATTLE_WORKSPACE" --test_output=errors //:auth_test
./bazel-bin/roles
```

The [tests](src/tests.rt) exercise byte classes, canonical padding, size
limits, duplicates, verifier failures and missing middleware. The example
compares complete HTTP responses for both roles and schemes, including
denials. Hosted results remain pending. No timing or authentication
correctness theorem is claimed.
