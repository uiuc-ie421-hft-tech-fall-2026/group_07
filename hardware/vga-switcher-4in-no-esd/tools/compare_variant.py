"""Verify that compaction preserves the protected design's functional wiring."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
base_path=ROOT.parent/'vga-switcher-4in-eshop/design.json'
path=ROOT/'design.json'
base=json.loads(base_path.read_text())
variant=json.loads(path.read_text())
before={p['ref']:p for p in base['parts']}
after={p['ref']:p for p in variant['parts']}
assert set(before)-set(after)=={f'D{i}' for i in range(1,36)}
assert not set(after)-set(before)
for ref,p in after.items():
    original=before[ref]
    assert p['pins']==original['pins'],(ref,'Electrical wiring changed')
    assert p['rotation']==original['rotation'],(ref,'Pin orientation changed')
    for a,b in zip(p['pads'],original['pads']):
        for key in ('num','w','h','kind','drill','shape'):
            assert a[key]==b[key],(ref,a['num'],'Physical pad specification changed',key)
    assert p['mpn']=={'Q1':'DMN2056U-7','C9':'CC0805KRX5R7BB106'}.get(ref,original['mpn'])
assert (variant['board']['width'],variant['board']['height'])==(135,145)
record=dict(result='PASS', removed_references=[f'D{i}' for i in range(1,36)],
            retained_footprints=len(after), retained_pin_nets_unchanged=True,
            physical_pad_sizes_unchanged=True, component_rotation_unchanged=True,
            board_mm=[135,145], protected_board_mm=[base['board']['width'],base['board']['height']],
            area_reduction_percent=round(100*(1-135*145/(160*170)),2),
            design_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            protected_design_sha256=hashlib.sha256(base_path.read_bytes()).hexdigest())
(ROOT/'reports/variant-comparison.json').write_text(json.dumps(record,indent=2)+'\n')
print('PASS: only D1-D35 removed; retained pin nets, pad dimensions and orientations unchanged')
