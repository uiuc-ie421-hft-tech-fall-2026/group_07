# Input emulator: replay keyboard and mouse reports from the hub to the target,
# and report back to the hub whether the target has enumerated us.
#
# Wire protocol and behaviour: docs/HID-LINK.md. The frame parser, the status
# encoder and the release logic below are the same code the host tests exercise
# (tests/test_pico_hid_protocol.py).
#
# NOT YET RUN ON HARDWARE. See README.md before relying on it.

FIRMWARE_VERSION = (1, 1)  # 1.0 had no status channel and no absolute pointer

SYNC = 0xA5
# Hub -> Pico
KEYBOARD = 0x01
MOUSE = 0x02
RELEASE_ALL = 0x03
KEEPALIVE = 0x04
MOUSE_ABSOLUTE = 0x05
PAYLOAD_LENGTH = {KEYBOARD: 8, MOUSE: 4, RELEASE_ALL: 0, KEEPALIVE: 0, MOUSE_ABSOLUTE: 6}
# Pico -> hub
STATUS = 0x81
STATUS_LENGTH = 8

# Status flags
STATUS_USB = 0x01          # the target has configured the USB device
STATUS_HUB = 0x02          # a valid frame from the hub arrived within SILENCE_S
STATUS_SEND_FAILED = 0x04  # the last HID report could not be handed to USB
STATUS_ABSOLUTE = 0x08     # the absolute pointer device is present (boot.py)

SILENCE_S = 1.0  # release everything if the hub says nothing for this long
STATUS_INTERVAL_S = 0.5  # status heartbeat
STATUS_MIN_GAP_S = 0.05  # a change is reported at once, but no faster than this
RETRY_S = 0.1  # a report USB refused is offered again, but no faster than this


def crc8(data):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def encode_frame(kind, payload=b""):
    body = bytes((kind, len(payload))) + bytes(payload)
    return bytes((SYNC,)) + body + bytes((crc8(body),))


def encode_status(sequence, flags, leds, rx_errors):
    """sequence, flags, LED output report, version major, minor, bad frames (u16 LE), 0."""
    errors = min(rx_errors, 0xFFFF)
    return encode_frame(STATUS, bytes((sequence & 0xFF, flags & 0xFF, leds & 0xFF,
                                       FIRMWARE_VERSION[0], FIRMWARE_VERSION[1],
                                       errors & 0xFF, errors >> 8, 0)))


class FrameParser:
    """Incremental decoder. Bad frames are dropped and parsing resynchronises."""

    def __init__(self):
        self.buffer = bytearray()
        self.errors = 0  # frames dropped for a bad checksum

    def feed(self, data):
        """Add received bytes and return the complete (type, payload) frames."""
        buffer = self.buffer
        buffer.extend(data)
        frames = []
        position = 0
        available = len(buffer)
        while position < available:
            if buffer[position] != SYNC:
                position += 1
                continue
            if available - position < 3:
                break  # header not complete yet
            kind = buffer[position + 1]
            length = buffer[position + 2]
            if PAYLOAD_LENGTH.get(kind) != length:
                position += 1  # not a real frame start; look further on
                continue
            if available - position < length + 4:
                break  # wait for the rest of the frame
            body = bytes(buffer[position + 1:position + 3 + length])
            if crc8(body) == buffer[position + 3 + length]:
                frames.append((kind, body[2:]))
                position += length + 4
            else:
                self.errors += 1
                position += 1
        self.buffer = bytearray(buffer[position:])
        return frames


class Output:
    """One HID device and the newest report meant for it.

    A report USB refuses stays pending until USB takes it or a newer one replaces
    it, so a release is never lost and an old one never follows a newer press.
    """

    def __init__(self, device, length, motion_start=0, motion_end=0):
        self.device = device
        self.report = bytearray(length)
        # Relative movement is not repeated late: a retry carries buttons and position only.
        self.motion = slice(motion_start, motion_end)
        self.still = bytes(motion_end - motion_start)
        self.pending = False
        self.tried = 0.0

    def send(self, now):
        try:
            self.device.send_report(self.report)
            self.pending = False
        except OSError:  # target asleep, busy or not enumerated yet
            self.pending = True
            self.tried = now
            self.report[self.motion] = self.still
        return not self.pending


