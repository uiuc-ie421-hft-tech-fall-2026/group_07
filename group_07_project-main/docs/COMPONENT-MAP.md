# Reviewed component maps

`GET /api/component-map/<machine_id>` reads a root-managed JSON file from
`/etc/kvm/component-maps/<machine_id>.json`. It requires the normal signed-in
session. The route is read only; no browser or agent request can publish a
physical location. The default directory has no maps, so an unreviewed target
returns 404.

Example shape (labels and source are illustrative, not an X9 board map):

```json
{
  "machine_id": "target-01",
  "model": "reviewed board model",
  "reviewed_source": "service manual and on-site slot inspection",
  "frus": [
    {"id": "dimm-a2", "label": "DIMM A2", "slot_label": "A2", "source_locator": "mc0/dimm2",
     "region": {"x": 120, "y": 300, "width": 80, "height": 240}}
  ]
}
```

## Offline validation before installation

`scripts/validate_component_map.py` checks a candidate file without installing
it. The reviewer supplies the target and the exact board model/revision string
established by the physical review:

```bash
python3 scripts/validate_component_map.py \
  --machine target-01 \
  --model "Reviewed board model and revision" \
  ./candidate.json
```

Use `--json` for machine-readable output. Exit status 0 means the file is
internally valid for that machine and model; exit status 1 means do not install
it. A passing file is still only identification guidance: the validator cannot
prove that the cited review happened. The install step and the physical review
remain separate human decisions.

The validator mirrors the runtime reader's bounds and then adds pre-install
checks:

- the path exists, is a nonempty regular file of at most 16 KiB, and is not
  a symlink;
- the JSON object contains no duplicate keys, trailing content, nonstandard
  `NaN`/`Infinity` constants, or unpaired UTF-16 surrogates, so the runtime
  reader and the offline validator cannot interpret different text;
- the top-level object has a slug `machine_id` matching `--machine` and a
  bounded `model` exactly matching `--model`;
- `reviewed_source` is present, bounded, and not a placeholder such as
  `unknown`, `TBD`, or `unreviewed`;
- `frus` is an array of at most 128 objects, each with a unique slug `id` and
  bounded printable `label`, `slot_label`, and `source_locator` text;
- every optional `region` is an object with integer `x`, `y`, `width`, and
  `height` values on the 1000 by 1000 canvas, positive extent, and all corners
  inside the canvas;
- exact duplicates are rejected as the runtime reader rejects them, and the
  offline check additionally rejects normalized duplicates. Normalization is
  deliberately conservative: it case-folds and collapses whitespace only.
  Slashes, underscores, hyphens, and other punctuation remain significant
  because the runtime lookup is an exact source-string match;
- when rows collide after normalization but give the same physical identifier
  different slot labels, display labels, or source locators, the diagnostics
  name the conflicting fields instead of hiding the cause behind the runtime
  reader's generic 422.

Diagnostics contain `field`, `code`, and `message`, for example
`frus[0].region.width [region_exceeds_canvas]`. A nonexistent candidate is
reported as `missing`, while a present but malformed or unsafe candidate is
`invalid`. This mirrors the API's distinction: no reviewed map is 404
`component_map_not_found`; an installed invalid regular file is 422
`invalid_component_map`. The runtime refuses to follow a symlink and therefore
serves it as no reviewed map; the offline validator names `symlink_rejected`
before anything is installed.

The only checked-in machine-readable fixture map is
`tests/fixtures/synthetic_component_map.json`. It is not an X9, X10, or any
other real board map, and its coordinates must not be reused for a real target.
The regression tests validate that fixture offline, load it through the
existing reader, and exercise swapped models, missing or placeholder
provenance, corners outside the canvas, duplicate normalized locators with
alternate spacing, conflicting labels, duplicate IDs, duplicate JSON keys,
trailing content, nonstandard constants, unpaired surrogates, symlinks, and
the missing-versus-invalid messages.

Create a map only after checking the board model and physical labels against
the target and an authoritative service document. `source_locator` is an
exact match to the locator recorded with a finding; `slot_label` is an exact
match to its reviewed slot label. Do not infer either from a
generic sensor name. The API validates the machine ID, bounded text, unique
FRU IDs, regular file, size, and symlink refusal. A 404 means no reviewed map;
a 422 means the configured map is invalid. A map is identification guidance,
not evidence that a component has failed.

Optional `region` coordinates are integers on a 1000 by 1000 top-down board
canvas. They must be measured and checked against the reviewed physical
orientation. The example coordinates are placeholders and must not be used
for a real target. Without regions, the console shows a labeled table.

## W09 evidence still needed for the real maps

No reviewed X9SPU-F or X10DRU-XLL component map exists yet. W09 must collect
the following before either real candidate can be written, validated, or
installed. Do not disturb live parts to obtain it; record inaccessible areas
instead.

| Real map | Information still needed |
|---|---|
| X9SPU-F | Exact board model **and revision** from a readable board marking, manual cover/revision, or other authoritative evidence (the currently recorded software evidence identifies the X9 model but not its physical revision); the target's confirmed `machine_id`/inventory association; DIMM bank lettering, orientation and populated slots; exact locator strings produced by that machine's memtest, EDAC, or BMC evidence rather than generic sensor names; visible fan-header labels; riser arrangement; drive and PSU bay labels if those FRUs will be mapped; a reference scale and enough photographs to measure top-down regions; which labels or areas are inaccessible; reviewer, date, and document/photo identifiers for `reviewed_source`. |
| X10DRU-XLL | The same identity, provenance, DIMM, locator, fan, drive, region-scale, orientation, accessibility and reviewer evidence for this board. In addition, record the actual riser/NIC arrangement and the chassis PSU bay labels/count rather than inferring them from the motherboard model; the current software evidence does not establish those physical details. |

Locator strings are not physically visible on the board. After W09, correlate
the photographed labels with exact locator strings from that same machine's
memtest, EDAC, or BMC evidence; never substitute a generic sensor name or
another server's locator.

The expected `--machine` and `--model` validator arguments come from this
review, not from the candidate file itself. A candidate whose model belongs to
the other board must fail even if its JSON schema is otherwise valid.
