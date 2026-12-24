"""Bounded keyboard input shared by the root MCP gateway and native VGA bridge.

The private Unix socket is not a WebSocket/browser endpoint.  Never expose input
or credentials in logs; delivery is not proof that a host interpreted it.
"""
import asyncio
import json
import socket
import struct

SOCKET_PATH = "/run/kvm-bmc-video/input.sock"
MAX_EVENTS = 256
MAX_REQUEST = 8192
TIMEOUT = 60
NORMAL = {c: 4 + i for i, c in enumerate("abcdefghijklmnopqrstuvwxyz")}
NORMAL.update({c: 30 + i for i, c in enumerate("1234567890")})
NORMAL.update({" ": 44, "-": 45, "=": 46, "[": 47, "]": 48, "\\": 49,
               ";": 51, "'": 52, "`": 53, ",": 54, ".": 55, "/": 56})
SHIFTED = {c.upper(): c for c in "abcdefghijklmnopqrstuvwxyz"}
SHIFTED.update(dict(zip('!@#$%^&*()_+{}|:"~<>?', "1234567890-=[]\\;'`,./")))
KEYS = {"enter": 40, "esc": 41, "backspace": 42, "tab": 43, "space": 44,
        "home": 74, "pageup": 75, "delete": 76, "end": 77, "pagedown": 78,
        "right": 79, "left": 80, "down": 81, "up": 82,
        **{f"f{i}": 57 + i for i in range(1, 13)}}
KEYS.update({"ctrl-c": (224, NORMAL["c"]), "ctrl-u": (224, NORMAL["u"]),
             "ctrl-l": (224, NORMAL["l"]), "ctrl-d": (224, NORMAL["d"]),
             **{f"alt-f{i}": (226, KEYS[f"f{i}"]) for i in range(1, 13)},
             **{f"ctrl-alt-f{i}": (224, 226, KEYS[f"f{i}"]) for i in range(1, 13)}})


class InputError(Exception):
    def __init__(self, message, kind="invalid"):
        super().__init__(message)
        self.kind = kind


def events(text="", keys=None):
    """Validate the entire action before opening a console. No implicit Enter."""
    if not isinstance(text, str) or (keys is not None and not isinstance(keys, list)):
        raise InputError("Invalid keyboard arguments")
    keys = keys or []
    if not 1 <= len(text) + len(keys) <= MAX_EVENTS:
        raise InputError(f"Send 1 to {MAX_EVENTS} keyboard events")
    result = []
    for char in text:
        if char in NORMAL:
            result.append((NORMAL[char],))
        elif char in SHIFTED:
            result.append((225, NORMAL[SHIFTED[char]]))
        else:
            raise InputError("Only printable US-ASCII text is supported; use explicit keys")
    for key in keys:
        if not isinstance(key, str) or key not in KEYS:
            raise InputError("Unsupported console key")
        code = KEYS[key]
        result.append((code,) if isinstance(code, int) else code)
    return result


def packet(code, pressed):
    return bytes((4, 0, int(pressed), 0, 0)) + struct.pack(">I", code) + bytes(9)


def stroke(codes):
    # Canonical press/release sequence, useful for verifying the wire format.
    return b"".join(packet(code, True) for code in codes) + b"".join(
        packet(code, False) for code in reversed(codes))


class KeyboardPeer:
    """Minimal internal RFB peer for the existing authenticated ATEN bridge.

    The bridge owns credentials, socket, heartbeat, and protocol checks. This
    peer accepts no caller-provided wire frames and discards framebuffer data.
    """
    def __init__(self, sequence, guard, pause=0.08):
        self.sequence = sequence
        self.guard = guard
        self.pause = pause
        self.version = None
        self.replies = 0
        self.sent = 0
        self.complete = False
        self.held = ()

    async def send(self, frame):
        if self.version is None:
            self.version = frame

    async def recv(self):
        self.replies += 1
        if self.replies == 1:
            return self.version
        if self.replies == 2:
            return b"\x10"
        if self.replies == 3:
            return bytes(48)
        raise InputError("Unexpected keyboard handshake", "failed")

    def release_pending(self):
        pending, self.held = self.held, ()
        return b"".join(packet(code, False) for code in reversed(pending))

    async def __aiter__(self):
        self.guard()
        # ClientInit is consumed by bridge(); start native image/input processing.
        yield b"\x01\x37\x07\x07\x80"
        await asyncio.sleep(self.pause)
        for codes in self.sequence:
            self.guard()
            self.held = codes
            yield b"".join(packet(code, True) for code in codes)
            # Preserve a real key-down interval for slower native HID hardware.
            await asyncio.sleep(self.pause / 2)
            yield b"".join(packet(code, False) for code in reversed(codes))
            self.held = ()
            # bridge() has drained the release before resuming this iterator.
            self.sent += 1
            await asyncio.sleep(self.pause / 2)
        self.complete = True


def request(server, expected_host, text="", keys=None, *, path=SOCKET_PATH):
    """Root-only transport to the bridge. Never retry an uncertain mutation."""
    sequence = events(text, keys)
    payload = json.dumps({"server": server, "expected_host": expected_host,
                          "text": text, "keys": keys or []}).encode() + b"\n"
    if len(payload) > MAX_REQUEST:
        raise InputError("Keyboard request too large")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
            stream.settimeout(TIMEOUT + 5)
            stream.connect(path)
            stream.sendall(payload)
            with stream.makefile("rb") as reader:
                response = reader.readline(MAX_REQUEST + 1)
        if not response or len(response) > MAX_REQUEST:
            raise InputError("Keyboard delivery unconfirmed; inspect screen before retrying", "failed")
        result = json.loads(response)
        if not isinstance(result, dict):
            raise ValueError("Invalid response")
    except (OSError, ValueError) as error:
        raise InputError("Keyboard bridge unavailable or delivery unconfirmed; inspect screen before retrying",
                         "unavailable") from error
    if not result.get("ok"):
        # The bridge returns only fixed error messages, never text from the host.
        raise InputError(result.get("error", "Keyboard delivery unconfirmed"), result.get("kind", "failed"))
    count = result.get("events_sent")
    if type(count) is not int or count != len(sequence):
        raise InputError("Keyboard delivery unconfirmed; inspect screen before retrying", "failed")
    return {"delivered": True, "events_sent": count, "verified": False}
