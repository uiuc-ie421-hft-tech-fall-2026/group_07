"""Hub monitor: alert rules, debouncing, notifications and an end-to-end run against kvm-web."""

import contextlib
import http.client
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error

from required import needs
from server_fixture import ServerFixture


SERVICE = Path(__file__).resolve().parents[1] / "services/kvm-monitor"
spec = importlib.util.spec_from_file_location("kvm_monitor", SERVICE / "monitor.py")
monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monitor)


def alert(alert_id, severity="fault", title=None):
    return {"id": alert_id, "severity": severity, "title": title or alert_id, "detail": "detail", "tab": None}


class Response(io.BytesIO):
    def __init__(self, status=200):
        super().__init__(b"ok")
        self.status = status


class Opener:
    """Records requests instead of sending them."""

    def __init__(self, status=200, fail=False):
        self.requests = []
        self.status = status
        self.fail = fail

    def open(self, request, timeout):
        self.requests.append(request)
        if self.fail:
            raise urllib.error.URLError("unreachable")
        return Response(self.status)


class AlertRuleTest(unittest.TestCase):
    def test_remote_capture_alert_ignores_target_power_state(self):
        state = {"capture_node_expected": True,
                 "observation": {"power": {"state": "off"},
                                 "video_health": {"ok": False, "last_frame_age_s": None}}}
        self.assertEqual([item["id"] for item in monitor.evaluate(state)], ["capture_node_stale"])
        state["observation"]["video_health"]["ok"] = True
        self.assertEqual(monitor.evaluate(state), [])

    def test_rules_match_the_shared_cases(self):
        cases = json.loads((SERVICE / "alert-cases.json").read_text())["cases"]
        self.assertGreaterEqual(len(cases), 12)
        for case in cases:
            with self.subTest(case["name"]):
                got = [[item["id"], item["severity"], item["title"], item["detail"]]
                       for item in monitor.evaluate(case["state"])]
                self.assertEqual(got, case["expected"])


class TrackerTest(unittest.TestCase):
    def test_debounces_escalates_reminds_and_clears(self):
        tracker = monitor.Tracker(raise_after=2, clear_after=2, remind_s=600)
        kinds = lambda events: [(event["event"], event["id"]) for event in events]

        # One bad sample is not enough.
        self.assertEqual(tracker.update([alert("fan", "warn")], 0), [])
        self.assertEqual(tracker.update([], 15), [])
        self.assertEqual(tracker.update([alert("fan", "warn")], 30), [])
        raised = tracker.update([alert("fan", "warn")], 45)
        self.assertEqual(kinds(raised), [("raised", "fan")])
        self.assertEqual(raised[0]["since"], "1970-01-01T00:00:30Z")  # when the run that raised it began

        # Warn to fault is news; staying a fault is a reminder only after remind_s.
        self.assertEqual(kinds(tracker.update([alert("fan", "fault")], 60)), [("escalated", "fan")])
        self.assertEqual(tracker.update([alert("fan", "fault")], 600), [])
        self.assertEqual(kinds(tracker.update([alert("fan", "fault")], 660)), [("reminder", "fan")])
        self.assertEqual(tracker.update([alert("fan", "fault")], 700), [])

        # One clear sample is not enough either.
        self.assertEqual(tracker.update([], 715), [])
        self.assertEqual(tracker.update([alert("fan", "fault")], 730), [])
        self.assertEqual(tracker.update([], 745), [])
        cleared = tracker.update([], 760)
        self.assertEqual(kinds(cleared), [("cleared", "fan")])
        self.assertEqual(tracker.snapshot(), [])

    def test_warnings_do_not_remind_and_raise_after_one_is_immediate(self):
        tracker = monitor.Tracker(raise_after=1, clear_after=1, remind_s=60)
        self.assertEqual([event["event"] for event in tracker.update([alert("a", "warn"), alert("b")], 0)],
                         ["raised", "raised"])
        self.assertEqual([event["id"] for event in tracker.update([alert("a", "warn"), alert("b")], 3600)], ["b"])
        snapshot = tracker.snapshot()
        self.assertEqual([item["id"] for item in snapshot], ["b", "a"])  # faults first
        self.assertEqual(snapshot[0]["since"], "1970-01-01T00:00:00Z")


EVENT = {"event": "raised", "id": "sensor:fan4", "severity": "fault", "title": "FAN4 critical",
         "detail": "BMC reports 0 RPM.", "at": "2026-11-17T09:00:00Z", "since": "2026-11-17T08:59:30Z"}
CLEARED = {**EVENT, "event": "cleared", "at": "2026-11-17T10:00:00Z"}


