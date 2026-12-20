import io
import json
import urllib.error
from unittest.mock import patch
from test_hub_gateway import GatewayCase, hub
from playbook import MemoryDiagnosticWorkflow  # noqa: E402

REPORT = "Memtest86+\nErrors: 4\nFailing Address: 0xABCDEF\nDIMM: CPU0_A1"
BOARD = {"machine_id": "host", "frus": [{"source_locator": "CPU0_A1", "slot_label": "A1"}]}

WINDOW = ("2026-12-19T12:00:00Z", "2026-12-19T12:05:00Z")
HOST_A_REPORT = "Memtest86+\nErrors: 4\nFailing Address: 0xABCDEF\nDIMM: CPU0_A1"
HOST_B_REPORT = "Memtest86+\nErrors: 4\nFailing Address: 0x123456\nDIMM: P1-DIMMA1"
HOST_A_BOARD = {"machine_id": "host-a", "frus": [{"source_locator": "CPU0_A1", "slot_label": "A1"}]}
HOST_B_BOARD = {"machine_id": "host-b", "frus": [{"source_locator": "P1-DIMMA1", "slot_label": "A1"}]}
HOST_A_SEL = {"machine_id": "host-a", "timestamp": "2026-12-19T12:02:00Z",
              "locator": "CPU0_A1", "message": "Correctable Memory ECC"}
STALE_SEL = {"machine_id": "host-a", "timestamp": "2026-12-18T12:02:00Z",
             "locator": "CPU0_A1", "message": "Correctable Memory ECC"}
HOST_A_EDAC_DELTA = {"machine_id": "host-a", "window_start": WINDOW[0], "window_end": WINDOW[1],
                     "locator": "mc0/dimm0", "label": "CPU0_A1",
                     "delta_corrected": 2, "delta_uncorrected": 0}


