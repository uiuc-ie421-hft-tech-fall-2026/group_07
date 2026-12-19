"""Synthetic redacted BMC evidence for offline dump normalization tests (FAN04).

Every host, credential, serial, UUID and address below is invented for the fixture;
nothing was copied from a real machine. Two sentinel strings mark the redaction
contract that the tests assert:

- MODEL_SENTINEL sits in allowed inventory fields (the system and board model) and
  must survive normalization all the way into the product dump.
- PRIVATE_SENTINEL sits in sensitive metadata — resources a dump must never read
  (accounts, sessions, network protocol, virtual media) and non-whitelisted fields
  of resources it does read — and must never appear in the product response, its
  per-section errors, logs or audit records.

The fixture is a Redfish-capable generation in the shape of the older schema real
boards serve: a service root, one system, one chassis with a Thermal collection
(temperatures and fans, no Sensors collection) and one manager with a log chain.
"""

# Invented fixture values, deliberately grep-able.
MODEL_SENTINEL = "SYS-620U-FIXTUREMODEL-ZZ9"
PRIVATE_SENTINEL = "FIXTURE-PRIVATE-XYZZY-987"
FIXTURE_USER = "fixture-admin"
FIXTURE_PASSWORD = "fixture-passphrase"
FIXTURE_HOST = "192.0.2.77"  # TEST-NET-1, documentation range

# Resources a diagnostic dump must never read, however loudly the BMC advertises them.
# Account, session, network and media data can carry names, addresses and image paths.
NEVER_READ = (
    "/redfish/v1/AccountService",
    "/redfish/v1/SessionService",
    "/redfish/v1/UpdateService",
    "/redfish/v1/Managers/1/NetworkProtocol",
    "/redfish/v1/Managers/1/EthernetInterfaces",
    "/redfish/v1/Managers/1/VirtualMedia",
    "/redfish/v1/Managers/1/VirtualMedia/CD",
    "/redfish/v1/Systems/1/Bios",
)


