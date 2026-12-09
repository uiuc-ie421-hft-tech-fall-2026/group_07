"""Make generated files byte-stable between runs so git diffs show real changes (code review C6)."""
from __future__ import annotations
import re

_GUID = "{00000000-0000-0000-0000-000000000000}"


def pin_dxf(doc):
    """Fixed creation/update dates and GUIDs in an ezdxf document header."""
    h = doc.header
    for k in ("$TDCREATE", "$TDUPDATE", "$TDUCREATE", "$TDUUPDATE"):
        h[k] = 2460000.5
    for k in ("$FINGERPRINTGUID", "$VERSIONGUID"):
        h[k] = _GUID
    return doc


def pin_step(path):
    """Replace the FILE_NAME timestamp of a STEP file with a fixed one."""
    with open(path, "r", encoding="latin-1") as f:
        s = f.read()
    s2 = re.sub(r"(FILE_NAME\('[^']*',')[^']*(')", r"\g<1>2026-01-01T00:00:00\g<2>", s, count=1)
    if s2 != s:
        with open(path, "w", encoding="latin-1", newline="") as f:
            f.write(s2)
