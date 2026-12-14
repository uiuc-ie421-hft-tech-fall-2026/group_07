"""Reviewed component maps are bounded, exact, and read-only."""

import json
from pathlib import Path
import tempfile
import unittest

from server_fixture import ServerFixture


class ComponentMapApiTest(unittest.TestCase):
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
            self.assertEqual(server.request("/api/component-map/target-01")[0], 422)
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
            self.assertEqual(server.request("/api/component-map/target-01")[0], 404)


if __name__ == "__main__":
    unittest.main()
