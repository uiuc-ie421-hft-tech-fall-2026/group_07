"""Role and route coverage: the matrix, the static diff, its negative controls, and runtime probes.

Three layers, in the style of HubApiTest:

1. tests/role_route_matrix.json is the machine-readable table of every route with its cookie,
   token, role, per-target access, confirmation and audit expectations (schema in the file).
2. route_inventory.py statically extracts the routes the services actually dispatch and diffs
   both ways; the negative controls prove the diff names a removed read-like POST row and an
   injected route by method and path.
3. Runtime probes re-check the matrix's central expectations against a running hub (fake BMC)
   and a running kvm-web (fake sidecar): the four role expectations, an allowed global role
   denied on a read-only target with zero calls to the fake actuator, and kvm-web's recorded
   fan-control denial. The hub does NOT audit access denials today — that gap is deliberate,
   documented in docs/ROLE-ROUTE-COVERAGE.md, and pinned by a probe below so a future fix
   updates the matrix, the docs and this test together.
"""

import hashlib
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from server_fixture import ServerFixture
from test_hub_gateway import GatewayCase

import route_inventory

ROOT = Path(__file__).resolve().parents[1]


def load_rows():
    return route_inventory.load_matrix(ROOT)["rows"]


class MatrixSchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matrix = route_inventory.load_matrix(ROOT)
        cls.rows = cls.matrix["rows"]

    def test_every_row_has_the_required_fields_and_valid_values(self):
        required = {"service", "transport", "method", "path", "cookie", "token", "role",
                    "target_access", "confirmation", "audit", "expect", "edge", "browser"}
        services = {"kvm-web", "kvm-hub", "kvm-bmc-video", "mediamtx"}
        outcomes = {"401", "403", "allow", "token", "body"}
        for row in self.rows:
            with self.subTest(row=f"{row.get('service')} {row.get('method')} {row.get('path')}"):
                missing = required - set(row)
                self.assertFalse(missing, f"missing fields: {missing}")
                self.assertIn(row["service"], services)
                self.assertIn(row["transport"], ("http", "ws"))
                self.assertIn(row["method"], route_inventory.METHODS)
                self.assertTrue(row["path"].startswith("/"))
                self.assertEqual(set(row["expect"]), {"anonymous", "viewer", "operator", "admin"})
                for outcome in row["expect"].values():
                    self.assertIn(outcome, outcomes)

    def test_no_duplicate_method_path_transport_rows(self):
        keys = [(row["service"], row["transport"], row["method"], row["path"]) for row in self.rows]
        duplicates = sorted({key for key in keys if keys.count(key) > 1})
        self.assertEqual(duplicates, [])

    def test_dynamic_server_ids_use_one_canonical_placeholder(self):
        self.assertEqual(self.matrix["server_placeholder"], "<server>")
        # Every templated segment is one of the known typed placeholders; anything a hub route
        # captures as a BMC server name (the hub's [A-Za-z0-9_.-]{1,64} server group) is <server>.
        known = {"<server>", "<id>", "<file>", "<name>", "<machine>"}
        for row in self.rows:
            for segment in row["path"].split("/"):
                if segment.startswith("<"):
                    self.assertIn(segment, known, f"{row['path']} uses untyped placeholder {segment}")

    def test_the_read_like_posts_the_negative_controls_rely_on_are_marked(self):
        memtest = [row for row in self.rows
                   if row["service"] == "kvm-hub" and row["method"] == "POST" and row["path"] == "/hub/api/memtest"]
        self.assertEqual(len(memtest), 1)
        self.assertTrue(memtest[0].get("read_like"))
        dump = [row for row in self.rows
                if row["service"] == "kvm-web" and row["method"] == "POST" and row["path"] == "/api/bmc/dump"]
        self.assertEqual(len(dump), 1)
        self.assertTrue(dump[0].get("read_like"))


class StaticDiffTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = route_inventory.discover(ROOT)
        cls.rows = load_rows()

    def test_discovered_routes_and_matrix_cover_each_other_exactly(self):
        problems = route_inventory.diff_matrix(self.rows, self.evidence)
        self.assertEqual(problems, [], "static extraction and matrix disagree:\n" + "\n".join(problems))

    def test_negative_control_removing_a_read_like_post_names_method_and_path(self):
        """The card's control: delete the POST /hub/api/memtest row in memory; the diff must say
        exactly which method and path lost its row."""
        rows = [row for row in self.rows
                if not (row["service"] == "kvm-hub" and row["method"] == "POST" and row["path"] == "/hub/api/memtest")]
        problems = route_inventory.diff_matrix(rows, self.evidence)
        self.assertIn("discovered route has no matrix row: kvm-hub POST /hub/api/memtest", problems)

    def test_negative_control_removing_the_kvm_web_read_like_post_names_method_and_path(self):
        rows = [row for row in self.rows
                if not (row["service"] == "kvm-web" and row["method"] == "POST" and row["path"] == "/api/bmc/dump")]
        problems = route_inventory.diff_matrix(rows, self.evidence)
        self.assertIn("discovered route has no matrix row: kvm-web POST /api/bmc/dump", problems)

    def test_negative_control_a_fake_discovered_route_without_a_row_is_named(self):
        """A route the extractor discovers but the matrix lacks must fail the diff naming it;
        simulates a route added to the code without updating the matrix."""
        fake = list(self.evidence) + [{"service": "kvm-hub", "path": "/hub/api/inventory/candidates/merge",
                                       "prefix": False, "method": "POST"}]
        problems = route_inventory.diff_matrix(self.rows, fake)
        self.assertIn("discovered route has no matrix row: kvm-hub POST /hub/api/inventory/candidates/merge",
                      problems)

    def test_negative_control_a_stale_matrix_row_is_named(self):
        """The other direction: a matrix row nothing dispatches must be named as stale."""
        rows = list(self.rows) + [{"service": "kvm-hub", "transport": "http", "method": "GET",
                                   "path": "/hub/api/definitely-not-a-route", "cookie": "required", "token": "none",
                                   "role": "viewer", "target_access": "none", "confirmation": "none", "audit": "none",
                                   "expect": {"anonymous": "401", "viewer": "allow", "operator": "allow",
                                              "admin": "allow"},
                                   "edge": "session", "browser": "none"}]
        problems = route_inventory.diff_matrix(rows, self.evidence)
        self.assertIn("matrix row names no discovered route: kvm-hub GET /hub/api/definitely-not-a-route", problems)


