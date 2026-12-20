#!/usr/bin/env python3
"""A stand-in for ipmitool that answers like a Supermicro X9 BMC (X9DRi-LN4+, firmware 3.48).

Usage: fake_ipmitool.py --state STATE.json [ipmitool options] COMMAND...
The state file holds power, fan mode and the call log, so tests can inspect it.
Like a real X9 it refuses RMCP+ cipher suites above 3.
"""

import json
import os
import sys
import time

import tempfile

def save_state_atomically(state_path, state):
    """Concurrent fake invocations share the state file; a truncated rewrite can tear it.
    Write a sibling and rename so readers only ever see complete JSON."""
    fd, temporary = tempfile.mkstemp(dir=os.path.dirname(state_path), prefix=".state-")
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(state, handle)
        os.replace(temporary, state_path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


MC_INFO = """Device ID                 : 32
Device Revision           : 1
Firmware Revision         : 3.48
IPMI Version              : 2.0
Manufacturer ID           : 10876
Manufacturer Name         : Supermicro
Product ID                : 1572 (0x0624)
Product Name              : Unknown (0x624)
Device Available          : yes
Provides Device SDRs      : no
Additional Device Support :
    Sensor Device
    SDR Repository Device
    SEL Device
    FRU Inventory Device
    IPMB Event Receiver
    IPMB Event Generator
    Chassis Device
Aux Firmware Rev Info     :
    0x00
    0x00
    0x00
    0x00
"""

MC_GUID = "System GUID  : 00000000-0000-0000-0000-0025904c1a2b\nTimestamp    : 01/01/1970 00:00:00\n"

LAN_ALERTS = """Alert Destination       : 0
Alert Acknowledge       : Unacknowledged
Destination Type        : PET Trap
Retry Interval          : 0
Number of Retries       : 0
Alert Gateway           : Default
Alert IP Address        : 0.0.0.0
Alert MAC Address       : 00:00:00:00:00:00

Alert Destination       : 1
Alert Acknowledge       : Unacknowledged
Destination Type        : PET Trap
Retry Interval          : 0
Number of Retries       : 3
Alert Gateway           : Default
Alert IP Address        : 192.0.2.20
Alert MAC Address       : 00:25:90:ff:ff:01
"""

PEF_INFO = " 0x51 | 4 | 4 | 00000000-0000-0000-0000-0025904c1a2b | Alert,Power-off,Reset,Power-cycle,Diagnostic-interrupt\n"
PEF_STATUS = " 01/01/1970 00:00:00 | 0x0005 | 0xffff | 0x0007 | PEF,PEF event messages | Alert,Power-off\n"
PEF_POLICY = " 1 | 1 | enabled | Match-always | 1 | 802.3 LAN | PET | public | 10 | 3 | 192.0.2.20 | 00:25:90:ff:ff:01\n"
PEF_FILTER_LIST = """ 1 | enabled, configurable | Temperature | 17 | Non-recoverable | Threshold | (0x01/0x0200),<UC | Alert | 1
 2 | disabled, configurable
"""

FRU = """FRU Device Description : Builtin FRU Device (ID 0)
 Chassis Type          : Other
 Chassis Part Number   : CSE-826BE16-R920LPB
 Chassis Serial        : C8260LF26AB0123
 Board Mfg Date        : Mon Jan  1 00:00:00 1996
 Board Mfg             : Supermicro
 Board Product         : X9DRi-LN4+/X9DR3-LN4+
 Board Serial          : VM13CS012345
 Board Part Number     : X9DRi-LN4+/X9DR3-LN4+
 Product Manufacturer  : Supermicro
 Product Name          :
 Product Part Number   : SYS-6027R-TRF
"""

SENSOR = """CPU1 Temp        | 38.000     | degrees C  | ok    | 0.000     | 0.000     | 0.000     | 83.000    | 88.000    | 88.000
CPU2 Temp        | 41.000     | degrees C  | ok    | 0.000     | 0.000     | 0.000     | 83.000    | 88.000    | 88.000
System Temp      | 30.000     | degrees C  | ok    | -9.000    | -7.000    | -5.000    | 80.000    | 85.000    | 90.000
Peripheral Temp  | 36.000     | degrees C  | ok    | -9.000    | -7.000    | -5.000    | 80.000    | 85.000    | 90.000
FAN1             | 3375.000   | RPM        | ok    | 300.000   | 450.000   | 600.000   | 18975.000 | 19050.000 | 19125.000
FAN2             | na         |            | na    | na        | na        | na        | na        | na        | na
FANA             | 375.000    | RPM        | cr    | 300.000   | 450.000   | 600.000   | 18975.000 | 19050.000 | 19125.000
12V              | 12.137     | Volts      | ok    | 10.144    | 10.272    | 10.784    | 12.960    | 13.280    | 13.408
PS1 Status       | 0x1        | discrete   | 0x0100| na        | na        | na        | na        | na        | na
Chassis Intru    | 0x0        | discrete   | 0x0000| na        | na        | na        | na        | na        | na
"""

SDR = """CPU1 Temp        | 01h | ok  |  3.1 | 38 degrees C
CPU2 Temp        | 02h | ok  |  3.2 | 41 degrees C
System Temp      | 11h | ok  |  7.1 | 30 degrees C
Peripheral Temp  | 12h | ok  |  7.2 | 36 degrees C
FAN1             | 41h | ok  | 29.1 | 3375 RPM
FAN2             | 42h | ns  | 29.2 | No Reading
FANA             | 45h | cr  | 29.5 | 375 RPM
12V              | 30h | ok  |  7.17 | 12.14 Volts
PS1 Status       | C8h | ok  | 10.1 | Presence detected
"""

SEL_INFO = """SEL Information
Version          : 1.5 (v1.5, v2 compliant)
Entries          : 2
Free Space       : 10208 bytes
Percent Used     : 0%
Last Add Time    : 11/18/2026 09:12:44
Last Del Time    : Not Available
Overflow         : false
Supported Cmds   : 'Reserve' 'Get Alloc Info'
"""

SEL = """   1 | 11/02/2026 | 14:05:31 | Power Supply #0xc8 | Failure detected | Asserted
   2 | 11/18/2026 | 09:12:44 | Fan #0x45 | Lower Critical going low  | Asserted
"""

LAN = """Set in Progress         : Set Complete
Auth Type Support       : NONE MD2 MD5 PASSWORD
Auth Type Enable        : Callback : MD2 MD5 PASSWORD
                        : User     : MD2 MD5 PASSWORD
                        : Operator : MD2 MD5 PASSWORD
                        : Admin    : MD2 MD5 PASSWORD
IP Address Source       : Static Address
IP Address              : 192.168.67.10
Subnet Mask             : 255.255.255.0
MAC Address             : 00:25:90:4c:1a:2b
SNMP Community String   : public
IP Header               : TTL=0x40 Flags=0x40 Precedence=0x00 TOS=0x10
BMC ARP Control         : ARP Responses Enabled, Gratuitous ARP Disabled
Gratituous ARP Intrvl   : 2.0 seconds
Default Gateway IP      : 192.168.67.1
Default Gateway MAC     : 00:00:00:00:00:00
Backup Gateway IP       : 0.0.0.0
Backup Gateway MAC      : 00:00:00:00:00:00
802.1q VLAN ID          : Disabled
802.1q VLAN Priority    : 0
RMCP+ Cipher Suites     : 1,2,3,6,7,8,11,12
Cipher Suite Priv Max   : aaaaXXaaaXXaaXX
                        :     X=Cipher Suite Unused
                        :     c=CALLBACK
                        :     u=USER
                        :     o=OPERATOR
                        :     a=ADMIN
                        :     O=OEM
Bad Password Threshold  : 3
Invalid password disable: yes
Attempt Count Reset Int.: 300
User Lockout Time       : 300
"""
LAN6 = """Getting parameter(s)...
IPv6/IPv4 Support:
    IPv6 only: no
    IPv4 and IPv6: yes
    IPv6 Destination Addresses for LAN alerting: no
IPv6/IPv4 Addressing Enables: both
IPv6 Status:
    Static address max:  4
    Dynamic address max: 8
    DHCPv6 support:      yes
    SLAAC support:       yes
IPv6 Static Address 0:
    Enabled:        yes
    Address:        2001:db8::10/64
    Status:         active
IPv6 Dynamic Address 0:
    Source/Type:    SLAAC
    Address:        fe80::5a20:ffff:feff:ffff/64
    Status:         active
IPv6 DHCPv6 DUID storage length: 4
IPv6 Static Router 0:
    Address:        fe80::1
    Prefix:         2001:db8::/64
IPv6 Dynamic Router 0:
    Address:        fe80::2
    MAC:            02:00:00:00:00:01
    Prefix:         2001:db8:1::/48
IPv6 Router Address Configuration Control:
    Enable static router address:  yes
    Enable dynamic router address: yes
"""

USERS = """ID  Name	     Callin  Link Auth	IPMI Msg   Channel Priv Limit
1                    true    false      false      Unknown (0x00)
2   ADMIN            false   false      true       ADMINISTRATOR
"""

BOOT_LABELS = {
    "none": "No override",
    "pxe": "Force PXE",
    "disk": "Force Boot from default Hard-Drive",
    "safe": "Force Boot from default Hard-Drive, request Safe Mode",
    "diag": "Force Boot from Diagnostic Partition",
    "cdrom": "Force Boot from CD/DVD",
    "bios": "Force Boot into BIOS Setup",
    "floppy": "Force Boot from Floppy/primary removable media",
}


def boot_flags(state):
    """The X9's bootparam 5 report for the stateful fake.

    `chassis bootdev DEVICE options=...` updates the report. The driver's raw clear marks
    `flags-invalidated`, which is what a BMC reports after boot flag valid bit is off."""
    bootdev = state.get("bootdev") or ["pxe"]
    device = bootdev[0]
    options = ",".join(str(item) for item in bootdev[1:])
    persistent = "persistent" in options
    efi = "efiboot" in options
    invalidated = "flags-invalidated" in bootdev[1:]
    return "\n".join((
        "Boot parameter version: 1",
        "Boot parameter 5 is valid/unlocked",
        "Boot parameter data: 8004000000",
        " Boot Flags :",
        "   - Boot Flag Invalid" if invalidated else "   - Boot Flag Valid",
        "   - Options apply to all future boots" if persistent else "   - Options apply to only next boot",
        "   - BIOS EFI boot" if efi else "   - BIOS PC Compatible (legacy) boot",
        f"   - Boot Device Selector : {BOOT_LABELS.get(device, BOOT_LABELS['none'])}",
        "   - Console Redirection control : System Default",
        "   - BIOS verbosity : Console redirection occurs per BIOS configuration setting (default)",
        "   - BIOS Mux Control Override : BIOS uses recommended setting of the mux at the end of POST",
        "",
    ))


def fail(message, code=1):
    sys.stderr.write(message + "\n")
    sys.exit(code)


def main():
    args = sys.argv[1:]
    assert args[0] == "--state"
    state_path = args[1]
    args = args[2:]
    with open(state_path) as handle:
        state = json.load(handle)
    options, command = {}, []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg in ("-I", "-H", "-p", "-U", "-N", "-R", "-C", "-L"):
            options[arg] = args[index + 1]
            index += 2
        elif arg == "-E":
            options[arg] = True
            index += 1
        else:
            command = args[index:]
            break
    state.setdefault("calls", []).append({"argv": sys.argv[3:], "password_env": os.environ.get("IPMI_PASSWORD")})

    def save():
        save_state_atomically(state_path, state)

    save()
    if os.environ.get("IPMI_PASSWORD") != state.get("password", "ADMIN"):
        fail("Error: Unable to establish IPMI v2 / RMCP+ session\nRAKP 2 message indicates an error : unauthorized name")
    if options.get("-I") == "lanplus" and int(options.get("-C", "17")) > 3:
        fail("Error in open session response message : no matching cipher suite\n"
             "Error: Unable to establish IPMI v2 / RMCP+ session")
    words = " ".join(command)
    out = None
    if words == "mc info":
        out = MC_INFO
    elif words == "mc guid":
        out = MC_GUID
    elif words == "fru print 0":
        out = FRU
    elif words == "sensor":
        out = SENSOR
    elif words == "sdr elist full":
        out = SDR
    elif words == "sdr type Power Supply":
        # Sensor type 0x08 only, compact records included. state["psu_sdr"] replaces the X9's one supply.
        out = state.get("psu_sdr", "PS1 Status       | C8h | ok  | 10.1 | Presence detected\n")
    elif words == "sel info" and "sel" in state:
        # A log the test fills: state["sel"] holds [date, time, sensor, event, direction] rows, and
        # sel_capacity (default 512) how many fit, as on an X9.
        capacity = state.get("sel_capacity", 512)
        count = len(state["sel"])
        out = SEL_INFO.replace("Entries          : 2", f"Entries          : {count}").replace(
            "Percent Used     : 0%", f"Percent Used     : {min(100, count * 100 // capacity)}%").replace(
            "Overflow         : false", f"Overflow         : {'true' if count >= capacity else 'false'}")
    elif words.startswith("sel elist") and "sel" in state:
        rows = [f"{index + 1:4x} | " + " | ".join(row) for index, row in enumerate(state["sel"])]
        if command[2:3] == ["last"]:
            rows = rows[-int(command[3]):]
        out = "".join(row + "\n" for row in rows)
    elif words == "sel clear" and "sel" in state:
        state["sel"] = [[time.strftime("%m/%d/%Y"), time.strftime("%H:%M:%S"), "Event Logging Disabled #0x07",
                         "Log area reset/cleared", "Asserted"]]
        state["sel_clears"] = state.get("sel_clears", 0) + 1
        out = "Clearing SEL.  Please allow a few seconds to erase.\n"
    elif words == "sel info":
        out = SEL_INFO
    elif words.startswith("sel elist"):
        out = SEL
    elif words == "sel clear":
        out = "Clearing SEL.  Please allow a few seconds to erase.\n"
    elif words == "lan print 1":
        out = LAN
    elif words == "lan6 print 1":
        out = LAN6
    elif words == "user list 1":
        out = USERS
    elif words == "lan alert print 1":
        out = LAN_ALERTS
    elif words == "pef info":
        out = PEF_INFO
    elif words == "pef status":
        out = PEF_STATUS
    elif words == "pef policy list":
        if state.get("fail_pef_policy_list"):
            fail("Invalid command: pef policy list")
        out = PEF_POLICY
    elif words == "pef filter list":
        out = PEF_FILTER_LIST
    elif words == "chassis power status":
        out = f"Chassis Power is {state['power']}\n"
    elif words == "chassis status":
        out = (f"System Power         : {state['power']}\nPower Overload       : false\nPower Interlock      : inactive\n"
               "Main Power Fault     : false\nPower Control Fault  : false\nPower Restore Policy : always-off\n"
               "Last Power Event     : \nChassis Intrusion    : inactive\nFront-Panel Lockout  : inactive\n"
               "Drive Fault          : false\nCooling/Fan Fault    : false\n")
    elif command[:2] == ["chassis", "power"]:
        action = command[2]
        state["power"] = {"on": "on", "off": "off", "soft": "off", "cycle": "on", "reset": "on"}.get(action, state["power"])
        out = {"on": "Chassis Power Control: Up/On", "off": "Chassis Power Control: Down/Off",
               "soft": "Chassis Power Control: Soft", "cycle": "Chassis Power Control: Cycle",
               "reset": "Chassis Power Control: Reset", "diag": "Chassis Power Control: Diag"}[action] + "\n"
    elif command[:2] == ["chassis", "bootdev"]:
        state["bootdev"] = command[2:]
        out = f"Set Boot Device to {command[2]}\n"
    elif words == "chassis bootparam get 5":
        out = boot_flags(state)
    elif command[:2] == ["chassis", "identify"]:
        out = "Chassis identify interval: %s\n" % command[2]
    elif command[:2] == ["mc", "reset"]:
        out = f"Sent {command[2]} reset command to MC\n"
    elif command[:2] == ["sol", "deactivate"]:
        state["sol_deactivations"] = state.get("sol_deactivations", 0) + 1
        out = ""
    elif command[:2] == ["sol", "activate"]:
        save()
        import tty
        tty.setraw(sys.stdin.fileno())  # real ipmitool puts the terminal in raw mode too
        # A BIOS-like screen drawn with cursor moves, then echo what arrives on stdin.
        sys.stdout.write("[SOL Session operational.  Use ~? for help]\r\n")
        sys.stdout.write("\x1b[2J\x1b[1;1H\x1b[0;37;44mAptio Setup Utility\x1b[0m\x1b[3;3HMain  Advanced  Boot"
                         "\x1b[5;3HBIOS Version   3.2\x1b[25;1HF10: Save & Exit")
        sys.stdout.flush()
        end = time.time() + 30
        import select
        while time.time() < end:
            ready, _, _ = select.select([sys.stdin], [], [], 0.2)
            if ready:
                data = os.read(sys.stdin.fileno(), 64)
                if not data:
                    break
                state = json.load(open(state_path))
                state.setdefault("sol_input", []).append(data.decode("latin-1"))
                save_state_atomically(state_path, state)
                if data == b"\x1b[B":
                    sys.stdout.write("\x1b[7;3H> Advanced selected")
                    sys.stdout.flush()
        return
    elif command[:1] == ["raw"]:
        request = [int(value, 16) for value in command[1:]]
        if request == [0x00, 0x08, 0x05, 0x00, 0x00, 0x00, 0x00, 0x00]:
            state["bootdev"] = ["none", "flags-invalidated"]
            out = "\n"
        elif request[:3] == [0x30, 0x45, 0x00]:
            out = " %02x\n" % state.get("fan_mode", 0)
        elif request[:3] == [0x30, 0x45, 0x01]:
            state["fan_mode"] = request[3]
            out = "\n"
        elif request[:4] == [0x30, 0x91, 0x5A, 0x03]:
            if state.get("no_manual_duty"):
                # Like the X9 (firmware 3.19) on the hub test bench.
                fail("Unable to send RAW command (channel=0x0 netfn=0x30 lun=0x0 cmd=0x91 rsp=0x82): Unknown (0x82)")
            state.setdefault("duty", {})[str(request[4])] = request[5]
            out = "\n"
        elif request[:4] == [0x30, 0x70, 0x0C, 0x00]:
            out = " 01\n"
        elif request[:2] == [0x06, 0x01]:
            out = " 20 01 03 48 02 9f 7c 2a 00 24 06 00 00 00 00\n"
        else:
            fail("Unable to send RAW command (channel=0x0 netfn=0x%x lun=0x0 cmd=0x%x rsp=0xc1): Invalid command"
                 % (request[0], request[1]))
    if out is None:
        fail(f"Invalid command: {words}")
    save()
    sys.stdout.write(out)


if __name__ == "__main__":
    main()
