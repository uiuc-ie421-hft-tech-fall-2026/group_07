# Input emulator: replay keyboard and mouse reports from the hub to the target.
#
# Wire protocol and behaviour: docs/HID-LINK.md. The frame parser below is the
# same code the host tests exercise (tests/test_pico_hid_protocol.py).
#
# NOT YET RUN ON HARDWARE. See README.md before relying on it.

SYNC = 0xA5
KEYBOARD = 0x01
MOUSE = 0x02
RELEASE_ALL = 0x03
KEEPALIVE = 0x04
PAYLOAD_LENGTH = {KEYBOARD: 8, MOUSE: 4, RELEASE_ALL: 0, KEEPALIVE: 0}
SILENCE_S = 1.0  # release everything if the hub says nothing for this long


def crc8(data):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


class FrameParser:
    """Incremental decoder. Bad frames are dropped and parsing resynchronises."""

    def __init__(self):
        self.buffer = bytearray()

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
                position += 1
        self.buffer = bytearray(buffer[position:])
        return frames


class Emulator:
    """Applies frames to the HID devices and releases on silence."""

    def __init__(self, keyboard, mouse, clock):
        self.keyboard = keyboard
        self.mouse = mouse
        self.clock = clock
        self.last_frame = clock()
        self.held = False
        self.release()

    def _send(self, device, report):
        try:
            device.send_report(report)
        except OSError:
            pass  # target asleep or not enumerated yet; the hub will send again

    def release(self):
        self._send(self.keyboard, bytes(8))
        self._send(self.mouse, bytes(4))
        self.held = False

    def handle(self, kind, payload):
        self.last_frame = self.clock()
        if kind == KEYBOARD:
            self._send(self.keyboard, payload)
            self.held = self.held or any(payload)
        elif kind == MOUSE:
            self._send(self.mouse, payload)
            self.held = self.held or bool(payload[0])
        elif kind == RELEASE_ALL:
            self.release()

    def tick(self):
        """Call regularly. Returns True if the link is considered alive."""
        alive = self.clock() - self.last_frame < SILENCE_S
        if not alive and self.held:
            self.release()
        return alive


def main():
    import time

    import board
    import busio
    import digitalio
    import usb_hid

    def find(usage):
        for device in usb_hid.devices:
            if device.usage_page == 0x01 and device.usage == usage:
                return device
        raise RuntimeError("HID device missing; check boot.py")

    # Hub TX -> GP1 (UART0 RX). GP0 (UART0 TX) is reserved for a status channel.
    uart = busio.UART(board.GP0, board.GP1, baudrate=115200, timeout=0, receiver_buffer_size=256)
    led = digitalio.DigitalInOut(board.LED)
    led.switch_to_output(False)

    parser = FrameParser()
    emulator = Emulator(find(0x06), find(0x02), time.monotonic)
    while True:
        data = uart.read(64)
        if data:
            for kind, payload in parser.feed(data):
                emulator.handle(kind, payload)
        led.value = emulator.tick()  # lit while the hub is talking


try:
    import board  # noqa: F401  (present only on the microcontroller)
except ImportError:
    board = None

if board is not None:
    main()
