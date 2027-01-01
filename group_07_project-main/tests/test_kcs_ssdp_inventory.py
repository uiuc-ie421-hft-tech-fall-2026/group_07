"""Offline fixtures for the read-only KCS-control and SSDP inventory adapters."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "services/kvm-mcp"
sys.path.insert(0, str(SERVICE))

import ipmi  # noqa: E402
from ipmi import IpmiError  # noqa: E402
import kcs_ssdp_inventory as inventory  # noqa: E402
import redfish  # noqa: E402


class RawChannelFixture:
    """A tiny raw-IPMI responder for the three read-only channel commands."""

    def __init__(self, info, volatile, nonvolatile):
        self.info = info
        self.volatile = volatile
        self.nonvolatile = nonvolatile
        self.calls = []

    def raw(self, netfn, command, *data, timeout=15):
        self.calls.append((netfn, command, data))
        if (netfn, command, data) == (0x06, 0x42, (0x0F,)):
            return self.info
        if (netfn, command, data) == (0x06, 0x41, (0x0F, 0x80)):
            if isinstance(self.volatile, Exception):
                raise self.volatile
            return self.volatile
        if (netfn, command, data) == (0x06, 0x41, (0x0F, 0x40)):
            if isinstance(self.nonvolatile, Exception):
                raise self.nonvolatile
            return self.nonvolatile
        raise AssertionError("unexpected raw request")


class KcsParserTest(unittest.TestCase):
    INFO = [0x0F, 0x0C, 0x05, 0x00, 0x52, 0x11, 0x00, 0x00, 0x00]
    ADMIN_ACCESS = [0x22, 0x04]

    def test_standard_channel_info_identifies_the_kcs_system_interface(self):
        parsed = inventory.parse_channel_info(self.INFO)
        self.assertEqual(parsed["channel"], 15)
        self.assertEqual((parsed["medium"], parsed["medium_code"]), ("system_interface", 0x0C))
        self.assertEqual((parsed["protocol"], parsed["protocol_code"]), ("kcs", 0x05))
        self.assertEqual((parsed["session_support"], parsed["session_support_code"]),
                         ("session-less", 0))
        self.assertEqual(parsed["active_session_count"], 0)
        self.assertEqual(parsed["protocol_vendor_id"], 0x1152)

    def test_channel_access_preserves_bits_and_standard_privilege(self):
        parsed = inventory.parse_channel_access(self.ADMIN_ACCESS, source="fixture")
        self.assertTrue(parsed["present"])
        self.assertEqual((parsed["access_mode"], parsed["access_mode_code"]),
                         ("always_available", 2))
        self.assertEqual((parsed["privilege_limit"], parsed["privilege_limit_code"]),
                         ("administrator", 4))
        self.assertEqual(parsed["privilege_limit_qualification"], "standard")
        self.assertTrue(parsed["alerting_disabled"])
        self.assertFalse(parsed["per_message_authentication_disabled"])
        self.assertFalse(parsed["user_level_authentication_disabled"])
        self.assertEqual(parsed["source"], "fixture")

    def test_supermicro_no_access_is_explicitly_vendor_qualified(self):
        parsed = inventory.parse_channel_access([0x02, 0x0F], source="fixture")
        self.assertEqual((parsed["privilege_limit"], parsed["privilege_limit_code"]),
                         ("no_access", 15))
        self.assertEqual(parsed["privilege_limit_qualification"], "vendor_extension")

    def test_unknown_enums_are_null_never_guessed(self):
        parsed = inventory.parse_channel_access([0x07, 0x09], source="fixture")
        self.assertIsNone(parsed["access_mode"])
        self.assertEqual(parsed["access_mode_qualification"], "unknown_enum")
        self.assertIsNone(parsed["privilege_limit"])
        self.assertEqual(parsed["privilege_limit_qualification"], "unknown_enum")

    def test_malformed_standard_replies_are_rejected(self):
        with self.assertRaises(ValueError):
            inventory.parse_channel_info(self.INFO[:-1])
        with self.assertRaises(ValueError):
            inventory.parse_channel_access([0x22], source="fixture")

    def test_collector_issues_only_the_three_standard_reads(self):
        raw = RawChannelFixture(self.INFO, self.ADMIN_ACCESS, [0x02, 0x0F])
        result = inventory.collect_kcs_ipmi(raw.raw)
        self.assertEqual(raw.calls, [
            (0x06, 0x42, (0x0F,)),
            (0x06, 0x41, (0x0F, 0x80)),
            (0x06, 0x41, (0x0F, 0x40)),
        ])
        self.assertEqual(result["volatile"]["privilege_limit"], "administrator")
        self.assertEqual(result["nonvolatile"]["privilege_limit"], "no_access")
        self.assertEqual(result["source_errors"], {})

    def test_non_kcs_channel_is_unsupported_not_mislabeled(self):
        lan_info = [0x0F, 0x04, 0x01, 0x80, 0, 0, 0, 0, 0]
        raw = RawChannelFixture(lan_info, self.ADMIN_ACCESS, self.ADMIN_ACCESS)
        with self.assertRaises(IpmiError) as caught:
            inventory.collect_kcs_ipmi(raw.raw)
        self.assertEqual(caught.exception.kind, "unsupported")
        self.assertEqual(raw.calls, [(0x06, 0x42, (0x0F,))])

    def test_one_missing_access_generation_keeps_the_other_generation(self):
        raw = RawChannelFixture(
            self.INFO,
            IpmiError("channel access unsupported", "unsupported"),
            self.ADMIN_ACCESS,
        )
        result = inventory.collect_kcs_ipmi(raw.raw)
        self.assertFalse(result["volatile"]["present"])
        self.assertIsNone(result["volatile"]["privilege_limit"])
        self.assertEqual(result["nonvolatile"]["privilege_limit"], "administrator")
        self.assertEqual(result["source_errors"], {"volatile": "unsupported"})

    def test_both_access_reads_unsupported_is_an_unsupported_inventory(self):
        error = IpmiError("channel access unsupported", "unsupported")
        raw = RawChannelFixture(self.INFO, error, error)
        with self.assertRaises(IpmiError) as caught:
            inventory.collect_kcs_ipmi(raw.raw)
        self.assertEqual(caught.exception.kind, "unsupported")


class DriverFixture:
    def __init__(self, method, value):
        self.value = value
        self.calls = 0
        setattr(self, method, self.read)

    def read(self):
        self.calls += 1
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


class AdapterBoundaryTest(unittest.TestCase):
    RESULT_KEYS = {"status", "operation", "provenance", "observed_at", "fields", "reason", "missing"}

    def assert_shape(self, output, operation):
        self.assertEqual(set(output), self.RESULT_KEYS)
        self.assertEqual(output["operation"], operation)
        self.assertEqual(set(output["provenance"]), {"operation", "server", "driver", "source"})
        self.assertEqual(output["observed_at"], 1700000000.25)

    def kcs_payload(self):
        volatile = inventory.parse_channel_access([0x22, 0x04], source="ipmi-get-channel-access-volatile")
        nonvolatile = inventory.parse_channel_access([0x22, 0x04], source="ipmi-get-channel-access-nonvolatile")
        volatile["unexpected"] = {"password": "fixture-secret"}
        return {
            "channel": 15,
            "medium": "system_interface",
            "medium_code": 12,
            "protocol": "kcs",
            "protocol_code": 5,
            "session_support": "session-less",
            "session_support_code": 0,
            "active_session_count": 0,
            "protocol_vendor_id": 7154,
            "volatile": volatile,
            "nonvolatile": nonvolatile,
            "source_errors": {},
            "sources": ["ipmi-get-channel-info", "ipmi-get-channel-access-volatile",
                        "ipmi-get-channel-access-nonvolatile"],
        }

    def test_kcs_read_is_supported_allowlisted_and_secret_free(self):
        driver = DriverFixture("kcs_control", self.kcs_payload())
        result = inventory.read_kcs_control(
            driver, server="fixture-server", driver_family="supermicro", clock=lambda: 1700000000.25)
        output = result.as_dict()
        self.assert_shape(output, "kcs_control")
        self.assertEqual(output["status"], "supported")
        self.assertEqual(output["fields"]["volatile"]["privilege_limit"], "administrator")
        self.assertNotIn("unexpected", json.dumps(output))
        self.assertNotIn("fixture-secret", json.dumps(output))
        self.assertEqual(driver.calls, 1)

    def test_kcs_policy_denial_and_capability_absence_happen_before_driver_access(self):
        driver = DriverFixture("kcs_control", self.kcs_payload())
        denied = inventory.read_kcs_control(
            driver, server="fixture-server", driver_family="supermicro", permitted=False,
            clock=lambda: 1700000000.25)
        absent = inventory.read_kcs_control(
            driver, server="fixture-server", driver_family="supermicro", supported=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((denied.status, denied.reason), ("denied", "policy_denied"))
        self.assertEqual((absent.status, absent.reason), ("unsupported", "capability_absent"))
        self.assertEqual(driver.calls, 0)

    def ssdp_payload(self):
        return {
            "present": True,
            "enabled": False,
            "port": 0,
            "notify_ttl": 2,
            "notify_multicast_interval_seconds": 0,
            "notify_ipv6_scope": "site",
            "notify_ipv6_scope_qualification": "recognized",
            "source": "redfish-manager-network-protocol",
            "unexpected": {"community": "fixture-secret"},
        }

    def test_ssdp_read_preserves_zero_and_false_and_is_secret_free(self):
        driver = DriverFixture("ssdp_state", self.ssdp_payload())
        result = inventory.read_ssdp_state(
            driver, server="fixture-server", driver_family="supermicro", clock=lambda: 1700000000.25)
        output = result.as_dict()
        self.assert_shape(output, "ssdp_state")
        self.assertEqual(output["status"], "supported")
        self.assertEqual((output["fields"]["enabled"], output["fields"]["port"],
                          output["fields"]["notify_multicast_interval_seconds"]), (False, 0, 0))
        self.assertNotIn("unexpected", json.dumps(output))
        self.assertNotIn("fixture-secret", json.dumps(output))
        self.assertEqual(driver.calls, 1)

    def test_ssdp_policy_denial_and_capability_absence_happen_before_driver_access(self):
        driver = DriverFixture("ssdp_state", self.ssdp_payload())
        denied = inventory.read_ssdp_state(
            driver, server="fixture-server", driver_family="supermicro", permitted=False,
            clock=lambda: 1700000000.25)
        absent = inventory.read_ssdp_state(
            driver, server="fixture-server", driver_family="supermicro", supported=False,
            clock=lambda: 1700000000.25)
        self.assertEqual((denied.status, denied.reason), ("denied", "policy_denied"))
        self.assertEqual((absent.status, absent.reason), ("unsupported", "capability_absent"))
        self.assertEqual(driver.calls, 0)


class FakeRedfishClient:
    def __init__(self, manager, network_protocol=None):
        self.manager = manager
        self.network_protocol = network_protocol
        self.gets = []

    def managers(self, max_age=0):
        return [self.manager]

    def get(self, path, max_age=0):
        self.gets.append(path)
        if self.network_protocol is None:
            raise IpmiError("not found", "unsupported")
        return self.network_protocol


class SsdpSurfaceTest(unittest.TestCase):
    def test_redfish_ssdp_normalizes_the_standard_fields(self):
        normalized = inventory.normalize_ssdp({
            "ProtocolEnabled": True,
            "Port": 1900,
            "NotifyTTL": 2,
            "NotifyMulticastIntervalSeconds": 600,
            "NotifyIPv6Scope": "Link",
        }, source="fixture")
        self.assertEqual((normalized["enabled"], normalized["port"], normalized["notify_ttl"]), (True, 1900, 2))
        self.assertEqual(normalized["notify_multicast_interval_seconds"], 600)
        self.assertEqual((normalized["notify_ipv6_scope"], normalized["notify_ipv6_scope_qualification"]),
                         ("link", "recognized"))
        self.assertEqual(normalized["source"], "fixture")

    def test_ssdp_zero_and_false_are_values_while_invalid_and_unknown_stay_null(self):
        normalized = inventory.normalize_ssdp({
            "ProtocolEnabled": False,
            "Port": 0,
            "NotifyTTL": 0,
            "NotifyMulticastIntervalSeconds": 0,
            "NotifyIPv6Scope": "FutureScope",
        }, source="fixture")
        self.assertEqual((normalized["enabled"], normalized["port"], normalized["notify_ttl"],
                          normalized["notify_multicast_interval_seconds"]), (False, 0, 0, 0))
        self.assertIsNone(normalized["notify_ipv6_scope"])
        self.assertEqual(normalized["notify_ipv6_scope_qualification"], "unknown_enum")
        invalid = inventory.normalize_ssdp({"ProtocolEnabled": "yes", "Port": 65536, "NotifyTTL": 300,
                                            "NotifyMulticastIntervalSeconds": -1}, source="fixture")
        self.assertEqual((invalid["enabled"], invalid["port"], invalid["notify_ttl"],
                          invalid["notify_multicast_interval_seconds"]), (None, None, None, None))

    def test_collect_redfish_reads_only_the_manager_local_network_protocol_path(self):
        manager = {"@odata.id": "/redfish/v1/Managers/1",
                   "NetworkProtocol": {"@odata.id": "/redfish/v1/Managers/1/NetworkProtocol"}}
        client = FakeRedfishClient(manager, {"SSDP": {"ProtocolEnabled": True, "Port": 1900}})
        result = inventory.collect_ssdp_redfish(client)
        self.assertEqual(client.gets, ["/redfish/v1/Managers/1/NetworkProtocol"])
        self.assertEqual((result["enabled"], result["port"]), (True, 1900))

    def test_absent_ssdp_member_is_unsupported_not_disabled(self):
        manager = {"@odata.id": "/redfish/v1/Managers/1",
                   "NetworkProtocol": {"@odata.id": "/redfish/v1/Managers/1/NetworkProtocol"}}
        client = FakeRedfishClient(manager, {"HTTPS": {"ProtocolEnabled": True}})
        with self.assertRaises(IpmiError) as caught:
            inventory.collect_ssdp_redfish(client)
        self.assertEqual(caught.exception.kind, "unsupported")


class DriverIntegrationTest(unittest.TestCase):
    TARGET = {"host": "bmc-fixture", "user": "fixture-user", "password": "not-a-credential",
              "verify_tls": False, "redfish": "off"}

    def ipmi_driver(self):
        replies = {
            ("0x06", "0x42", "0x0f"): "0f 0c 05 00 52 11 00 00 00\n",
            ("0x06", "0x41", "0x0f", "0x80"): "22 04\n",
            ("0x06", "0x41", "0x0f", "0x40"): "22 04\n",
        }

        def runner(argv, env, timeout, stdin=None):
            tail = tuple(argv[argv.index("raw") + 1:])
            self.assertIn(tail, replies)
            return SimpleNamespace(returncode=0, stdout=replies[tail], stderr="")

        return ipmi.IpmiDriver(dict(self.TARGET), runner=runner)

    def test_ipmi_driver_exposes_kcs_control_as_a_standard_read(self):
        driver = self.ipmi_driver()
        self.assertTrue(driver.capabilities()["kcs_control"])
        result = driver.kcs_control()
        self.assertEqual((result["channel"], result["protocol"]), (15, "kcs"))
        self.assertEqual(result["volatile"]["privilege_limit"], "administrator")

    def test_redfish_driver_exposes_ssdp_but_not_kcs(self):
        manager = {"@odata.id": "/redfish/v1/Managers/1",
                   "NetworkProtocol": {"@odata.id": "/redfish/v1/Managers/1/NetworkProtocol"}}
        client = FakeRedfishClient(manager, {"SSDP": {"ProtocolEnabled": True, "Port": 1900}})
        driver = redfish.RedfishDriver(dict(self.TARGET), client=client)
        caps = driver.capabilities()
        self.assertFalse(caps["kcs_control"])
        self.assertTrue(caps["ssdp_state"])
        self.assertEqual((driver.ssdp_state()["enabled"], driver.ssdp_state()["port"]), (True, 1900))

    def test_ipmi_driver_redfish_ssdp_result(self):
        driver = self.ipmi_driver()
        manager = {"@odata.id": "/redfish/v1/Managers/1",
                   "NetworkProtocol": {"@odata.id": "/redfish/v1/Managers/1/NetworkProtocol"}}
        driver.redfish = FakeRedfishClient(manager, {"SSDP": {"ProtocolEnabled": False, "Port": 1900}})
        self.assertTrue(driver.capabilities()["ssdp_state"])
        self.assertEqual(driver.ssdp_state()["enabled"], False)


if __name__ == "__main__":
    unittest.main()
