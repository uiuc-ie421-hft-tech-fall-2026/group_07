"""Reviewed component maps are bounded, exact, and read-only."""

import json
from pathlib import Path
import tempfile
import unittest

from server_fixture import ServerFixture


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "synthetic_component_map.json"


class ComponentMapApiTest(unittest.TestCase):
    def test_synthetic_fixture_loads_through_existing_reader(self):
        with tempfile.TemporaryDirectory() as directory:
            maps = Path(directory) / "maps"
            maps.mkdir()
            (maps / "synthetic-01.json").write_bytes(FIXTURE.read_bytes())
            server = ServerFixture(extra_env={"KVM_COMPONENT_MAP_DIR": str(maps)}).start()
            self.addCleanup(server.stop)
            status, _, body = server.request("/api/component-map/synthetic-01")
            self.assertEqual(status, 200)
            loaded = json.loads(body)
            self.assertEqual(loaded["model"], "Synthetic ExampleBoard 1000")
            self.assertEqual(loaded["frus"][0]["region"], {"x": 120, "y": 300, "width": 80, "height": 240})

    def test_missing_and_invalid_maps_have_distinct_error_messages(self):
        with tempfile.TemporaryDirectory() as directory:
            maps = Path(directory) / "maps"
            maps.mkdir()
            (maps / "target-01.json").write_text("{not json")
            server = ServerFixture(extra_env={"KVM_COMPONENT_MAP_DIR": str(maps)}).start()
            self.addCleanup(server.stop)
            missing = server.request("/api/component-map/absent")
            self.assertEqual(missing[0], 404)
            self.assertEqual(json.loads(missing[2])["error"], "component_map_not_found")
            invalid = server.request("/api/component-map/target-01")
            self.assertEqual(invalid[0], 422)
            self.assertEqual(json.loads(invalid[2])["error"], "invalid_component_map")

    def test_exact_reviewed_map_and_missing_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            maps = root / "maps"
            maps.mkdir()
            data = {"machine_id": "target-01", "model": "reviewed board",
                    "reviewed_source": "service manual page 12",
                    "frus": [{"id": "dimm-a2", "label": "DIMM A2", "slot_label": "A2", "source_locator": "mc0/dimm2",
                              "region": {"x": 120, "y": 300, "width": 80, "height": 240}}]}
            (maps / "target-01.json").write_text(json.dumps(data))
            server = ServerFixture(extra_env={"KVM_COMPONENT_MAP_DIR": str(maps)}).start()
            self.addCleanup(server.stop)
            status, _, body = server.request("/api/component-map/target-01")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["frus"][0]["source_locator"], "mc0/dimm2")
            self.assertEqual(json.loads(body)["frus"][0]["region"]["width"], 80)
            self.assertEqual(server.request("/api/component-map/target-01", "POST", {})[0], 405)
            self.assertEqual(server.request("/api/component-map/other")[0], 404)
            self.assertEqual(server.request("/api/component-map/../target-01")[0], 404)

    def test_rejects_wrong_identity_duplicate_and_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            maps = root / "maps"
            maps.mkdir()
            file = maps / "target-01.json"
            data = {"machine_id": "other", "model": "board", "reviewed_source": "manual",
                    "frus": [{"id": "dimm-a2", "label": "A2"}]}
            file.write_text(json.dumps(data))
            server = ServerFixture(extra_env={"KVM_COMPONENT_MAP_DIR": str(maps)}).start()
            self.addCleanup(server.stop)
            wrong_identity = server.request("/api/component-map/target-01")
            self.assertEqual(wrong_identity[0], 422)
            self.assertEqual(json.loads(wrong_identity[2])["error"], "invalid_component_map")
            data["machine_id"] = "target-01"
            data["frus"].append(data["frus"][0])
            file.write_text(json.dumps(data))
            self.assertEqual(server.request("/api/component-map/target-01")[0], 422)
            data["frus"][1] = {"id": "dimm-b1", "label": "B1", "slot_label": "A2"}
            data["frus"][0]["slot_label"] = "A2"
            file.write_text(json.dumps(data))
            self.assertEqual(server.request("/api/component-map/target-01")[0], 422)
            data["frus"] = [{"id": "dimm-a2", "label": "A2",
                             "region": {"x": 990, "y": 0, "width": 20, "height": 10}}]
            file.write_text(json.dumps(data))
            self.assertEqual(server.request("/api/component-map/target-01")[0], 422)
            file.unlink()
            file.symlink_to(root / "outside")
            symlinked = server.request("/api/component-map/target-01")
            self.assertEqual(symlinked[0], 404)
            self.assertEqual(json.loads(symlinked[2])["error"], "component_map_not_found")


if __name__ == "__main__":
    unittest.main()
