"""Offline component-map validation uses synthetic maps and exact diagnostics."""

import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / "scripts/validate_component_map.py"
FIXTURE = PROJECT / "tests/fixtures/synthetic_component_map.json"
spec = importlib.util.spec_from_file_location("validate_component_map", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ComponentMapValidatorTest(unittest.TestCase):
    def setUp(self):
        self.payload = json.loads(FIXTURE.read_text())
        self.machine = self.payload["machine_id"]
        self.model = self.payload["model"]

    def validate_payload(self, payload):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / f"{self.machine}.json"
            path.write_text(json.dumps(payload))
            return module.validate_file(path, self.machine, self.model)

    @staticmethod
    def codes(result):
        return [item["code"] for item in result["diagnostics"]]

    def test_accepted_synthetic_fixture_passes_offline_validation(self):
        result = module.validate_file(FIXTURE, self.machine, self.model)
        self.assertEqual(result["status"], "valid")
        self.assertTrue(result["valid"])
        self.assertEqual(result["diagnostics"], [])

    def test_machine_and_swapped_model_have_separate_diagnostics(self):
        wrong_machine = copy.deepcopy(self.payload)
        wrong_machine["machine_id"] = "synthetic-02"
        result = self.validate_payload(wrong_machine)
        self.assertFalse(result["valid"])
        self.assertEqual(self.codes(result), ["machine_mismatch"])
        self.assertEqual(result["diagnostics"][0]["field"], "machine_id")

        swapped_model = copy.deepcopy(self.payload)
        swapped_model["model"] = "Synthetic OtherBoard 2000"
        result = self.validate_payload(swapped_model)
        self.assertFalse(result["valid"])
        self.assertEqual(self.codes(result), ["model_mismatch"])
        self.assertEqual(result["diagnostics"][0]["field"], "model")

    def test_missing_or_placeholder_provenance_is_not_a_review(self):
        missing = copy.deepcopy(self.payload)
        del missing["reviewed_source"]
        result = self.validate_payload(missing)
        self.assertFalse(result["valid"])
        self.assertEqual(self.codes(result), ["missing_field"])
        self.assertEqual(result["diagnostics"][0]["field"], "reviewed_source")

        for placeholder in ("unknown", "TBD", "placeholder"):
            with self.subTest(placeholder=placeholder):
                payload = copy.deepcopy(self.payload)
                payload["reviewed_source"] = placeholder
                result = self.validate_payload(payload)
                self.assertIn("missing_provenance", self.codes(result))
                self.assertEqual(result["diagnostics"][0]["field"], "reviewed_source")

    def test_out_of_range_geometry_names_the_region_field(self):
        corner = copy.deepcopy(self.payload)
        corner["frus"][0]["region"]["x"] = 990
        result = self.validate_payload(corner)
        self.assertFalse(result["valid"])
        self.assertEqual(self.codes(result), ["region_exceeds_canvas"])
        self.assertEqual(result["diagnostics"][0]["field"], "frus[0].region.width")
        self.assertIn("right edge is 1070", result["diagnostics"][0]["message"])

        coordinate = copy.deepcopy(self.payload)
        coordinate["frus"][0]["region"]["y"] = 1001
        result = self.validate_payload(coordinate)
        self.assertIn("coordinate_out_of_range", self.codes(result))
        self.assertTrue(any(item["field"] == "frus[0].region.y" for item in result["diagnostics"]))

    def test_duplicate_normalized_locator_with_alternate_spacing_conflicts(self):
        payload = copy.deepcopy(self.payload)
        payload["frus"].append({
            "id": "dimm-b1",
            "label": "Synthetic DIMM B1",
            "slot_label": "B1",
            "source_locator": "  cpu0   DIMM    a2  ",
            "region": {"x": 220, "y": 300, "width": 80, "height": 240},
        })
        result = self.validate_payload(payload)
        self.assertFalse(result["valid"])
        codes = self.codes(result)
        self.assertIn("duplicate_normalized_source_locator", codes)
        self.assertIn("conflicting_slot_label", codes)
        self.assertIn("conflicting_label", codes)
        duplicate = next(item for item in result["diagnostics"]
                         if item["code"] == "duplicate_normalized_source_locator")
        self.assertEqual(duplicate["field"], "frus[2].source_locator")
        self.assertIn("cpu0 dimm a2", duplicate["message"])

    def test_duplicate_normalized_slot_with_alternate_spacing_conflicts(self):
        payload = copy.deepcopy(self.payload)
        payload["frus"].append({
            "id": "dimm-copy",
            "label": "Confusing synthetic DIMM",
            "slot_label": " a2  ",
            "source_locator": "CPU0 DIMM COPY",
        })
        result = self.validate_payload(payload)
        self.assertFalse(result["valid"])
        codes = self.codes(result)
        self.assertIn("duplicate_normalized_slot_label", codes)
        self.assertIn("conflicting_source_locator", codes)
        self.assertIn("conflicting_label", codes)
        duplicate = next(item for item in result["diagnostics"]
                         if item["code"] == "duplicate_normalized_slot_label")
        self.assertEqual(duplicate["field"], "frus[2].slot_label")

    def test_duplicate_fru_id_is_reported_separately(self):
        payload = copy.deepcopy(self.payload)
        payload["frus"].append({
            "id": "dimm-a2",
            "label": "Another synthetic part",
            "slot_label": "B1",
            "source_locator": "CPU0 DIMM B1",
        })
        result = self.validate_payload(payload)
        self.assertFalse(result["valid"])
        self.assertEqual(self.codes(result), ["duplicate_id"])
        self.assertEqual(result["diagnostics"][0]["field"], "frus[2].id")

    def test_duplicate_json_keys_are_rejected_before_reader_divergence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / f"{self.machine}.json"
            text = json.dumps(self.payload)
            duplicate = text.replace('"model": "Synthetic ExampleBoard 1000"',
                                     '"model": "Synthetic ExampleBoard 1000", "model": "Synthetic OtherBoard 2000"')
            path.write_text(duplicate)
            result = module.validate_file(path, self.machine, self.model)
        self.assertFalse(result["valid"])
        self.assertEqual(self.codes(result), ["duplicate_key"])
        self.assertIn("model", result["diagnostics"][0]["message"])

    def test_trailing_nonstandard_and_unpaired_json_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / f"{self.machine}.json"
            text = json.dumps(self.payload)
            constant = text.replace('"reviewed_source":', '"extension": NaN, "reviewed_source":', 1)
            path.write_text(constant)
            constant_result = module.validate_file(path, self.machine, self.model)

            surrogate = text.replace('"reviewed_source":',
                                     '"extension": "\\ud800", "reviewed_source":', 1)
            path.write_text(surrogate)
            surrogate_result = module.validate_file(path, self.machine, self.model)

            path.write_text(text + "\n garbage")
            trailing_result = module.validate_file(path, self.machine, self.model)

        self.assertEqual(self.codes(constant_result), ["invalid_json"])
        self.assertIn("NaN", constant_result["diagnostics"][0]["message"])
        self.assertEqual(self.codes(surrogate_result), ["invalid_unicode"])
        self.assertIn("cJSON", surrogate_result["diagnostics"][0]["message"])
        self.assertEqual(self.codes(trailing_result), ["invalid_json"])
        self.assertIn("Extra data", trailing_result["diagnostics"][0]["message"])

    def test_symlink_is_rejected_before_reading(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target.json"
            target.write_text(json.dumps(self.payload))
            link = root / f"{self.machine}.json"
            link.symlink_to(target)
            result = module.validate_file(link, self.machine, self.model)
        self.assertFalse(result["valid"])
        self.assertEqual(self.codes(result), ["symlink_rejected"])
        self.assertIn("regular reviewed file", result["diagnostics"][0]["message"])

    def test_missing_and_invalid_maps_have_distinct_messages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = module.validate_file(root / "absent.json", self.machine, self.model)
            invalid_file = root / f"{self.machine}.json"
            invalid_file.write_text("{not json")
            invalid = module.validate_file(invalid_file, self.machine, self.model)

        self.assertEqual(missing["status"], "missing")
        self.assertEqual(self.codes(missing), ["missing_map"])
        self.assertIn("MISSING component map", module.format_human(missing))
        self.assertEqual(invalid["status"], "invalid")
        self.assertEqual(self.codes(invalid), ["invalid_json"])
        self.assertIn("INVALID component map", module.format_human(invalid))
        self.assertNotEqual(missing["status"], invalid["status"])

    def test_text_and_region_bounds_keep_field_specific_diagnostics(self):
        payload = copy.deepcopy(self.payload)
        payload["reviewed_source"] = "x" * 513
        payload["frus"][0]["label"] = "bad\nlabel"
        payload["frus"][0]["region"]["width"] = 0
        result = self.validate_payload(payload)
        codes = self.codes(result)
        self.assertIn("text_too_long", codes)
        self.assertIn("control_character", codes)
        self.assertIn("empty_region", codes)
        self.assertTrue(any(item["field"] == "reviewed_source" for item in result["diagnostics"]))
        self.assertTrue(any(item["field"] == "frus[0].label" for item in result["diagnostics"]))
        self.assertTrue(any(item["field"] == "frus[0].region.width" for item in result["diagnostics"]))

    def test_cli_json_output_is_machine_readable(self):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            status = module.main(["--machine", self.machine, "--model", self.model,
                                  "--json", str(FIXTURE)])
        self.assertEqual(status, 0)
        result = json.loads(stream.getvalue())
        self.assertTrue(result["valid"])
        self.assertEqual(result["diagnostics"], [])


if __name__ == "__main__":
    unittest.main()
