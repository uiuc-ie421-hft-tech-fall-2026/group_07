"""Bounded serial-over-LAN sessions for an agent.

An agent cannot hold an interactive terminal, so each call opens SOL, sends
optional keystrokes, collects output for a few seconds, and closes the payload
again. Output goes through a small VT100 screen model, so a BIOS setup menu
(redrawn with cursor moves) comes back as the 80x25 text a person would see,
alongside the plain scrolled text.
"""

import os
import re
import select
import signal
import subprocess
import time

from ipmi import IpmiError, classify_stderr

KEYS = {
    "enter": b"\r", "esc": b"\x1b", "tab": b"\t", "backspace": b"\x7f", "space": b" ",
    "up": b"\x1b[A", "down": b"\x1b[B", "right": b"\x1b[C", "left": b"\x1b[D",
    "home": b"\x1b[1~", "insert": b"\x1b[2~", "delete": b"\x1b[3~", "end": b"\x1b[4~",
    "pageup": b"\x1b[5~", "pagedown": b"\x1b[6~",
    "f1": b"\x1bOP", "f2": b"\x1bOQ", "f3": b"\x1bOR", "f4": b"\x1bOS",
    "f5": b"\x1b[15~", "f6": b"\x1b[17~", "f7": b"\x1b[18~", "f8": b"\x1b[19~",
    "f9": b"\x1b[20~", "f10": b"\x1b[21~", "f11": b"\x1b[23~", "f12": b"\x1b[24~",
    # AMI Aptio's VT100+ mode also accepts ESC-digit / ESC-letter for function keys.
    "ami-f2": b"\x1b2", "ami-f4": b"\x1b4", "ami-f10": b"\x1b0", "ami-del": b"\x1b-",
    "ctrl-c": b"\x03", "ctrl-d": b"\x04", "ctrl-z": b"\x1a", "ctrl-alt-del": b"\x1bR\x1br\x1bR",
}


