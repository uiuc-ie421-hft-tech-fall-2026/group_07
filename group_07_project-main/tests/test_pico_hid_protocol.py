"""Input emulator firmware logic, run on the host without a Pico.

Covers the frame parser and the release-on-silence rule in
firmware/pico-hid/code.py. USB enumeration and UART wiring need real hardware.
"""

import importlib.util
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "firmware/pico-hid/code.py"
spec = importlib.util.spec_from_file_location("pico_hid_firmware", SOURCE)
firmware = importlib.util.module_from_spec(spec)
spec.loader.exec_module(firmware)


def frame(kind, payload=b""):
    body = bytes([kind, len(payload)]) + bytes(payload)
    return bytes([firmware.SYNC]) + body + bytes([firmware.crc8(body)])


class Device:
    def __init__(self, fail=False):
        self.reports = []
        self.fail = fail

    def send_report(self, report):
        if self.fail:
            raise OSError("USB not ready")
        self.reports.append(bytes(report))


class ParserTest(unittest.TestCase):
    def test_checksum_matches_the_hub_implementation(self):
        # Same vector the hub produces for a keepalive and a key press
        # (tests/test_kvm_api.py decodes the hub's frames with this CRC).
        self.assertEqual(firmware.crc8(b"123456789"), 0xF4)  # CRC-8, polynomial 0x07
        self.assertEqual(frame(firmware.KEEPALIVE), bytes([0xA5, 0x04, 0x00, firmware.crc8(b"\x04\x00")]))

    def test_frames_split_across_reads_and_back_to_back(self):
        key = frame(firmware.KEYBOARD, [2, 0, 4, 0, 0, 0, 0, 0])
        move = frame(firmware.MOUSE, [1, 127, 0x81, 3])
        stream = key + move + frame(firmware.KEEPALIVE)
        parser = firmware.FrameParser()
        frames = []
        for index in range(len(stream)):
            frames += parser.feed(stream[index:index + 1])
        self.assertEqual(frames, [(firmware.KEYBOARD, bytes([2, 0, 4, 0, 0, 0, 0, 0])),
                                  (firmware.MOUSE, bytes([1, 127, 0x81, 3])),
                                  (firmware.KEEPALIVE, b"")])
        self.assertEqual(firmware.FrameParser().feed(stream), frames)

    def test_noise_and_corruption_are_dropped_and_parsing_recovers(self):
        good = frame(firmware.KEYBOARD, [0, 0, 5, 0, 0, 0, 0, 0])
        corrupt = bytearray(good)
        corrupt[5] ^= 0xFF
        wrong_length = bytes([firmware.SYNC, firmware.KEYBOARD, 3, 1, 2, 3, 0])
        unknown_type = bytes([firmware.SYNC, 0x7F, 0, 0])
        stream = b"\x00\xff" + bytes(corrupt) + wrong_length + unknown_type + bytes([firmware.SYNC]) + good
        self.assertEqual(firmware.FrameParser().feed(stream),
                         [(firmware.KEYBOARD, bytes([0, 0, 5, 0, 0, 0, 0, 0]))])

    def test_buffer_does_not_grow_on_garbage(self):
        parser = firmware.FrameParser()
        for _ in range(100):
            parser.feed(bytes(range(64)))
        self.assertLess(len(parser.buffer), 16)


class EmulatorTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.keyboard = Device()
        self.mouse = Device()
        self.emulator = firmware.Emulator(self.keyboard, self.mouse, lambda: self.now)
        self.keyboard.reports.clear()
        self.mouse.reports.clear()

    def test_starts_released(self):
        keyboard, mouse = Device(), Device()
        firmware.Emulator(keyboard, mouse, lambda: 0.0)
        self.assertEqual((keyboard.reports, mouse.reports), ([bytes(8)], [bytes(4)]))

    def test_held_key_survives_with_keepalives_and_is_released_on_silence(self):
        press = bytes([0, 0, 0x4C, 0, 0, 0, 0, 0])  # Delete held during POST
        self.emulator.handle(firmware.KEYBOARD, press)
        for _ in range(40):  # ten seconds of keepalives
            self.now += 0.25
            self.emulator.handle(firmware.KEEPALIVE, b"")
            self.assertTrue(self.emulator.tick())
        self.assertEqual(self.keyboard.reports, [press])

        self.now += firmware.SILENCE_S + 0.01
        self.assertFalse(self.emulator.tick())
        self.assertEqual(self.keyboard.reports, [press, bytes(8)])
        self.assertEqual(self.mouse.reports, [bytes(4)])
        self.emulator.tick()  # already released: nothing more is sent
        self.assertEqual(len(self.keyboard.reports), 2)

    def test_silence_with_nothing_held_sends_nothing(self):
        self.emulator.handle(firmware.MOUSE, bytes([0, 5, 5, 0]))
        self.now += 5
        self.assertFalse(self.emulator.tick())
        self.assertEqual(self.mouse.reports, [bytes([0, 5, 5, 0])])
        self.assertEqual(self.keyboard.reports, [])

    def test_release_all_and_mouse_button_tracking(self):
        self.emulator.handle(firmware.MOUSE, bytes([1, 0, 0, 0]))
        self.emulator.handle(firmware.RELEASE_ALL, b"")
        self.assertEqual(self.mouse.reports, [bytes([1, 0, 0, 0]), bytes(4)])
        self.assertEqual(self.keyboard.reports, [bytes(8)])
        self.now += 5
        self.emulator.tick()
        self.assertEqual(len(self.keyboard.reports), 1)

    def test_usb_not_ready_does_not_stop_the_loop(self):
        emulator = firmware.Emulator(Device(fail=True), Device(fail=True), lambda: self.now)
        emulator.handle(firmware.KEYBOARD, bytes([2, 0, 4, 0, 0, 0, 0, 0]))
        self.now += 5
        self.assertFalse(emulator.tick())


if __name__ == "__main__":
    unittest.main()
