"""Service toggle tests, plus an offline two-lease boot-address refresh model."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from server_fixture import ServerFixture


PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / "scripts/netboot_control.py"
BOOT_ASSETS_SPEC = importlib.util.spec_from_file_location("boot_asset_server", PROJECT / "scripts/boot_asset_server.py")
boot_assets = importlib.util.module_from_spec(BOOT_ASSETS_SPEC)
BOOT_ASSETS_SPEC.loader.exec_module(boot_assets)


class NetbootControlTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="netboot-control-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "netboot.conf"
        self.config.write_text("# isolated boot network\nENABLE=0\nIFACE=boot0\n")
        self.config.chmod(0o600)
        self.log = self.root / "systemctl.log"
        self.fake = self.root / "systemctl"
        self.fake.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$NETBOOT_CONTROL_TEST_LOG\"\n"
                             "case \"$*\" in *\"$NETBOOT_CONTROL_TEST_FAIL\"*) "
                             "[ -z \"$NETBOOT_CONTROL_TEST_FAIL\" ] || exit 1 ;; esac\n")
        self.fake.chmod(0o755)

    def run_control(self, state, fail=""):
        env = os.environ.copy()
        env.update({"NETBOOT_CONTROL_TEST_MODE": "1",
                    "NETBOOT_CONTROL_TEST_CONFIG": str(self.config),
                    "NETBOOT_CONTROL_TEST_SYSTEMCTL": str(self.fake),
                    "NETBOOT_CONTROL_TEST_LOG": str(self.log),
                    "NETBOOT_CONTROL_TEST_FAIL": fail})
        return subprocess.run([sys.executable, str(SCRIPT), state], env=env,
                              text=True, capture_output=True, timeout=5)

    def test_enable_disable_and_idempotence(self):
        self.assertEqual(self.run_control("enable").returncode, 0)
        self.assertIn("ENABLE=1\n", self.config.read_text())
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.run_control("enable").returncode, 0)
        self.assertEqual(len(self.log.read_text().splitlines()), 2)
        self.assertEqual(self.run_control("disable").returncode, 0)
        self.assertIn("ENABLE=0\n", self.config.read_text())
        self.assertEqual(len(self.log.read_text().splitlines()), 4)

    def test_failed_start_rolls_back_config_and_services(self):
        result = self.run_control("enable", "enable --now kvm-boot-http.service")
        self.assertEqual(result.returncode, 1)
        self.assertIn("service action failed", result.stderr)
        self.assertIn("ENABLE=0\n", self.config.read_text())
        self.assertIn("disable --now kvm-netboot.service", self.log.read_text())

    def test_rejects_symlink_and_ambiguous_flag(self):
        original = self.root / "original.conf"
        self.config.rename(original)
        self.config.symlink_to(original)
        self.assertEqual(self.run_control("enable").returncode, 1)
        self.config.unlink()
        original.rename(self.config)
        self.config.write_text("ENABLE=0\nENABLE=1\n")
        self.config.chmod(0o600)
        self.assertEqual(self.run_control("enable").returncode, 1)
        self.assertFalse(self.log.exists())


class NetbootLeaseRefreshTest(unittest.TestCase):
    """Model lease A, its loss and lease B with the real shell/Python helpers and fake commands.

    No network namespace or live service is touched: the fake `ip` command reads the lease from a
    file, fake dnsmasq only validates and exits, and fake tgtadm keeps its state in JSON. Loopback
    addresses are used only as text except that boot_asset_server's parser validates them.
    """

    # Port 80 also checks the spelling operators copy from rescue_nfs_test: its URL omits the
    # default port even though the publication file is always host:port.
    PORT = 80
    A = "127.0.0.1"
    B = "127.0.0.2"
    A_CIDR = A + "/8"
    B_CIDR = B + "/8"
    HOST_A = f"{A}:{PORT}"
    HOST_B = f"{B}:{PORT}"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="netboot-lease-refresh-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.tftp = self.root / "tftp"
        self.tftp.mkdir()
        for image in ("undionly.kpxe", "snponly.efi"):
            (self.tftp / image).write_text("test bootloader")
        self.images = self.root / "images"
        self.images.mkdir()
        self.menu = self.root / "http" / "boot" / "menu.ipxe"
        self.rescue = self.root / "rescue"
        self.rescue.mkdir()
        self.run_dir = self.root / "run"
        self.lease = self.root / "lease"
        self.write_lease("")
        self.command_log = self.root / "commands.log"
        self.nfs_export = self.root / "nfs-export"
        self.nfs_conf = self.root / "kvm-rescue.conf"
        self.nfs_conf.write_text("# Written by scripts/rescue_nfs_test.py for the T9 rescue test; undo removes it.\n"
                                 "[nfsd]\nhost=192.0.2.1\nport=2049\nvers3=n\nvers4=y\nudp=n\ntcp=y\n")
        self.config = self.root / "netboot.conf"
        self.luns = self.root / "iscsi"
        self.tgt_state = self.root / "tgt.json"
        self.tgt_log = self.root / "tgtadm.log"
        self.tgtadm = self.bin / "tgtadm"
        fake_tgtadm = PROJECT / "tests" / "fake_tgtadm.py"
        self.tgtadm.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{fake_tgtadm}' \"$@\"\n")
        self.tgtadm.chmod(0o755)
        self.write_config()
        self.write_fake_commands()

    def write_config(self):
        values = {
            "ENABLE": "1",
            "NETBOOT_MODE": "proxy",
            "NETBOOT_PROXY_MACS": "52:54:00:ab:cd:01",
            "NETBOOT_RESERVATIONS": "",
            "IFACE": "boot0",
            "ADDR": "auto",
            "NETMASK": "",
            "DHCP_RANGE": "",
            "NETBOOT_HTTP_HOST": f"auto:{self.PORT}",
            "TFTP_ROOT": str(self.tftp),
            "NETBOOT_IMAGE_ROOT": str(self.images),
            "NETBOOT_MENU_PATH": str(self.menu),
            "NETBOOT_RESCUE_ROOT": str(self.rescue),
            "ISCSI_ENABLE": "1",
            "ISCSI_ROOT": str(self.luns),
            "ISCSI_IQN_BASE": "iqn.2026-12.lan.kvm-test",
            "ISCSI_MAX_LUN_BYTES": str(1024 * 1024 * 1024),
            "ISCSI_ALLOWED_INITIATORS": "127.0.0.20",
            "ISCSI_EXPECTED_MOUNT": "",
        }
        self.config.write_text("".join(f"{key}='{value}'\n" for key, value in values.items()))
        self.config.chmod(0o600)

    def fake_command(self, name, body):
        path = self.bin / name
        path.write_text("#!/usr/bin/env bash\nset -eu\n" + body)
        path.chmod(0o755)

    def write_fake_commands(self):
        self.fake_command("ip", """
