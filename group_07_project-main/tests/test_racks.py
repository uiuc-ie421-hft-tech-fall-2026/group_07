"""The rack layout (services/kvm-hub/racks.py, docs/RACK.md): validation, storage and the hub's routes."""

import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/kvm-mcp"))
sys.path.insert(0, str(ROOT / "services/kvm-hub"))

import racks  # noqa: E402
import targets as target_config  # noqa: E402
from test_hub_gateway import GatewayCase  # noqa: E402

# The hub passes the bmc-targets.ini names only: @console is a connection, not a machine.
KNOWN = ["x9-lab", "x10-db"]
ROUNDTRIP = json.loads((ROOT / "tests/fixtures/rack_layout_roundtrip.json").read_text())


def layout(*rack_list):
    return {"racks": list(rack_list)}


def rack(name="Rack A", height=42, items=(), **extra):
    return {"name": name, "height": height, "items": list(items), **extra}


def roundtrip_layout():
    """The shared realistic fixture: two BMC machines, peripherals and a legacy @console entry."""
    return copy.deepcopy(ROUNDTRIP)


class ValidateTest(unittest.TestCase):
    def problems(self, data, known=KNOWN):
        with self.assertRaises(racks.RackError) as caught:
            racks.validate(data, known)
        return caught.exception.problems

    def test_a_valid_layout_is_cleaned_sorted_and_given_ids(self):
        clean, notes = racks.validate(layout(
            rack("  Rack   A ", 42, [{"server": "x9-lab", "bottom": 10, "height": 2, "extra": 1},
                                    {"kind": "switch", "label": "Core", "bottom": 42, "height": 1},
                                    {"server": "@console", "bottom": 1, "height": 3.0}]),
            rack("Lab", 12, id="rack-1")), KNOWN)
        self.assertEqual(notes, [])
        first, second = clean["racks"]
        self.assertEqual((first["id"], first["name"], second["id"]), ("rack-2", "Rack A", "rack-1"))
        self.assertEqual(first["items"], [{"server": "@console", "bottom": 1, "height": 3},
                                          {"server": "x9-lab", "bottom": 10, "height": 2},
                                          {"kind": "switch", "label": "Core", "bottom": 42, "height": 1}])

    def test_bounds(self):
        self.assertIn("does not fit a 12U rack",
                      self.problems(layout(rack(height=12, items=[{"server": "x9-lab", "bottom": 12, "height": 2}])))[0])
        self.assertIn("bottom U must be 1 or more",
                      self.problems(layout(rack(items=[{"server": "x9-lab", "bottom": 0, "height": 1}])))[0])
        self.assertIn("bottom U", self.problems(layout(rack(items=[{"server": "x9-lab", "bottom": True,
                                                                      "height": 1}])))[0])
        # The top U is usable.
        racks.validate(layout(rack(height=12, items=[{"server": "x9-lab", "bottom": 12, "height": 1}])), KNOWN)

    def test_heights(self):
        for height in (0, 61, "42", 1.5, None):
            self.assertIn("height must be 1 to 60 U", self.problems(layout(rack(height=height)))[0], height)
        for height in (0, 61, 2.5):
            self.assertIn("height must be 1 to 60 U", self.problems(layout(rack(
                items=[{"server": "x9-lab", "bottom": 1, "height": height}])))[0])
        racks.validate(layout(rack(height=1), rack(height=60)), KNOWN)

    def test_overlaps_are_refused_with_both_names(self):
        problems = self.problems(layout(rack(items=[
            {"server": "x9-lab", "bottom": 10, "height": 2},
            {"kind": "pdu", "label": "PDU 1", "bottom": 11, "height": 1}])))
        self.assertEqual(problems, ["rack 'Rack A': PDU 1 overlaps x9-lab at U11"])
        # Touching ranges are fine.
        racks.validate(layout(rack(items=[{"server": "x9-lab", "bottom": 10, "height": 2},
                                          {"kind": "blank", "bottom": 12, "height": 1}])), KNOWN)

    def test_every_problem_is_reported(self):
        problems = self.problems(layout(rack(name="", height=70), rack(items=[
            {"kind": "toaster", "bottom": 1, "height": 1}, {"server": "../etc", "bottom": 2, "height": 1}])))
        self.assertEqual(len(problems), 4, problems)

    def test_a_server_is_placed_once_and_one_console(self):
        self.assertIn("already placed", self.problems(layout(
            rack(items=[{"server": "x9-lab", "bottom": 1, "height": 1}]),
            rack("B", items=[{"server": "x9-lab", "bottom": 1, "height": 1}])))[0])
        self.assertIn("only one server", self.problems(layout(rack(items=[
            {"server": "x9-lab", "bottom": 1, "height": 1, "console": True},
            {"server": "@console", "bottom": 2, "height": 1}])))[0])
        clean, _ = racks.validate(layout(rack(items=[{"server": "x9-lab", "bottom": 1, "height": 1,
                                                      "console": True}])), KNOWN)
        self.assertIs(clean["racks"][0]["items"][0]["console"], True)

    def test_unknown_servers_are_kept_and_noted(self):
        clean, notes = racks.validate(layout(rack(items=[{"server": "old-name", "bottom": 5, "height": 1}])), KNOWN)
        self.assertEqual(clean["racks"][0]["items"][0]["server"], "old-name")
        self.assertEqual(notes, ["old-name is not in bmc-targets.ini (renamed or removed?)"])

    def test_limits(self):
        self.assertIn("at most 16 racks", self.problems(layout(*[rack(str(n)) for n in range(17)]))[0])
        many = [{"kind": "blank", "bottom": n, "height": 1} for n in range(1, 61)]
        self.assertIn("at most 240 items",
                      self.problems(layout(*[rack(str(n), 60, many) for n in range(5)]))[0])
        self.assertIn("racks list", self.problems({"racks": "no"})[0])
        self.assertIn("id must be", self.problems(layout(rack(id="Rack A")))[0])
        self.assertIn("used twice", self.problems(layout(rack(id="a"), rack("B", id="a")))[0])

    def test_versions_parse_from_headers_and_json(self):
        for value, expected in (('"racks-3"', 3), ('W/"racks-3"', 3), ("7", 7), (4, 4), (0, 0), (None, None),
                                ("abc", None), (True, None), (-1, None), (-1.0, None), ("-1", None)):
            self.assertEqual(racks.parse_version(value), expected, value)

    def test_grid_and_rack_positions_validate_and_round_trip(self):
        clean, notes = racks.validate({
            "grid": {"depth": 2, "width": 3},
            "racks": [
                rack("Front Left", 42, [{"server": "x9-lab", "bottom": 1, "height": 2}], row=1, col=1),
                rack("Back Right", 24, [{"server": "x10-db", "bottom": 5, "height": 3}], row=2, col=3),
            ],
        }, KNOWN)
        self.assertEqual(notes, [])
        self.assertEqual(clean["grid"], {"depth": 2, "width": 3})
        self.assertEqual((clean["racks"][0]["row"], clean["racks"][0]["col"]), (1, 1))
        self.assertEqual((clean["racks"][1]["row"], clean["racks"][1]["col"]), (2, 3))

        self.assertIn("grid depth must be 1 to 8", " ".join(self.problems({"grid": {"depth": 0, "width": 2}, "racks": []})))
        self.assertIn("grid width must be 1 to 8", " ".join(self.problems({"grid": {"depth": 1, "width": 9}, "racks": []})))
        self.assertIn("cannot hold 3 racks", " ".join(self.problems({
            "grid": {"depth": 1, "width": 2},
            "racks": [rack("A"), rack("B"), rack("C")],
        })))
        self.assertIn("row and col require a grid", " ".join(self.problems(layout(rack("A", row=1, col=1)))))
        self.assertIn("specify both row and col", " ".join(self.problems({
            "grid": {"depth": 2, "width": 2}, "racks": [rack("A", row=1)],
        })))
        self.assertIn("outside grid 2x2", " ".join(self.problems({
            "grid": {"depth": 2, "width": 2}, "racks": [rack("A", row=3, col=1)],
        })))
        self.assertIn("already used by rack 'A'", " ".join(self.problems({
            "grid": {"depth": 2, "width": 2}, "racks": [rack("A", row=1, col=2), rack("B", row=1, col=2)],
        })))

        with tempfile.TemporaryDirectory() as tmp:
            store = racks.RackStore(tmp)
            record, _ = store.save({"grid": {"depth": 1, "width": 2}, "racks": [rack("A", 42, row=1, col=2)]}, 0, KNOWN, "alice")
            self.assertEqual(record["grid"], {"depth": 1, "width": 2})
            view = store.view(KNOWN, True)
            self.assertEqual(view["grid"], {"depth": 1, "width": 2})
            self.assertEqual(view["limits"]["min_grid"], 1)
            self.assertEqual(view["limits"]["max_grid"], 8)


class StoreTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.store = racks.RackStore(self.dir, clock=lambda: 1_800_000_000)

    def test_save_bumps_the_version_and_refuses_a_stale_one(self):
        self.assertEqual(self.store.view(KNOWN, False)["version"], 0)
        record, _ = self.store.save(layout(rack(items=[{"server": "x9-lab", "bottom": 1, "height": 1}])),
                                    0, KNOWN, "alice")
        self.assertEqual((record["version"], record["updated_by"]), (1, "alice"))
        with self.assertRaises(racks.RackConflict):
            self.store.save(layout(), 0, KNOWN, "bob")
        self.assertEqual(json.loads((self.dir / "racks.json").read_text())["version"], 1)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["racks.json"])  # no temp file left
        view = self.store.view(KNOWN, True)
        self.assertEqual(view["unplaced"], ["x10-db"])
        self.assertEqual(view["missing"], [])
        # A target removed from bmc-targets.ini shows as missing, not dropped.
        view = self.store.view(["x10-db"], True)
        self.assertEqual(view["missing"], ["x9-lab"])
        self.assertEqual(view["racks"][0]["items"][0]["server"], "x9-lab")

    def test_simultaneous_saves_keep_exactly_one_editors_layout(self):
        self.store.save(roundtrip_layout(), 0, KNOWN, "carol")
        labels = ("PDU editor A", "PDU editor B")

        def edited(label):
            data = roundtrip_layout()
            pdu = next(item for rack in data["racks"] for item in rack["items"] if item.get("kind") == "pdu")
            pdu["label"] = label
            return data

        # Hold both editors inside validation until both are ready. They then race for the
        # store lock with the same expected version, which is the simultaneous-save case.
        barrier = threading.Barrier(2)
        real_validate = racks.validate

        def gated_validate(data, known):
            pdu = next((item for rack in data.get("racks", []) for item in rack.get("items", [])
                        if item.get("kind") == "pdu"), {})
            if pdu.get("label") in labels:
                barrier.wait(5)
            return real_validate(data, known)

        outcomes = []

        def editor(label):
            try:
                record, _ = self.store.save(edited(label), 1, KNOWN, label)
                outcomes.append(("saved", label, record["version"]))
            except racks.RackConflict:
                outcomes.append(("conflict", label, None))
            except Exception as error:  # reported below; an exception in a thread is otherwise easy to miss
                outcomes.append(("error", label, repr(error)))

        with mock.patch.object(racks, "validate", side_effect=gated_validate):
            threads = [threading.Thread(target=editor, args=(label,)) for label in labels]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
        self.assertEqual([thread.is_alive() for thread in threads], [False, False])
        self.assertEqual(sorted(kind for kind, _, _ in outcomes), ["conflict", "saved"], outcomes)
        self.assertEqual(next(version for kind, _, version in outcomes if kind == "saved"), 2)
        winner = next(label for kind, label, _ in outcomes if kind == "saved")
        loser = next(label for kind, label, _ in outcomes if kind == "conflict")
        stored = json.loads((self.dir / "racks.json").read_text())
        self.assertEqual((stored["version"], stored["updated_by"]), (2, winner))
        stored_text = json.dumps(stored)
        self.assertIn(winner, stored_text)
        self.assertNotIn(loser, stored_text)

    def test_only_machines_are_counted_and_the_console_is_a_connection(self):
        machines = ["x10", "x9-lab"]
        # Empty layout: two servers, both unplaced; @console is not a third.
        view = self.store.view(machines, True)
        self.assertEqual((view["servers"], view["unplaced"], view["missing"]), (machines, machines, []))
        self.assertEqual(view["console"], {"id": "@console", "machine": None})
        # An older caller that still lists @console among the targets gets the same answer.
        self.assertEqual(self.store.view(machines + [racks.CONSOLE_ID], True)["servers"], machines)
        # Both placed, one marked as the console's machine: nothing unplaced, nothing missing.
        record, notes = self.store.save(layout(rack(items=[
            {"server": "x10", "bottom": 1, "height": 2, "console": True},
            {"server": "x9-lab", "bottom": 3, "height": 2}])), 0, machines, "alice")
        view = self.store.view(machines, True)
        self.assertEqual((notes, view["unplaced"], view["missing"]), ([], [], []))
        self.assertEqual(view["console"]["machine"], "x10")
        # A layout saved earlier with the @console entry still loads, saves and opens the console,
        # and @console is neither unplaced nor missing.
        _, notes = self.store.save(layout(rack(items=[
            {"server": "@console", "bottom": 1, "height": 2},
            {"server": "x9-lab", "bottom": 3, "height": 2}])), 1, machines, "alice")
        view = self.store.view(machines, True)
        self.assertEqual((notes, view["unplaced"], view["missing"]), ([], ["x10"], []))
        self.assertEqual(view["console"]["machine"], "@console")

    def test_an_unreadable_file_is_reported_and_replaced_by_the_next_save(self):
        (self.dir / "racks.json").write_text("{not json")
        view = self.store.view(KNOWN, True)
        self.assertEqual((view["version"], view["racks"]), (0, []))
        self.assertIn("unreadable", view["load_error"])
        self.store.save(layout(rack()), 0, KNOWN, "alice")
        self.assertNotIn("load_error", self.store.view(KNOWN, True))

    def write_record(self, record):
        (self.dir / "racks.json").write_text(json.dumps(record))

    def assert_corrupt_record_falls_back(self, record):
        self.write_record(record)
        view = self.store.view(KNOWN, True)
        self.assertEqual((view["version"], view["racks"]), (0, []))
        self.assertIn("load_error", view)

    def test_a_corrupt_file_is_reported_and_replaced_by_the_next_save(self):
        for version in (None, "3", True, -1, -1.0, 1.5):
            with self.subTest(version=version):
                self.assert_corrupt_record_falls_back({"version": version, "racks": []})
        for entry in (None, "rack", [], 4):
            with self.subTest(rack_entry=entry):
                self.assert_corrupt_record_falls_back({"version": 4, "racks": [entry]})
        for items in ("bad", 123, None, {}, True):
            with self.subTest(items=items):
                broken = {"id": "rack-1", "name": "Rack A", "height": 42, "items": items}
                self.assert_corrupt_record_falls_back({"version": 4, "racks": [broken]})

        # The fallback is version 0, so the next save replaces the corrupt file instead of
        # crashing while trying to increment whatever value corruption left behind.
        self.write_record({"version": "3", "racks": []})
        record, _ = self.store.save(layout(rack()), 0, KNOWN, "alice")
        self.assertEqual(record["version"], 1)
        self.assertNotIn("load_error", self.store.view(KNOWN, True))

    def test_a_record_without_a_version_or_items_still_loads(self):
        self.write_record({"racks": [{"id": "rack-1", "name": "Rack A", "height": 42}]})
        view = self.store.view(KNOWN, True)
        self.assertEqual((view["version"], len(view["racks"])), (0, 1))
        self.assertNotIn("load_error", view)


