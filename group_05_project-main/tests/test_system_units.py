"""Static checks on the systemd units in system/: what each sandbox lets the service reach."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYSTEM = ROOT / "system"


def unit_settings(path):
    """{key: [values]} from a unit file, every section together; later lines append."""
    settings = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith(("#", ";", "[")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        settings.setdefault(key.strip(), []).append(value.strip())
    return settings


def units(pattern="*.service"):
    found = sorted(SYSTEM.glob(pattern))
    assert found, f"no {pattern} in {SYSTEM}"
    return found


class ProtectHomeTest(unittest.TestCase):
    def test_units_that_run_from_the_install_link_can_read_home(self):
        # install.sh links /opt/pikvm to the checkout, which is often under /home (/home/pi/...).
        # ProtectHome=yes empties /home inside the unit, so that link points at nothing there.
        for path in units():
            settings = unit_settings(path)
            runs_from_link = any("/opt/pikvm" in v for key in ("ExecStart", "ExecStartPre", "ExecStartPost",
                                                                "ExecStopPost", "WorkingDirectory")
                                 for v in settings.get(key, []))
            if not runs_from_link:
                continue
            with self.subTest(unit=path.name):
                for value in settings.get("ProtectHome", []):
                    self.assertIn(value, ("read-only", "no", "false"),
                                  f"{path.name} hides /home from a service that may run from a checkout there")


if __name__ == "__main__":
    unittest.main()
