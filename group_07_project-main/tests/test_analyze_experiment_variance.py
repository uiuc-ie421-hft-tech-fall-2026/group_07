"""Offline CLI for turning a stored no-op experiment record into canonical variance JSON."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/analyze_experiment_variance.py"

import test_experiment_variance as fixture  # noqa: E402


def product_record(experiment_id="x01234567"):
    runs = fixture.make_runs(4)
    return {"id": experiment_id, "machine": dict(fixture.MACHINE), "workload": "cpu-burn/1",
            "image": "alpine-rescue", "state": "awaiting-decision",
            "change": {"kind": "none", "plan": None, "description": ""},
            "runs_per_arm": 2, "arms": {"baseline": runs[:2], "batch": runs[2:]},
            "attempts": []}


class AnalyzeExperimentVarianceCliTest(unittest.TestCase):
    def run_cli(self, args, text=None):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "services/kvm-hub") + os.pathsep + str(ROOT / "services/kvm-mcp")
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], input=text,
                              text=True, capture_output=True, env=env, timeout=15)

    def write(self, directory, payload):
        path = Path(directory) / "input.json"
        path.write_text(json.dumps(payload))
        return str(path)

    def test_api_response_json_becomes_canonical_redacted_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = self.write(tmp, {"experiment": product_record()})
            result = self.run_cli([source])
        self.assertEqual(result.returncode, 0, result.stderr)
        decoded = json.loads(result.stdout)
        self.assertEqual(decoded["schema"], "experiment-noop-variance/1")
        self.assertEqual(decoded["outcome"], "measured")
        self.assertEqual(decoded["source"]["id"], "x01234567")
        self.assertTrue(result.stdout.endswith("\n"))
        self.assertNotIn(fixture.MACHINE["serial"], result.stdout)
        self.assertNotIn(fixture.MACHINE["guid"], result.stdout)

    def test_state_file_selects_the_requested_experiment(self):
        wanted = product_record("xaaaaaaa")
        other = product_record("xbbbbbbb")
        other["change"] = {"kind": "manual", "description": "not a control"}
        with tempfile.TemporaryDirectory() as tmp:
            source = self.write(tmp, {"experiments": [other, wanted]})
            missing = self.run_cli([source])
            selected = self.run_cli([source, "--experiment", "xaaaaaaa"])
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("--experiment", missing.stderr)
        self.assertEqual(selected.returncode, 0, selected.stderr)
        self.assertEqual(json.loads(selected.stdout)["source"]["id"], "xaaaaaaa")

    def test_stdin_bare_record_and_output_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = str(Path(tmp) / "analysis.json")
            result = self.run_cli(["-", "-o", output], text=json.dumps(product_record()))
            written = json.loads(Path(output).read_text())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(written["outcome"], "measured")

    def test_analytical_rejection_is_still_a_successful_cli_run(self):
        record = product_record()
        record["change"] = {"kind": "manual", "description": "real change"}
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_cli([self.write(tmp, record)])
        self.assertEqual(result.returncode, 0, result.stderr)
        decoded = json.loads(result.stdout)
        self.assertEqual(decoded["outcome"], "rejected")
        self.assertTrue(any(problem["code"] == "not_noop_experiment" for problem in decoded["problems"]))

    def test_malformed_input_is_a_usage_error_not_an_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text("not json")
            result = self.run_cli([str(path)])
        self.assertEqual(result.returncode, 2)
        self.assertIn("error:", result.stderr)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
