#!/usr/bin/env python3
"""A fake Redfish BMC for the virtual lab. Standard library only.

It serves a small DMTF Redfish tree over plain HTTP so the hub's `redfish`
driver (services/kvm-mcp) has something to read without real hardware:
one system, one chassis with temperature, fan and voltage sensors, one
manager with an event log, and two PCIe devices.

    fake_bmc.py --scenario healthy|attention|off|down [--port 8000]

Scenarios:
    healthy    powered on, every sensor OK, a quiet event log
    attention  powered on, a critical slot temperature, a GPU reporting a
               warning, a failed second power supply and a PCI SERR in the
               event log
    off        powered off (standby sensors only)
    down       listens on nothing, so the hub reports the BMC as unreachable

Power actions and boot overrides are accepted and kept in memory, so the
control tools can be tried too. State resets when the container restarts.
This is a lab stand-in, not a model of any real BMC's quirks.
"""

import argparse
import base64
import http.server
import json
import math
import os
import threading
import time

SYSTEM = "/redfish/v1/Systems/1"
CHASSIS = "/redfish/v1/Chassis/1"
MANAGER = "/redfish/v1/Managers/1"
RESET = SYSTEM + "/Actions/ComputerSystem.Reset"
RESET_TYPES = ["On", "ForceOff", "GracefulShutdown", "ForceRestart", "PowerCycle"]
SCENARIOS = ["healthy", "attention", "off", "down"]