class MemtestTest(GatewayCase):
    def test_tool_and_exact_map(self):
        result, _ = self.service.hub.call("analyze_memtest", {"machine_id": "host", "transcript": REPORT})
        self.assertEqual(result["addresses"], ["0xABCDEF"])
        self.assertEqual(hub.mcp.memtest.draft(result, BOARD)["slot_label"], "A1")
        for board in ({}, dict(BOARD, machine_id="wrong"), dict(BOARD, frus=BOARD["frus"] * 2)):
            self.assertIsNone(hub.mcp.memtest.draft(result, board))
        for report in ("Errors: 0", "Errors: 1", "Failing Address: abcd", REPORT + "\nDIMM: other",
                       REPORT + "\nErrors: 0", "Errors: 0\nDIMM: CPU0_A1"):
            self.assertIsNone(hub.mcp.memtest.analyze("host", report)["locator"])

    def test_ambiguous_evidence_never_selects_a_slot(self):
        for line in ("DIMM: P1 B1", "DIMM: P1_B1 (channel 2)", "DIMM locator:",
                     "Second locator: B2", "Final Errors: 0.", "Errors: 0, passed",
                     "Errors: unknown", "Errors: 1,000"):
            with self.subTest(line=line):
                result = hub.mcp.memtest.analyze("host", REPORT + "\n" + line)
                self.assertIsNone(result["locator"])
                self.assertIsNone(hub.mcp.memtest.draft(result, BOARD))

    def test_browser_draft(self):
        def post(machine="host", headers=None):
            return self.json_request("POST", "/hub/api/memtest", {"machine_id": machine, "transcript": REPORT},
                                     headers=headers)
        self.assertEqual(post()[0], 401)
        cookie = {"Cookie": "session=op"}
        self.assertEqual(post("../other", cookie)[0], 400)
        real = hub.urllib.request.urlopen

        def open_map(request, **kwargs):
            if request.full_url.endswith("/api/component-map/host"):
                self.assertEqual(request.get_header("Cookie"), "session=op")
                return io.BytesIO(json.dumps(BOARD).encode())
            return real(request, **kwargs)

        with patch.object(hub.urllib.request, "urlopen", open_map):
            self.assertEqual(post(headers=cookie)[1]["draft"]["slot_label"], "A1")

    def test_workflow_run_output_exercises_the_same_draft_in_diagnose_without_saving(self):
        self.service.hub.targets["x9-lab"]["inventory_id"] = "host-a"
        workflow = MemoryDiagnosticWorkflow(
            self.service.hub, self.temp / "memory-workflow",
            component_map_reader=lambda machine_id: HOST_A_BOARD if machine_id == "host-a" else None)
        proposal = workflow.propose("x9-lab", "memtest86plus", "operator")
        run_id = proposal["id"]
        workflow.select_entry(run_id, "memtest86plus", "operator", operator_approved=True)
        workflow.record_boot(run_id, "memtest86plus", "operator", operator_attested=True)
        received = workflow.submit_transcript(run_id, HOST_A_REPORT, run_id, "operator")
        self.assertEqual(received["map_match"]["status"], "matched")
        self.assertEqual(received["map_match"]["draft"]["slot_label"], "A1")
        self.assertEqual(received["evidence"]["run_id"], run_id)

        real = hub.urllib.request.urlopen

        def open_map(request, **kwargs):
            if "/api/diagnostics/memory" in request.full_url:
                raise AssertionError("Diagnose review must not save the workflow draft automatically")
            if request.full_url.endswith("/api/component-map/host-a"):
                return io.BytesIO(json.dumps(HOST_A_BOARD).encode())
            return real(request, **kwargs)

        with patch.object(hub.urllib.request, "urlopen", open_map):
            status, body = self.json_request(
                "POST", "/hub/api/memtest",
                {"machine_id": "host-a", "transcript": received["evidence"]["transcript"]},
                headers={"Cookie": "session=op"})
        self.assertEqual(status, 200)
        self.assertEqual(body["draft"], received["map_match"]["draft"])
        self.assertEqual(body["next_step"], "Review the proposed slot and evidence before recording.")

    def test_evidence_fields_and_cross_host_isolation(self):
        # Coherent fixture: host-a has a memtest transcript, in-window SEL entry, and EDAC delta,
        # while host-b reuses the same physical slot label ("A1") with its own locator.
        self.assertTrue(WINDOW[0] <= HOST_A_SEL["timestamp"] <= WINDOW[1])
        self.assertFalse(WINDOW[0] <= STALE_SEL["timestamp"] <= WINDOW[1])
        self.assertEqual(HOST_A_EDAC_DELTA["machine_id"], HOST_A_BOARD["machine_id"])
        self.assertEqual((HOST_A_EDAC_DELTA["window_start"], HOST_A_EDAC_DELTA["window_end"]), WINDOW)

        result_a, _ = self.service.hub.call("analyze_memtest", {"machine_id": "host-a", "transcript": HOST_A_REPORT})
        self.assertEqual(result_a["machine_id"], "host-a")
        self.assertEqual(result_a["addresses"], ["0xABCDEF"])
        self.assertEqual(result_a["locator"], "CPU0_A1")
        self.assertEqual(result_a["max_reported_errors"], 4)
        self.assertEqual(result_a["next_step"], "Check the exact locator against the reviewed component map in Diagnose.")

        proposed_a = hub.mcp.memtest.draft(result_a, HOST_A_BOARD)
        self.assertEqual(proposed_a, {
            "machine_id": "host-a",
            "slot_label": "A1",
            "locator": "CPU0_A1",
            "evidence": "memtest; locator CPU0_A1; reported errors 4; failing addresses 0xABCDEF",
            "confidence": 0.5,
        })
        self.assertNotIn("0xABCDEF", proposed_a["locator"])
        self.assertNotIn("0xABCDEF", proposed_a["slot_label"])

        for board in (
            HOST_B_BOARD,
            {"machine_id": "host-b", "frus": HOST_A_BOARD["frus"]},
            {"machine_id": "host-a", "frus": [{"source_locator": "P1-DIMMA1", "slot_label": "A1"}]},
            {"machine_id": "host-a", "frus": [{"source_locator": "CPU0_A1", "slot_label": ""}]},
            {"machine_id": "host-a", "frus": HOST_A_BOARD["frus"] * 2},
        ):
            with self.subTest(board=board):
                self.assertIsNone(hub.mcp.memtest.draft(result_a, board))

        self.assertIsNone(hub.mcp.memtest.draft(hub.mcp.memtest.analyze("host-b", HOST_A_REPORT), HOST_A_BOARD))
        result_b = hub.mcp.memtest.analyze("host-b", HOST_B_REPORT)
        self.assertEqual(hub.mcp.memtest.draft(result_b, HOST_B_BOARD), {
            "machine_id": "host-b",
            "slot_label": "A1",
            "locator": "P1-DIMMA1",
            "evidence": "memtest; locator P1-DIMMA1; reported errors 4; failing addresses 0x123456",
            "confidence": 0.5,
        })

    def test_unresolved_cases_and_uncertainty_messages(self):
        cases = (
            ("zero_errors", "Memtest86+\nErrors: 0\nDIMM: CPU0_A1",
             "Collect an explicit nonzero error count or failing address."),
            ("zero_errors_with_address", "Memtest86+\nErrors: 0\nFailing Address: 0xABCDEF\nDIMM: CPU0_A1",
             "Conflicting results. Check the final error count from a single run."),
            ("address_only", "Memtest86+\nFailing Address: 0xABCDEF",
             "No unique locator. Check EDAC or the BMC event log for this target and run."),
            ("address_with_errors_no_locator", "Memtest86+\nErrors: 4\nFailing Address: 0xABCDEF",
             "No unique locator. Check EDAC or the BMC event log for this target and run."),
            ("unknown_locator", "Memtest86+\nErrors: 4\nFailing Address: 0xABCDEF\nDIMM: unknown",
             "No unique locator. Check EDAC or the BMC event log for this target and run."),
            ("none_locator", "Memtest86+\nErrors: 4\nFailing Address: 0xABCDEF\nDIMM: none",
             "No unique locator. Check EDAC or the BMC event log for this target and run."),
            ("unavailable_locator", "Memtest86+\nErrors: 4\nFailing Address: 0xABCDEF\nDIMM: unavailable",
             "No unique locator. Check EDAC or the BMC event log for this target and run."),
            ("multiple_locators", HOST_A_REPORT + "\nDIMM: CPU0_B1",
             "No unique locator. Check EDAC or the BMC event log for this target and run."),
            ("stale_sel_prefixed_locator",
             HOST_A_REPORT + f"\nSEL {STALE_SEL['timestamp']} {STALE_SEL['message']} | DIMM: {STALE_SEL['locator']}",
             "No unique locator. Check EDAC or the BMC event log for this target and run."),
            ("edac_prefixed_locator",
             HOST_A_REPORT + f"\nEDAC {HOST_A_EDAC_DELTA['locator']} delta=+{HOST_A_EDAC_DELTA['delta_corrected']} | locator: CPU0_A1",
             "No unique locator. Check EDAC or the BMC event log for this target and run."),
            ("unrecognized_error_count", "Memtest86+\nErrors: unknown\nFailing Address: 0xABCDEF\nDIMM: CPU0_A1",
             "Unrecognized error count. Check the original report before assigning a slot."),
        )
        for name, transcript, expected_message in cases:
            with self.subTest(case=name):
                result = hub.mcp.memtest.analyze("host-a", transcript)
                self.assertIsNone(result["locator"])
                self.assertIsNone(hub.mcp.memtest.draft(result, HOST_A_BOARD))
                self.assertEqual(result["next_step"], expected_message)

    def test_browser_unresolved_and_wrong_board_never_guess(self):
        cookie = {"Cookie": "session=op"}
        real = hub.urllib.request.urlopen
        map_calls = []
        board_response = HOST_A_BOARD

        def open_map(request, **kwargs):
            if "/api/diagnostics/memory" in request.full_url:
                raise AssertionError("memtest review must never save a finding automatically")
            if "/api/component-map/" in request.full_url:
                map_calls.append(request.full_url)
                if isinstance(board_response, Exception):
                    raise board_response
                return io.BytesIO(json.dumps(board_response).encode())
            return real(request, **kwargs)

        def post(payload):
            return self.json_request("POST", "/hub/api/memtest", payload, headers=cookie)

        with patch.object(hub.urllib.request, "urlopen", open_map):
            for name, payload, expected_step in (
                ("address_only", {"machine_id": "host-a", "transcript": "Memtest86+\nFailing Address: 0xABCDEF"},
                 "No unique locator. Check EDAC or the BMC event log for this target and run."),
                ("zero_errors", {"machine_id": "host-a", "transcript": "Memtest86+\nErrors: 0\nDIMM: CPU0_A1"},
                 "Collect an explicit nonzero error count or failing address."),
                ("multiple_locators", {"machine_id": "host-a", "transcript": HOST_A_REPORT + "\nDIMM: CPU0_B1"},
                 "No unique locator. Check EDAC or the BMC event log for this target and run."),
                # Current endpoint reads only machine_id and transcript; out-of-band SEL/EDAC/window
                # fields are not auto-joined or used to guess a physical slot.
                ("out_of_band_sel_edac", {
                    "machine_id": "host-a",
                    "transcript": "Memtest86+\nErrors: 4\nFailing Address: 0xABCDEF",
                    "sel": HOST_A_SEL,
                    "edac": HOST_A_EDAC_DELTA,
                    "window": list(WINDOW),
                }, "No unique locator. Check EDAC or the BMC event log for this target and run."),
            ):
                with self.subTest(case=name):
                    status, body = post(payload)
                    self.assertEqual(status, 200)
                    self.assertIsNone(body["locator"])
                    self.assertIsNone(body["draft"])
                    self.assertEqual(body["next_step"], expected_step)
            self.assertEqual(map_calls, [])

            for name, response in (
                ("wrong_host_board", HOST_B_BOARD),
                ("wrong_host_same_locator", {"machine_id": "host-b", "frus": HOST_A_BOARD["frus"]}),
                ("missing_map_404", urllib.error.HTTPError("http://auth/api/component-map/host-a", 404, "Not Found", {}, None)),
            ):
                with self.subTest(case=name):
                    board_response = response
                    status, body = post({"machine_id": "host-a", "transcript": HOST_A_REPORT})
                    self.assertEqual(status, 200)
                    self.assertEqual(body["locator"], "CPU0_A1")
                    self.assertIsNone(body["draft"])
                    self.assertEqual(body["next_step"], "No exact reviewed map match. Verify the target and locator.")

            board_response = HOST_A_BOARD
            status, body = post({"machine_id": "host-a", "transcript": HOST_A_REPORT})
            self.assertEqual(status, 200)
            self.assertEqual(body["addresses"], ["0xABCDEF"])
            self.assertEqual(body["locator"], "CPU0_A1")
            self.assertEqual(body["draft"], {
                "machine_id": "host-a",
                "slot_label": "A1",
                "locator": "CPU0_A1",
                "evidence": "memtest; locator CPU0_A1; reported errors 4; failing addresses 0xABCDEF",
                "confidence": 0.5,
            })
            self.assertEqual(body["next_step"], "Review the proposed slot and evidence before recording.")
            self.assertTrue(all(url.endswith("/api/component-map/host-a") for url in map_calls))
            self.assertEqual(len(map_calls), 4)
