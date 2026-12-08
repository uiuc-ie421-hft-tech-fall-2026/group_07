"""Configuration and readiness checks for the ATEN browser bridge."""

import asyncio
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
try:
    from websockets.asyncio.server import serve  # noqa: F401
except ImportError:
    # These tests exercise helpers without starting the WebSocket server.
    server = types.ModuleType("websockets.asyncio.server")
    server.serve = None
    with patch.dict(sys.modules, {"websockets": types.ModuleType("websockets"),
                                  "websockets.asyncio": types.ModuleType("websockets.asyncio"),
                                  "websockets.asyncio.server": server}):
        spec = importlib.util.spec_from_file_location("bmc_video", ROOT / "services/kvm-bmc-video/main.py")
        video = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(video)
else:
    spec = importlib.util.spec_from_file_location("bmc_video", ROOT / "services/kvm-bmc-video/main.py")
    video = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(video)


class ConfigurationTest(unittest.TestCase):
    def test_password_file_auto_driver_and_https(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "secret").write_text("test-password\n")
            config = root / "bmc-config"
            config.write_text(
                "[hub]\naudit_log = ignored\n"
                "[x9-lab]\nhost = 127.0.0.1\nuser = ADMIN\n"
                "password_file = secret\ndriver = auto\n"
                "web = https://127.0.0.1\nverify_tls = 1\n")
            config.chmod(0o600)
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory,
                                      "KVM_BMC_VIDEO_TARGET": ""}):
                target = video.configuration()
            self.assertEqual(target["password"], "test-password")
            self.assertEqual(target["driver"], "auto")
            self.assertEqual(target["web"], "https://127.0.0.1")
            self.assertTrue(target["verify_tls"])

    def test_named_target_among_multiple(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "bmc-config"
            config.write_text(
                "[one]\nhost = 127.0.0.1\nuser = ADMIN\npassword = test\ndriver = auto\n"
                "[two]\nhost = 127.0.0.2\nuser = ADMIN\npassword = test\ndriver = auto\n")
            config.chmod(0o600)
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory,
                                      "KVM_BMC_VIDEO_TARGET": ""}):
                with self.assertRaisesRegex(RuntimeError, "Select one"):
                    video.configuration()
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory,
                                      "KVM_BMC_VIDEO_TARGET": "two"}):
                self.assertEqual(video.configuration()["host"], "127.0.0.2")


class SessionTest(unittest.TestCase):
    def test_uses_configured_https_base(self):
        target = {"host": "127.0.0.1", "user": "ADMIN", "password": "test",
                  "web": "https://127.0.0.1", "verify_tls": True}
        with patch.object(video, "_new_session_at", return_value=("user", "pass")) as create:
            self.assertEqual(video.new_session(target), ("user", "pass"))
        create.assert_called_once_with("https://127.0.0.1", "127.0.0.1", "ADMIN", "test", True)

    def test_readiness_fails_when_authentication_fails(self):
        with patch.object(video, "new_session", side_effect=RuntimeError("login failed")):
            self.assertFalse(asyncio.run(video.check_ready({"host": "127.0.0.1"})))


if __name__ == "__main__":
    unittest.main()
