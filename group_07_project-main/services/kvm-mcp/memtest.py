"""Read a single memtest transcript. Never infer a physical slot from a failing address."""
import re

COUNT_FIELD = re.compile(r"\berrors?(?:[ \t]+count)?[ \t]*[:=][ \t]*", re.I)
COUNT = re.compile(r"(\d{1,10})(?!\w|[,.]\d)")
ADDRESS = re.compile(r"\b(?:failing|error)[ \t]+address[ \t]*[:=][ \t]*((?:0x)?[\da-f]{4,16})\b", re.I)
DIMM_FIELD = re.compile(r"\b(?:DIMM(?:[ \t]+locator)?|locator)[ \t]*[:=][ \t]*", re.I)
DIMM = re.compile(r"[\w./-]{1,128}")


def analyze(machine_id, transcript):
    if not isinstance(machine_id, str) or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", machine_id):
        raise ValueError("Check the target ID")
    if not isinstance(transcript, str) or not 0 < len(transcript) <= 16384:
        raise ValueError("Supply up to 16384 characters from one memtest run")
    text = re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", transcript.replace("\r", "\n"))
    # Every labelled field must be understood before proposing a slot. Ignoring
    # malformed lines can make an ambiguous transcript look like a unique match.
    fields = [COUNT.match(text, label.end()) for label in COUNT_FIELD.finditer(text)]
    counts = [int(match[1]) for match in fields if match]
    addresses = sorted(set(ADDRESS.findall(text)))
    locators = set()
    ambiguous = False
    for line in text.splitlines():
        label = DIMM_FIELD.search(line)
        if label:
            value = line[label.end():].strip()
            if line[:label.start()].strip() or not DIMM.fullmatch(value):
                ambiguous = True
            else:
                locators.add(value)
    locators = sorted(locators)
    result = {"machine_id": machine_id, "addresses": addresses[:8], "max_reported_errors": max(counts, default=None),
              "locator": None, "next_step": "Collect an explicit nonzero error count or failing address."}
    if not any(counts) and not addresses:
        return result
    if len(counts) != len(fields):
        result["next_step"] = "Unrecognized error count. Check the original report before assigning a slot."
    elif 0 in counts:
        result["next_step"] = "Conflicting results. Check the final error count from a single run."
    elif ambiguous or len(locators) != 1 or locators[0].lower() in ("unknown", "none", "unavailable"):
        result["next_step"] = "No unique locator. Check EDAC or the BMC event log for this target and run."
    else:
        result.update(locator=locators[0], next_step="Check the exact locator against the reviewed component map in Diagnose.")
    return result


def draft(result, board):
    if not result["locator"] or board.get("machine_id") != result["machine_id"]:
        return None
    matches = [fru for fru in board.get("frus", []) if fru.get("source_locator") == result["locator"]]
    if len(matches) != 1 or not matches[0].get("slot_label"):
        return None
    evidence = ["memtest", "locator " + result["locator"]]
    if result["max_reported_errors"]:
        evidence.append("reported errors " + str(result["max_reported_errors"]))
    if result["addresses"]:
        evidence.append("failing addresses " + ", ".join(result["addresses"]))
    return {"machine_id": result["machine_id"], "slot_label": matches[0]["slot_label"],
            "locator": result["locator"], "evidence": "; ".join(evidence), "confidence": 0.5}
