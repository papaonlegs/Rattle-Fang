# JSON string work

This diagnostic for [#817](https://github.com/hvckfy/Rattle-Fang/issues/817)
separates two changes on the same synthetic pages:

- **Scan.** The parser passes a string that nobody reads with a
  [proven byte scan](../../docs/GUARANTEES.md#json-strings-that-nobody-reads)
  instead of a walk over whole characters. The two builds share
  [main.rt](main.rt) and differ in the Fang revision.
- **Borrow.** `JsonValue::borrow_string` returns plain text without a copy.
  Both arms run in the candidate build.

It calls the parser in process. HTTP, UUID rules and aliases stay outside. The
[codec profile](../json-codec/README.md) is the HTTP control for the same pair
of revisions.

## Pages

A page is an array of 1, 10 or 100 records with a UUID, two names, a
timestamp and about 750 bytes of `data`. `plain` holds base64 text, `unicode`
raw characters of one to four bytes, and `escaped` quotes, backslashes, a line
feed, a control character and a `\u` escape. The driver parses each printed
page with Python and compares the decoded size of the strings.

| Mode | Work of one operation |
| --- | --- |
| `parse` | `JsonText::parse_with_limits` |
| `index` | `JsonTree::parse_with_limits` and the list of records |
| `owned` | `index`, then `string()` for `id` and `data` of each record |
| `borrowed` | `index`, then `borrow_string()` for both, with `string()` for escaped text |

## Reproduce

Request the profiles `json-strings` and `json-string-allocations` of the
[measurement workflow](../../.github/workflows/package-measurements.yml). The
first builds the reference revision named in
[run.sh](../optional/run.sh) and the checkout on one runner. The second counts
Rattle heap requests with the [calibrated debugger counters](../sync/allocations.py)
in a separate build without inlining.

The timed plan has nine pages, eleven arms and six pairs, so 594 fresh
processes. Arms rotate and reverse between pairs. Each comparison has a control
of two equal arms. A sample discards 16 operations, then records every latency
and the CPU time of the process around the timed loop. A failed check leaves no
completion record, and such a run is not evidence.

## Decision rule

The rule is fixed before the first run.

- A page **gains** if CPU per operation falls in all six pairs and the median
  change exceeds the largest change of its control.
- A page **regresses** if CPU per operation or P99 rises by more than 3% in the
  median, in at least five pairs, and by more than the largest change of its
  control. The scan is then revised or removed.
- Anything else is no difference. Report it as such.

Shared runners add noise. Results describe these pages, not an application.