class Emulator:
    """Applies frames to the HID devices and releases on silence."""

    def __init__(self, keyboard, mouse, clock, absolute=None):
        self.keyboard = keyboard
        self.mouse = mouse
        self.absolute = absolute  # None when boot.py did not add the absolute pointer
        self.keys = Output(keyboard, 8)
        self.pointer = Output(mouse, 4, 1, 4)
        # The last absolute report always carries a position, so releasing its
        # buttons repeats that position instead of jumping to the corner.
        self.tablet = None if absolute is None else Output(absolute, 6, 5, 6)
        self.outputs = (self.keys, self.pointer) + (() if absolute is None else (self.tablet,))
        self.clock = clock
        self.last_frame = clock()
        # Each report is the complete state of its device. Track the three
        # independent sources instead of treating any earlier press as held
        # forever: an explicit all-up must not cause a redundant release after
        # a later link loss, while one still-held button must cause exactly one.
        self.keyboard_held = False
        self.mouse_buttons = 0
        self.absolute_buttons = 0
        self.held = False
        self.send_failed = False
        self.release()

    def _send(self, output):
        self.send_failed = not output.send(self.clock())

    def _update_held(self):
        self.held = self.keyboard_held or bool(self.mouse_buttons) or bool(self.absolute_buttons)

    def release(self):
        self.keys.report[:] = bytes(8)
        self._send(self.keys)
        self.pointer.report[:] = bytes(4)
        self._send(self.pointer)
        tablet = self.tablet
        if tablet is not None and (tablet.report[0] or tablet.pending):
            tablet.report[0] = 0  # buttons up
            tablet.report[5] = 0  # no wheel
            self._send(tablet)
        self.keyboard_held = False
        self.mouse_buttons = 0
        self.absolute_buttons = 0
        self.held = False

    def handle(self, kind, payload):
        self.last_frame = self.clock()
        if kind == KEYBOARD:
            self.keys.report[:] = payload
            self._send(self.keys)
            self.keyboard_held = any(payload)
        elif kind == MOUSE:
            self.pointer.report[:] = payload
            self._send(self.pointer)
            self.mouse_buttons = payload[0]
        elif kind == MOUSE_ABSOLUTE:
            if self.absolute is None:
                return  # boot.py left the absolute pointer out: ignore it like an unknown type
            self.tablet.report[:] = payload
            self._send(self.tablet)
            self.absolute_buttons = payload[0]
        elif kind == RELEASE_ALL:
            self.release()
        self._update_held()

    def tick(self):
        """Call regularly. Returns True if the link is considered alive."""
        now = self.clock()
        alive = now - self.last_frame < SILENCE_S
        if not alive and self.held:
            self.release()
        for output in self.outputs:
            if output.pending and now - output.tried >= RETRY_S:
                self._send(output)
        return alive

    def status_flags(self, usb_connected, alive):
        return ((STATUS_USB if usb_connected else 0) | (STATUS_HUB if alive else 0) |
                (STATUS_SEND_FAILED if self.send_failed else 0) |
                (STATUS_ABSOLUTE if self.absolute is not None else 0))


def read_leds(keyboard, previous):
    """The keyboard's lock LEDs (bit 0 Num, 1 Caps, 2 Scroll) from its last output report.

    CircuitPython 8 returns each output report once and then None until the host
    sends another, so the last value is carried forward. 7.x had a property.
    """
    getter = getattr(keyboard, "get_last_received_report", None)
    try:
        report = getter() if getter is not None else getattr(keyboard, "last_received_report", None)
    except (OSError, ValueError):
        report = None
    return report[0] if report else previous


class StatusReporter:
    """Status frames for the hub: on every change, and at least every STATUS_INTERVAL_S."""

    def __init__(self, clock):
        self.clock = clock
        self.sequence = 0
        self.sent_at = None
        self.last = None

    def poll(self, flags, leds, rx_errors):
        """Returns the frame to send now, or None. The error count alone never forces one."""
        now = self.clock()
        if self.sent_at is not None:
            since = now - self.sent_at
            changed = (flags, leds) != self.last
            if since < STATUS_MIN_GAP_S or (not changed and since < STATUS_INTERVAL_S):
                return None
        frame = encode_status(self.sequence, flags, leds, rx_errors)
        self.sequence = (self.sequence + 1) & 0xFF
        self.sent_at = now
        self.last = (flags, leds)
        return frame


def main():
    import time

    import board
    import busio
    import digitalio
    import supervisor
    import usb_hid

    def find(usage):
        return [device for device in usb_hid.devices if device.usage_page == 0x01 and device.usage == usage]

    keyboards = find(0x06)
    # Both pointers are Generic Desktop / Mouse. boot.py enables the relative one
    # first, and usb_hid.devices keeps the order they were enabled in.
    mice = find(0x02)
    if not keyboards or not mice:
        raise RuntimeError("HID device missing; check boot.py")
    keyboard = keyboards[0]

    # Hub TX -> GP1 (UART0 RX). GP0 (UART0 TX) -> hub RX carries the status frames.
    uart = busio.UART(board.GP0, board.GP1, baudrate=115200, timeout=0, receiver_buffer_size=256)
    led = digitalio.DigitalInOut(board.LED)
    led.switch_to_output(False)

    parser = FrameParser()
    emulator = Emulator(keyboard, mice[0], time.monotonic, mice[1] if len(mice) > 1 else None)
    status = StatusReporter(time.monotonic)
    leds = 0
    while True:
        data = uart.read(64)
        if data:
            for kind, payload in parser.feed(data):
                emulator.handle(kind, payload)
        alive = emulator.tick()
        led.value = alive  # lit while the hub is talking
        leds = read_leds(keyboard, leds)
        frame = status.poll(emulator.status_flags(supervisor.runtime.usb_connected, alive),
                            leds, parser.errors)
        if frame:
            uart.write(frame)


try:
    import board  # noqa: F401  (present only on the microcontroller)
except ImportError:
    board = None

if board is not None:
    main()