class NotifierTest(unittest.TestCase):
    def notifier(self, opener, **config):
        return monitor.Notifier({"hub_name": "rack-a", "webhook_url": "https://hooks.example/x", **config}, opener)

    def test_webhook_formats(self):
        for kind, check in (
            ("json", lambda body: self.assertEqual((json.loads(body)["subject"], json.loads(body)["events"][0]["id"]),
                                                   ("[rack-a] FAN4 critical (+1 more)", "sensor:fan4"))),
            ("slack", lambda body: self.assertTrue(json.loads(body)["text"].startswith("*[rack-a] FAN4 critical"))),
            ("discord", lambda body: self.assertIn("FAULT FAN4 critical: BMC reports 0 RPM.", json.loads(body)["content"])),
            ("ntfy", lambda body: self.assertIn(b"OK    cleared: FAN4 critical", body)),
        ):
            with self.subTest(kind):
                opener = Opener()
                results = self.notifier(opener, webhook_format=kind).send([EVENT, CLEARED])
                self.assertEqual(results, {"webhook": "ok"})
                request = opener.requests[0]
                self.assertEqual((request.full_url, request.get_method()), ("https://hooks.example/x", "POST"))
                check(request.data)
        opener = Opener()
        self.notifier(opener, webhook_format="ntfy").send([EVENT])
        self.assertEqual(opener.requests[0].get_header("Priority"), "high")
        opener = Opener()
        self.notifier(opener, webhook_format="ntfy").send([CLEARED])
        self.assertEqual(opener.requests[0].get_header("Priority"), "default")
        self.assertEqual(monitor.summarize("rack-a", [CLEARED])[0], "[rack-a] 1 alert(s) cleared")

    def test_failures_are_reported_not_raised(self):
        self.assertEqual(self.notifier(Opener(fail=True)).send([EVENT]), {"webhook": "failed: URLError"})
        self.assertEqual(self.notifier(Opener(status=500)).send([EVENT])["webhook"], "failed: ValueError")

    def test_email(self):
        sent = []

        class Smtp:
            def __init__(self, host, port, timeout):
                sent.append(("connect", host, port))

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def starttls(self, context=None):
                # The mail server must prove who it is before the login is sent.
                verified = (context is not None and context.verify_mode == ssl.CERT_REQUIRED
                            and context.check_hostname)
                sent.append(("starttls",) if verified else ("starttls", "unverified"))

            def login(self, user, password):
                sent.append(("login", user))

            def send_message(self, message):
                sent.append(("send", message["Subject"], message["To"], message.get_content()))

        notifier = monitor.Notifier({"hub_name": "rack-a", "smtp_host": "mail.example", "smtp_port": 587,
                                     "smtp_user": "hub", "smtp_password": "pw", "smtp_to": "ops@example.com"},
                                    Opener(), smtp_factory=Smtp)
        self.assertEqual(notifier.channels(), ["email"])
        self.assertEqual(notifier.send([EVENT]), {"email": "ok"})
        self.assertEqual(sent[:3], [("connect", "mail.example", 587), ("starttls",), ("login", "hub")])
        self.assertEqual(sent[3][1:3], ("[rack-a] FAN4 critical", "ops@example.com"))
        self.assertIn("BMC reports 0 RPM.", sent[3][3])


