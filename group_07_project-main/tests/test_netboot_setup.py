"""Run the real setup script with temporary paths and fake network commands."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from server_fixture import PROJECT


class NetbootSetupTest(unittest.TestCase):
    def test_usb_ncm_interface_uses_isolated_address_and_dhcp(self):
        self.values.update(IFACE="usb0", ADDR="192.168.68.1/24",
                           DHCP_RANGE="192.168.68.50,192.168.68.100",
                           NETBOOT_HTTP_HOST="192.168.68.1:8001")
        fake_ip = self.bin / "ip"
        fake_ip.write_text(fake_ip.read_text().replace("boot0", "usb0")
                           .replace("192.168.66.1", "192.168.68.1"))
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ip -4 addr add 192.168.68.1/24 dev usb0", self.commands())
        config = (self.root / "run/dnsmasq.conf").read_text()
        self.assertIn("interface=usb0\n", config)
        self.assertIn("dhcp-range=192.168.68.50,192.168.68.100,255.255.255.0,12h", config)
        self.assertIn("http://192.168.68.1:8001/boot/menu.ipxe", config)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="kvm-shell-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.tftp = self.root / "tftp"
        self.tftp.mkdir()
        for image in ("undionly.kpxe", "snponly.efi"):
            (self.tftp / image).write_text("test bootloader")
        self.config = self.root / "netboot.conf"
        self.log = self.root / "commands.log"
        self.values = {
            "ENABLE": "1", "IFACE": "boot0", "ADDR": "192.168.66.1/24",
            "NETMASK": "255.255.255.0", "DHCP_RANGE": "192.168.66.50,192.168.66.100",
            "NETBOOT_HTTP_HOST": "192.168.66.1:8000", "TFTP_ROOT": str(self.tftp),
        }
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}",
                    "NETBOOT_CONFIG_FILE": str(self.config), "NETBOOT_RUN_DIR": str(self.root / "run"),
                    "KVM_SHELL_LOG": str(self.log), "KVM_FAKE_DEFAULT_ROUTE": "0",
                    "KVM_FAKE_HAS_ADDR": "0", "KVM_FAKE_MISSING_LINK": "0",
                    "KVM_FAKE_ROUTE_FAILURE": "0",
                    "KVM_FAKE_DNSMASQ_FAILURE": "0",
                    "KVM_FAKE_LINK_SET_FAILURE": "0",
                    "KVM_HUB_NET_RUN_DIR": str(self.root / "hub-net")}
        self.fake("ip", '''
printf 'ip %s\\n' "$*" >> "$KVM_SHELL_LOG"
case "$*" in
  'link show dev boot0') [ "$KVM_FAKE_MISSING_LINK" = 0 ] ;;
  '-4 route show default dev boot0')
    if [ "$KVM_FAKE_ROUTE_FAILURE" = 1 ]; then exit 2; fi
    if [ "$KVM_FAKE_DEFAULT_ROUTE" = 1 ]; then echo 'default via 192.168.66.254 dev boot0'; fi ;;
  '-o -4 addr show dev boot0'|'-o -4 addr show dev boot0 scope global')
    if [ "$KVM_FAKE_HAS_ADDR" = 1 ]; then echo '2: boot0 inet 192.168.66.1/24 scope global boot0'; fi
    # A router lease as ip prints it, then a second address that ADDR=auto must not take.
    if [ -n "${KVM_FAKE_LAN_ADDR:-}" ]; then
      echo "2: boot0    inet $KVM_FAKE_LAN_ADDR brd 100.69.1.255 scope global dynamic noprefixroute boot0\\       valid_lft 85754sec preferred_lft 85754sec"
      echo '2: boot0    inet 10.9.9.9/24 scope global secondary boot0\\       valid_lft forever preferred_lft forever'
    fi ;;
  'link set dev boot0 up') [ "$KVM_FAKE_LINK_SET_FAILURE" = 0 ] ;;
  '-4 addr add 192.168.66.1/24 dev boot0') : ;;
  *) echo "Unexpected ip command: $*" >&2; exit 99 ;;
esac
''')
        self.fake("dnsmasq", '''
printf 'dnsmasq %s\\n' "$*" >> "$KVM_SHELL_LOG"
if [ "$1" = --test ] && [ "$KVM_FAKE_DNSMASQ_FAILURE" = 1 ]; then exit 42; fi
''')

    def fake(self, name, body):
        path = self.bin / name
        path.write_text("#!/usr/bin/env bash\nset -eu\n" + body)
        path.chmod(0o755)

    def run_setup(self, **updates):
        values = {**self.values, **updates}
        self.config.write_text("\n".join(f"{key}='{value}'" for key, value in values.items()) + "\n")
        return subprocess.run(["bash", str(PROJECT / "scripts/netboot_setup.sh")],
                              env=self.env, text=True, capture_output=True, timeout=10)

    def commands(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_disabled_service_does_not_touch_network(self):
        result = self.run_setup(ENABLE="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("disabled", result.stdout)
        self.assertEqual(self.commands(), [])
        self.assertFalse((self.root / "run").exists())

    def test_missing_config_fails_before_any_command(self):
        result = subprocess.run(["bash", str(PROJECT / "scripts/netboot_setup.sh")],
                                env=self.env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing", result.stderr)
        self.assertEqual(self.commands(), [])

    def test_default_route_interface_is_refused(self):
        self.env["KVM_FAKE_DEFAULT_ROUTE"] = "1"
        result = self.run_setup()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("default-route interface", result.stderr)
        self.assertFalse(any("link set" in command or "dnsmasq" in command for command in self.commands()))

    def test_missing_interface_is_refused(self):
        self.env["KVM_FAKE_MISSING_LINK"] = "1"
        result = self.run_setup()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not exist", result.stderr)
        self.assertEqual(self.commands(), ["ip link show dev boot0"])

    def test_route_query_failure_prevents_network_mutation(self):
        self.env["KVM_FAKE_ROUTE_FAILURE"] = "1"
        result = self.run_setup()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Failed to query default routes", result.stderr)
        self.assertFalse(any("link set" in command or "dnsmasq" in command for command in self.commands()))

    def test_interface_lost_between_validation_and_setup_starts_no_responder(self):
        # Validation is deliberately before the first network mutation. If the port disappears as
        # that mutation begins, the script must stop there: no address is added, no dnsmasq
        # configuration is published, and no broad DHCP/TFTP responder starts.
        self.env["KVM_FAKE_LINK_SET_FAILURE"] = "1"
        result = self.run_setup()
        self.assertNotEqual(result.returncode, 0)
        commands = self.commands()
        self.assertIn("ip link set dev boot0 up", commands)
        self.assertFalse(any("addr add" in command or "dnsmasq" in command for command in commands), commands)
        self.assertFalse((self.root / "run/dnsmasq.conf").exists())
        self.assertFalse((self.root / "run/http-host").exists())

    def test_invalid_configuration_is_rejected_before_network_mutation(self):
        for key, value in (("IFACE", "boot0;touch oops"), ("ADDR", "garbage"),
                           ("ADDR", "999.999.999.1/24"), ("ADDR", "192.168.66.0/24"),
                           ("ADDR", "192.168.66.1/31"),
                           ("NETMASK", "bad"), ("DHCP_RANGE", "bad"),
                           ("NETMASK", "255.255.0.0"),
                           ("DHCP_RANGE", "192.168.67.50,192.168.67.100"),
                           ("DHCP_RANGE", "192.168.66.100,192.168.66.50"),
                           ("DHCP_RANGE", "192.168.66.1,192.168.66.50"),
                           ("DHCP_RANGE", "192.168.66.0,192.168.66.50"),
                           ("NETBOOT_HTTP_HOST", "example.com:8000"),
                           ("NETBOOT_HTTP_HOST", "192.168.67.1:8000"),
                           ("NETBOOT_HTTP_HOST", "192.168.66.1:0"),
                           ("NETBOOT_HTTP_HOST", "192.168.66.1:65536"),
                           ("TFTP_ROOT", "relative/path"), ("TFTP_ROOT", "/tmp/../etc"),
                           ("TFTP_ROOT", "/tmp/tftp\nlog-queries")):
            with self.subTest(key=key, value=value):
                self.log.unlink(missing_ok=True)
                result = self.run_setup(**{key: value})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"Invalid {key}", result.stderr)
                self.assertFalse(any("link set" in command or "dnsmasq" in command for command in self.commands()))

    def test_generates_isolated_dhcp_and_bios_uefi_chainload_configuration(self):
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = (self.root / "run/dnsmasq.conf").read_text().splitlines()
        required = ["port=0", "interface=boot0", "bind-dynamic", "dhcp-authoritative",
                    "dhcp-range=192.168.66.50,192.168.66.100,255.255.255.0,12h",
                    "dhcp-option=option:router", "dhcp-option=option:dns-server",
                    "enable-tftp", f"tftp-root={self.tftp}", "dhcp-match=set:ipxe,175",
                    "dhcp-match=set:efi64,option:client-arch,7",
                    "dhcp-match=set:efi64,option:client-arch,9",
                    "dhcp-boot=tag:!ipxe,tag:efi64,snponly.efi",
                    "dhcp-boot=tag:!ipxe,tag:!efi64,undionly.kpxe",
                    "dhcp-boot=tag:ipxe,http://192.168.66.1:8000/boot/menu.ipxe"]
        for line in required:
            self.assertIn(line, lines)
        commands = self.commands()
        self.assertIn("ip -4 addr add 192.168.66.1/24 dev boot0", commands)
        self.assertEqual(commands[-2:], [f"dnsmasq --test --conf-file={self.root}/run/dnsmasq.conf",
                                         f"dnsmasq --no-daemon --conf-file={self.root}/run/dnsmasq.conf"])

    def test_reservations_become_dhcp_hosts(self):
        result = self.run_setup(NETBOOT_RESERVATIONS="52:54:00:AB:cd:01=192.168.66.20 52:54:00:ab:cd:02=192.168.66.60")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = (self.root / "run/dnsmasq.conf").read_text().splitlines()
        self.assertEqual([line for line in lines if line.startswith("dhcp-host=")],
                         ["dhcp-host=52:54:00:ab:cd:01,192.168.66.20", "dhcp-host=52:54:00:ab:cd:02,192.168.66.60"])
        self.run_setup()
        self.assertFalse(any(line.startswith("dhcp-host=")
                             for line in (self.root / "run/dnsmasq.conf").read_text().splitlines()))

    def test_invalid_reservations_are_rejected_before_network_mutation(self):
        for value in ("52:54:00:ab:cd=192.168.66.20", "52:54:00:ab:cd:01;x=192.168.66.20",
                      "52:54:00:ab:cd:01=192.168.67.20", "52:54:00:ab:cd:01=192.168.66.1",
                      "52:54:00:ab:cd:01=192.168.66.255", "52:54:00:ab:cd:01",
                      "52:54:00:ab:cd:01=192.168.66.20 52:54:00:ab:cd:01=192.168.66.21",
                      "52:54:00:ab:cd:01=192.168.66.20 52:54:00:ab:cd:02=192.168.66.20"):
            with self.subTest(value=value):
                self.log.unlink(missing_ok=True)
                result = self.run_setup(NETBOOT_RESERVATIONS=value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Invalid NETBOOT_RESERVATIONS", result.stderr)
                self.assertFalse(any("link set" in command or "dnsmasq" in command for command in self.commands()))

    def test_existing_address_is_not_added_twice(self):
        self.env["KVM_FAKE_HAS_ADDR"] = "1"
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any("addr add" in command for command in self.commands()))

    def test_dnsmasq_validation_failure_prevents_launch(self):
        self.env["KVM_FAKE_DNSMASQ_FAILURE"] = "1"
        result = self.run_setup()
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertFalse(any("--no-daemon" in command for command in self.commands()))
        self.assertFalse((self.root / "run/http-host").exists())

    def test_publishes_the_boot_listener_and_drops_a_stale_one(self):
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        published = self.root / "run/http-host"
        self.assertEqual(published.read_text(), "192.168.66.1:8000\n")
        # A run that stops early, or a disabled one, leaves no address for the listeners to use.
        for updates in ({"ADDR": "garbage"}, {"ENABLE": "0"}):
            with self.subTest(updates=updates):
                published.write_text("192.168.66.9:8000\n")
                self.run_setup(**updates)
                self.assertFalse(published.exists())

    def test_port_already_serving_hub_net_dhcp_is_refused(self):
        hub_net = self.root / "hub-net"
        hub_net.mkdir()
        (hub_net / "dnsmasq.conf").write_text("port=0\ninterface=boot0\nbind-interfaces\n")
        (hub_net / "pid").write_text(f"{os.getpid()}\n")  # a live process stands in for its dnsmasq
        result = self.run_setup()
        self.assertEqual(result.returncode, 1)
        self.assertIn("kvm-hub-net already serves BMC DHCP", result.stderr)
        self.assertFalse(any("link set" in command or "dnsmasq" in command for command in self.commands()))
        # A left-over config from a stopped kvm-hub-net, or one for another port, does not block netboot.
        for conf, pid in (("interface=boot0\n", "999999999\n"), ("interface=eth1\n", f"{os.getpid()}\n")):
            with self.subTest(conf=conf, pid=pid):
                (hub_net / "dnsmasq.conf").write_text(conf)
                (hub_net / "pid").write_text(pid)
                self.log.unlink(missing_ok=True)
                result = self.run_setup()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"dnsmasq --no-daemon --conf-file={self.root}/run/dnsmasq.conf", self.commands())

    PROXY = {"NETBOOT_MODE": "proxy", "NETBOOT_PROXY_MACS": "52:54:00:AB:cd:01 52:54:00:ab:cd:02",
             "DHCP_RANGE": "", "NETMASK": ""}

    def test_proxy_mode_answers_only_listed_macs_and_leaves_the_lan_alone(self):
        # The LAN port carries the default route and kvm-hub-net may serve DHCP on it: proxy mode
        # hands out no leases, so neither blocks it.
        self.env["KVM_FAKE_DEFAULT_ROUTE"] = "1"
        self.env["KVM_FAKE_HAS_ADDR"] = "1"
        hub_net = self.root / "hub-net"
        hub_net.mkdir()
        (hub_net / "dnsmasq.conf").write_text("interface=boot0\n")
        (hub_net / "pid").write_text(f"{os.getpid()}\n")
        result = self.run_setup(**self.PROXY)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = (self.root / "run/dnsmasq.conf").read_text().splitlines()
        for line in ("dhcp-range=192.168.66.0,proxy,255.255.255.0",
                     "dhcp-host=52:54:00:ab:cd:01,set:kvmtarget", "dhcp-host=52:54:00:ab:cd:02,set:kvmtarget",
                     "dhcp-ignore=tag:!kvmtarget",
                     'pxe-service=tag:!ipxe,x86PC,"KVM hub network boot",undionly.kpxe',
                     'pxe-service=tag:!ipxe,X86-64_EFI,"KVM hub network boot",snponly.efi',
                     'pxe-service=tag:!ipxe,BC_EFI,"KVM hub network boot",snponly.efi',
                     "dhcp-boot=tag:ipxe,http://192.168.66.1:8000/boot/menu.ipxe"):
            self.assertIn(line, lines)
        for line in lines:
            self.assertFalse(line.startswith(("dhcp-authoritative", "dhcp-option")), line)
            self.assertNotRegex(line, r"^dhcp-range=(?!.*,proxy,)")
        commands = self.commands()
        self.assertFalse(any("route" in c or "link set" in c or "addr add" in c for c in commands), commands)
        self.assertEqual(commands[-1], f"dnsmasq --no-daemon --conf-file={self.root}/run/dnsmasq.conf")

    def test_proxy_mode_needs_the_hubs_current_lan_address(self):
        result = self.run_setup(**self.PROXY)
        self.assertEqual(result.returncode, 1)
        self.assertIn("does not have the address 192.168.66.1/24", result.stderr)
        self.assertFalse(any("dnsmasq" in c or "addr add" in c for c in self.commands()))

    def test_proxy_mode_configuration_is_checked(self):
        self.env["KVM_FAKE_HAS_ADDR"] = "1"
        for updates, field in (({"NETBOOT_PROXY_MACS": ""}, "NETBOOT_PROXY_MACS"),
                               ({"NETBOOT_PROXY_MACS": "52:54:00:ab:cd"}, "NETBOOT_PROXY_MACS"),
                               ({"NETBOOT_PROXY_MACS": "52:54:00:ab:cd:01 52:54:00:AB:CD:01"}, "NETBOOT_PROXY_MACS"),
                               ({"NETBOOT_PROXY_MACS": "52:54:00:ab:cd:01;x"}, "NETBOOT_PROXY_MACS"),
                               ({"NETBOOT_RESERVATIONS": "52:54:00:ab:cd:01=192.168.66.20"}, "NETBOOT_RESERVATIONS"),
                               ({"NETBOOT_MODE": "bridge"}, "NETBOOT_MODE")):
            with self.subTest(updates=updates):
                self.log.unlink(missing_ok=True)
                result = self.run_setup(**{**self.PROXY, **updates})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"Invalid {field}", result.stderr)
                self.assertFalse(any("dnsmasq" in c for c in self.commands()))

    def test_proxy_auto_addr_takes_the_lan_lease(self):
        self.env["KVM_FAKE_DEFAULT_ROUTE"] = "1"
        self.env["KVM_FAKE_LAN_ADDR"] = "100.69.0.120/23"
        for http_host, published in (("auto", "100.69.0.120:8001"), ("auto:9000", "100.69.0.120:9000"),
                                     ("100.69.0.120:8002", "100.69.0.120:8002")):
            with self.subTest(http_host=http_host):
                self.log.unlink(missing_ok=True)
                result = self.run_setup(**self.PROXY, ADDR="auto", NETBOOT_HTTP_HOST=http_host)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("using 100.69.0.120/23 from boot0", result.stdout)
                lines = (self.root / "run/dnsmasq.conf").read_text().splitlines()
                self.assertIn("dhcp-range=100.69.0.0,proxy,255.255.254.0", lines)
                self.assertIn(f"dhcp-boot=tag:ipxe,http://{published}/boot/menu.ipxe", lines)
                self.assertEqual((self.root / "run/http-host").read_text(), published + "\n")
                commands = self.commands()
                self.assertIn("ip -o -4 addr show dev boot0 scope global", commands)
                self.assertFalse(any("link set" in c or "addr add" in c for c in commands), commands)

    def test_a_new_lease_moves_the_rescue_nfs_export(self):
        self.env["KVM_FAKE_DEFAULT_ROUTE"] = "1"
        self.env["KVM_FAKE_LAN_ADDR"] = "100.69.0.122/23"
        nfs_conf = self.root / "kvm-rescue.conf"
        self.env["NETBOOT_NFS_CONF"] = str(nfs_conf)
        self.fake("systemctl", 'printf \'systemctl %s\\n\' "$*" >> "$KVM_SHELL_LOG"\n')
        written = ("# Written by scripts/rescue_nfs_test.py for the T9 rescue test; undo removes it.\n"
                   "[nfsd]\nhost=100.69.0.120\nport=2049\nvers3=n\nvers4=y\nudp=n\ntcp=y\n")
        nfs_conf.write_text(written)
        result = self.run_setup(**self.PROXY, ADDR="auto", NETBOOT_HTTP_HOST="auto")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(nfs_conf.read_text(), written.replace("host=100.69.0.120", "host=100.69.0.122"))
        self.assertIn("systemctl --no-block try-restart nfs-server.service", self.commands())

        # Same address again: nothing to do.
        self.log.unlink()
        self.run_setup(**self.PROXY, ADDR="auto", NETBOOT_HTTP_HOST="auto")
        self.assertFalse(any(c.startswith("systemctl") for c in self.commands()))
        # A file the rescue test did not write, or a fixed ADDR, is left alone.
        nfs_conf.write_text("[nfsd]\nhost=100.69.0.120\n")
        self.run_setup(**self.PROXY, ADDR="auto", NETBOOT_HTTP_HOST="auto")
        self.assertEqual(nfs_conf.read_text(), "[nfsd]\nhost=100.69.0.120\n")

    def test_proxy_auto_http_host_uses_a_fixed_addr(self):
        self.env["KVM_FAKE_HAS_ADDR"] = "1"
        result = self.run_setup(**self.PROXY, NETBOOT_HTTP_HOST="auto")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("dhcp-boot=tag:ipxe,http://192.168.66.1:8001/boot/menu.ipxe",
                      (self.root / "run/dnsmasq.conf").read_text().splitlines())
        self.assertFalse(any("scope global" in c for c in self.commands()))

    def test_proxy_auto_addr_needs_an_address_on_the_port(self):
        result = self.run_setup(**self.PROXY, ADDR="auto", NETBOOT_HTTP_HOST="auto")
        self.assertEqual(result.returncode, 1)
        self.assertIn("boot0 has no IPv4 address", result.stderr)
        self.assertFalse(any("dnsmasq" in c for c in self.commands()))
        self.assertFalse((self.root / "run/http-host").exists())

    def test_auto_is_checked_and_needs_proxy_mode(self):
        self.env["KVM_FAKE_LAN_ADDR"] = "100.69.0.120/23"
        for updates, field in (({"ADDR": "auto"}, "ADDR"),
                               ({"NETBOOT_HTTP_HOST": "auto"}, "NETBOOT_HTTP_HOST"),
                               ({"NETBOOT_HTTP_HOST": "auto:8001"}, "NETBOOT_HTTP_HOST"),
                               ({**self.PROXY, "ADDR": "auto", "NETBOOT_HTTP_HOST": "auto:0"}, "NETBOOT_HTTP_HOST"),
                               ({**self.PROXY, "ADDR": "auto", "NETBOOT_HTTP_HOST": "auto:x"}, "NETBOOT_HTTP_HOST"),
                               ({**self.PROXY, "ADDR": "auto", "NETBOOT_HTTP_HOST": "autox"}, "NETBOOT_HTTP_HOST"),
                               ({**self.PROXY, "ADDR": "auto", "NETBOOT_HTTP_HOST": "100.69.0.121:8001"},
                                "NETBOOT_HTTP_HOST")):
            with self.subTest(updates=updates):
                self.log.unlink(missing_ok=True)
                result = self.run_setup(**updates)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"Invalid {field}", result.stderr)
                self.assertFalse(any("link set" in c or "addr add" in c or "dnsmasq" in c for c in self.commands()))


if __name__ == "__main__":
    unittest.main()
