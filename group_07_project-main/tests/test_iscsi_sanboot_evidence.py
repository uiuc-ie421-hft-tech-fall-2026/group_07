"""Offline SAN-root evidence validator tests: synthetic pass, partial evidence and precise failures."""

import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/iscsi_sanboot_evidence.py"
spec = importlib.util.spec_from_file_location("iscsi_sanboot_evidence", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

TRIAL = "disk09-lab-a"
ROOT_IQN = "iqn.2026-12.kvm-lab.invalid:os-root-a"
WORK_IQN = "iqn.2026-12.kvm-lab.invalid:work-data-a"
MARKER_TOKEN = "disk09-lab-a-4f9c2e71a903"
PROBE_TOKEN = "disk09-lab-a-link-81bd0a44c2"


def byte_payload(token, evidence_ref):
    content = (token + "\n").encode("ascii")
    return {
        "token": token,
        "byte_length": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "content_hex": content.hex(),
        "evidence_ref": evidence_ref,
    }


def marker_write(token=MARKER_TOKEN):
    row = byte_payload(token, "private-evidence/disk09-lab-a/boot1-marker-write")
    row.update({"status": "written", "synced": "yes"})
    return row


def marker_read(token=MARKER_TOKEN):
    row = byte_payload(token, "private-evidence/disk09-lab-a/boot2-marker-read")
    row["status"] = "read"
    return row


def fill_event(event, timestamp, ref):
    event.update({"status": "observed", "at": timestamp, "evidence_ref": ref})


def passing_record():
    record = copy.deepcopy(module.evidence_template())
    record["capture"].update({
        "status": "complete",
        "captured_at": "2026-12-21T00:09:20Z",
        "operator_ref": "operator-redacted",
        "evidence_ref": "private-evidence/disk09-lab-a/redacted-bundle",
    })
    record["trial"].update({
        "id": TRIAL,
        "started_at": "2026-12-21T00:00:00Z",
        "completed_at": "2026-12-21T00:09:00Z",
        "firmware_mode": "uefi",
        "lab_only": "yes",
        "disposable_vm": "yes",
        "disposable_backing": "yes",
        "isolated_network": "yes",
    })
    record["artifacts"]["installer_image"].update({
        "id": "installer-image-a", "kind": "http_iso",
    })
    record["artifacts"]["root_lun"].update({
        "id": "root-lun-a", "portal_ref": "portal-a", "target_iqn": ROOT_IQN, "lun": 1,
    })
    record["artifacts"]["work_lun"] = {
        "id": "work-lun-a", "role": "work_data", "kind": "iscsi_lun",
        "portal_ref": "portal-a", "target_iqn": WORK_IQN, "lun": 1,
    }

    timelines = [
        ["2026-12-21T00:01:00Z", "2026-12-21T00:01:08Z", "2026-12-21T00:01:35Z",
         "2026-12-21T00:01:39Z", "2026-12-21T00:01:44Z", "2026-12-21T00:02:20Z"],
        ["2026-12-21T00:05:00Z", "2026-12-21T00:05:08Z", "2026-12-21T00:05:35Z",
         "2026-12-21T00:05:39Z", "2026-12-21T00:05:44Z", "2026-12-21T00:06:20Z"],
    ]
    for index, boot in enumerate(record["boots"], start=1):
        boot["firmware_mode"] = "uefi"
        for phase, timestamp in zip(module.PHASES, timelines[index - 1]):
            fill_event(boot["timeline"][phase], timestamp,
                       f"private-evidence/disk09-lab-a/boot{index}-{phase}")
        boot["root"].update({
            "source": "iscsi",
            "portal_ref": "portal-a",
            "target_iqn": ROOT_IQN,
            "lun": 1,
            "session_ref": f"session-boot{index}-a",
            "backing_id": "root-lun-a",
            "evidence_ref": f"private-evidence/disk09-lab-a/boot{index}-root",
        })
    record["boots"][0]["marker_written"] = marker_write()
    record["boots"][1]["marker_read"] = marker_read()

    record["delete_guard"].update({
        "at": "2026-12-21T00:07:00Z",
        "object_id": "root-lun-a",
        "session_ref": "session-boot2-a",
        "active_sessions": 1,
        "attempted": "yes",
        "result": "refused",
        "refusal_reason": "active_session",
        "object_present_after": "yes",
        "evidence_ref": "private-evidence/disk09-lab-a/delete-refused",
    })
    record["delete_guard"]["identity_after"].update({
        "backing_id": "root-lun-a", "target_iqn": ROOT_IQN, "lun": 1,
    })

    probe = byte_payload(PROBE_TOKEN, "private-evidence/disk09-lab-a/link-loss-write")
    probe.update({
        "attempted": "yes",
        "system_result": "failed",
        "bytes_after_reconnect": "absent",
    })
    record["link_loss"].update({
        "link_down_at": "2026-12-21T00:08:00Z",
        "link_up_at": "2026-12-21T00:08:20Z",
    })
    record["link_loss"]["write_probe"] = probe
    record["link_loss"]["reconnect"].update({
        "observed": "yes",
        "portal_ref": "portal-a",
        "target_iqn": ROOT_IQN,
        "lun": 1,
        "backing_id": "root-lun-a",
        "session_ref": "session-boot2-a",
        "evidence_ref": "private-evidence/disk09-lab-a/reconnect",
    })
    record["link_loss"]["post_reconnect_write"].update({
        "attempted": "yes",
        "verified": "yes",
        "backing_id": "root-lun-a",
        "session_ref": "session-boot2-a",
        "evidence_ref": "private-evidence/disk09-lab-a/post-reconnect-write",
    })
    return record


def check(result, check_id):
    matches = [row for row in result["checks"] if row["id"] == check_id]
    if len(matches) != 1:
        raise AssertionError(f"missing unique check {check_id}")
    return matches[0]


class IscsiSanbootEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="iscsi-sanboot-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_template_is_structurally_valid_but_everything_remains_partial(self):
        template = module.evidence_template()
        self.assertEqual(module.document_errors(template), [])
        result = module.validate_evidence(template)
        self.assertEqual(result["verdict"], "partial")
        self.assertEqual(check(result, "document")["status"], "pass")
        self.assertGreaterEqual(result["summary"]["partial"], 8)
        self.assertFalse(result["sanboot_root_evidence_sufficient"])

    def test_well_formed_synthetic_record_passes_every_check(self):
        result = module.validate_evidence(passing_record())
        self.assertEqual(result["verdict"], "pass", result)
        self.assertEqual(result["summary"], {"pass": 10, "partial": 0, "fail": 0})
        self.assertTrue(all(row["status"] == "pass" for row in result["checks"]))
        self.assertTrue(result["sanboot_root_evidence_sufficient"])
        self.assertIn("offline document validation only", result["scope"])

    def test_installer_root_and_work_identifiers_cannot_be_conflated(self):
        for mode in ("installer", "work", "tuple"):
            with self.subTest(mode=mode):
                record = passing_record()
                if mode == "installer":
                    record["artifacts"]["root_lun"]["id"] = "installer-image-a"
                elif mode == "work":
                    record["artifacts"]["work_lun"]["id"] = "root-lun-a"
                else:
                    record["artifacts"]["work_lun"]["target_iqn"] = ROOT_IQN
                result = module.validate_evidence(record)
                self.assertEqual(result["verdict"], "fail")
                self.assertEqual(check(result, "artifact_separation")["status"], "fail")

    def test_unknown_firmware_is_partial_and_contradictory_firmware_fails(self):
        record = passing_record()
        record["trial"]["firmware_mode"] = "unknown"
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "partial")
        self.assertEqual(check(result, "firmware_mode")["status"], "partial")

        record = passing_record()
        record["boots"][1]["firmware_mode"] = "legacy"
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual(check(result, "firmware_mode")["status"], "fail")

    def test_loader_only_boot_is_partial_not_a_san_root_success(self):
        record = passing_record()
        boot = record["boots"][1]
        for phase in module.PHASES[2:]:
            boot["timeline"][phase].update({"status": "not_reached", "at": "", "evidence_ref": ""})
        boot["root"]["source"] = "unknown"
        boot["marker_read"]["status"] = "unknown"
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "partial")
        timeline = check(result, "boot_timeline")
        self.assertEqual(timeline["status"], "partial")
        self.assertTrue(any("loader-only" in reason for reason in timeline["reasons"]))

    def test_observed_progress_after_not_reached_is_contradictory(self):
        record = passing_record()
        record["boots"][0]["timeline"]["initramfs_login"]["status"] = "not_reached"
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "fail")
        reasons = check(result, "boot_timeline")["reasons"]
        self.assertTrue(any("contradicts" in reason or "observed after" in reason for reason in reasons))

    def test_ram_installer_or_wrong_target_root_never_counts_as_san_root(self):
        for mode, mutate in (
            ("ram", lambda root: root.update({"source": "ram"})),
            ("installer", lambda root: root.update({"source": "installer_image"})),
            ("wrong-target", lambda root: root.update({"target_iqn": WORK_IQN})),
            ("wrong-backing", lambda root: root.update({"backing_id": "work-lun-a"})),
        ):
            with self.subTest(mode=mode):
                record = passing_record()
                mutate(record["boots"][0]["root"])
                result = module.validate_evidence(record)
                self.assertEqual(result["verdict"], "fail")
                self.assertEqual(check(result, "root_identity")["status"], "fail")

    def test_copy_pasted_boot_session_is_stale_contradictory_evidence(self):
        record = passing_record()
        record["boots"][1]["root"]["session_ref"] = "session-boot1-a"
        record["delete_guard"]["session_ref"] = "session-boot1-a"
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "fail")
        self.assertTrue(any("reuse" in reason for reason in check(result, "root_identity")["reasons"]))

    def test_repeat_boot_marker_must_be_byte_identical(self):
        record = passing_record()
        record["boots"][1]["marker_read"] = marker_read("disk09-lab-a-beef0011aa22")
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "fail")
        reasons = check(result, "repeat_boot_marker")["reasons"]
        self.assertTrue(any("differ" in reason for reason in reasons))

    def test_missing_marker_read_is_partial(self):
        record = passing_record()
        record["boots"][1]["marker_read"]["status"] = "unknown"
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "partial")
        self.assertEqual(check(result, "repeat_boot_marker")["status"], "partial")

    def test_delete_guard_cannot_use_the_finished_first_boot_session(self):
        record = passing_record()
        record["delete_guard"]["session_ref"] = "session-boot1-a"
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "fail")
        reasons = check(result, "delete_guard")["reasons"]
        self.assertTrue(any("second-boot" in reason for reason in reasons))

    def test_delete_success_or_absent_object_fails_but_wrong_session_count_is_partial(self):
        record = passing_record()
        record["delete_guard"]["result"] = "deleted"
        record["delete_guard"]["object_present_after"] = "no"
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual(check(result, "delete_guard")["status"], "fail")

        record = passing_record()
        record["delete_guard"]["active_sessions"] = 2
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "partial")
        self.assertEqual(check(result, "delete_guard")["status"], "partial")

    def test_link_loss_reconnect_to_different_backing_session_or_bytes_fails(self):
        for mode in ("backing", "session", "bytes"):
            with self.subTest(mode=mode):
                record = passing_record()
                if mode == "backing":
                    record["link_loss"]["reconnect"]["backing_id"] = "other-lun-a"
                elif mode == "session":
                    record["link_loss"]["reconnect"]["session_ref"] = "session-other-a"
                    record["link_loss"]["post_reconnect_write"]["session_ref"] = "session-other-a"
                else:
                    record["link_loss"]["write_probe"]["bytes_after_reconnect"] = "different"
                result = module.validate_evidence(record)
                self.assertEqual(result["verdict"], "fail")
                self.assertEqual(check(result, "link_loss_integrity")["status"], "fail")

    def test_link_loss_unknown_write_evidence_is_partial(self):
        record = passing_record()
        record["link_loss"]["write_probe"]["system_result"] = "unknown"
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "partial")
        self.assertEqual(check(result, "link_loss_integrity")["status"], "partial")

    def test_same_identity_reconnect_allows_a_deferred_successful_write(self):
        record = passing_record()
        record["link_loss"]["write_probe"]["system_result"] = "succeeded"
        record["link_loss"]["write_probe"]["bytes_after_reconnect"] = "byte_identical"
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "pass", result)

    def test_stale_or_time_traveling_capture_fails(self):
        for captured_at in ("2026-12-21T01:09:01Z", "2026-12-21T00:08:59Z"):
            with self.subTest(captured_at=captured_at):
                record = passing_record()
                record["capture"]["captured_at"] = captured_at
                result = module.validate_evidence(record)
                self.assertEqual(result["verdict"], "fail")
                self.assertEqual(check(result, "capture_freshness")["status"], "fail")

    def test_missing_shape_field_and_network_identifier_fail_document_validation(self):
        record = passing_record()
        del record["delete_guard"]["active_sessions"]
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual(check(result, "document")["status"], "fail")
        self.assertTrue(any("active_sessions" in reason for reason in check(result, "document")["reasons"]))

        record = passing_record()
        record["capture"]["evidence_ref"] = "private-evidence/192.0.2.10/capture"
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "fail")
        reasons = check(result, "document")["reasons"]
        self.assertTrue(any("network identifier" in reason for reason in reasons))

    def test_reserved_iqn_pseudonyms_and_compressed_network_identifiers_are_enforced(self):
        record = passing_record()
        real_iqn = "iqn.2026-12.com.example:os-root-a"
        record["artifacts"]["root_lun"]["target_iqn"] = real_iqn
        for boot in record["boots"]:
            boot["root"]["target_iqn"] = real_iqn
        record["delete_guard"]["identity_after"]["target_iqn"] = real_iqn
        record["link_loss"]["reconnect"]["target_iqn"] = real_iqn
        result = module.validate_evidence(record)
        self.assertEqual(result["verdict"], "fail")
        reasons = check(result, "document")["reasons"]
        self.assertTrue(any(".invalid" in reason for reason in reasons))

        for identifier in ("::1", "2001:db8::", "00-11-22-33-44-55"):
            with self.subTest(identifier=identifier):
                record = passing_record()
                record["delete_guard"]["refusal_reason"] = "active_session " + identifier
                result = module.validate_evidence(record)
                self.assertEqual(result["verdict"], "fail")
                reasons = check(result, "document")["reasons"]
                self.assertTrue(any("network identifier" in reason for reason in reasons))

    def test_cli_outputs_machine_readable_pass_and_partial_exit_status(self):
        evidence = self.root / "evidence.json"
        evidence.write_text(json.dumps(passing_record()))
        output = io.StringIO()
        with mock.patch("sys.stdout", output):
            status = module.main([str(evidence)])
        self.assertEqual(status, 0)
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["verdict"], "pass")
        self.assertEqual(payload["schema"], module.VALIDATION_SCHEMA_VERSION)

        partial = passing_record()
        partial["trial"]["firmware_mode"] = "unknown"
        evidence.write_text(json.dumps(partial))
        output = io.StringIO()
        with mock.patch("sys.stdout", output):
            status = module.main([str(evidence)])
        self.assertEqual(status, 2)
        self.assertEqual(json.loads(output.getvalue())["verdict"], "partial")

    def test_cli_malformed_json_fails_and_input_is_not_modified(self):
        evidence = self.root / "bad.json"
        original = b'{"schema": malformed json'
        evidence.write_bytes(original)
        payload, status = module.validate_file(evidence)
        self.assertEqual(status, 1)
        self.assertEqual(payload["verdict"], "fail")
        self.assertEqual(evidence.read_bytes(), original)

    def test_cli_template_is_valid_intake_shape(self):
        output = io.StringIO()
        with mock.patch("sys.stdout", output):
            status = module.main(["--template"])
        self.assertEqual(status, 0)
        template = json.loads(output.getvalue())
        self.assertEqual(template["schema"], module.SCHEMA_VERSION)
        self.assertEqual(module.document_errors(template), [])


if __name__ == "__main__":
    unittest.main()
