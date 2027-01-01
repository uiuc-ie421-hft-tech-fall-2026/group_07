"""Offline tests for ADM07 isolated sensitive service policy plans."""

import copy
import json
import sys
import unittest
from pathlib import Path

HUB_DIR = Path(__file__).resolve().parent.parent / "services" / "kvm-hub"
if str(HUB_DIR) not in sys.path:
    sys.path.insert(0, str(HUB_DIR))

import service_policy_plan as spp


def _base_inputs():
    target = {"host": "198.51.100.10", "access": "full", "driver": "supermicro"}
    local_recovery = {
        "local_admin_present": True,
        "recovery_path": "physical_console",
        "verified": True,
        "admin_source_ip": "198.51.100.5",
        "alternative_management_channel": "ipmi_lan",
    }
    current_config = {
        "directory_providers": {
            "provider": "LDAP",
            "enabled": False,
            "require_tls": True,
            "fallback_local_auth": True,
        },
        "access_lists": {
            "default_action": "deny",
            "rules": [
                {"order": 1, "action": "allow", "cidr": "198.51.100.0/24"},
            ],
        },
        "ports": {
            "https_enabled": True,
            "https_port": 443,
            "http_enabled": False,
            "ssl_redirect": True,
            "ssh_enabled": False,
            "wsman_enabled": False,
        },
        "dynamic_dns": {"enabled": False, "require_tsig_or_tls": True},
        "snmp": {"enabled": False, "version": "v3", "v3_auth_priv_only": True},
        "kcs": {
            "volatile_access_mode": "always_available",
            "nonvolatile_access_mode": "always_available",
            "privilege_limit": "operator",
            "vendor_disable_kcs": False,
        },
        "ssdp": {"enabled": False, "port": 1900, "ipv6_scope": "link"},
        "vendor_auth_policy": {
            "smc_rakp_enabled": True,
            "require_rmcp_plus": True,
            "min_cipher_suite": 17,
            "lockout_threshold": 5,
            "lockout_window_s": 300,
        },
    }
    evidence = {
        "present": True,
        "status": "ok",
        "providers": [{"provider": "LDAP", "understood": True, "enabled": False}],
    }
    return target, local_recovery, current_config, evidence


