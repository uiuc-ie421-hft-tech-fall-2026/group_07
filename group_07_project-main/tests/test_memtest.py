import io
import json
from unittest.mock import patch
from test_hub_gateway import GatewayCase, hub

REPORT = "Memtest86+\nErrors: 4\nFailing Address: 0xABCDEF\nDIMM: CPU0_A1"
BOARD = {"machine_id": "host", "frus": [{"source_locator": "CPU0_A1", "slot_label": "A1"}]}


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
