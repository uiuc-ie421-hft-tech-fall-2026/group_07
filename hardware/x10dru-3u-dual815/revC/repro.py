"""Make generated files byte-stable between runs so git diffs show real changes (code review C6)."""
from __future__ import annotations
import re

_GUID = "{00000000-0000-0000-0000-000000000000}"


def pin_dxf(doc):
    """Fixed creation/update dates and GUIDs in an ezdxf document header."""
    import ezdxf
    ezdxf.options.write_fixed_meta_data_for_testing = True   # saveas() otherwise re-stamps $TDUPDATE / GUIDs
    h = doc.header
    for k in ("$TDCREATE", "$TDUPDATE", "$TDUCREATE", "$TDUUPDATE"):
        h[k] = 2460000.5
    for k in ("$FINGERPRINTGUID", "$VERSIONGUID"):
        h[k] = _GUID
    from ezdxf.document import CREATED_BY_EZDXF, WRITTEN_BY_EZDXF
    meta = doc.ezdxf_metadata()                               # "1.4.5 @ <now>" stamps
    for k in (CREATED_BY_EZDXF, WRITTEN_BY_EZDXF):
        meta[k] = f"{ezdxf.__version__} @ 2026-01-01T00:00:00+00:00"
    cl = doc.classes.classes                                  # CLASS order follows a set: sort it
    items = sorted(cl.items(), key=lambda kv: tuple(str(x) for x in kv[0]))
    cl.clear()
    cl.update(items)
    return doc


def pin_step(path):
    """Replace the FILE_NAME timestamp of a STEP file with a fixed one."""
    with open(path, "r", encoding="latin-1") as f:
        s = f.read()
    s2 = re.sub(r"(FILE_NAME\('[^']*',')[^']*(')", r"\g<1>2026-01-01T00:00:00\g<2>", s, count=1)
    if s2 != s:
        with open(path, "w", encoding="latin-1", newline="") as f:
            f.write(s2)