class ServicePolicyPlanTest(unittest.TestCase):
    def test_catalog_covers_all_eight_isolated_capabilities_disabled(self):
        catalog = spp.list_capability_catalog()
        expected = {
            "directory_providers",
            "access_lists",
            "ports",
            "dynamic_dns",
            "snmp",
            "kcs",
            "ssdp",
            "vendor_auth_policy",
        }
        self.assertEqual(set(catalog.keys()), expected)
        for name, item in catalog.items():
            self.assertFalse(item["execution_enabled"], name)
            self.assertEqual(item["coverage_decision"], "defer_write", name)
            self.assertTrue(item["rollback_boundary"], name)

    def test_valid_single_capability_plan_stays_disabled_and_pure(self):
        target, recovery, current, evidence = _base_inputs()
        before_bytes = json.dumps(current, sort_keys=True).encode("utf-8")
        proposal = {
            "capability": "directory_providers",
            "settings": {
                "provider": "LDAP",
                "enabled": True,
                "require_tls": True,
                "fallback_local_auth": True,
            },
        }
        plan = spp.build_service_policy_plan(
            target=target,
            firmware="supermicro_x10_aten",
            management_channel="redfish_https",
            local_recovery=recovery,
            current_config=current,
            proposal=proposal,
            evidence=evidence,
        )
        self.assertEqual(plan["status"], "planned_disabled")
        self.assertFalse(plan["execution_enabled"])
        self.assertEqual(plan["mode"], "plan_only")
        self.assertEqual(plan["blocked_reasons"], [])
        self.assertEqual(plan["diff"]["changed_fields"], ["enabled"])
        self.assertEqual(json.dumps(current, sort_keys=True).encode("utf-8"), before_bytes)

    def test_rejects_unknown_firmware_enum(self):
        target, recovery, current, evidence = _base_inputs()
        before_bytes = json.dumps(current, sort_keys=True).encode("utf-8")
        plan = spp.build_service_policy_plan(
            target=target,
            firmware="mystery_bmc_v99",
            management_channel="redfish_https",
            local_recovery=recovery,
            current_config=current,
            proposal={"capability": "snmp", "settings": {"enabled": False}},
            evidence=evidence,
        )
        self.assertEqual(plan["status"], "blocked")
        codes = {r["code"] for r in plan["blocked_reasons"]}
        self.assertIn("unsupported_firmware", codes)
        self.assertEqual(json.dumps(current, sort_keys=True).encode("utf-8"), before_bytes)

    def test_unavailable_without_sufficient_evidence(self):
        target, recovery, current, _ = _base_inputs()
        plan = spp.build_service_policy_plan(
            target=target,
            firmware="supermicro_x10_aten",
            management_channel="redfish_https",
            local_recovery=recovery,
            current_config=current,
            proposal={"capability": "snmp", "settings": {"enabled": False}},
            evidence=None,
        )
        self.assertEqual(plan["status"], "unavailable")
        codes = {r["code"] for r in plan["blocked_reasons"]}
        self.assertIn("insufficient_evidence", codes)

    def test_rejects_loss_of_last_admin_path_in_access_list(self):
        target, recovery, current, evidence = _base_inputs()
        before_bytes = json.dumps(current, sort_keys=True).encode("utf-8")
        plan = spp.build_service_policy_plan(
            target=target,
            firmware="supermicro_x10_aten",
            management_channel="redfish_https",
            local_recovery=recovery,
            current_config=current,
            proposal={
                "capability": "access_lists",
                "settings": {
                    "default_action": "deny",
                    "rules": [
                        {"order": 1, "action": "allow", "cidr": "203.0.113.0/24"},
                    ],
                },
            },
            evidence=evidence,
        )
        self.assertEqual(plan["status"], "blocked")
        codes = {r["code"] for r in plan["blocked_reasons"]}
        self.assertIn("loss_of_last_admin_path", codes)
        self.assertEqual(json.dumps(current, sort_keys=True).encode("utf-8"), before_bytes)

    def test_rejects_overlapping_and_contradictory_ordered_rules(self):
        target, recovery, current, evidence = _base_inputs()
        before_bytes = json.dumps(current, sort_keys=True).encode("utf-8")
        plan = spp.build_service_policy_plan(
            target=target,
            firmware="supermicro_x10_aten",
            management_channel="redfish_https",
            local_recovery=recovery,
            current_config=current,
            proposal={
                "capability": "access_lists",
                "settings": {
                    "default_action": "deny",
                    "rules": [
                        {"order": 1, "action": "allow", "cidr": "198.51.100.0/24"},
                        {"order": 2, "action": "deny", "cidr": "198.51.100.0/28"},
                    ],
                },
            },
            evidence=evidence,
        )
        self.assertEqual(plan["status"], "blocked")
        codes = {r["code"] for r in plan["blocked_reasons"]}
        self.assertIn("overlapping_or_contradictory_rules", codes)
        self.assertEqual(json.dumps(current, sort_keys=True).encode("utf-8"), before_bytes)

    def test_rejects_weaker_security_across_capabilities(self):
        target, recovery, current, evidence = _base_inputs()
        cases = [
            ("ports", {"http_enabled": True}),
            ("ports", {"ssl_redirect": False}),
            ("snmp", {"enabled": True, "version": "v2c"}),
            ("dynamic_dns", {"enabled": True, "require_tsig_or_tls": False}),
            ("ssdp", {"enabled": True}),
            ("kcs", {"privilege_limit": "administrator"}),
            ("vendor_auth_policy", {"min_cipher_suite": 3}),
            ("vendor_auth_policy", {"lockout_threshold": 0}),
            ("directory_providers", {"provider": "LDAP", "enabled": True, "require_tls": False}),
        ]
        for cap, settings in cases:
            with self.subTest(capability=cap, settings=settings):
                plan = spp.build_service_policy_plan(
                    target=target,
                    firmware="supermicro_x10_aten",
                    management_channel="redfish_https",
                    local_recovery=recovery,
                    current_config=current,
                    proposal={"capability": cap, "settings": settings},
                    evidence=evidence,
                )
                self.assertEqual(plan["status"], "blocked")
                codes = {r["code"] for r in plan["blocked_reasons"]}
                self.assertIn("weaker_security", codes)

    def test_rejects_unrecognized_options_and_multiple_capabilities(self):
        target, recovery, current, evidence = _base_inputs()
        plan_opt = spp.build_service_policy_plan(
            target=target,
            firmware="supermicro_x10_aten",
            management_channel="redfish_https",
            local_recovery=recovery,
            current_config=current,
            proposal={"capability": "ports", "settings": {"telnet_enabled": True}},
            evidence=evidence,
        )
        self.assertEqual(plan_opt["status"], "blocked")
        self.assertIn("unrecognized_option", {r["code"] for r in plan_opt["blocked_reasons"]})

        plan_multi = spp.build_service_policy_plan(
            target=target,
            firmware="supermicro_x10_aten",
            management_channel="redfish_https",
            local_recovery=recovery,
            current_config=current,
            proposal={
                "capabilities": ["ports", "snmp"],
                "settings": {"http_enabled": False},
            },
            evidence=evidence,
        )
        self.assertEqual(plan_multi["status"], "blocked")
        self.assertIn("multiple_capabilities", {r["code"] for r in plan_multi["blocked_reasons"]})

    def test_rejects_insufficient_authorization_and_missing_local_recovery(self):
        target, recovery, current, evidence = _base_inputs()
        read_target = copy.deepcopy(target)
        read_target["access"] = "control"
        plan = spp.build_service_policy_plan(
            target=read_target,
            firmware="supermicro_x10_aten",
            management_channel="redfish_https",
            local_recovery={"local_admin_present": False, "verified": False},
            current_config=current,
            proposal={"capability": "snmp", "settings": {"enabled": False}},
            evidence=evidence,
        )
        self.assertEqual(plan["status"], "blocked")
        codes = {r["code"] for r in plan["blocked_reasons"]}
        self.assertIn("insufficient_authorization", codes)
        self.assertIn("missing_local_recovery", codes)

    def test_rejects_and_never_serializes_secret_fields(self):
        target, recovery, current, evidence = _base_inputs()
        plan = spp.build_service_policy_plan(
            target=target,
            firmware="supermicro_x10_aten",
            management_channel="redfish_https",
            local_recovery=recovery,
            current_config=current,
            proposal={
                "capability": "directory_providers",
                "settings": {
                    "provider": "LDAP",
                    "enabled": True,
                    "require_tls": True,
                    "bind_password": "fictional-secret-value",
                },
            },
            evidence=evidence,
        )
        self.assertEqual(plan["status"], "blocked")
        codes = {r["code"] for r in plan["blocked_reasons"]}
        self.assertIn("secret_material_forbidden", codes)
        serialized = json.dumps(plan)
        self.assertNotIn("fictional-secret-value", serialized)
        self.assertNotIn("bind_password", plan["diff"]["proposed"])

    def test_blocks_ununderstood_provider_from_par08_evidence(self):
        target, recovery, current, evidence = _base_inputs()
        evidence["providers"] = [{"provider": "LDAP", "understood": False, "enabled": None}]
        plan = spp.build_service_policy_plan(
            target=target,
            firmware="supermicro_x10_aten",
            management_channel="redfish_https",
            local_recovery=recovery,
            current_config=current,
            proposal={"capability": "directory_providers", "settings": {"provider": "LDAP", "enabled": False}},
            evidence=evidence,
        )
        self.assertEqual(plan["status"], "blocked")
        self.assertIn("insufficient_evidence", {r["code"] for r in plan["blocked_reasons"]})


if __name__ == "__main__":
    unittest.main()
