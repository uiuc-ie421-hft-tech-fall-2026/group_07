"""Offline tests for ADM09 generation-specific media compatibility classification."""

import json
import sys
import unittest
from pathlib import Path

HUB_DIR = Path(__file__).resolve().parent.parent / "services" / "kvm-hub"
if str(HUB_DIR) not in sys.path:
    sys.path.insert(0, str(HUB_DIR))

import media_compat_plan as mcp


class MediaCompatPlanTest(unittest.TestCase):
    def test_matrix_covers_every_generation_and_transport_pair(self):
        matrix = mcp.get_compatibility_matrix()
        pairs = {(row["generation"], row["transport"]) for row in matrix}
        expected = {
            (gen, transport)
            for gen in mcp.FIRMWARE_GENERATIONS
            for transport in mcp.TRANSPORTS
        }
        self.assertEqual(pairs, expected)
        for row in matrix:
            self.assertIn(row["status"], ("supported", "unavailable", "out_of_scope"))
            self.assertIn(row["decision"], ("support", "defer", "out_of_scope"))
            self.assertIn(row["ui_state"], ("enabled", "disabled_unavailable", "hidden_out_of_scope"))

    def test_unavailable_floppy_neither_remaps_existing_drives_nor_detaches_viewers(self):
        active_media = {
            "mounted_cd": {
                "attached": True,
                "device_type": "cdrom",
                "image": "smb://198.51.100.10/vmedia/rescue.iso",
            },
            "attached_remote_drive": {
                "attached": True,
                "device_type": "usb_mass_storage",
                "name": "disk0.img",
            },
        }
        active_viewers = [{"session_id": "viewer-1", "role": "operator"}]
        media_before = json.dumps(active_media, sort_keys=True)
        viewers_before = json.dumps(active_viewers, sort_keys=True)

        result = mcp.evaluate_media_selection(
            generation="supermicro_x9_aten",
            transport="virtual_floppy",
            active_media=active_media,
            active_viewers=active_viewers,
        )

        self.assertFalse(result["allowed"])
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["device_type"], "floppy")
        self.assertEqual(result["ui_state"], "disabled_unavailable")
        self.assertFalse(result["remapped_existing_drive"])
        self.assertIsNone(result["fallback_transport"])
        self.assertEqual(result["detached_viewers"], [])
        self.assertIn("floppy", result["status_text"])
        self.assertEqual(result["preserved_media"]["mounted_cd"]["device_type"], "cdrom")
        self.assertEqual(result["preserved_media"]["attached_remote_drive"]["device_type"], "usb_mass_storage")
        self.assertEqual(result["preserved_viewers"], active_viewers)
        self.assertEqual(json.dumps(active_media, sort_keys=True), media_before)
        self.assertEqual(json.dumps(active_viewers, sort_keys=True), viewers_before)

    def test_java_and_browser_cred_transports_are_explicitly_out_of_scope(self):
        for transport in ("client_streamed_storage", "java_ikvm_applet", "browser_direct_bmc_creds"):
            with self.subTest(transport=transport):
                result = mcp.evaluate_media_selection(
                    generation="supermicro_x10_aten",
                    transport=transport,
                    active_viewers=[{"session_id": "viewer-2", "role": "viewer"}],
                )
                self.assertFalse(result["allowed"])
                self.assertEqual(result["status"], "out_of_scope")
                self.assertEqual(result["decision"], "out_of_scope")
                self.assertEqual(result["ui_state"], "hidden_out_of_scope")
                self.assertIsNone(result["fallback_transport"])
                self.assertEqual(result["detached_viewers"], [])

    def test_unknown_generation_or_transport_stays_unavailable_with_no_fallback(self):
        result = mcp.evaluate_media_selection(
            generation="unknown_bmc_gen",
            transport="usb_image_upload",
        )
        self.assertFalse(result["allowed"])
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["ui_state"], "disabled_unavailable")
        self.assertIsNone(result["fallback_transport"])
        self.assertFalse(result["remapped_existing_drive"])

    def test_supported_transport_blocks_on_mounted_cd_conflict_without_remapping(self):
        active_media = {
            "mounted_cd": {
                "attached": True,
                "device_type": "cdrom",
                "image": "smb://198.51.100.10/vmedia/install.iso",
            }
        }
        result = mcp.evaluate_media_selection(
            generation="supermicro_x10_aten",
            transport="network_cd",
            active_media=active_media,
        )
        self.assertFalse(result["allowed"])
        self.assertEqual(result["status"], "conflict")
        self.assertFalse(result["remapped_existing_drive"])
        self.assertIsNone(result["fallback_transport"])
        self.assertEqual(result["conflicts"][0]["kind"], "mounted_cd")
        self.assertEqual(result["conflicts"][0]["existing_device_type"], "cdrom")

    def test_supported_nbd_drive_does_not_conflict_with_mounted_cd_alone(self):
        active_media = {
            "mounted_cd": {
                "attached": True,
                "device_type": "cdrom",
                "image": "smb://198.51.100.10/vmedia/install.iso",
            }
        }
        result = mcp.evaluate_media_selection(
            generation="redfish_standard",
            transport="nbd_remote_drive",
            active_media=active_media,
        )
        self.assertTrue(result["allowed"])
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["device_type"], "usb_mass_storage")
        self.assertEqual(result["conflicts"], [])


if __name__ == "__main__":
    unittest.main()
