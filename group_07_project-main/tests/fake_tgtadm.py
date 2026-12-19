"""A stand-in for tgtadm that keeps tgtd's targets and portals in a JSON file.

FAKE_TGTADM_STATE names the file: {"down": bool, "fail": "text", "portals": [...],
"targets": {"<tid>": {"iqn", "luns": {"<lun>": path}, "acl": [...], "sessions": n}}}.
Each call is appended to FAKE_TGTADM_LOG. A call whose arguments contain "fail" exits 22.
"""

import json
import os
import sys


def main(argv):
    state_path = os.environ["FAKE_TGTADM_STATE"]
    try:
        with open(state_path) as stream:
            state = json.load(stream)
    except FileNotFoundError:
        state = {}
    state.setdefault("portals", ["0.0.0.0:3260", "[::]:3260"])
    state.setdefault("targets", {})
    with open(os.environ["FAKE_TGTADM_LOG"], "a") as log:
        log.write(" ".join(argv) + "\n")
    if state.get("down"):
        print("tgtadm: failed to send request hdr to tgt daemon, Transport endpoint is not connected",
              file=sys.stderr)
        return 107
    if state.get("fail") and state["fail"] in " ".join(argv):
        print("tgtadm: injected failure", file=sys.stderr)
        return 22

    options = {}
    index = 0
    while index < len(argv):
        if argv[index].startswith("--") and index + 1 < len(argv):
            options[argv[index][2:]] = argv[index + 1]
            index += 2
        else:
            index += 1
    mode, op = options.get("mode"), options.get("op")
    targets = state["targets"]
    target = targets.get(options.get("tid", ""))

    if mode == "target" and op == "show":
        for tid in sorted(targets, key=int):
            item = targets[tid]
            print(f"Target {tid}: {item['iqn']}")
            print("    System information:\n        Driver: iscsi\n        State: ready")
            print("    I_T nexus information:")
            for nexus in range(item.get("sessions", 0)):
                client = item.get("client", "iqn.2010-04.org.ipxe:test")
                peer = item.get("peer", "192.168.66.20")
                print(f"        I_T nexus: {nexus + 1}\n            Initiator: {client} alias: none")
                print(f"            Connection: 0\n                IP Address: {peer}")
            print("    LUN information:\n        LUN: 0\n            Type: controller")
            print("            Backing store type: null\n            Backing store path: None")
            for lun, path in sorted(item["luns"].items()):
                readonly = "Yes" if item.get("readonly") else "No"
                swp = "Yes" if item.get("swp") else "No"
                print(f"        LUN: {lun}\n            Type: disk\n            Readonly: {readonly}\n            SWP: {swp}")
                print(f"            Backing store type: rdwr")
                print(f"            Backing store path: {path}")
            print("    Account information:\n    ACL information:")
            for address in item["acl"]:
                print(f"        {address}")
        return 0
    if mode == "target" and op == "new":
        if options["tid"] in targets or any(t["iqn"] == options["targetname"] for t in targets.values()):
            print("tgtadm: this target already exists", file=sys.stderr)
            return 22
        targets[options["tid"]] = {"iqn": options["targetname"], "luns": {}, "acl": [], "sessions": 0}
    elif mode == "target" and op == "delete":
        if target is None:
            return 22
        if target.get("sessions") and "force" not in argv:
            print("tgtadm: this target is still active", file=sys.stderr)
            return 22
        del targets[options["tid"]]
    elif mode == "target" and op in ("bind", "unbind"):
        if target is None:
            return 22
        address = options["initiator-address"]
        if op == "bind" and address not in target["acl"]:
            target["acl"].append(address)
        elif op == "unbind" and address in target["acl"]:
            target["acl"].remove(address)
    elif mode == "logicalunit" and op == "new":
        if target is None or not os.path.exists(options["backing-store"]):
            return 22
        target["luns"][options["lun"]] = options["backing-store"]
    elif mode == "portal" and op == "show":
        for portal in state["portals"]:
            print(f"Portal: {portal},1")
        return 0
    elif mode == "portal" and op in ("new", "delete"):
        portal = options["param"].split("=", 1)[1]
        if op == "new":
            if portal in state["portals"]:
                return 22
            state["portals"].append(portal)
        else:
            if portal not in state["portals"]:
                return 22
            state["portals"].remove(portal)
    else:
        print(f"fake tgtadm: unsupported {argv}", file=sys.stderr)
        return 22
    with open(state_path, "w") as stream:
        json.dump(state, stream)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
