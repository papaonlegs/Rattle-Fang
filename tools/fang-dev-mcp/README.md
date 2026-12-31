# Local Fang development catalog

Use the [optional server](../../packages/fang-mcp/README.md) to inspect a
curated snapshot of public examples, API and evidence links. The executable
prints its ephemeral IPv4 loopback address. Connect an HTTP client to
`/mcp` there without a token or Origin header. Keep it local.

- Ask `fang_example` for `app`, `json` or `middleware`.
- Use `fang_evidence` to inspect separate revisions for the package run
  and a historical AnTT verdict, including the boundary of the decimal
  length decoder's contract.
- Read `fang://docs/index` and `fang://api/routes` for the pinned references.
- Request `review_contract` with a handler description for a review prompt.

The catalog does not inspect a live checkout, fetch external content,
read credentials, start commands or write files. The links describe the
documented revision. They make no claims about newer builds.

On hosted Linux, build `//:dev_mcp` in this module with the pinned Rattle
override. Run `timeout 90s python3 -I client.py ./bazel-bin/dev_mcp` to exercise the
adapter against an independent HTTP client with synthetic input.


The client includes malformed JSON, ambiguous and out-of-range IDs, invalid
metadata, mismatched and repeated HTTP fields, byte-boundary strings, error
redaction and a final successful ping. The separate [package fixtures](../../packages/fang-mcp/src/tests.rt)
exercise principal changes, active grant revocation, cancellation and overload.
No test-only access controls or blocking callbacks are exposed by this executable.
