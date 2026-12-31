# Ordinary path with streaming support compiled in

[Version 1 budget run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52798678791/job/163430233557)
on the optimized proof-enabled benchmark server. The base is
[the revision after #738](https://github.com/hvckfy/Rattle-Fang/commit/b85b9e02e0e158dd7e474c5dfc42501317af194a).
The candidate includes the streaming and JSON changes before the later
HTTP/2 admission merge. The workflow records both exact inputs.

| Workload | Metric | Base | Candidate | Budget |
| --- | --- | ---: | ---: | ---: |
| plaintext | 64-byte code lines | 524 | 529 | 550 |
| plaintext | Instructions | 7,647 | 7,682 | 8,100 |
| plaintext | Deepest stack, bytes | 9,768 | 9,848 | 9,900 |
| json | 64-byte code lines | 552 | 561 | 585 |
| json | Instructions | 8,245 | 8,280 | 8,700 |
| json | Deepest stack, bytes | 9,920 | 9,984 | 10,050 |

Both routes fit the existing limits. The recorded path adds 35 instructions
to each case. The estimated stack is 52 bytes below the plaintext limit and
66 below the JSON limit. Recheck the stack after any further response layout
changes. The router dispatch frame increased from 1,168 to 1,200 bytes.
These are [code and stack observations](../../tools/hot-path/README.md).
They cannot establish unchanged throughput or tail latency.
