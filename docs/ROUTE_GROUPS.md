# Middleware order in route groups

Fang executes middleware sequentially from outer global handlers down to nested group and route-specific callbacks. This guide references [tests/consumer/group_example.rt](../tests/consumer/group_example.rt) as its executable baseline.

## Middleware hierarchy

For the unmounted `RouterBuilder`/`RouteGroup` registrations in this example, legacy middleware callbacks can be attached at four levels:

1. **Global middleware**: Configured during `RouterBuilder::new(&[global_middleware])`. Runs on matched routes registered with the router.
2. **Outer group middleware**: Defined on a `RouteGroup::new(b"/prefix", &[outer_middleware])`. Runs for matched routes registered through that group, not every route sharing the same literal prefix.
3. **Nested group middleware**: Attached via `group.nested(b"/subpath", &[nested_middleware])`. Runs for matched routes registered through the nested group, after its inherited outer group middleware.
4. **Route-level middleware**: Passed directly to `builder.add_group_pattern(&group, b"GET", b"/pattern", handler, &[route_middleware])`. Runs after all enclosing group middleware immediately before the route handler.

## Execution flow table

The following table traces request execution across middleware layers for both a normal request and early-response short-circuiting:

| Scenario | Global | Outer Group | Nested Group | Route Middleware | Route Handler | Response Source |
| --- | --- | --- | --- | --- | --- | --- |
| **Normal Request** | Executes (`Ok(None)`) | Executes (`Ok(None)`) | Executes (`Ok(None)`) | Executes (`Ok(None)`) | Executes | Route Handler |
| **Early Response at Global** | Returns `Ok(Some(res))` | Skipped | Skipped | Skipped | Skipped | Global Middleware |
| **Early Response at Outer** | Executes (`Ok(None)`) | Returns `Ok(Some(res))` | Skipped | Skipped | Skipped | Outer Group Middleware |
| **Early Response at Nested** | Executes (`Ok(None)`) | Executes (`Ok(None)`) | Returns `Ok(Some(res))` | Skipped | Skipped | Nested Group Middleware |
| **Early Response at Route** | Executes (`Ok(None)`) | Executes (`Ok(None)`) | Executes (`Ok(None)`) | Returns `Ok(Some(res))` | Skipped | Route Middleware |

## Early responses and short-circuiting

- **Short-circuiting**: If any middleware layer returns `Ok(Some(response))`, subsequent pre-handlers and the route handler are skipped. The table above describes pre-handlers only.
- **Error handling**: In this legacy `RequestError` example, returning `Err(RequestError)` from middleware or the handler halts processing and sends the fixed redacted 500 response. Configurable error policies and typed `ApplicationError` callbacks use the separately documented [error contract](DESIGN.md#middleware-and-error-handling-implemented-api-not-stable).
- **Unmatched requests**: A path miss (404) or method mismatch (405) does not enter any middleware, including global middleware. The legacy example checks both responses; a matching path alone does not enter the chain.

## Contextual post-handlers

The legacy callbacks in `group_example.rt` do not register posts. For matched contextual routes, a `ContextLayer` can have a pre-handler and a post-handler. The scoped fixture uses `RouteGroup::with_layers` and `RouterBuilder::add_group_pattern_with_layers`; within each scope, legacy pre-handlers precede contextual layers. The layer is entered before its pre-handler runs. After a successful handler response or an early response, posts of entered layers run in reverse entry order, including the layer that produced the early response. Later unentered layers do not run posts. For example, with posts on four entered contextual layers, a normal response unwinds route, nested, outer, then global; an early response from the outer layer unwinds outer then global. These examples assume all named layers have posts and their pre-handlers have entered, not that the legacy callbacks in the table have posts.

A pre-handler or handler error skips posts. A post error discards the response draft and skips the remaining posts. The [context loopback example](../tests/consumer/context_loopback.rt) exercises normal reverse post order, early responses, failures and unmatched requests. See [scoped middleware and configurable errors](DESIGN.md#scoped-middleware-and-configurable-errors-implemented-hosted-verification-passed) for the full unstable contract.

## Mounted router modules

A route registered through `App::mount` or nested `Routes::mount` can add middleware scopes between the application's router-wide callbacks and the module's groups or route callbacks. The matched route enters application-wide callbacks, mount layers, module layers, then the module's groups and route callbacks; nested modules repeat the order from the outside in. Entered contextual posts still unwind in reverse. The four-level table above covers the unmounted legacy example only.

For a matched mounted route, the nearest configured module callback-error policy for that route (inherited through enclosing modules if needed, otherwise the application's policy) handles failures in any of that request's callbacks, including application-wide or mount callbacks. Path and method misses remain application-wide policies and do not enter route middleware. See [composing an application from modules](DESIGN.md#composing-an-application-from-modules) and the [composition consumer](../tests/consumer/compose_example.rt) for the full unstable composition contract and executable examples.