class Bmc:
    """One fake server's state. The tree is rebuilt on every read so sensors drift a little."""

    def __init__(self, scenario, name):
        self.scenario = scenario
        self.name = name
        self.lock = threading.Lock()
        self.power = "Off" if scenario == "off" else "On"
        self.boot = {"BootSourceOverrideTarget": "None", "BootSourceOverrideEnabled": "Disabled"}
        self.led = "Off"
        self.events = [
            {"Id": "1", "Created": "2026-12-01T08:00:01+00:00", "SensorType": "Power Supply",
             "Message": "PSU 1 presence detected", "Severity": "OK"},
            {"Id": "2", "Created": "2026-12-01T08:00:09+00:00", "SensorType": "System Event",
             "Message": "System boot completed", "Severity": "OK"},
        ]
        if scenario == "attention":
            self.events.append({"Id": "3", "Created": "2026-12-06T21:14:40+00:00",
                                "SensorType": "Critical Interrupt", "Message": "PCI SERR on bus 3B",
                                "Severity": "Critical"})

    def _drift(self, base, swing=1.5, period=90.0):
        return round(base + swing * math.sin(time.time() / period * 2 * math.pi), 1)

    def tree(self):
        on = self.power == "On"
        hot = self.scenario == "attention"
        ok = {"State": "Enabled", "Health": "OK"}
        temperatures = [
            {"Name": "System Temp", "ReadingCelsius": self._drift(31 if on else 24), "PhysicalContext": "SystemBoard",
             "Status": ok, "UpperThresholdNonCritical": 80, "UpperThresholdCritical": 85},
        ]
        fans, voltages, power_control = [], [], []
        if on:
            temperatures += [
                {"Name": "CPU1 Temp", "ReadingCelsius": self._drift(52), "PhysicalContext": "CPU", "Status": ok,
                 "UpperThresholdNonCritical": 88, "UpperThresholdCritical": 95},
                {"Name": "CPU2 Temp", "ReadingCelsius": self._drift(49, period=70.0), "PhysicalContext": "CPU",
                 "Status": ok, "UpperThresholdNonCritical": 88, "UpperThresholdCritical": 95},
                {"Name": "GPU0 Temp", "ReadingCelsius": self._drift(71 if hot else 58), "PhysicalContext": "GPU",
                 "Status": ok},
                {"Name": "Slot 3 Temp", "ReadingCelsius": self._drift(91 if hot else 44, swing=0.8),
                 "Status": {"State": "Enabled", "Health": "Critical" if hot else "OK"},
                 "UpperThresholdCritical": 85, "RelatedItem": [{"@odata.id": CHASSIS + "/PCIeSlots"}]},
            ]
            fans = [{"Name": f"FAN{n}", "Reading": int(self._drift(7800 if hot else 5400, swing=120, period=40.0 + n)),
                     "ReadingUnits": "RPM", "Status": ok, "LowerThresholdCritical": 600} for n in (1, 2, 3, 4)]
            voltages = [{"Name": "12V", "ReadingVolts": 12.1, "Status": ok, "LowerThresholdCritical": 10.8,
                         "UpperThresholdCritical": 13.2},
                        {"Name": "5VCC", "ReadingVolts": 5.03, "Status": ok},
                        {"Name": "3.3VCC", "ReadingVolts": 3.31, "Status": ok}]
            power_control = [{"Name": "System Power", "PowerConsumedWatts": int(self._drift(610 if hot else 380, 12))}]
        gpu = SYSTEM + "/PCIeDevices/gpu0"
        nic = SYSTEM + "/PCIeDevices/nic0"
        entries = MANAGER + "/LogServices/SEL/Entries"
        events = [{"@odata.id": f"{entries}/{event['Id']}", **event} for event in self.events]
        tree = {
            "/redfish/v1": {
                "@odata.id": "/redfish/v1/", "RedfishVersion": "1.11.0", "Vendor": "LabFake",
                "Product": "Virtual lab BMC", "Name": f"Fake BMC {self.name}",
                "Systems": {"@odata.id": "/redfish/v1/Systems"}, "Chassis": {"@odata.id": "/redfish/v1/Chassis"},
                "Managers": {"@odata.id": "/redfish/v1/Managers"}},
            "/redfish/v1/Systems": {"Members": [{"@odata.id": SYSTEM}]},
            SYSTEM: {
                "@odata.id": SYSTEM, "PowerState": self.power, "Manufacturer": "LabFake", "Model": "VL-2000",
                "SerialNumber": f"LAB-{self.name.upper()}", "BiosVersion": "1.0-lab", "HostName": self.name,
                "Status": {"State": "Enabled" if on else "StandbyOffline",
                           "Health": "Critical" if hot and on else "OK"},
                "IndicatorLED": self.led, "Boot": dict(self.boot),
                "Actions": {"#ComputerSystem.Reset": {
                    "target": RESET, "ResetType@Redfish.AllowableValues": RESET_TYPES}},
                "PCIeDevices": [{"@odata.id": gpu}, {"@odata.id": nic}] if on else []},
            gpu: {
                "Id": "gpu0", "Name": "GPU 0", "DeviceType": "SingleFunction", "Manufacturer": "LabFake",
                "Model": "VG-100", "Status": {"State": "Enabled", "Health": "Warning" if hot else "OK"},
                "PCIeInterface": {"PCIeType": "Gen4", "MaxPCIeType": "Gen4", "LanesInUse": 16, "MaxLanes": 16},
                "Slot": {"SlotType": "FullLength", "Lanes": 16,
                         "Location": {"PartLocation": {"ServiceLabel": "Slot 1"}}},
                "PCIeFunctions": {"@odata.id": gpu + "/PCIeFunctions"},
                "EnvironmentMetrics": {"@odata.id": gpu + "/EnvironmentMetrics"}},
            gpu + "/PCIeFunctions": {"Members": [{"@odata.id": gpu + "/PCIeFunctions/0"}]},
            gpu + "/PCIeFunctions/0": {
                "Id": "0", "DeviceClass": "DisplayController", "FunctionType": "Physical", "VendorId": "0x1AB8",
                "DeviceId": "0x0100", "Status": {"Health": "OK"}},
            gpu + "/EnvironmentMetrics": {
                "TemperatureCelsius": {"Reading": self._drift(71 if hot else 58)},
                "PowerWatts": {"Reading": 250 if hot else 140}},
            nic: {
                "Id": "nic0", "Name": "NIC 0", "Manufacturer": "LabFake", "Model": "VN-10G",
                "Status": {"State": "Enabled", "Health": "OK"},
                "PCIeInterface": {"PCIeType": "Gen3", "MaxPCIeType": "Gen3", "LanesInUse": 8, "MaxLanes": 8}},
            "/redfish/v1/Chassis": {"Members": [{"@odata.id": CHASSIS}]},
            CHASSIS: {
                "@odata.id": CHASSIS, "ChassisType": "RackMount", "Manufacturer": "LabFake", "Model": "VL-2000",
                "PhysicalSecurity": {"IntrusionSensor": "Normal"},
                "Thermal": {"@odata.id": CHASSIS + "/Thermal"}, "Power": {"@odata.id": CHASSIS + "/Power"}},
            CHASSIS + "/Thermal": {"Temperatures": temperatures, "Fans": fans},
            CHASSIS + "/Power": {
                "Voltages": voltages, "PowerControl": power_control,
                # Two bays; in the attention scenario the second supply has failed.
                "PowerSupplies": [{"Name": "PSU1", "Status": ok},
                                  {"Name": "PSU2", "Status": {"State": "Enabled", "Health": "Critical"} if hot
                                   else ok}]},
            "/redfish/v1/Managers": {"Members": [{"@odata.id": MANAGER}]},
            MANAGER: {
                "@odata.id": MANAGER, "FirmwareVersion": "0.1-lab", "Manufacturer": "LabFake", "Model": "FakeBMC",
                "LogServices": {"@odata.id": MANAGER + "/LogServices"}},
            MANAGER + "/LogServices": {"Members": [{"@odata.id": MANAGER + "/LogServices/SEL"}]},
            MANAGER + "/LogServices/SEL": {"Entries": {"@odata.id": entries}},
            entries: {"Members@odata.count": len(events), "Members": events},
        }
        # Each entry is its own resource too, as Redfish has it.
        tree.update({event["@odata.id"]: event for event in events})
        return tree

    def log(self, message, sensor="System Event"):
        self.events.append({"Id": str(len(self.events) + 1),
                            "Created": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
                            "SensorType": sensor, "Message": message, "Severity": "OK"})

    def reset(self, reset_type):
        if reset_type not in RESET_TYPES:
            return 400, f"ResetType {reset_type!r} is not one of {', '.join(RESET_TYPES)}"
        if reset_type in ("ForceOff", "GracefulShutdown"):
            self.power = "Off"
        else:
            self.power = "On"
        self.log(f"Power action {reset_type} from the management interface")
        return 204, None

    def patch_system(self, body):
        boot = body.get("Boot")
        if isinstance(boot, dict):
            self.boot.update({key: value for key, value in boot.items() if isinstance(value, str)})
        if isinstance(body.get("IndicatorLED"), str):
            self.led = body["IndicatorLED"]
        return 204, None


