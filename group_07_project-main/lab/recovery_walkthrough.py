"""Exercise the checked-out recovery UI with synthetic servers in Chromium."""

import argparse
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


WEB = Path(__file__).resolve().parents[1] / "web"
FIXTURE_ORIGIN = "http://ui06.test"
TARGETS = ("rack-a1", "rack-a2")
IMAGES = {name: f"smb://fixture.invalid/recovery/{name}.iso" for name in TARGETS}
EVENTS = {"rack-a1": "Synthetic fan reading", "rack-a2": "Synthetic PCI warning"}
SESSION = {"user": "operator", "role": "operator"}


def activate(page, locator, keyboard):
    if not keyboard:
        locator.click()
        return
    expect(locator).to_be_visible()
    for _ in range(180):
        if locator.evaluate("(node) => node === document.activeElement"):
            locator.press("Enter")
            return
        page.keyboard.press("Tab")
    raise AssertionError(f"Could not reach the control by Tab: {locator}")


class Fixture:
    def __init__(self, origin, empty):
        self.origin = origin
        self.names = () if empty else TARGETS
        self.signed_in = False
        self.hold_media = False
        self.hold_events = False
        self.held_media = []
        self.held_events = []
        self.held_snapshot = []
        self.received = []
        self.last_snapshot = None

    def fleet(self):
        return {
            "total": len(self.names),
            "counts": {"ok": len(self.names)},
            "servers": [
                {"name": name, "state": "ok", "events": [{"event": EVENTS[name]}]}
                for name in self.names
            ],
        }

    @staticmethod
    def events(name):
        sensor = "PCI" if name == TARGETS[1] else "Fan"
        severity = "warning" if name == TARGETS[1] else "info"
        return {
            "server": name,
            "entries": 1,
            "percent_used": "1%",
            "overflow": None,
            "last_add_time": "2026-12-19",
            "events": [{
                "id": "0001",
                "date": "2026-12-19",
                "time": "18:00:00",
                "ts": "2026-12-19T18:00:00Z",
                "sensor": sensor,
                "event": EVENTS[name],
                "severity": severity,
            }],
        }

    def snapshot(self, route):
        name = route.request.post_data_json["server"]
        self.last_snapshot = {
            "server": name,
            "recorded_by": "operator",
            "sources": {"events": {"status": "observed", "detail": EVENTS[name]}},
        }
        route.fulfill(json={"run": self.last_snapshot})

    def route(self, route):
        url = urlsplit(route.request.url)
        path = url.path
        method = route.request.method
        if f"{url.scheme}://{url.netloc}" != self.origin:
            route.abort()
        elif path == "/hub/api/fleet":
            route.fulfill(json=self.fleet())
        elif path == "/hub/api/servers":
            route.fulfill(json={"servers": self.fleet()["servers"]})
        elif path == "/hub/api/vmedia":
            route.fulfill(json={
                "can_mount": True,
                "servers": [{"server": name, "sources": [IMAGES[name]]} for name in self.names],
            })
        elif path == "/hub/api/vmedia/" + TARGETS[0] and method == "GET":
            if self.hold_media:
                self.held_media.append(route)
            else:
                self.drive(route, TARGETS[0])
        elif path == "/hub/api/vmedia/" + TARGETS[1] and method == "GET":
            self.drive(route, TARGETS[1])
        elif method == "GET" and re.fullmatch(r"/hub/api/bmc/[A-Za-z0-9_.-]{1,64}/events", path):
            name = path.rsplit("/", 2)[-2]
            if name in self.names:
                if name == TARGETS[0] and self.hold_events:
                    self.held_events.append(route)
                else:
                    route.fulfill(json=self.events(name))
            else:
                route.fulfill(status=404, json={"error": "server not found"})
        elif path == "/hub/api/diagnostic-run" and method == "GET":
            route.fulfill(json={"run": self.last_snapshot})
        elif path == "/hub/api/diagnostic-run" and method == "POST":
            name = route.request.post_data_json["server"]
            if name == TARGETS[0]:
                self.held_snapshot.append(route)
            else:
                self.snapshot(route)
        elif path == "/api/audit":
            route.fulfill(json=[
                {"action": "Synthetic review", "user": "operator", "target": name,
                 "result": EVENTS[name], "ts": "2026-12-19T18:00:00Z"}
                for name in self.names
            ])
        elif path.startswith("/whep/"):
            route.fulfill(status=503, json={"error": "Video disabled in the walkthrough"})
        elif method not in ("GET", "HEAD") and path not in ("/api/auth/login", "/api/auth/logout"):
            self.received.append(path)
            route.abort()
        elif self.origin != FIXTURE_ORIGIN:
            route.continue_()
        elif path == "/api/auth/login":
            self.signed_in = True
            route.fulfill(json={"ok": True})
        elif path == "/api/auth/logout":
            self.signed_in = False
            route.fulfill(json={"ok": True})
        elif path == "/api/auth/me":
            route.fulfill(status=200 if self.signed_in else 401, json=SESSION if self.signed_in else {})
        else:
            file = (WEB / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
            if file.is_relative_to(WEB) and file.is_file():
                route.fulfill(path=file)
            else:
                route.fulfill(status=404, json={})

    @staticmethod
    def drive(route, name):
        route.fulfill(json={
            "devices": [{"media_types": ["CD"], "inserted": True, "image": IMAGES[name]}],
        })


def sign_in(page, origin, keyboard):
    page.goto(origin + "/login.html")
    if keyboard:
        page.keyboard.press("Tab")
        if not page.locator("#username").evaluate("(node) => node === document.activeElement"):
            page.keyboard.press("Tab")
        expect(page.locator("#username")).to_be_focused()
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.type("operator")
        page.keyboard.press("Tab")
        expect(page.locator("#password")).to_be_focused()
        page.keyboard.type(os.environ.get("LAB_PASSWORD", "lab-password-123"))
    else:
        page.locator("#username").fill("operator")
        page.locator("#password").fill(os.environ.get("LAB_PASSWORD", "lab-password-123"))
    activate(page, page.get_by_role("button", name="Sign in"), keyboard)
    page.wait_for_url(re.compile(r"/(?:#rack)?$"))


def walkthrough(context, origin, keyboard):
    fixture = Fixture(origin, empty=False)
    context.route("**/*", fixture.route)
    page = context.new_page()
    sign_in(page, origin, keyboard)
    activate(page, page.get_by_role("link", name="Servers", exact=True), keyboard)
    a, b = TARGETS
    selected = page.locator("#selected-card")
    activate(page, page.get_by_role("link", name=a, exact=True).first, keyboard)
    expect(selected).to_contain_text(a)
    read = page.get_by_role("button", name="Read the drive")
    media_target = page.locator("#vmedia-server")
    media_status = page.locator("#vmedia-status")
    expect(media_target).to_have_value(a)
    expect(media_status).to_contain_text(IMAGES[a])
    events_panel = page.locator("#selected-events")
    fixture.hold_events = True
    activate(page, events_panel.locator("summary").filter(has_text="Review BMC events"), keyboard)
    expect(page.locator("#event-notice")).to_contain_text("Reading events")
    fixture.hold_media = True
    activate(page, read, keyboard)
    expect(media_status).to_contain_text(a)
    activate(page, page.get_by_role("link", name=b, exact=True).first, keyboard)
    expect(selected).to_contain_text(b)
    expect(media_target).to_have_value(b)
    expect(page.locator("#vmedia-image")).to_have_value(IMAGES[b])
    expect(media_status).not_to_contain_text(IMAGES[a])
    with page.expect_request(f"**/hub/api/vmedia/{b}"):
        fixture.drive(fixture.held_media.pop(), a)
    expect(read).to_be_enabled()
    expect(media_status).not_to_contain_text(IMAGES[a])
    expect(media_status).to_contain_text(IMAGES[b])
    expect(page.locator("#event-notice")).to_contain_text(f"Recent events · {b}")
    event_rows = page.locator("#event-rows li")
    b_event = event_rows.filter(has_text=EVENTS[b])
    expect(b_event).to_have_count(1)
    expect(b_event).to_be_visible()
    assert len(fixture.held_events) == 1, "the first server's events response was not held"
    fixture.held_events.pop().fulfill(json=Fixture.events(a))
    page.evaluate("() => new Promise(requestAnimationFrame)")
    expect(page.locator("#event-notice")).to_contain_text(f"Recent events · {b}")
    expect(b_event).to_have_count(1)
    expect(event_rows.filter(has_text=EVENTS[a])).to_have_count(0)
    # The native confirmation reveals the target and intent. Always dismiss it.
    confirmation = []

    def dismiss(dialog):
        confirmation.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", dismiss)
    activate(page, page.get_by_role("button", name="Boot this image now"), keyboard)
    assert confirmation and b in confirmation[0] and IMAGES[b] in confirmation[0]
    activate(page, page.get_by_role("link", name="Back to console"), keyboard)
    page.goto(f"{origin}/#console={a}")
    diagnose = page.get_by_role("button", name="Diagnose", exact=True)
    mobile_panel = page.viewport_size["width"] < 1100
    if mobile_panel:
        activate(page, page.get_by_role("button", name="Show or hide the console"), keyboard)
    activate(page, diagnose, keyboard)
    diagnostic_target = page.locator("#diagnostic-run-server")
    expect(diagnostic_target).to_have_value(a)
    snapshot = page.get_by_role("button", name="Collect snapshot")
    status = page.locator("#diagnostic-run-status")
    activate(page, snapshot, keyboard)
    expect(status).to_contain_text("Collecting read-only evidence")
    page.goto(f"{origin}/#console={b}")
    expect(diagnostic_target).to_have_value(b)
    fixture.snapshot(fixture.held_snapshot.pop())
    expect(snapshot).to_be_enabled()
    expect(status).not_to_contain_text(a)
    expect(page.locator("#diagnostic-run-sources li")).to_have_count(0)
    activate(page, snapshot, keyboard)
    expect(status).to_contain_text(b)
    expect(page.locator("#diagnostic-run-sources")).to_contain_text(EVENTS[b])
    activate(page, page.get_by_role("button", name="Activity", exact=True), keyboard)
    for name in TARGETS:
        row = page.locator("#audit-list li").filter(has_text=name)
        expect(row).to_contain_text(EVENTS[name])
    if mobile_panel:
        activate(page, page.get_by_role("button", name="Close console"), keyboard)
    activate(page, page.get_by_role("button", name="Sign out"), keyboard)
    page.wait_for_url("**/login.html")
    expect(page.get_by_role("button", name="Sign in")).to_be_visible()
    assert not fixture.received, f"Unexpected mutation requests: {fixture.received}"
    print(f"{page.viewport_size}: login, focus, media preview, events, Activity and sign-out passed")


def empty_fleet(context, origin):
    fixture = Fixture(origin, empty=True)
    context.route("**/*", fixture.route)
    page = context.new_page()
    sign_in(page, origin, keyboard=True)
    activate(page, page.get_by_role("link", name="Servers", exact=True), keyboard=True)
    expect(page.locator("#fleet-empty")).to_contain_text("No servers are configured")
    setup_link = page.get_by_role("link", name="View server setup instructions")
    setup = page.locator("#fleet-setup")
    expect(setup).to_be_hidden()
    activate(page, setup_link, keyboard=True)
    page.wait_for_url("**/*#fleet-setup")
    expect(setup.get_by_role("heading", name="Add a server to the hub")).to_be_visible()
    expect(setup).to_contain_text("The browser operator role alone cannot change this file.")
    activate(page, setup.get_by_role("link", name="Close instructions"), keyboard=True)
    page.wait_for_url("**/*#fleet-setup-link")
    expect(setup).to_be_hidden()
    assert not fixture.received
    print(f"{page.viewport_size}: empty-fleet setup opened and closed by keyboard")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab-port", type=int, help="Use real lab sign-in and static pages on this loopback port")
    parser.add_argument("--channel", help="Browser channel, e.g. chrome or msedge")
    args = parser.parse_args()
    origin = f"http://127.0.0.1:{args.lab_port}" if args.lab_port else FIXTURE_ORIGIN
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=args.channel)
        for viewport, keyboard in (({"width": 1366, "height": 900}, False),
                                   ({"width": 390, "height": 844}, True)):
            context = browser.new_context(viewport=viewport, service_workers="block")
            context.route_web_socket("**/*", lambda socket: socket.close())
            walkthrough(context, origin, keyboard)
            context.unroute_all(behavior="wait")
            context.close()
        context = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
        context.route_web_socket("**/*", lambda socket: socket.close())
        empty_fleet(context, origin)
        context.unroute_all(behavior="wait")
        context.close()
        browser.close()


if __name__ == "__main__":
    raise SystemExit(main())