printf 'ip %s\\n' "$*" >> "$KVM_SHELL_LOG"
case "$*" in
  'link show dev boot0') : ;;
  '-o -4 addr show dev boot0 scope global'|'-o -4 addr show dev boot0')
    if [ -s "$KVM_FAKE_LEASE_FILE" ]; then
      lease=$(cat "$KVM_FAKE_LEASE_FILE")
      printf '2: boot0    inet %s brd 127.255.255.255 scope global dynamic noprefixroute boot0\\n' "$lease"
    fi ;;
  *) echo "Unexpected ip command: $*" >&2; exit 99 ;;
esac
""")
        self.fake_command("dnsmasq", """
printf 'dnsmasq %s\\n' "$*" >> "$KVM_SHELL_LOG"
""")
        self.fake_command("systemctl", """
printf 'systemctl %s\\n' "$*" >> "$KVM_SHELL_LOG"
# The fixture's nfs-server is this restart hook: it represents the export host nfsd would use
# after systemd re-reads the managed config. Keeping it separate from the config lets the test
# distinguish a rewritten file from a restart that never happened.
if [ "$*" = '--no-block try-restart nfs-server.service' ]; then
  sed -n 's/^host=//p' "$NETBOOT_NFS_CONF" > "$KVM_FAKE_NFS_EXPORT"