def redfish_resources():
    """The complete Redfish-capable generation. Tests copy and mutate it per case:
    remove one collection, point a reference outside the local tree, drop a field."""
    return {
        "/redfish/v1/": {
            "RedfishVersion": "1.6.0",
            "UUID": "31373034-3834-4530-3942-314643383945",
            "Vendor": "FixtureOEM",
            "Product": "FixtureBMC",
            "Systems": {"@odata.id": "/redfish/v1/Systems"},
            "Chassis": {"@odata.id": "/redfish/v1/Chassis"},
            "Managers": {"@odata.id": "/redfish/v1/Managers"},
            "AccountService": {"@odata.id": "/redfish/v1/AccountService"},
            "SessionService": {"@odata.id": "/redfish/v1/SessionService"},
            "UpdateService": {"@odata.id": "/redfish/v1/UpdateService"},
            # Sensitive metadata inside a resource the dump does read: the whitelist
            # of inventory fields, not the transport, is what keeps this out.
            "Oem": {"FixtureOEM": {"LicenseKey": PRIVATE_SENTINEL}},
        },
        "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
        "/redfish/v1/Systems/1": {
            "Id": "1", "Name": "Fixture Node", "Manufacturer": "FixtureOEM",
            "Model": MODEL_SENTINEL, "SKU": "SKU-0000-fixture",
            "SerialNumber": "SNFIXTURE000001", "PartNumber": "PN-FIXTURE-000",
            "BiosVersion": "2.0f-fixture", "PowerState": "On",
            "Status": {"State": "Enabled", "Health": "OK"},
            "ProcessorSummary": {"Count": 2, "Model": "FixtureCPU 8C", "Status": {"Health": "OK"}},
            "MemorySummary": {"TotalSystemMemoryGiB": 128, "Status": {"Health": "OK"}},
            "Boot": {"BootSourceOverrideTarget": "None"},
            "Bios": {"@odata.id": "/redfish/v1/Systems/1/Bios"},
            "Oem": {"FixtureOEM": {"ManagementSecret": PRIVATE_SENTINEL}},
        },
        "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
        "/redfish/v1/Chassis/1": {
            "Id": "1", "Name": "Fixture Chassis", "ChassisType": "RackMount",
            "Manufacturer": "FixtureOEM", "Model": "CSE-FIXTURE-825",
            "SerialNumber": "CFIXTURE000001", "PartNumber": "PN-CHASSIS-000",
            "Status": {"State": "Enabled", "Health": "OK"},
            "Thermal": {"@odata.id": "/redfish/v1/Chassis/1/Thermal"},
            "Oem": {"FixtureOEM": {"AssetSecret": PRIVATE_SENTINEL}},
        },
        "/redfish/v1/Chassis/1/Thermal": {
            "Id": "Thermal", "Name": "Thermal",
            "Temperatures": [
                {"MemberId": "0", "Name": "Inlet Temp", "ReadingCelsius": 24.5,
                 "Status": {"Health": "OK"}, "UpperThresholdCritical": 42,
                 "PhysicalContext": "Intake"},
                {"MemberId": "1", "Name": "CPU1 Temp", "ReadingCelsius": 51,
                 "Status": {"Health": "OK"}, "UpperThresholdCritical": 85,
                 "RelatedItem": [{"@odata.id": "/redfish/v1/Systems/1/Processors/CPU1"}]},
                {"MemberId": "2", "Name": "PCH Temp", "ReadingCelsius": 44,
                 "Status": {"Health": "Warning"}, "UpperThresholdCritical": 78},
            ],
            "Fans": [
                {"MemberId": "0", "FanName": "FAN1", "Reading": 4200, "ReadingUnits": "RPM",
                 "Status": {"Health": "OK"}},
                {"MemberId": "1", "FanName": "FAN2", "Reading": 4300, "ReadingUnits": "RPM",
                 "Status": {"Health": "OK"}},
                # A fan the BMC reports in percent rather than RPM: the unit passes through.
                {"MemberId": "2", "FanName": "FAN3", "Reading": 55, "ReadingUnits": "Percent",
                 "Status": {"Health": "OK"}},
            ],
        },
        "/redfish/v1/Managers": {"Members": [{"@odata.id": "/redfish/v1/Managers/1"}]},
        "/redfish/v1/Managers/1": {
            "Id": "1", "Name": "Fixture BMC Manager", "ManagerType": "BMC",
            "Model": "FixtureBMC-Card", "FirmwareVersion": "4.61-fixture",
            "Status": {"State": "Enabled", "Health": "OK"},
            "NetworkProtocol": {"@odata.id": "/redfish/v1/Managers/1/NetworkProtocol"},
            "EthernetInterfaces": {"@odata.id": "/redfish/v1/Managers/1/EthernetInterfaces"},
            "VirtualMedia": {"@odata.id": "/redfish/v1/Managers/1/VirtualMedia"},
            "LogServices": {"@odata.id": "/redfish/v1/Managers/1/LogServices"},
            "Oem": {"FixtureOEM": {"License": PRIVATE_SENTINEL}},
        },
        "/redfish/v1/Managers/1/LogServices": {"Members": [
            {"@odata.id": "/redfish/v1/Managers/1/LogServices/SEL"}]},
        "/redfish/v1/Managers/1/LogServices/SEL": {
            "Id": "SEL", "Name": "System Event Log",
            "Entries": {"@odata.id": "/redfish/v1/Managers/1/LogServices/SEL/Entries"}},
        "/redfish/v1/Managers/1/LogServices/SEL/Entries": {"Members": [
            {"@odata.id": "/redfish/v1/Managers/1/LogServices/SEL/Entries/1"},
            {"@odata.id": "/redfish/v1/Managers/1/LogServices/SEL/Entries/2"}]},
        "/redfish/v1/Managers/1/LogServices/SEL/Entries/1": {
            "Id": "1", "Created": "2026-11-15T12:00:00Z", "Severity": "Warning",
            "Message": "FAN1 lower non-critical going low",
            "Oem": {"FixtureOEM": {"RawHex": PRIVATE_SENTINEL}}},
        "/redfish/v1/Managers/1/LogServices/SEL/Entries/2": {
            "Id": "2", "Created": "2026-11-15T12:05:00Z", "Severity": "OK",
            "Message": "PSU input lost"},
        # Everything below exists so that a regression which reads it leaks the sentinel
        # into the output and fails the tests. A correct dump never asks for it at all.
        "/redfish/v1/AccountService": {"Name": PRIVATE_SENTINEL, "Accounts": {
            "@odata.id": "/redfish/v1/AccountService/Accounts"}},
        "/redfish/v1/SessionService": {"Name": PRIVATE_SENTINEL},
        "/redfish/v1/UpdateService": {"Name": PRIVATE_SENTINEL},
        "/redfish/v1/Managers/1/NetworkProtocol": {"HostName": PRIVATE_SENTINEL,
                                                   "FQDN": PRIVATE_SENTINEL},
        "/redfish/v1/Managers/1/EthernetInterfaces": {"Members": [
            {"@odata.id": "/redfish/v1/Managers/1/EthernetInterfaces/1"}]},
        "/redfish/v1/Managers/1/EthernetInterfaces/1": {"MACAddress": PRIVATE_SENTINEL},
        "/redfish/v1/Managers/1/VirtualMedia": {"Members": [
            {"@odata.id": "/redfish/v1/Managers/1/VirtualMedia/CD"}]},
        "/redfish/v1/Managers/1/VirtualMedia/CD": {
            "Image": "/fixture-share/images/private.iso", "ImageName": PRIVATE_SENTINEL,
            "ConnectedVia": "URI"},
        "/redfish/v1/Systems/1/Bios": {"Attributes": {"AdminPassword": PRIVATE_SENTINEL}},
    }


