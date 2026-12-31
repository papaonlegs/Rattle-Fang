# SQL adapter comparison

The [pinned fixtures](../../packages/fang-sql/mysql/README.md) ran
sequentially on loopback on a Debian 13 VM, eight logical CPUs,
AMD Ryzen 7 5825U. See the [inventory](runs.csv) for the source revision
and toolchain. The Bazel target used the isolated OpenSSL provider.
Both servers reported the expected version and negotiated TLS.
CRUD, parameter binding, typed NULLs, binary data, commit and rollback
passed against both engines.

Each row below gives the median of four round means. Order alternated.
The [raw totals](mysql.csv) include counts and nanoseconds. Each round
uses 8,192 render operations and 32 executions per arm.

| Engine version | Plan | Render ns/op | Execute µs/op |
| --- | --- | ---: | ---: |
| 8.4.13 | manual | 32.2 | 447.2 |
| 8.4.13 | generated | 192.2 | 459.9 |
| 11.8.10 | manual | 34.1 | 413.5 |
| 11.8.10 | generated | 213.0 | 419.2 |

The manual arm builds owned SQL from a constant and a parameter vector.
The generated arm renders an existing statement tree. Both check SQL
bytes and all descriptors. This fixed manual statement was faster
to construct. The table measures elapsed time. Execution reuses
a pre-rendered plan over an existing connection, checks the same row
and includes TLS and server time. Four rounds on one query cannot
establish a general execution penalty. Keep rendering outside a loop
when a statement can be reused unchanged.