@needs(shutil.which("openssl"), "needs the openssl command for a self-signed certificate")
class MailServerCertificateTest(unittest.TestCase):
    """Email over STARTTLS, against a mail server whose certificate is self-signed for "localhost"."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.certificate = os.path.join(directory.name, "cert.pem")
        self.key = os.path.join(directory.name, "key.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-out", self.certificate,
                        "-keyout", self.key, "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                        "-days", "1"], check=True, capture_output=True)
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.listener.close)
        self.after_tls = []     # the SMTP commands sent once TLS was up: the login is one of them
        thread = threading.Thread(target=self.serve, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)

    @staticmethod
    def line(stream):
        data = b""
        while not data.endswith(b"\n"):
            byte = stream.recv(1)
            if not byte:
                return None
            data += byte
        return data.strip()

    def serve(self):
        """One SMTP conversation: STARTTLS is offered, and everything after it is accepted."""
        try:
            connection, _ = self.listener.accept()
        except OSError:
            return
        with connection:
            connection.settimeout(10)
            stream, encrypted = connection, False
            try:
                stream.sendall(b"220 mail.test ESMTP\r\n")
                while (command := self.line(stream)) is not None:
                    verb = command.split()[0].upper() if command else b""
                    if encrypted:
                        self.after_tls.append(verb.decode())
                    if verb == b"EHLO":
                        stream.sendall(b"250-mail.test\r\n" + (b"250 AUTH PLAIN\r\n" if encrypted else b"250 STARTTLS\r\n"))
                    elif verb == b"STARTTLS":
                        stream.sendall(b"220 go ahead\r\n")
                        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                        context.load_cert_chain(self.certificate, self.key)
                        stream = context.wrap_socket(connection, server_side=True)
                        encrypted = True
                    elif verb == b"AUTH":
                        stream.sendall(b"235 accepted\r\n")
                    elif verb == b"DATA":
                        stream.sendall(b"354 send it\r\n")
                        while self.line(stream) not in (b".", None):
                            pass
                        stream.sendall(b"250 queued\r\n")
                    elif verb == b"QUIT":
                        stream.sendall(b"221 bye\r\n")
                        return
                    else:
                        stream.sendall(b"250 ok\r\n")
            except OSError:     # the client refused the certificate, or went away
                return
            finally:
                stream.close()  # wrap_socket took the connection over

    def send(self, host):
        notifier = monitor.Notifier({"hub_name": "rack-a", "smtp_host": host,
                                     "smtp_port": self.listener.getsockname()[1], "smtp_user": "hub",
                                     "smtp_password": "pw", "smtp_to": "ops@example.com"}, Opener())
        return notifier.send([EVENT])

    def test_a_certificate_the_hub_does_not_trust_stops_before_the_login(self):
        self.assertEqual(self.send("localhost"), {"email": "failed: SSLCertVerificationError"})
        self.assertEqual(self.after_tls, [])

    def test_a_certificate_for_another_name_stops_before_the_login(self):
        # Trusted, but issued to "localhost": the hub was told to reach the server as 127.0.0.1.
        with mock.patch.dict(os.environ, {"SSL_CERT_FILE": self.certificate}):
            self.assertEqual(self.send("127.0.0.1"), {"email": "failed: SSLCertVerificationError"})
        self.assertEqual(self.after_tls, [])

    def test_a_trusted_certificate_delivers(self):
        with mock.patch.dict(os.environ, {"SSL_CERT_FILE": self.certificate}):
            self.assertEqual(self.send("localhost"), {"email": "ok"})
        self.assertEqual(self.after_tls, ["EHLO", "AUTH", "MAIL", "RCPT", "DATA", "QUIT"])


class FakeClient:
    def __init__(self):
        self.state = {}

    def collect(self):
        return self.state


class FakeNotifier:
    def __init__(self, ok=True):
        self.ok = ok
        self.batches = []

    def channels(self):
        return ["webhook:json"]

    def send(self, events):
        self.batches.append([event["event"] for event in events])
        return {"webhook": "ok" if self.ok else "failed: URLError"}


class MonitorServiceTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="kvm-monitor-test-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = {"state_path": str(self.root / "alerts.json"), "history_path": str(self.root / "h/history.jsonl"),
                       "poll_s": 15, "raise_after": 1, "clear_after": 1, "remind_s": 0, "hub_name": "rack-a"}

    def test_poll_writes_state_and_history_and_retries_delivery(self):
        client, notifier = FakeClient(), FakeNotifier(ok=False)
        ticks = [1000.0]
        monotonic = [200.0]
        service = monitor.Monitor(self.config, client, notifier, clock=lambda: ticks[0],
                                  monotonic_clock=lambda: monotonic[0])
        client.state = {"observation": None}
        service.poll_once()
        state = json.loads((self.root / "alerts.json").read_text())
        self.assertTrue(state["running"])
        self.assertEqual(state["updated_at_unix_ms"], 1000000)
        self.assertEqual([item["id"] for item in state["active"]], ["hub_status"])
        self.assertFalse(state["last_check_ok"])
        self.assertEqual(state["last_poll"]["ok"], False)
        self.assertIsNone(state["last_successful_poll"])
        self.assertEqual(state["undelivered_batches"], 1)
        self.assertEqual(state["last_delivery"]["results"], {"webhook": "failed: URLError"})
        self.assertEqual(state["delivery"]["last_attempt"]["age_s"], 0)
        self.assertIsNone(state["delivery"]["last_success"])
        self.assertEqual(state["delivery"]["last_failure"]["results"], {"webhook": "failed: URLError"})
        self.assertEqual(state["delivery"]["external_receipt"], "unconfirmed")

        notifier.ok = True
        ticks[0] += 15
        monotonic[0] += 9     # delivery ages follow the monotonic clock, not the wall clock
        client.state = {"observation": {"power": {"state": "on"}}}
        service.poll_once()
        # The failed batch is retried, then the clear goes out. Recovery does not erase
        # the evidence that the first attempt failed, and ages use the monotonic clock.
        self.assertEqual(notifier.batches, [["raised"], ["raised"], ["cleared"]])
        state = json.loads((self.root / "alerts.json").read_text())
        self.assertEqual(state["undelivered_batches"], 0)
        self.assertEqual(state["last_poll"]["ok"], True)
        self.assertEqual(state["last_successful_poll"]["ok"], True)
        self.assertEqual(state["delivery"]["last_success"]["results"], {"webhook": "ok"})
        self.assertEqual(state["delivery"]["last_failure"]["age_s"], 9)
        self.assertEqual(state["delivery"]["last_attempt"]["results"], {"webhook": "ok"})
        self.assertEqual([event["event"] for event in state["recent"]], ["cleared", "raised"])
        history = (self.root / "h/history.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(line)["event"] for line in history], ["raised", "cleared"])

    def test_clears_can_be_kept_quiet_and_retries_are_bounded(self):
        notifier = FakeNotifier(ok=False)
        client = FakeClient()
        config = {**self.config, "notify_cleared": False, "tracking_path": str(self.root / "lib/tracking.json")}
        service = monitor.Monitor(config, client, notifier, clock=lambda: 0.0)
        client.state = {"observation": None}
        for _ in range(8):
            service.poll_once()
        self.assertEqual(len(notifier.batches), 5)   # one batch, tried five times, then dropped
        state = json.loads((self.root / "alerts.json").read_text())
        self.assertEqual(state["delivery"]["retry_exhausted_batches"], 1)
        self.assertEqual(state["delivery"]["last_retry_exhausted"]["results"], {"webhook": "failed: URLError"})
        self.assertEqual(state["delivery"]["last_attempt"]["ok"], False)
        restarted = monitor.Monitor(config, client, notifier, clock=lambda: 15.0)
        self.assertEqual(restarted.retry_exhausted_batches, 1)
        self.assertIsNotNone(restarted.last_retry_exhausted)
        client.state = {}
        service.poll_once()
        self.assertEqual(len(notifier.batches), 5)   # the clear is recorded but not sent
        self.assertEqual(service.recent[-1]["event"], "cleared")

    def test_unexpected_channel_errors_are_retried_a_bounded_number_of_times(self):
        class Smtp:
            def __init__(self, host, port, timeout):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def starttls(self, context=None):
                pass

            def login(self, user, password):
                password.encode("ascii")    # smtplib's AUTH fails like this on a non-ASCII password

            def send_message(self, message):
                raise AssertionError("not reached")

        class BadStatusOpener(Opener):
            def open(self, request, timeout):
                self.requests.append(request)
                raise http.client.BadStatusLine("garbage")

        for opener, channel in ((Opener(), "email"), (BadStatusOpener(), "webhook")):
            with self.subTest(channel):
                (self.root / "alerts.json").unlink(missing_ok=True)
                config = {**self.config, "notify_cleared": False, "webhook_url": "https://hooks.example/x",
                          "smtp_host": "mail.example", "smtp_to": "ops@example.com", "smtp_user": "hub",
                          "smtp_password": "pässword"}
                notifier = monitor.Notifier(config, opener, smtp_factory=Smtp)
                client = FakeClient()
                client.state = {"observation": None}
                service = monitor.Monitor(config, client, notifier, clock=lambda: 0.0)
                for _ in range(8):
                    service.poll_once()
                # The webhook goes first; it gets the one batch at most five times, not on every poll.
                self.assertEqual(len(opener.requests), 5)
                self.assertEqual(service.outbox, [])
                state = json.loads((self.root / "alerts.json").read_text())
                self.assertEqual([item["id"] for item in state["active"]], ["hub_status"])
                self.assertEqual(state["undelivered_batches"], 0)
                self.assertTrue(state["last_delivery"]["results"][channel].startswith("failed: "))

        class Exploding(FakeNotifier):
            def send(self, events):
                super().send(events)
                raise RuntimeError("bug")

        (self.root / "alerts.json").unlink()
        notifier = Exploding()
        client = FakeClient()
        client.state = {"observation": None}
        service = monitor.Monitor({**self.config, "notify_cleared": False}, client, notifier, clock=lambda: 0.0)
        for _ in range(8):
            service.poll_once()
        self.assertEqual(len(notifier.batches), 5)
        self.assertTrue((self.root / "alerts.json").exists())

    def test_open_alerts_and_pending_notifications_survive_a_restart(self):
        config = {**self.config, "clear_after": 2, "tracking_path": str(self.root / "lib/tracking.json")}
        kinds = lambda events: [(event["event"], event["id"]) for event in events]
        client, notifier = FakeClient(), FakeNotifier(ok=False)
        first = monitor.Monitor(config, client, notifier, clock=lambda: 1000.0)
        client.state = {"observation": None}
        self.assertEqual(kinds(first.poll_once()), [("raised", "hub_status")])
        self.assertEqual(len(first.outbox), 1)

        # A restart: the open alert is neither raised again nor forgotten, and the undelivered
        # batch goes out from the new process.
        notifier = FakeNotifier()
        second = monitor.Monitor(config, client, notifier, clock=lambda: 1015.0)
        self.assertEqual(second.poll_once(), [])
        self.assertEqual(notifier.batches, [["raised"]])
        self.assertEqual(second.tracker.snapshot()[0]["since"], "1970-01-01T00:16:40Z")

        # It clears while the monitor is restarted again; the clear is still announced, once.
        third = monitor.Monitor(config, client, notifier, clock=lambda: 1030.0)
        client.state = {"observation": {"power": {"state": "on"}}}
        self.assertEqual(third.poll_once(), [])
        fourth = monitor.Monitor(config, client, notifier, clock=lambda: 1045.0)
        self.assertEqual(kinds(fourth.poll_once()), [("cleared", "hub_status")])
        self.assertEqual(fourth.poll_once(), [])
        self.assertEqual(notifier.batches, [["raised"], ["cleared"]])
        state = json.loads((self.root / "alerts.json").read_text())
        self.assertEqual([event["event"] for event in state["recent"]], ["cleared", "raised"])

        # A damaged or odd file is ignored rather than stopping the monitor.
        for text in ("{not json", "[]", json.dumps({"active": {"x": {"id": "y"}}, "outbox": [[[], 0], "x"],
                                                    "seen": {"a": True}, "recent": [5]})):
            with self.subTest(text):
                (self.root / "lib/tracking.json").write_text(text)
                with contextlib.redirect_stderr(io.StringIO()):
                    fresh = monitor.Monitor(config, client, FakeNotifier(), clock=lambda: 2000.0)
                self.assertEqual((fresh.tracker.active, fresh.tracker.seen, fresh.outbox, fresh.recent),
                                 ({}, {}, [], []))
                fresh.poll_once()
                self.assertEqual(json.loads((self.root / "lib/tracking.json").read_text())["active"], {})

    def test_a_poll_exception_still_writes_a_fresh_failed_check(self):
        class BrokenClient:
            def collect(self):
                raise RuntimeError("broken read")

        service = monitor.Monitor(self.config, BrokenClient(), FakeNotifier(), clock=lambda: 1000.0,
                                  monotonic_clock=lambda: 20.0)
        with self.assertRaises(RuntimeError):
            service.poll_once()
        state = json.loads((self.root / "alerts.json").read_text())
        self.assertTrue(state["running"])
        self.assertEqual(state["updated_at_unix_ms"], 1000000)
        self.assertFalse(state["last_check_ok"])
        self.assertFalse(state["last_poll"]["ok"])
        self.assertIsNone(state["last_successful_poll"])

    def test_successful_poll_failed_delivery_and_unproven_delivery_are_distinct(self):
        wall = [5000.0]
        monotonic = [50.0]
        client, notifier = FakeClient(), FakeNotifier(ok=False)
        service = monitor.Monitor(self.config, client, notifier, clock=lambda: wall[0],
                                  monotonic_clock=lambda: monotonic[0])
        # The observation read succeeds while a netboot fault gives the monitor something to send.
        client.state = {"observation": {"power": {"state": "on"}},
                        "netboot": {"controlStatus": "failed", "controlError": "synthetic failure"}}
        service.poll_once()
        state = json.loads((self.root / "alerts.json").read_text())
        self.assertTrue(state["last_check_ok"])
        self.assertTrue(state["last_poll"]["ok"])
        self.assertTrue(state["last_successful_poll"]["ok"])
        self.assertTrue(state["delivery"]["configured"])
        self.assertFalse(state["delivery"]["last_attempt"]["ok"])
        self.assertIsNone(state["delivery"]["last_success"])
        self.assertEqual(state["delivery"]["last_failure"]["results"], {"webhook": "failed: URLError"})

        # A quiet healthy poll with the same configured channel has no delivery evidence at all.
        quiet_config = {**self.config, "state_path": str(self.root / "quiet-alerts.json")}
        quiet_client = FakeClient()
        quiet_client.state = {"observation": {"power": {"state": "on"}}}
        quiet = monitor.Monitor(quiet_config, quiet_client, FakeNotifier(), clock=lambda: wall[0],
                                monotonic_clock=lambda: monotonic[0])
        quiet.poll_once()
        quiet_state = json.loads((self.root / "quiet-alerts.json").read_text())
        self.assertTrue(quiet_state["last_check_ok"])
        self.assertTrue(quiet_state["delivery"]["configured"])
        self.assertIsNone(quiet_state["delivery"]["last_attempt"])
        self.assertIsNone(quiet_state["delivery"]["last_success"])

    def test_state_and_tracking_redact_private_endpoint_sentinels(self):
        sentinel = "https://private-endpoint.example/webhook/token=ops01-secret-sentinel"

        class LeakyNotifier:
            def channels(self):
                return ["webhook:json", sentinel]

            def send(self, events):
                return {sentinel: f"failed: URLError while posting to {sentinel}",
                        "webhook": "failed: URLError"}

        config = {**self.config, "tracking_path": str(self.root / "lib/tracking.json")}
        client = FakeClient()
        client.state = {"observation": {"power": {"state": "on"}},
                        "netboot": {"controlStatus": "failed", "controlError": "synthetic failure"}}
        service = monitor.Monitor(config, client, LeakyNotifier(), clock=lambda: 1000.0,
                                  monotonic_clock=lambda: 10.0)
        service.poll_once()
        state_text = (self.root / "alerts.json").read_text()
        tracking_text = (self.root / "lib/tracking.json").read_text()
        self.assertNotIn(sentinel, state_text)
        self.assertNotIn(sentinel, tracking_text)
        self.assertNotIn('"monotonic"', state_text)     # only derived ages are public
        state = json.loads(state_text)
        self.assertEqual(state["channels"], ["webhook:json", "channel"])
        self.assertEqual(state["delivery"]["last_attempt"]["results"]["channel"], "failed: DeliveryError")
        self.assertEqual(state["delivery"]["last_attempt"]["results"]["webhook"], "failed: URLError")

    def test_a_missing_channel_result_is_not_delivery_success(self):
        class PartialNotifier:
            def channels(self):
                return ["webhook:json", "email"]

            def send(self, events):
                return {"webhook": "ok"}

        client = FakeClient()
        client.state = {"observation": {"power": {"state": "on"}},
                        "netboot": {"controlStatus": "failed", "controlError": "synthetic failure"}}
        service = monitor.Monitor(self.config, client, PartialNotifier(), clock=lambda: 1000.0,
                                  monotonic_clock=lambda: 10.0)
        service.poll_once()
        state = json.loads((self.root / "alerts.json").read_text())
        self.assertFalse(state["delivery"]["last_attempt"]["ok"])
        self.assertEqual(state["delivery"]["last_attempt"]["results"],
                         {"webhook": "ok", "email": "failed: NoResult"})
        self.assertIsNone(state["delivery"]["last_success"])

        class EmptyNotifier(PartialNotifier):
            def send(self, events):
                return {}

        empty = monitor.Monitor(self.config, client, EmptyNotifier(), clock=lambda: 1015.0,
                                monotonic_clock=lambda: 25.0)
        empty.poll_once()
        state = json.loads((self.root / "alerts.json").read_text())
        self.assertEqual(state["delivery"]["last_attempt"]["results"],
                         {"webhook": "failed: NoResult", "email": "failed: NoResult"})

    def test_delivery_evidence_survives_restart_without_inventing_receipt(self):
        config = {**self.config, "tracking_path": str(self.root / "lib/tracking.json")}
        wall = [1000.0]
        monotonic = [20.0]
        client = FakeClient()
        client.state = {"observation": {"power": {"state": "on"}},
                        "netboot": {"controlStatus": "failed", "controlError": "synthetic failure"}}
        first = monitor.Monitor(config, client, FakeNotifier(), clock=lambda: wall[0],
                                monotonic_clock=lambda: monotonic[0])
        first.poll_once()
        wall[0] += 15
        monotonic[0] += 15
        second = monitor.Monitor(config, client, FakeNotifier(), clock=lambda: wall[0],
                                 monotonic_clock=lambda: monotonic[0])
        second.poll_once()
        state = json.loads((self.root / "alerts.json").read_text())
        self.assertEqual(state["delivery"]["last_success"]["age_s"], 15)
        self.assertEqual(state["delivery"]["last_success"]["results"], {"webhook": "ok"})
        self.assertEqual(state["delivery"]["external_receipt"], "unconfirmed")
        self.assertIn("cannot prove a person received", state["delivery"]["receipt_note"])

    def test_a_saved_batch_with_no_configured_destination_is_not_delivered(self):
        tracking = self.root / "lib/tracking.json"
        tracking.parent.mkdir(parents=True)
        tracking.write_text(json.dumps({"version": 2, "outbox": [[[EVENT], 0]], "recent": []}))

        class NoChannels(FakeNotifier):
            def channels(self):
                return []

            def send(self, events):
                return {}

        config = {**self.config, "tracking_path": str(tracking)}
        client = FakeClient()
        client.state = {"observation": {"power": {"state": "on"}}}
        service = monitor.Monitor(config, client, NoChannels(), clock=lambda: 1000.0,
                                  monotonic_clock=lambda: 20.0)
        service.poll_once()
        state = json.loads((self.root / "alerts.json").read_text())
        self.assertFalse(state["delivery"]["configured"])
        self.assertEqual(state["delivery"]["last_attempt"]["results"], {"send": "failed: NoDestination"})
        self.assertFalse(state["delivery"]["last_attempt"]["ok"])
        self.assertEqual(state["delivery"]["undelivered_batches"], 1)

    def test_disabled_config_writes_an_explicit_disabled_state(self):
        state_path = self.root / "disabled-alerts.json"
        state_path.write_text(json.dumps({"running": True, "enabled": True, "last_check_ok": True,
                                          "updated_at_unix_ms": 1, "channels": ["webhook:json"]}))
        config_path = self.root / "monitor.conf"
        config_path.write_text(f"ENABLED=0\nSTATE_PATH={state_path}\nTRACKING_PATH=\nHISTORY_PATH=\n")
        with contextlib.redirect_stderr(io.StringIO()):
            result = monitor.main(["--config", str(config_path)])
        self.assertEqual(result, 0)
        state = json.loads(state_path.read_text())
        self.assertFalse(state["running"])
        self.assertFalse(state["enabled"])
        self.assertEqual(state["stopped_reason"], "disabled")
        self.assertIsNone(state["last_check_ok"])
        self.assertEqual(state["active"], [])
        self.assertFalse(state["delivery"]["configured"])

    def test_config(self):
        path = self.root / "monitor.conf"
        self.assertFalse(monitor.read_config(path)["enabled"])
        path.write_text("# hub\nENABLED=1\nHUB_NAME=rack-a\nPOLL_S=30\nWEBHOOK_URL=https://ntfy.sh/x\n"
                        "WEBHOOK_FORMAT=ntfy\nNOTIFY_CLEARED=0\n")
        config = monitor.read_config(path)
        self.assertEqual((config["enabled"], config["poll_s"], config["webhook_format"], config["notify_cleared"]),
                         (True, 30, "ntfy", False))
        for bad in ("WEBHOOK_FORMAT=teams\n", "POLL_S=1\n", "POLL_S=abc\n", "ENABLED=yes\n", "NOPE=1\n", "junk\n"):
            with self.subTest(bad):
                path.write_text(bad)
                with self.assertRaises(monitor.MonitorError):
                    monitor.read_config(path)


class FleetAlertTest(unittest.TestCase):
    def fleet(self, now=1000.0, **server):
        return {"updated_epoch": now, "poll_seconds": 120,
                "servers": [{"name": "x9-lab", "state": "attention", "attention": [], **server}]}

    def test_attention_lines_become_stable_alerts(self):
        first = monitor.evaluate_fleet(self.fleet(attention=[
            "PCIe GPU 0 is warning", "1 PCIe bus error(s) in the event log, newest 2026-11-21 09:30:00: PCI SERR",
            "FAN3 is critical", "FAN3 is critical"]), 1000.0)
        self.assertEqual([(alert["id"], alert["severity"]) for alert in first],
                         [("fleet:x9-lab:pcie-gpu-0", "warn"),
                          ("fleet:x9-lab:pcie-bus-error-s-in-the-event-log", "fault"),
                          ("fleet:x9-lab:fan3", "fault")])
        later = monitor.evaluate_fleet(self.fleet(attention=[
            "PCIe GPU 0 is critical", "3 PCIe bus error(s) in the event log, newest 2026-11-22 10:00:00: PCI PERR"]),
            1000.0)
        self.assertEqual([alert["id"] for alert in later], [alert["id"] for alert in first[:2]])
        self.assertEqual(later[0]["severity"], "fault")    # same alert, escalated

    def test_unreachable_stale_and_malformed(self):
        alerts = monitor.evaluate_fleet(self.fleet(state="unreachable", error="no IPMI answer"), 1000.0)
        self.assertEqual([(a["id"], a["severity"], a["detail"]) for a in alerts],
                         [("fleet:x9-lab:unreachable", "fault", "no IPMI answer")])
        self.assertEqual([a["id"] for a in monitor.evaluate_fleet(self.fleet(now=0.0), 1000.0)], ["fleet:stale"])
        for bad in (None, [], {"servers": "x"}, {"updated_epoch": 1000.0, "servers": [None, {"name": 5}]}):
            self.assertFalse([a for a in monitor.evaluate_fleet(bad, 1000.0) if a["id"] != "fleet:stale"])
        self.assertEqual(monitor.evaluate_fleet(self.fleet(attention=[None, "", 7]), 1000.0), [])

    def test_monitor_tracks_fleet_alerts_from_the_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fleet-servers.json"
            config = {"state_path": str(Path(directory) / "alerts.json"), "fleet_path": str(path),
                      "raise_after": 2, "clear_after": 1, "remind_s": 0}
            client, notifier = FakeClient(), FakeNotifier()
            client.state = {"observation": {"power": {"state": "on"}}}
            service = monitor.Monitor(config, client, notifier, clock=lambda: 1000.0)
            path.write_text(json.dumps(self.fleet(attention=["Slot 3 Temp is critical"])))
            self.assertEqual(service.poll_once(), [])          # debounced
            self.assertEqual([e["title"] for e in service.poll_once()], ["x9-lab: Slot 3 Temp is critical"])
            path.write_text("{not json")                     # damaged: keep the alert, do not clear it
            self.assertEqual(service.poll_once(), [])
            path.write_text(" " * (2 * 1024 * 1024 + 1))     # oversized: the same
            self.assertEqual(service.poll_once(), [])
            path.unlink()                                    # gone: kvm-hub is not watching servers
            self.assertEqual([e["event"] for e in service.poll_once()], ["cleared"])

    def test_a_damaged_file_left_alone_goes_stale(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fleet-servers.json"
            now = [1000.0]
            config = {"state_path": str(Path(directory) / "alerts.json"), "fleet_path": str(path),
                      "raise_after": 1, "clear_after": 1, "remind_s": 0}
            client = FakeClient()
            client.state = {"observation": {"power": {"state": "on"}}}
            service = monitor.Monitor(config, client, FakeNotifier(), clock=lambda: now[0])
            path.write_text(json.dumps(self.fleet()))
            service.poll_once()
            path.write_bytes(b"\xff\xfe")
            now[0] += 601
            self.assertIn("Server checks have stopped", [e["title"] for e in service.poll_once()])

    def test_odd_values_do_not_make_alerts(self):
        self.assertEqual(monitor.evaluate_fleet(self.fleet(attention="FAN1 is critical"), 1000.0), [])
        for updated in (float("nan"), float("inf"), 1000.0 + 10 ** 9):
            self.assertEqual([a["id"] for a in monitor.evaluate_fleet(self.fleet(now=updated), 1000.0)],
                             ["fleet:stale"])
        fleet = self.fleet(state="unreachable")
        fleet["poll_seconds"] = float("nan")
        fleet["servers"] += [dict(fleet["servers"][0]), {"name": "  ", "state": "unreachable"}]
        self.assertEqual([a["id"] for a in monitor.evaluate_fleet(fleet, 1000.0)], ["fleet:x9-lab:unreachable"])


class RoutineAlertTest(unittest.TestCase):
    """The hub agent's daily sweep (kvm-hub/routine.py) writes routine.json; its event-log findings notify."""

    def state(self, finished=1000.0, enabled=True):
        return {"enabled": enabled, "last_run": {"finished": "2026-12-15T06:15:00Z", "finished_epoch": finished},
                "findings": {"x9-lab:sel-full": {"server": "x9-lab", "kind": "sel_full", "severity": "warn",
                                                 "text": "x9-lab: its BMC event log is 86% full"},
                             "x9-lab:attention:fana": {"server": "x9-lab", "kind": "attention", "severity": "fault",
                                                       "text": "x9-lab: FANA is critical"}}}

    def test_event_log_findings_and_a_stopped_sweep(self):
        alerts = monitor.evaluate_routine(self.state(), 1000.0)
        # Attention lines are the fleet checks' to raise; the sweep adds only the event log.
        self.assertEqual([(a["id"], a["severity"]) for a in alerts], [("routine:x9-lab:sel_full", "warn")])
        stale = monitor.evaluate_routine(self.state(), 1000.0 + monitor.ROUTINE_STALE_S + 1)
        self.assertEqual(stale[0]["id"], "routine:stale")
        self.assertEqual([a["id"] for a in monitor.evaluate_routine(self.state(enabled=False), 10 ** 9)],
                         ["routine:x9-lab:sel_full"])
        for bad in (None, "unreadable", {"findings": [1]}, {"last_run": {"finished_epoch": float("nan")}, "enabled": True}):
            self.assertEqual(monitor.evaluate_routine(bad, 10 ** 9), [])

    def test_the_monitor_reads_the_file_and_the_config_names_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "routine.json"
            config = {"state_path": str(Path(directory) / "alerts.json"), "routine_path": str(path),
                      "raise_after": 1, "clear_after": 1, "remind_s": 0}
            client = FakeClient()
            client.state = {"observation": {"power": {"state": "on"}}}
            service = monitor.Monitor(config, client, FakeNotifier(), clock=lambda: 1000.0)
            path.write_text(json.dumps(self.state()))
            self.assertEqual([e["title"] for e in service.poll_once()], ["x9-lab: BMC event log nearly full"])
            conf = Path(directory) / "monitor.conf"
            conf.write_text("ROUTINE_PATH=\n")
            self.assertEqual(monitor.read_config(conf)["routine_path"], "")
        self.assertEqual(monitor.read_config("/nonexistent")["routine_path"], "/var/lib/kvm/agent/routine.json")