def make_handler(bmc, user, password):
    expected = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "FakeBMC/0.1"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # one line per write is enough for a lab
            # command is None or "" (and path unset) when the request line could not be read.
            if self.command and self.command != "GET":
                print(f"{bmc.name}: {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}", flush=True)

        def _reply(self, status, body=None, content_type="application/json"):
            payload = b"" if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            if self.close_connection:
                self.send_header("Connection", "close")
            if status == 401:
                self.send_header("WWW-Authenticate", 'Basic realm="fake-bmc"')
            if status == 405:  # only Systems/1 takes PATCH
                self.send_header("Allow", "GET")
            if status != 204:  # a 204 has no body, and HTTP forbids a Content-Length on one
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _error(self, status, message):
            self._reply(status, {"error": {"code": "Base.1.0.GeneralError", "message": message}})

        def _authorized(self):
            return self.headers.get("Authorization") == expected

        def _body(self):
            length = self.headers.get("Content-Length") or "0"
            digits = length.lstrip("0") or "0"  # sized before int(), which refuses 4300+ digits
            if not (length.isascii() and length.isdigit()) or len(digits) > 5 or int(digits) > 65536:
                # Not read, so it must not be taken for the next request: close after replying.
                self.close_connection = True
                return None
            try:
                value = json.loads(self.rfile.read(int(length)) or b"{}")
            except ValueError:
                return None
            return value if isinstance(value, dict) else None

        def do_GET(self):
            path = self.path.split("?", 1)[0].rstrip("/")
            if path == "":
                page = f"<html><head><title>Fake BMC {bmc.name}</title></head><body>Virtual lab BMC</body></html>"
                return self._reply(200, page.encode(), "text/html")
            with bmc.lock:
                tree = bmc.tree()
            if path == "/redfish/v1":  # the service root is public, as on a real BMC
                return self._reply(200, tree[path])
            if not self._authorized():
                return self._error(401, "wrong or missing user name or password")
            if path not in tree:
                return self._error(404, f"no resource at {path}")
            self._reply(200, tree[path])

        def do_POST(self):
            path = self.path.rstrip("/")
            body = self._body()
            if not self._authorized():
                return self._error(401, "wrong or missing user name or password")
            if path != RESET:
                return self._error(404, f"no action at {path}")
            if body is None:
                return self._error(400, "the request body is not a JSON object")
            with bmc.lock:
                status, message = bmc.reset(body.get("ResetType"))
            self._error(status, message) if message else self._reply(status)

        def do_PATCH(self):
            path = self.path.rstrip("/")
            body = self._body()
            if not self._authorized():
                return self._error(401, "wrong or missing user name or password")
            if path != SYSTEM:
                return self._error(405, f"{path} cannot be changed")
            if body is None:
                return self._error(400, "the request body is not a JSON object")
            with bmc.lock:
                status, _ = bmc.patch_system(body)
            self._reply(status)

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--scenario", choices=SCENARIOS, default=os.environ.get("SCENARIO", "healthy"))
    parser.add_argument("--name", default=os.environ.get("BMC_NAME") or os.uname().nodename)
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument("--user", default=os.environ.get("BMC_USER", "lab"))
    parser.add_argument("--password", default=os.environ.get("BMC_PASSWORD", "lab-bmc-password"))
    args = parser.parse_args()
    # argparse checks --scenario against its choices, but not a default taken from SCENARIO.
    if args.scenario not in SCENARIOS:
        parser.error(f"SCENARIO={args.scenario!r} is not one of {', '.join(SCENARIOS)}")
    if args.scenario == "down":
        print(f"{args.name}: scenario 'down', not listening (the hub should report it unreachable)", flush=True)
        threading.Event().wait()
        return
    server = http.server.ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(
        Bmc(args.scenario, args.name), args.user, args.password))
    print(f"{args.name}: fake Redfish BMC, scenario '{args.scenario}', on port {args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