class Screen:
    """Just enough of a VT100 to recover what is on screen."""

    def __init__(self, columns=80, rows=25):
        self.columns, self.rows = columns, rows
        self.grid = [[" "] * columns for _ in range(rows)]
        self.row = self.col = 0
        self.saved = (0, 0)

    def _scroll(self):
        self.grid.pop(0)
        self.grid.append([" "] * self.columns)
        self.row = self.rows - 1

    def _put(self, char):
        if self.col >= self.columns:
            self.col = 0
            self.row += 1
        if self.row >= self.rows:
            self._scroll()
        self.grid[self.row][self.col] = char
        self.col += 1

    def _csi(self, params, final):
        numbers = [int(part) if part.isdigit() else 0 for part in params.lstrip("?").split(";")] if params else []
        first = numbers[0] if numbers else 0
        if final in "Hf":
            row = (numbers[0] if len(numbers) > 0 and numbers[0] else 1) - 1
            col = (numbers[1] if len(numbers) > 1 and numbers[1] else 1) - 1
            self.row, self.col = min(max(row, 0), self.rows - 1), min(max(col, 0), self.columns - 1)
        elif final == "A":
            self.row = max(self.row - (first or 1), 0)
        elif final == "B":
            self.row = min(self.row + (first or 1), self.rows - 1)
        elif final == "C":
            self.col = min(self.col + (first or 1), self.columns - 1)
        elif final == "D":
            self.col = max(self.col - (first or 1), 0)
        elif final == "J":
            if first == 2 or first == 3:
                self.grid = [[" "] * self.columns for _ in range(self.rows)]
            elif first == 0:
                self.grid[self.row][self.col:] = [" "] * (self.columns - self.col)
                for row in range(self.row + 1, self.rows):
                    self.grid[row] = [" "] * self.columns
            elif first == 1:
                for row in range(self.row):
                    self.grid[row] = [" "] * self.columns
                self.grid[self.row][:self.col + 1] = [" "] * (self.col + 1)
        elif final == "K":
            if first == 0:
                self.grid[self.row][self.col:] = [" "] * (self.columns - self.col)
            elif first == 1:
                self.grid[self.row][:self.col + 1] = [" "] * (self.col + 1)
            else:
                self.grid[self.row] = [" "] * self.columns
        elif final == "s":
            self.saved = (self.row, self.col)
        elif final == "u":
            self.row, self.col = self.saved
        # m (colours), h/l (modes) and the rest change nothing visible in text.

    def feed(self, text):
        index = 0
        while index < len(text):
            char = text[index]
            if char == "\x1b":
                match = re.match(r"\x1b\[([0-9;?]*)([@-~])", text[index:])
                if match:
                    self._csi(match.group(1), match.group(2))
                    index += match.end()
                    continue
                other = re.match(r"\x1b(?:[()][0-9A-Za-z]|[78=>cDEM]|O.)?", text[index:])
                if other and other.group(0) == "\x1b7":
                    self.saved = (self.row, self.col)
                elif other and other.group(0) == "\x1b8":
                    self.row, self.col = self.saved
                index += max(other.end() if other else 1, 1)
                continue
            if char == "\r":
                self.col = 0
            elif char == "\n":
                self.row += 1
                if self.row >= self.rows:
                    self._scroll()
            elif char == "\b":
                self.col = max(self.col - 1, 0)
            elif char == "\t":
                self.col = min((self.col // 8 + 1) * 8, self.columns - 1)
            elif char >= " " and char != "\x7f":
                self._put(char)
            index += 1

    def text(self):
        lines = ["".join(row).rstrip() for row in self.grid]
        while lines and not lines[-1]:
            lines.pop()
        return "\n".join(lines)


ANSI = re.compile(r"\x1b\[[0-9;?]*[@-~]|\x1b[()][0-9A-Za-z]|\x1b[78=>cDEM]|\x1bO.")


def plain_text(text):
    text = ANSI.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)


def encode_input(keys=None, text=None):
    """Turn a list of key names and literal text into the byte chunks to send, in order."""
    chunks = []
    for key in keys or []:
        name = str(key).lower()
        if name not in KEYS:
            raise IpmiError(f"unknown key {key!r}; known keys: {', '.join(sorted(KEYS))}", "invalid")
        chunks.append(KEYS[name])
    if text:
        chunks.append(text.encode("latin-1", "replace"))
    encoded = b"".join(chunks)
    if encoded.startswith(b"~") or re.search(rb"[\r\n]~", encoded):
        raise IpmiError("refusing serial input with a tilde at the start of a line: "
                        "ipmitool would treat it as a SOL escape", "invalid")
    return chunks


def session(ipmitool, keys=None, text=None, seconds=5.0, settle=1.5, takeover=False,
            spawn=None, max_bytes=256 * 1024):
    """Open SOL, wait `settle` s, send input, read for `seconds`, then close.

    `spawn(argv, env)` returns (process, fd); tests replace it.
    """
    import pty  # POSIX only; imported here so the rest of the server loads anywhere

    if takeover:
        try:
            ipmitool.run("sol", "deactivate", timeout=10)
        except IpmiError:
            pass
    chunks = encode_input(keys, text)
    argv, env = ipmitool.argv("sol", "activate", "usesolkeepalive")

    def default_spawn(argv, env):
        master, slave = pty.openpty()
        process = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, env=env,
                                   close_fds=True, start_new_session=True)
        os.close(slave)
        return process, master

    process, fd = (spawn or default_spawn)(argv, env)
    output = bytearray()
    # A live ipmitool process alone is not proof of SOL ownership.
    activated = False
    banner = b"[SOL Session operational."

    def pump(duration, until_active=False):
        end = time.monotonic() + duration
        while len(output) < max_bytes:
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            ready, _, _ = select.select([fd], [], [], remaining)
            if not ready:
                return
            try:
                data = os.read(fd, 4096)
            except OSError:
                return
            if not data:
                return
            output.extend(data[:max_bytes - len(output)])
            if until_active and banner in output:
                return

    try:
        pump(settle)
        if banner not in output and process.poll() is None:
            pump(seconds, until_active=True)
        if banner not in output or process.poll() is not None:
            text_out = output.decode("latin-1", "replace")
            kind, explanation = classify_stderr(text_out)
            if kind == "busy" and not takeover:
                explanation += "; pass takeover=true to end it"
            raise IpmiError(f"SOL did not start: {explanation}", kind, text_out[-400:])
        activated = True
        sent = 0
        for chunk in chunks:
            remaining = chunk
            while remaining:
                written = os.write(fd, remaining)
                if written <= 0:
                    raise IpmiError("serial console input was not accepted by the pseudo-terminal", "failed")
                sent += written
                remaining = remaining[written:]
            pump(0.4)
        pump(seconds)
    finally:
        running = process.poll() is None
        if running:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except (OSError, AttributeError):
                process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
        try:
            os.close(fd)
        except OSError:
            pass
        if activated and running:
            try:
                ipmitool.run("sol", "deactivate", timeout=10)
            except IpmiError:
                pass

    decoded = output.decode("latin-1", "replace")
    # ipmitool prints its own banner before the host's output.
    decoded = re.sub(r"^\[SOL Session operational\.[^\n]*\n?", "", decoded, flags=re.MULTILINE)
    screen = Screen()
    screen.feed(decoded)
    return {"screen": screen.text(), "text": plain_text(decoded)[-16000:], "bytes": len(output),
            "truncated": len(output) >= max_bytes}