class HubRuntimeProbeTest(GatewayCase):
    """The matrix's central hub expectations against a running hub with the fake X9 BMC."""

    ADMIN = {"Cookie": "session=admin"}
    OPERATOR = {"Cookie": "session=op"}
    VIEWER = {"Cookie": "session=view"}

    def test_read_probe_get_fleet_for_the_four_roles(self):
        # The matrix's GET /hub/api/fleet row: anonymous 401, any signed-in role reads.
        self.assertEqual(self.json_request("GET", "/hub/api/fleet")[0], 401)
        for headers in (self.VIEWER, self.OPERATOR, self.ADMIN):
            status, fleet = self.json_request("GET", "/hub/api/fleet", headers=headers)
            self.assertEqual(status, 200)
            self.assertIn("servers", fleet)

    def test_read_probe_get_telemetry_for_the_four_roles(self):
        path = "/hub/api/telemetry/x9-lab"
        self.assertEqual(self.json_request("GET", path)[0], 401)
        for headers in (self.VIEWER, self.OPERATOR, self.ADMIN):
            status, telemetry = self.json_request("GET", path, headers=headers)
            self.assertEqual(status, 200)
            self.assertEqual(telemetry["server"], "x9-lab")
            self.assertIn("series", telemetry)
            self.assertEqual(self.json_request("GET", "/hub/api/telemetry/unknown", headers=headers)[0], 404)

    def test_confirmed_mutation_probe_power_echo_and_audit(self):
        """The hub's canonical confirmed mutation: the body must echo server/host/action/endpoint
        exactly as presented, a fresh session is required, and the success is audited."""
        path = "/hub/api/bmc/x9-lab/power"
        fleet = self.json_request("GET", "/hub/api/fleet", headers=self.OPERATOR)[1]
        endpoint = next(item["endpoint"] for item in fleet["servers"] if item["name"] == "x9-lab")
        confirm = {"server": "x9-lab", "host": "127.0.0.1", "action": "soft", "endpoint": endpoint}
        body = {"action": "soft", "confirm": confirm}
        self.assertEqual(self.json_request("POST", path, body)[0], 401)  # anonymous
        self.assertEqual(self.json_request("POST", path, body, self.VIEWER)[0], 403)  # viewer role
        stale = dict(body, confirm=dict(confirm, host="127.0.0.2"))
        self.assertEqual(self.json_request("POST", path, stale, self.OPERATOR)[0], 409)  # wrong echo
        status, result = self.json_request("POST", path, body, self.OPERATOR)
        self.assertEqual((status, result["action"]), (200, "soft"))
        self.assertEqual(self.work.read_state()["power"], "off")
        record = json.loads(self.work.audit.read_text().splitlines()[-1])
        self.assertEqual((record["tool"], record["ok"]), ("power", True))

    def test_allowed_global_role_on_read_only_target_is_denied_without_actuator_calls(self):
        """An admin holds every global role gate, yet the per-target access=read level still
        refuses the power action: 403, zero new calls to the fake actuator, and the power
        state untouched. The hub writes no audit record for this denial today — pinned here
        and documented as a gap in docs/ROLE-ROUTE-COVERAGE.md."""
        path = "/hub/api/bmc/x9-lab/power"
        target = self.service.hub.targets["x9-lab"]
        self.addCleanup(target.__setitem__, "access", target["access"])
        target["access"] = "read"
        fleet = self.json_request("GET", "/hub/api/fleet", headers=self.ADMIN)[1]
        endpoint = next(item["endpoint"] for item in fleet["servers"] if item["name"] == "x9-lab")
        body = {"action": "soft",
                "confirm": {"server": "x9-lab", "host": "127.0.0.1", "action": "soft", "endpoint": endpoint}}
        audit_before = self.work.audit.read_text() if self.work.audit.exists() else ""
        calls_before = list(self.work.read_state().get("calls", []))
        status, reply = self.json_request("POST", path, body, self.ADMIN)
        self.assertEqual(status, 403)
        self.assertIn("access", reply["error"])
        # Zero calls to the fake actuator and an unchanged machine. Background fleet reads may
        # legitimately poll the BMC meanwhile, so the assertion is precise: no power-verb argv.
        new_calls = self.work.read_state().get("calls", [])[len(calls_before):]
        power_verbs = [call["argv"] for call in new_calls
                       if call["argv"][:2] == ["chassis", "power"] and call["argv"][2:3] != ["status"]]
        self.assertEqual(power_verbs, [])
        self.assertEqual(self.work.read_state()["power"], "on")
        # The documented gap: the denial is visible in the response but not in the audit log.
        audit_after = self.work.audit.read_text() if self.work.audit.exists() else ""
        self.assertNotIn('"power"', audit_after[len(audit_before):],
                         "the hub suddenly audits access denials: update the matrix, "
                         "docs/ROLE-ROUTE-COVERAGE.md and this test")