def make_transport(resources, calls, probe, redirecting=()):
    """Serve fixture resources the way the real HTTPS read path behaves: a redirect
    raises before any content, and a missing resource is an HTTP error. Every attempt
    is appended to `calls`, so tests can prove what was and was not read."""
    def transport(path):
        calls.append(path)
        if path in redirecting:
            raise probe.ProbeError("BMC redirected the Redfish request", kind="redirected")
        if path not in resources:
            raise probe.ProbeError("BMC returned HTTP 404", kind="http_error")
        return resources[path]
    return transport


def redfish_client(probe, resources, calls, redirecting=()):
    """A RedfishClient with fixture credentials against the synthetic tree."""
    config = {"enabled": True, "host": FIXTURE_HOST, "user": FIXTURE_USER,
              "password": FIXTURE_PASSWORD, "verify_tls": True}
    return probe.RedfishClient(config, transport=make_transport(resources, calls, probe, redirecting))


class FixtureIpmiDriver:
    """The pre-Redfish (IPMI fallback) generation, shaped like the real driver's output.

    Inventory fields are the driver's curated mc-info/FRU selection; the board product
    carries the allowed model sentinel. users/lan_config fail the test if a dump ever
    invokes them: user lists and LAN settings are not part of a diagnostic dump."""

    def __init__(self, calls):
        self.calls = calls

    def _read(self, operation):
        self.calls.append(operation)

    def power_state(self):
        self._read("power_state")
        return "on"

    def chassis_status(self):
        self._read("chassis_status")
        return {"power": "on", "cooling_fault": False, "drive_fault": None,
                "power_restore_policy": "always-off"}

    def inventory(self):
        self._read("inventory")
        return {"bmc": {"firmware": "3.91-fixture", "manufacturer": "FixtureOEM",
                        "product": "FixtureBMC", "guid": "31373034-3834-4530-3942-314643383945"},
                "fru": {"Board Product": MODEL_SENTINEL, "Board Mfg": "FixtureOEM",
                        "Board Serial": "SNFIXTURE000001", "Product Name": "Fixture Node"}}

    def sensors(self, thresholds=False, max_age=0):
        self._read("sensors(thresholds)" if thresholds else "sensors")
        return [
            {"name": "CPU Temp", "value": 51, "unit": "degrees C", "status": "ok",
             "thresholds": {"upper_critical": 85} if thresholds else {}},
            {"name": "FAN1", "value": 4200, "unit": "RPM", "status": "ok",
             "thresholds": {}},
        ]

    def event_log(self, last=100):
        self._read(f"event_log(last={last})")
        return {"entries": 2, "percent_used": "1%", "overflow": None,
                "last_add_time": "11/15/2026 12:05:00",
                "events": [{"id": "1", "sensor": "FAN1", "event": "lower non-critical"},
                           {"id": "2", "sensor": "PSU1", "event": "input lost"}]}

    def users(self, *args):
        raise AssertionError("user lists are not part of a diagnostic dump")

    def lan_config(self, *args):
        raise AssertionError("LAN settings are not part of a diagnostic dump")