class EndToEndTest(unittest.TestCase):
    def test_monitor_reads_the_real_server_and_publishes_alerts(self):
        server = ServerFixture().start()
        self.addCleanup(server.stop)
        token = Path(server.env["KVM_MONITOR_TOKEN_PATH"])
        alerts_path = Path(server.env["KVM_ALERTS_PATH"])
        client = monitor.HubClient(server.base, token)
        state = client.collect()
        self.assertIsInstance(state["observation"], dict)
        self.assertIn("bmc", state["capabilities"])

        notifier = FakeNotifier()
        service = monitor.Monitor({"state_path": str(alerts_path), "history_path": "", "raise_after": 2,
                                   "clear_after": 2, "remind_s": 0, "poll_s": 15}, client, notifier)
        service.poll_once()
        self.assertEqual(notifier.batches, [])
        service.poll_once()
        # No frames and no HID output on the test server: both are raised once.
        self.assertEqual(notifier.batches, [["raised", "raised"]])
        status, _, body = server.request("/api/alerts")
        published = json.loads(body)
        self.assertEqual(status, 200)
        self.assertTrue(published["running"])
        self.assertEqual(sorted(item["id"] for item in published["active"]), ["input_unavailable", "video_stale"])

        # A stale token after a restart is read again from the file.
        server.restart()
        self.assertIsInstance(client.collect()["observation"], dict)
        token.unlink()
        self.assertIsNone(client.collect()["observation"])


if __name__ == "__main__":
    unittest.main()