class FanSidecar(BaseHTTPRequestHandler):
    """The loopback fake BMC fan endpoint; records what kvm-web relays."""
    posts = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        type(self).posts.append((self.path, json.loads(body)))
        reply = json.dumps({"status": "ok"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    def log_message(self, *_args):
        pass


class WebRuntimeProbeTest(unittest.TestCase):
    """kvm-web's role boundaries with real sessions: the fan-control admin boundary is the
    probe because its denial is one of the few the server records (audit action fan_control)."""

    def start(self):
        FanSidecar.posts = []
        # kvm-web only honors KVM_BMC_TEST_PORT with authentication disabled (a deliberate
        # interlock in sidecar_port()); with real sessions on, the sidecar is always the
        # hardcoded 127.0.0.1:8002, so the fake binds it — the idiom of
        # tests/system/test_server.py's test_thermal_policy_and_dump_follow_the_roles.
        try:
            sidecar = ThreadingHTTPServer(("127.0.0.1", 8002), FanSidecar)
        except OSError:
            self.skipTest("port 8002 (the BMC sidecar's) is in use on this host")
        thread = threading.Thread(target=sidecar.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(sidecar.server_close)
        self.addCleanup(sidecar.shutdown)
        directory = tempfile.TemporaryDirectory(prefix="route-coverage-web-")
        self.addCleanup(directory.cleanup)
        salt = b"route-coverage-salt"
        digest = hashlib.sha256(salt + b"probe-password").hexdigest()
        encoded = f"sha256${salt.hex()}${digest}"
        conf = Path(directory.name) / "auth.conf"
        conf.write_text(f"admin:{encoded}:admin\noperator:{encoded}:operator\nviewer:{encoded}:viewer\n")
        conf.chmod(0o600)
        env = {"KVM_AUTH_DISABLED": "0", "KVM_AUTH_CONF": str(conf), "KVM_COOKIE_SECURE": "0",
               "KVM_BMC_VERIFIED": "1"}
        server = ServerFixture(extra_env=env).start()
        self.addCleanup(server.stop)
        return server

    def login(self, server, user):
        status, headers, _ = server.request("/api/auth/login", "POST",
                                            {"username": user, "password": "probe-password"})
        self.assertEqual(status, 200)
        return {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}

    def test_fan_auto_boundary_records_the_denial_and_never_relays_it(self):
        server = self.start()

        def fans(body, headers=None):
            return server.request("/api/bmc/fans", "POST", body, headers=headers)

        # The four role expectations for a control POST at the session gate and the handler.
        self.assertEqual(fans({"mode": "auto"})[0], 401)  # anonymous: the gate
        viewer, operator, admin = self.login(server, "viewer"), self.login(server, "operator"), self.login(server, "admin")
        self.assertEqual(fans({"mode": "auto"}, viewer)[0], 403)  # viewer: read-only at the method gate
        # The operator is globally allowed for fan control, yet handing the fans to automatic
        # mode is admin-only: the refusal is the recorded denial, and nothing reaches the BMC.
        status, _, body = fans({"mode": "auto"}, operator)
        self.assertEqual((status, json.loads(body)["error"]), (403, "forbidden"))
        self.assertEqual(FanSidecar.posts, [])  # zero calls to the fake actuator so far
        # Operators may select quiet, and automatic takeover requires an admin.
        status, _, body = fans({"profile": "quiet"}, operator)
        self.assertEqual((status, json.loads(body)["status"]), (200, "ok"))
        self.assertEqual(FanSidecar.posts, [("/fans", {"profile": "quiet", "admin": False})])
        # The admin passes and the relay happens.
        self.assertEqual(fans({"mode": "auto"}, admin)[0], 200)
        self.assertEqual(FanSidecar.posts[-1], ("/fans", {"mode": "auto", "admin": True}))
        # The recorded denial: exactly one fan_control record with result denied for mode=auto,
        # and it is the operator's, while the two relayed writes are recorded ok.
        status, _, body = server.request("/api/audit?action=fan_control", headers=admin)
        events = sorted((event["target"], event["result"], event["user"]) for event in json.loads(body))
        self.assertEqual(events, sorted([("mode=auto", "denied", "operator"),
                                         ("profile=quiet", "ok", "operator"),
                                         ("mode=auto", "ok", "admin")]))


if __name__ == "__main__":
    unittest.main()
