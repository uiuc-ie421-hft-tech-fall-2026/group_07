"""Fresh native checks bound to the saved PCB and report hashes.

Run with KiCad's Python environment. Failed stages are retained, not hidden.
"""
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

stages = [
    ('fill', [sys.executable, 'tools/kicad_route.py', 'fill']),
    ('circuit', [sys.executable, 'tools/check_circuit.py', '--report', 'reports/circuit-checks.json']),
    ('variant', [sys.executable, 'tools/compare_variant.py']),
    ('erc', ['kicad-cli', 'sch', 'erc', '--severity-all', '--exit-code-violations', '--format', 'json', '-o', 'reports/erc.json', 'vga4.kicad_sch']),
    ('drc', ['kicad-cli', 'pcb', 'drc', '--all-track-errors', '--schematic-parity', '--severity-all', '--exit-code-violations', '--format', 'json', '-o', 'reports/drc.json', 'vga4.kicad_pcb']),
]
results = {}
for name, command in stages:
    results[name] = subprocess.run(command, cwd=ROOT).returncode
    if name == 'fill' and results[name]:
        raise SystemExit('Cannot validate: zone refill failed')
record = dict(utc=datetime.now(timezone.utc).isoformat(), return_codes=results,
              board_sha256=sha(ROOT/'vga4.kicad_pcb'),
              schematic_sha256=sha(ROOT/'vga4.kicad_sch'),
              project_sha256=sha(ROOT/'vga4.kicad_pro'),
              design_sha256=sha(ROOT/'design.json'),
              circuit_sha256=sha(ROOT/'reports/circuit-checks.json'),
              drc_sha256=sha(ROOT/'reports/drc.json'),
              erc_sha256=sha(ROOT/'reports/erc.json'))
(ROOT/'reports/validation-run.json').write_text(json.dumps(record, indent=2)+'\n')
results['shop'] = subprocess.run([sys.executable,'tools/check_shop.py'],cwd=ROOT).returncode
if (ROOT/'tools/audit_copper.py').exists():
    results['copper'] = subprocess.run([sys.executable,'tools/audit_copper.py'],cwd=ROOT).returncode
(ROOT/'reports/validation-run.json').write_text(json.dumps(record,indent=2)+'\n')
print(json.dumps(results, indent=2))
raise SystemExit(int(any(results.values())))
