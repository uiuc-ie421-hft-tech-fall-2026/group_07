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
