# BMC POST code sequences (PAR18)

`post_codes` is a read-only PAR02 operation modelling BIOS POST code sequences.

## Result table for the POST domain

| Case | Model |
|---|---|
| Published entry order | `position` preserves array order verbatim — never re-sorted by sequence number or time |
| Out-of-order sequence numbers | Reported as published; a firmware that orders strangely is evidence, not a bug to fix |
| Repeated code at two sequence positions | Two distinct entries — never deduplicated by code value |
| Original timestamps | Passed through untouched |
| Boot progress (`BootProgress`) | `last_state` plus the firmware's own boot time when published |
| No POST surface at all | `unsupported` — never an empty successful sequence |

The sequence is the evidence: order and timing are the information content of POST
codes, so the model's only job is faithful transport through the read boundary.