class RackApiTest(GatewayCase):
    ADMIN = {"Cookie": "session=admin"}
    OPERATOR = {"Cookie": "session=op"}
    VIEWER = {"Cookie": "session=view"}
    LAYOUT = layout(rack(items=[{"server": "x9-lab", "bottom": 3, "height": 2, "console": True},
                                {"kind": "switch", "label": "ToR", "bottom": 42, "height": 1}]))

    def use_two_bmcs(self):
        """Give the running hub the fixture's second target without changing the shared GatewayCase."""
        config = self.temp / "targets.ini"
        text = config.read_text()
        if "[x10-db]" not in text:
            config.write_text(text + "\n[x10-db]\nhost = 127.0.0.1\nuser = ADMIN\npassword = ADMIN\n"
                              "access = control\ndriver = supermicro-x9\nweb = off\n")
            config.chmod(0o600)
        self.service.hub.targets = target_config.load(str(config))["targets"]

    def test_two_bmc_peripheral_and_legacy_console_layout_round_trips(self):
        self.use_two_bmcs()
        status, before = self.json_request("GET", "/hub/api/racks", headers=self.ADMIN)
        self.assertEqual((status, before["servers"], before["unplaced"], before["missing"]),
                         (200, ["x10-db", "x9-lab"], ["x10-db", "x9-lab"], []))
        self.assertEqual(before["console"], {"id": "@console", "machine": None})

        fixture = roundtrip_layout()
        status, saved = self.json_request("PUT", "/hub/api/racks", dict(fixture, version=0), self.ADMIN)
        self.assertEqual((status, saved["version"], saved["notes"]), (200, 1, []))
        self.assertEqual(saved["racks"], fixture["racks"])
        self.assertEqual((saved["servers"], saved["unplaced"], saved["missing"]),
                         (["x10-db", "x9-lab"], [], []))
        self.assertEqual(saved["console"], {"id": "@console", "machine": "@console"})
        self.assertEqual(len(saved["servers"]), 2)  # @console is a connection, never a third server.

        # A viewer reload sees the same physical layout and counts but not edit permission.
        status, reloaded = self.json_request("GET", "/hub/api/racks", headers=self.VIEWER)
        self.assertEqual((status, reloaded["version"], reloaded["can_edit"]), (200, 1, False))
        self.assertEqual(reloaded["racks"], fixture["racks"])
        self.assertEqual((reloaded["servers"], reloaded["unplaced"], reloaded["missing"]),
                         (["x10-db", "x9-lab"], [], []))
        self.assertEqual(reloaded["console"]["machine"], "@console")

        # The reloaded representation is itself a valid editor payload: a no-change round trip
        # is accepted against its own version and preserves every identity, U range and peripheral.
        status, again = self.json_request("PUT", "/hub/api/racks",
                                          {"version": 1, "racks": reloaded["racks"]}, self.ADMIN)
        self.assertEqual((status, again["version"], again["notes"]), (200, 2, []))
        self.assertEqual(again["racks"], reloaded["racks"])
        self.assertEqual((again["servers"], again["unplaced"], again["missing"]),
                         (["x10-db", "x9-lab"], [], []))

    def test_every_role_reads_and_only_an_admin_writes(self):
        self.assertEqual(self.json_request("GET", "/hub/api/racks")[0], 401)
        for headers, can_edit in ((self.VIEWER, False), (self.OPERATOR, False), (self.ADMIN, True)):
            status, view = self.json_request("GET", "/hub/api/racks", headers=headers)
            self.assertEqual((status, view["can_edit"], view["version"]), (200, can_edit, 0))
            self.assertEqual((view["servers"], view["unplaced"]), (["x9-lab"], ["x9-lab"]))
            self.assertEqual(view["console"], {"id": "@console", "machine": None})
        for headers in (self.VIEWER, self.OPERATOR):
            status, reply = self.json_request("PUT", "/hub/api/racks", dict(self.LAYOUT, version=0), headers)
            self.assertEqual((status, reply), (403, {"error": "admin role required"}))
        self.assertFalse((self.temp / "agent" / "racks.json").exists())
        self.assertEqual(self.json_request("POST", "/hub/api/racks", {}, self.ADMIN)[0], 405)

        # The refusal is enforced after a layout exists too, not just before the first save.
        status, saved = self.json_request("PUT", "/hub/api/racks", dict(self.LAYOUT, version=0), self.ADMIN)
        self.assertEqual((status, saved["version"]), (200, 1))
        before = copy.deepcopy(saved["racks"])
        changed = copy.deepcopy(self.LAYOUT)
        changed["racks"][0]["items"][1]["label"] = "Viewer overwrite"
        for headers in (self.VIEWER, self.OPERATOR):
            status, reply = self.json_request("PUT", "/hub/api/racks", dict(changed, version=1), headers)
            self.assertEqual((status, reply), (403, {"error": "admin role required"}))
        status, after = self.json_request("GET", "/hub/api/racks", headers=self.ADMIN)
        self.assertEqual((status, after["version"], after["racks"]), (200, 1, before))

    def test_save_with_a_version_audits_and_returns_the_new_etag(self):
        status, headers, _ = self.request("GET", "/hub/api/racks", headers=self.ADMIN)
        self.assertEqual(headers["ETag"], '"racks-0"')
        self.assertEqual(self.json_request("PUT", "/hub/api/racks", self.LAYOUT, self.ADMIN)[0], 428)
        status, headers, raw = self.request("PUT", "/hub/api/racks", self.LAYOUT,
                                            {**self.ADMIN, "If-Match": '"racks-0"'})
        view = json.loads(raw)
        self.assertEqual((status, view["version"], headers["ETag"]), (200, 1, '"racks-1"'))
        self.assertEqual(view["unplaced"], [])
        self.assertEqual(view["racks"][0]["id"], "rack-1")
        audit = [json.loads(line) for line in self.work.audit.read_text().splitlines()]
        self.assertEqual((audit[-1]["tool"], audit[-1]["actor"], audit[-1]["arguments"]),
                         ("rack_layout_save", "alice", {"version": 1, "racks": 1, "items": 2,
                                                        "servers": ["x9-lab"]}))
        # A second editor still on version 0 is refused and sees the current layout. Its empty
        # layout would have erased the first editor's work if the conflict were not respected.
        winner_racks = copy.deepcopy(view["racks"])
        audit_lines = self.work.audit.read_text().splitlines()
        status, reply = self.json_request("PUT", "/hub/api/racks", dict(layout(), version=0), self.ADMIN)
        self.assertEqual(status, 409)
        self.assertIn("changed", reply["error"])
        self.assertEqual((reply["current"]["version"], reply["current"]["racks"]), (1, winner_racks))
        status, view = self.json_request("GET", "/hub/api/racks", headers=self.VIEWER)
        self.assertEqual((view["version"], view["updated_by"], view["racks"]), (1, "alice", winner_racks))
        self.assertEqual(len(view["racks"][0]["items"]), 2)
        self.assertEqual(self.work.audit.read_text().splitlines(), audit_lines)  # a refused overwrite is not audited as a save

    def test_invalid_layouts_list_their_problems(self):
        bad = layout(rack(height=12, items=[{"server": "x9-lab", "bottom": 1, "height": 2},
                                            {"kind": "pdu", "bottom": 2, "height": 1},
                                            {"kind": "blank", "bottom": 12, "height": 2}]))
        status, reply = self.json_request("PUT", "/hub/api/racks", dict(bad, version=0), self.ADMIN)
        self.assertEqual(status, 400)
        self.assertEqual(len(reply["problems"]), 2, reply)
        status, reply = self.json_request("PUT", "/hub/api/racks", dict(layout(rack(items=[
            {"server": "gone", "bottom": 1, "height": 1}])), version=0), self.ADMIN)
        self.assertEqual((status, reply["missing"], reply["notes"]),
                         (200, ["gone"], ["gone is not in bmc-targets.ini (renamed or removed?)"]))

    def test_a_saved_console_entry_is_not_a_machine(self):
        status, reply = self.json_request("PUT", "/hub/api/racks", dict(layout(rack(items=[
            {"server": "@console", "bottom": 1, "height": 2}])), version=0), self.ADMIN)
        self.assertEqual((status, reply["notes"], reply["missing"]), (200, [], []))
        self.assertEqual((reply["servers"], reply["unplaced"]), (["x9-lab"], ["x9-lab"]))
        self.assertEqual(reply["console"]["machine"], "@console")


if __name__ == "__main__":
    unittest.main()