fi
""")

    def write_lease(self, cidr):
        self.lease.write_text(cidr + "\n" if cidr else "")

    def setup_env(self):
        env = os.environ.copy()
        env.update({"PATH": f"{self.bin}:{os.environ['PATH']}",
                    "NETBOOT_CONFIG_FILE": str(self.config),
                    "NETBOOT_RUN_DIR": str(self.run_dir),
                    "NETBOOT_NFS_CONF": str(self.nfs_conf),
                    "KVM_FAKE_NFS_EXPORT": str(self.nfs_export),
                    "KVM_FAKE_LEASE_FILE": str(self.lease),
                    "KVM_SHELL_LOG": str(self.command_log)})
        return env

    def run_setup(self):
        return subprocess.run(["bash", str(PROJECT / "scripts/netboot_setup.sh")],
                              env=self.setup_env(), text=True, capture_output=True, timeout=10)

    def iscsi_env(self):
        env = os.environ.copy()
        env.update({"ISCSI_LUNS_TEST_MODE": "1",
                    "ISCSI_LUNS_TEST_CONFIG": str(self.config),
                    "ISCSI_LUNS_TEST_TGTADM": str(self.tgtadm),
                    "ISCSI_LUNS_TEST_RUN_DIR": str(self.run_dir),
                    "ISCSI_LUNS_TEST_MOUNTS": str(self.root / "mounts"),
                    "ISCSI_LUNS_TEST_UUID_DIR": str(self.root),
                    "ISCSI_LUNS_ADDRESS_WAIT": "3",
                    "FAKE_TGTADM_STATE": str(self.tgt_state),
                    "FAKE_TGTADM_LOG": str(self.tgt_log)})
        return env

    def run_iscsi(self, *args):
        result = subprocess.run([sys.executable, str(PROJECT / "scripts/iscsi_luns.py"), *args],
                                env=self.iscsi_env(), text=True, capture_output=True, timeout=10)
        try:
            return result.returncode, json.loads(result.stdout)
        except json.JSONDecodeError:
            self.fail(f"iscsi_luns did not print JSON: {result.stdout!r} stderr {result.stderr!r}")

    def start_iscsi(self, *args):
        return subprocess.Popen([sys.executable, str(PROJECT / "scripts/iscsi_luns.py"), *args],
                                env=self.iscsi_env(), text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def tgt_portals(self):
        return json.loads(self.tgt_state.read_text())["portals"] if self.tgt_state.exists() else []

    @staticmethod
    def netboot_state(server):
        status, _, body = server.request("/api/netboot")
        if status != 200:
            raise AssertionError(f"GET /api/netboot returned {status}: {body!r}")
        return json.loads(body)

    def wait_for_menu(self, server, host):
        expected = f"set boot-server {host}"
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = self.netboot_state(server)  # the route itself refreshes the menu host
            if self.menu.exists():
                text = self.menu.read_text()
                if expected in text.splitlines():
                    return text, state
            time.sleep(0.05)
        self.fail(f"the menu never gained {expected!r}")

    def test_lease_loss_and_renewal_move_menu_http_portal_and_rescue_nfs_together(self):
        # The fixture starts the consumers in the same order these unit edges produce when
        # kvm-netboot is restarted for a lease change. The restart itself is not faked here;
        # the consumer behavior after that cascade is what the fixture exercises below.
        self.assertIn("PartOf=kvm-netboot.service",
                      (PROJECT / "system/kvm-boot-http.service").read_text().splitlines())
        iscsi_unit = (PROJECT / "system/kvm-iscsi.service").read_text().splitlines()
        self.assertIn("PartOf=tgt.service kvm-netboot.service", iscsi_unit)
        self.assertIn("WantedBy=multi-user.target tgt.service kvm-netboot.service", iscsi_unit)
        binary = Path(os.environ.get("KVM_TEST_BINARY", PROJECT / "build" / "kvm-web-test"))
        if not binary.exists():
            self.skipTest("build/kvm-web-test is needed for the kvm-web menu consumer")
        server = ServerFixture(extra_env={"NETBOOT_HTTP_HOST": f"auto:{self.PORT}",
                                          "NETBOOT_RUN_DIR": str(self.run_dir),
                                          "NETBOOT_MENU_PATH": str(self.menu)})
        with server:
            # Empty lease: netboot stops before dnsmasq, both consumers wait only for a bounded
            # time, and the API does not present the previous generation as current.
            state = self.netboot_state(server)
            self.assertEqual(state["hostStatus"], "unresolved")
            self.assertNotIn("host", state)
            status, _, body = server.request("/api/boot-images/import", "POST", {
                "source": "iscsi", "name": "Lease LUN",
                "target": "iscsi:hub:::1:iqn.2026-12.lan.kvm-test:lease-disk"})
            self.assertEqual(status, 201, body)
            result = self.run_setup()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("no IPv4 address", result.stderr)
            self.assertFalse((self.run_dir / "http-host").exists())
            started = time.monotonic()
            with self.assertRaises(ValueError):
                boot_assets.load_config(self.config, self.run_dir, wait_seconds=0.2)
            self.assertLess(time.monotonic() - started, 1.5)
            self.assertEqual(self.netboot_state(server)["hostStatus"], "unresolved")
            self.assertFalse(self.menu.exists())

            # Lease A arrives while kvm-boot-http is in its startup wait. netboot publishes it only
            # after the generated dnsmasq configuration validates.
            errors = []

            def publish_a():
                try:
                    time.sleep(0.2)
                    self.write_lease(self.A_CIDR)
                    result = self.run_setup()
                    if result.returncode != 0:
                        errors.append(f"netboot_setup A: {result.stderr}")
                except BaseException as error:
                    errors.append(repr(error))

            publisher = threading.Thread(target=publish_a)
            publisher.start()
            try:
                asset_config = boot_assets.load_config(self.config, self.run_dir, wait_seconds=3)
            finally:
                publisher.join(timeout=5)
            self.assertEqual(errors, [])
            self.assertEqual((asset_config[0], asset_config[1]), (self.A, self.PORT))
            self.assertEqual((self.run_dir / "http-host").read_text(), self.HOST_A + "\n")
            self.assertIn(f"host={self.A}\n", self.nfs_conf.read_text())
            self.assertEqual(self.nfs_export.read_text(), self.A + "\n")
            self.assertIn("systemctl --no-block try-restart nfs-server.service",
                          self.command_log.read_text().splitlines())

            code, lun = self.run_iscsi("create", "lease-disk", "16")
            self.assertEqual(code, 0, lun)
            self.assertTrue(lun["target"].startswith("iscsi:hub:::1:"), lun["target"])
            self.assertEqual(self.tgt_portals(), [f"{self.A}:3260"])
            # The rescue's registration is copied as the current literal boot URL. kvm-web keeps
            # the hub alias for it, just as it does for iscsi:hub, so the next menu generation
            # does not copy lease A into the chain line.
            status, _, body = server.request("/api/boot-images/import", "POST", {
                "source": "ipxe", "name": "Alpine rescue",
                "url": f"http://{self.A}/rescue/alpine/boot.ipxe"})
            self.assertEqual(status, 201, body)
            rescue_image = json.loads(body)["image"]
            self.assertEqual(rescue_image["url"], "http://hub/rescue/alpine/boot.ipxe")
            status, _, body = server.request("/api/boot-images/import", "POST", {
                "source": "ipxe", "name": "Other script", "url": "http://192.0.2.10/other.ipxe"})
            self.assertEqual(status, 201, body)
            self.assertEqual(json.loads(body)["image"]["url"], "http://192.0.2.10/other.ipxe")
            menu_text, state = self.wait_for_menu(server, self.HOST_A)
            self.assertEqual((state["hostStatus"], state["host"]), ("ok", self.HOST_A))
            self.assertIn(f"set boot-host {self.A}", menu_text.splitlines())
            self.assertIn("sanboot iscsi:${boot-host}:::1:iqn.2026-12.lan.kvm-test:lease-disk || goto failed",
                          menu_text.splitlines())
            self.assertIn("chain http://${boot-server}/rescue/alpine/boot.ipxe || goto failed",
                          menu_text.splitlines())
            self.assertNotIn(self.HOST_B, menu_text)

            # A pre-alias catalog entry can be migrated only while its literal authority still is
            # the current listener. Restarting kvm-web here models that upgrade window: the file is
            # rewritten once, before the lease can move away from under it.
            catalog_path = server.images / ".boot-catalog.json"
            catalog = json.loads(catalog_path.read_text())
            legacy = next(image for image in catalog["images"] if image["name"] == "Alpine rescue")
            legacy["sourceUrl"] = f"http://{self.HOST_A}/rescue/alpine/boot.ipxe"
            catalog_path.write_text(json.dumps(catalog) + "\n")
            server.restart()
            menu_text, state = self.wait_for_menu(server, self.HOST_A)
            self.assertIn("chain http://${boot-server}/rescue/alpine/boot.ipxe || goto failed",
                          menu_text.splitlines())
            migrated = json.loads(catalog_path.read_text())
            migrated_rescue = next(image for image in migrated["images"] if image["name"] == "Alpine rescue")
            self.assertEqual(migrated_rescue["sourceUrl"], "http://hub/rescue/alpine/boot.ipxe")

            # Lease A is withdrawn. The next netboot start removes the publication before failing,
            # so every consumer has an explicit unavailable state rather than a healthy old lease.
            self.write_lease("")
            result = self.run_setup()
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((self.run_dir / "http-host").exists())
            state = self.netboot_state(server)
            self.assertEqual(state["hostStatus"], "unresolved")
            self.assertNotIn("host", state)
            with self.assertRaises(ValueError):
                boot_assets.load_config(self.config, self.run_dir, wait_seconds=0.1)
            code, listing = self.run_iscsi("list")
            self.assertEqual(code, 0)
            self.assertIn("has not published", listing["problem"])
            self.assertEqual(listing["portal"], "")
            self.assertEqual(listing["actualPortals"], [f"{self.A}:3260"])
            # The managed NFS file and the already-started nfsd have no withdrawal path: they still
            # describe the lost lease until a new one is published. That absence is explicit in the
            # handoff rather than hidden behind a health claim.
            self.assertIn(f"host={self.A}\n", self.nfs_conf.read_text())
            self.assertEqual(self.nfs_export.read_text(), self.A + "\n")
            self.assertEqual(
                self.command_log.read_text().count("systemctl --no-block try-restart nfs-server.service"), 1)

            # Lease B is already on the interface when the services start. kvm-iscsi begins first
            # and waits; netboot publishes B after dnsmasq validation, then restore moves the portal.
            self.write_lease(self.B_CIDR)
            restore = self.start_iscsi("restore")
            time.sleep(0.2)
            result = self.run_setup()
            self.assertEqual(result.returncode, 0, result.stderr)
            out, err = restore.communicate(timeout=8)
            self.assertEqual(restore.returncode, 0, err)
            restored = json.loads(out)
            self.assertEqual(restored["portal"], f"{self.B}:3260")
            self.assertEqual((self.run_dir / "http-host").read_text(), self.HOST_B + "\n")
            self.assertEqual(self.tgt_portals(), [f"{self.B}:3260"])
            self.assertIn(f"host={self.B}\n", self.nfs_conf.read_text())
            self.assertEqual(self.nfs_export.read_text(), self.B + "\n")
            self.assertEqual(
                self.command_log.read_text().count("systemctl --no-block try-restart nfs-server.service"), 2)

            # Every endpoint generated after that refresh belongs to generation B. iSCSI LUN URIs
            # name the generation-independent hub alias; the menu expands it through boot-host B.
            asset_config = boot_assets.load_config(self.config, self.run_dir, wait_seconds=0)
            self.assertEqual((asset_config[0], asset_config[1]), (self.B, self.PORT))
            menu_text, state = self.wait_for_menu(server, self.HOST_B)
            self.assertEqual((state["hostStatus"], state["host"]), ("ok", self.HOST_B))
            self.assertIn(f"set boot-host {self.B}", menu_text.splitlines())
            self.assertIn("chain http://${boot-server}/rescue/alpine/boot.ipxe || goto failed",
                          menu_text.splitlines())
            self.assertNotIn(self.HOST_A, menu_text)
            self.assertNotIn(f"set boot-host {self.A}", menu_text)

            # The aliased URL is persistent catalog state too: a kvm-web restart during or after
            # the lease change reloads it and still emits the current boot server.
            server.restart()
            menu_text, state = self.wait_for_menu(server, self.HOST_B)
            self.assertEqual((state["hostStatus"], state["host"]), ("ok", self.HOST_B))
            self.assertIn("chain http://${boot-server}/rescue/alpine/boot.ipxe || goto failed",
                          menu_text.splitlines())
            self.assertNotIn(self.HOST_A, menu_text)

            code, listing = self.run_iscsi("list")
            self.assertEqual((code, listing["problem"], listing["actualPortals"]),
                             (0, "", [f"{self.B}:3260"]))
            code, second = self.run_iscsi("create", "lease-b-disk", "16")
            self.assertEqual(code, 0, second)
            self.assertTrue(second["target"].startswith("iscsi:hub:::1:"), second["target"])
            self.assertEqual(self.tgt_portals(), [f"{self.B}:3260"])


if __name__ == "__main__":
    unittest.main()
