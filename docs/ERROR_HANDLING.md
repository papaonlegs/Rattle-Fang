# Choosing between HTTP statuses and application errors

Fang provides typed application errors (`ApplicationError`) alongside explicit HTTP responses (`Response::new`). Return a typed error for a fixed redacted default response, or construct a response when the application must choose the body or headers. The table and wire examples describe ordinary HTTP/1 one-shot responses without a custom error policy or security middleware. They are based on the [protocol tests](../src/protocol.rt) and [application loopback consumer](../tests/consumer/app_loopback.rt).

## Error decision matrix

| Error scenario | Preferred API | Returned Status | Wire Response Body & Redaction |
| --- | --- | ---: | --- |
| **Expected client error** (e.g. invalid parameter) | `ApplicationError::BadRequest` | 400 | `Bad Request\n` (Redacted phrase; input details hidden) |
| **Forbidden** (the application denies access) | `ApplicationError::Forbidden` | 403 | `Forbidden\n` |
| **Resource not found** | `ApplicationError::NotFound` | 404 | `Not Found\n` |
| **State conflict** | `ApplicationError::Conflict` | 409 | `Conflict\n` |
| **Unprocessable payload** | `ApplicationError::UnprocessableContent` | 422 | `Unprocessable Content\n` |
| **Rate limit exceeded** | `ApplicationError::TooManyRequests` | 429 | `Too Many Requests\n` |
| **Recoverable internal failure** | `ApplicationError::Internal` | 500 | `Internal Server Error\n` (Fully redacted) |
| **Service unavailable** | `ApplicationError::ServiceUnavailable` | 503 | `Service Unavailable\n` |
| **Authentication challenge** | `Response::new(Status::Unauthorized, ...)` | 401 | Custom body + application-supplied `WWW-Authenticate` header |

## Client errors vs. internal failures

### Expected client error (400 Bad Request)

When a handler rejects invalid parameters or invalid application input, return a typed `ApplicationError::BadRequest`:

```rust
use fang::{ApplicationError, Request, RequestValues, Response};

fn handle(_: &Request, _: &mut RequestValues) -> Result<Response, ApplicationError> {
    Err(ApplicationError::BadRequest)
}
```

**Wire response**:

```http
HTTP/1.1 400 Bad Request
Connection: close
Content-Length: 12

Bad Request
```

### Internal failure (500 Internal Server Error)

When a recoverable internal operation fails unexpectedly, such as a database call, map its error to `ApplicationError::Internal`:

```rust
use fang::{ApplicationError, Request, RequestValues, Response};

fn handle(_: &Request, _: &mut RequestValues) -> Result<Response, ApplicationError> {
    Err(ApplicationError::Internal)
}
```

**Wire response**:

```http
HTTP/1.1 500 Internal Server Error
Connection: close
Content-Length: 22

Internal Server Error
```

## Error redaction and security

Default `ApplicationError` responses use the fixed reason phrase plus a newline, without echoing diagnostics, request targets, query parameters or application data. They do not add `Content-Type`. The displayed status uses the request HTTP version; `HEAD` omits both body and `Content-Length`. The fixed 429 and 503 do not add `Retry-After`. A legacy `RequestError` label maps to a redacted 500. A panic aborts the process and does not produce an HTTP 500 response. A typed `NotFound` is a callback error, not a router path miss.

An application can separately map an internal error to a reviewed code and send it to a private writer with the optional [application logger](../packages/fang-log/README.md). Keep the original error text and request data out of both the diagnostic and the HTTP response.

Applications can [configure error policies](DESIGN.md#scoped-middleware-and-configurable-errors-implemented-hosted-verification-passed) to edit the stock draft; application-authored content and headers are the application's responsibility. Parser errors and I/O failures follow the transport's own rules.

Response constructors and metadata helpers reject invalid or oversized input; handle their return values explicitly. A matched response that exceeds the server's configured response-body cap becomes a fixed redacted 500. Invalid or oversized custom error-policy drafts also become fixed 500 responses.

## 401 Unauthorized and WWW-Authenticate challenges

`ApplicationError` does not include a 401 variant because HTTP requires a `WWW-Authenticate` challenge header (such as `Basic` or `Bearer`) for 401 responses. Because Fang cannot infer the application's authentication scheme, the application handler or authentication middleware must supply the challenge explicitly.

For a request that the application has decided to challenge, return an early response from contextual middleware. The [loopback consumer](../tests/consumer/app_loopback.rt) uses this exact empty-body challenge and verifies the handler is skipped. It is not an authentication implementation: the application must decide whether credentials are valid.

```rust
use fang::{ApplicationError, Request, RequestValues, Response, Status};

fn challenge(_: &Request, _: &mut RequestValues) -> Result<Option<Response>, ApplicationError> {
    let mut response = Response::new(Status::Unauthorized, Vec::new())
        .ok_or(ApplicationError::Internal)?;
    response.add_header(b"WWW-Authenticate", b"Bearer")
        .map_err(|_| ApplicationError::Internal)?;
    Ok(Some(response))
}
```

**Wire response**:

```http
HTTP/1.0 401 Unauthorized
Connection: close
WWW-Authenticate: Bearer
Content-Length: 0

```
