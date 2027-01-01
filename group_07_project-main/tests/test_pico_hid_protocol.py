"""Input emulator firmware logic, run on the host without a Pico.

Covers the frame parser, the release-on-silence rule, the status frames sent
back to the hub and the absolute pointer in firmware/pico-hid/code.py, and the
HID devices boot.py declares. USB enumeration and UART wiring need real hardware.
"""

import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest import mock


FIRMWARE = Path(__file__).resolve().parents[1] / "firmware/pico-hid"
spec = importlib.util.spec_from_file_location("pico_hid_firmware", FIRMWARE / "code.py")
firmware = importlib.util.module_from_spec(spec)
spec.loader.exec_module(firmware)


def frame(kind, payload=b""):
    body = bytes([kind, len(payload)]) + bytes(payload)
    return bytes([firmware.SYNC]) + body + bytes([firmware.crc8(body)])


def apply_stream(emulator, parser, data):
    """Run every complete frame in data through the emulator; return how many."""
    frames = parser.feed(data)
    for kind, payload in frames:
        emulator.handle(kind, payload)
    return len(frames)


class Device:
    def __init__(self, fail=False, clock=None):
        self.reports = []
        self.times = []
        self.fail = fail
        self.clock = clock

    def send_report(self, report):
        if self.fail:
            raise OSError("USB not ready")
        self.reports.append(bytes(report))
        if self.clock is not None:
            self.times.append(self.clock())


class ParserTest(unittest.TestCase):
    def test_checksum_matches_the_hub_implementation(self):
        # Same vector the hub produces for a keepalive and a key press
        # (tests/test_kvm_api.py decodes the hub's frames with this CRC).
        self.assertEqual(firmware.crc8(b"123456789"), 0xF4)  # CRC-8, polynomial 0x07
        self.assertEqual(frame(firmware.KEEPALIVE), bytes([0xA5, 0x04, 0x00, firmware.crc8(b"\x04\x00")]))
        self.assertEqual(firmware.encode_frame(firmware.MOUSE, [1, 2, 3, 4]), frame(firmware.MOUSE, [1, 2, 3, 4]))

    def test_frames_split_across_reads_and_back_to_back(self):
        key = frame(firmware.KEYBOARD, [2, 0, 4, 0, 0, 0, 0, 0])
        move = frame(firmware.MOUSE, [1, 127, 0x81, 3])
        point = frame(firmware.MOUSE_ABSOLUTE, [1, 0xFF, 0x7F, 0, 0x40, 0xFF])
        stream = key + move + point + frame(firmware.KEEPALIVE)
        parser = firmware.FrameParser()
        frames = []
        for index in range(len(stream)):
            frames += parser.feed(stream[index:index + 1])
        self.assertEqual(frames, [(firmware.KEYBOARD, bytes([2, 0, 4, 0, 0, 0, 0, 0])),
                                  (firmware.MOUSE, bytes([1, 127, 0x81, 3])),
                                  (firmware.MOUSE_ABSOLUTE, bytes([1, 0xFF, 0x7F, 0, 0x40, 0xFF])),
                                  (firmware.KEEPALIVE, b"")])
        self.assertEqual(firmware.FrameParser().feed(stream), frames)

    def test_noise_and_corruption_are_dropped_and_parsing_recovers(self):
        good = frame(firmware.KEYBOARD, [0, 0, 5, 0, 0, 0, 0, 0])
        corrupt = bytearray(good)
        corrupt[5] ^= 0xFF
        wrong_length = bytes([firmware.SYNC, firmware.KEYBOARD, 3, 1, 2, 3, 0])
        unknown_type = bytes([firmware.SYNC, 0x7F, 0, 0])
        stream = b"\x00\xff" + bytes(corrupt) + wrong_length + unknown_type + bytes([firmware.SYNC]) + good
        parser = firmware.FrameParser()
        self.assertEqual(parser.feed(stream), [(firmware.KEYBOARD, bytes([0, 0, 5, 0, 0, 0, 0, 0]))])
        self.assertEqual(parser.errors, 1)  # the corrupt frame; noise is not counted

    def test_status_frames_looped_back_are_not_obeyed(self):
        # A TX wire shorted to RX must not turn the emulator's own status into input.
        status = firmware.encode_status(1, 0xFF, 7, 0)
        self.assertEqual(firmware.FrameParser().feed(status + frame(firmware.KEEPALIVE)),
                         [(firmware.KEEPALIVE, b"")])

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
        keyboard, mouse, absolute = Device(), Device(), Device()
        firmware.Emulator(keyboard, mouse, lambda: 0.0, absolute)
        self.assertEqual((keyboard.reports, mouse.reports), ([bytes(8)], [bytes(4)]))
        self.assertEqual(absolute.reports, [])  # a position-less release would jump to the corner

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

    def test_explicit_all_up_is_not_released_again_after_silence(self):
        press = bytes([2, 0, 4, 0, 0, 0, 0, 0])
        button_down = bytes([1, 0, 0, 0])
        self.emulator.handle(firmware.KEYBOARD, press)
        self.emulator.handle(firmware.MOUSE, button_down)
        self.emulator.handle(firmware.KEYBOARD, bytes(8))
        self.emulator.handle(firmware.MOUSE, bytes(4))
        self.now += firmware.SILENCE_S + 0.01
        self.assertFalse(self.emulator.tick())
        self.assertEqual(self.keyboard.reports, [press, bytes(8)])
        self.assertEqual(self.mouse.reports, [button_down, bytes(4)])

    def test_corrupt_frames_do_not_keep_held_inputs_alive_across_reconnect(self):
        parser = firmware.FrameParser()
        press = bytes([2, 0, 4, 0, 0, 0, 0, 0])  # Shift+A held
        button_down = bytes([1, 0, 0, 0])
        valid = frame(firmware.KEYBOARD, press) + frame(firmware.MOUSE, button_down)
        self.assertEqual(apply_stream(self.emulator, parser, valid), 2)
        self.assertTrue(self.emulator.held)

        corrupt_keepalive = bytearray(frame(firmware.KEEPALIVE))
        corrupt_keepalive[-1] ^= 0xFF
        corrupt_key = bytearray(frame(firmware.KEYBOARD, press))
        corrupt_key[5] ^= 0xFF
        # No valid frame arrives after the press. Corruption neither counts as
        # traffic nor wedges the parser, so the watchdog still owns the input.
        self.now += 0.4
        self.assertEqual(apply_stream(self.emulator, parser, bytes(corrupt_keepalive)), 0)
        self.assertTrue(self.emulator.tick())
        self.now += 0.4
        self.assertEqual(apply_stream(self.emulator, parser, bytes(corrupt_key)), 0)
        self.assertTrue(self.emulator.tick())
        self.now += 0.3
        self.assertEqual(apply_stream(self.emulator, parser, bytes(corrupt_keepalive)), 0)
        self.assertFalse(self.emulator.tick())

        self.assertEqual(parser.errors, 3)
        self.assertEqual(self.keyboard.reports, [press, bytes(8)])
        self.assertEqual(self.mouse.reports, [button_down, bytes(4)])
        self.assertEqual(self.keyboard.reports.count(bytes(8)), 1)
        self.assertEqual(self.mouse.reports.count(bytes(4)), 1)
        self.assertFalse(self.emulator.held)

        # A fresh link starts from the released state. A keepalive alone cannot
        # resurrect the old press, and the next real press is strictly after all-up.
        reconnect = firmware.FrameParser()
        self.now += 0.1
        self.assertEqual(apply_stream(self.emulator, reconnect, frame(firmware.KEEPALIVE)), 1)
        self.emulator.tick()
        self.assertEqual(self.keyboard.reports, [press, bytes(8)])
        self.assertEqual(self.mouse.reports, [button_down, bytes(4)])
        new_press = bytes([0, 0, 30, 0, 0, 0, 0, 0])
        self.assertEqual(apply_stream(self.emulator, reconnect, frame(firmware.KEYBOARD, new_press)), 1)
        self.assertEqual(self.keyboard.reports, [press, bytes(8), new_press])
        self.assertEqual(self.mouse.reports, [button_down, bytes(4)])

    def test_release_latency_is_measured_from_the_last_valid_frame(self):
        clock = lambda: self.now
        keyboard = Device(clock=clock)
        mouse = Device(clock=clock)
        absolute = Device(clock=clock)
        emulator = firmware.Emulator(keyboard, mouse, clock, absolute)
        for device in (keyboard, mouse, absolute):
            device.reports.clear()
            device.times.clear()

        self.now = 0.2
        press_at = self.now
        emulator.handle(firmware.KEYBOARD, bytes([1, 0, 4, 0, 0, 0, 0, 0]))
        emulator.handle(firmware.MOUSE, bytes([1, 0, 0, 0]))
        drag = bytes([1, 0x00, 0x40, 0xFF, 0x1F, 0])
        emulator.handle(firmware.MOUSE_ABSOLUTE, drag)
        self.now = press_at + firmware.SILENCE_S - 0.001
        self.assertTrue(emulator.tick())
        self.assertEqual((keyboard.reports, mouse.reports, absolute.reports),
                         ([bytes([1, 0, 4, 0, 0, 0, 0, 0])], [bytes([1, 0, 0, 0])], [drag]))

        self.now += 0.002
        self.assertFalse(emulator.tick())
        latency = keyboard.times[-1] - press_at
        self.assertAlmostEqual(latency, firmware.SILENCE_S + 0.001)
        self.assertAlmostEqual(mouse.times[-1] - press_at, latency)
        self.assertAlmostEqual(absolute.times[-1] - press_at, latency)
        self.assertEqual(keyboard.reports[-1], bytes(8))
        self.assertEqual(mouse.reports[-1], bytes(4))
        self.assertEqual(absolute.reports[-1], bytes([0, 0x00, 0x40, 0xFF, 0x1F, 0]))
        print(f"\n  simulated HID release latency: {latency:.3f}s from the last valid frame "
              f"({latency - firmware.SILENCE_S:.3f}s after the watchdog)")

    def later(self, emulator, seconds=2.0):
        for _ in range(int(seconds / 0.01)):
            self.now += 0.01
            emulator.tick()

    def test_a_refused_silence_release_is_retried(self):
        self.emulator.handle(firmware.KEYBOARD, bytes([1, 0, 0x4C, 0, 0, 0, 0, 0]))
        self.emulator.handle(firmware.MOUSE, bytes([1, 0, 0, 0]))
        self.keyboard.fail = self.mouse.fail = True
        self.now = 1.1
        self.emulator.tick()
        self.keyboard.fail = self.mouse.fail = False
        self.later(self.emulator)
        self.assertEqual((self.keyboard.reports[-1], self.mouse.reports[-1]), (bytes(8), bytes(4)))
        sent = len(self.keyboard.reports)
        self.later(self.emulator)
        self.assertEqual(len(self.keyboard.reports), sent, "an accepted release is not repeated")

    def test_a_refused_key_up_from_the_hub_is_retried_while_the_link_is_alive(self):
        self.emulator.handle(firmware.KEYBOARD, bytes([0, 0, 0x28, 0, 0, 0, 0, 0]))
        self.keyboard.fail = True
        self.emulator.handle(firmware.KEYBOARD, bytes(8))
        self.keyboard.fail = False
        self.now = firmware.RETRY_S
        self.emulator.handle(firmware.KEEPALIVE, b"")
        self.assertTrue(self.emulator.tick())
        self.assertEqual(self.keyboard.reports[-1], bytes(8))
        self.assertFalse(self.emulator.send_failed)

    def test_an_old_release_does_not_follow_a_newer_press(self):
        self.keyboard.fail = True
        self.emulator.handle(firmware.RELEASE_ALL, b"")
        self.keyboard.fail = False
        press = bytes([0, 0, 4, 0, 0, 0, 0, 0])
        self.emulator.handle(firmware.KEYBOARD, press)
        for _ in range(50):
            self.now += 0.01
            self.emulator.handle(firmware.KEEPALIVE, b"")
            self.emulator.tick()
        self.assertEqual(self.keyboard.reports, [press])

    def test_retries_do_not_flood_usb(self):
        attempts = []

        class Refusing:
            def send_report(self, report):
                attempts.append(1)
                raise OSError("USB busy")

        emulator = firmware.Emulator(Refusing(), Device(), lambda: self.now)
        attempts.clear()
        for _ in range(1000):
            self.now += 0.001
            emulator.tick()
        self.assertTrue(5 <= len(attempts) <= 11, len(attempts))

    def test_refused_movement_is_not_replayed(self):
        self.mouse.fail = True
        self.emulator.handle(firmware.MOUSE, bytes([1, 5, 6, 1]))
        self.mouse.fail = False
        self.now = firmware.RETRY_S
        self.emulator.tick()
        self.assertEqual(self.mouse.reports, [bytes([1, 0, 0, 0])])

    def test_a_refused_absolute_release_is_retried_where_the_pointer_is(self):
        absolute = Device()
        emulator = firmware.Emulator(Device(), Device(), lambda: self.now, absolute)
        emulator.handle(firmware.MOUSE_ABSOLUTE, bytes([1, 0x10, 0x20, 0x30, 0x40, 0]))
        absolute.fail = True
        emulator.handle(firmware.RELEASE_ALL, b"")
        absolute.fail = False
        self.later(emulator)
        self.assertEqual(absolute.reports[-1], bytes([0, 0x10, 0x20, 0x30, 0x40, 0]))
        self.assertEqual(len(absolute.reports), 2)

    def test_usb_not_ready_does_not_stop_the_loop(self):
        emulator = firmware.Emulator(Device(fail=True), Device(fail=True), lambda: self.now)
        emulator.handle(firmware.KEYBOARD, bytes([2, 0, 4, 0, 0, 0, 0, 0]))
        self.now += 5
        self.assertFalse(emulator.tick())

    def test_absolute_pointer_releases_its_button_where_it_is(self):
        absolute = Device()
        emulator = firmware.Emulator(self.keyboard, self.mouse, lambda: self.now, absolute)
        drag = bytes([1, 0x00, 0x40, 0xFF, 0x1F, 0])  # left button down at (16384, 8191)
        emulator.handle(firmware.MOUSE_ABSOLUTE, drag)
        self.assertEqual(absolute.reports, [drag])
        self.now += firmware.SILENCE_S + 0.01
        self.assertFalse(emulator.tick())
        self.assertEqual(absolute.reports, [drag, bytes([0, 0x00, 0x40, 0xFF, 0x1F, 0])])
        # Released already: neither a later release nor silence sends it again.
        emulator.handle(firmware.RELEASE_ALL, b"")
        self.assertEqual(len(absolute.reports), 2)

    def test_absolute_frames_are_ignored_without_the_device(self):
        self.now = 0.9
        self.emulator.handle(firmware.MOUSE_ABSOLUTE, bytes([1, 0, 0, 0, 0, 0]))
        self.assertEqual((self.keyboard.reports, self.mouse.reports), ([], []))
        self.now = 1.5
        self.assertTrue(self.emulator.tick())  # still counts as the hub talking
        self.now += firmware.SILENCE_S + 0.1
        self.assertFalse(self.emulator.tick())
        self.assertEqual((self.keyboard.reports, self.mouse.reports), ([], []))

    def test_status_flags(self):
        self.assertEqual(self.emulator.status_flags(True, True), firmware.STATUS_USB | firmware.STATUS_HUB)
        self.assertEqual(self.emulator.status_flags(False, False), 0)
        emulator = firmware.Emulator(Device(fail=True), Device(fail=True), lambda: self.now, Device())
        self.assertEqual(emulator.status_flags(False, True),
                         firmware.STATUS_HUB | firmware.STATUS_SEND_FAILED | firmware.STATUS_ABSOLUTE)
        emulator.keyboard.fail = False
        emulator.handle(firmware.KEYBOARD, bytes(8))
        self.assertFalse(emulator.status_flags(True, True) & firmware.STATUS_SEND_FAILED)


class StatusTest(unittest.TestCase):
    def test_status_frame_layout(self):
        self.assertEqual(firmware.FIRMWARE_VERSION, (1, 1))  # the status/capability contract under test
        status = firmware.encode_status(0x1FE, firmware.STATUS_USB | firmware.STATUS_HUB, 0x02, 70000)
        self.assertEqual(len(status), firmware.STATUS_LENGTH + 4)
        self.assertEqual(status[:3], bytes([0xA5, firmware.STATUS, firmware.STATUS_LENGTH]))
        self.assertEqual(status[3:-1], bytes([0xFE, 0x03, 0x02, *firmware.FIRMWARE_VERSION, 0xFF, 0xFF, 0]))
        self.assertEqual(status[-1], firmware.crc8(status[1:-1]))
        self.assertEqual(firmware.encode_status(0, 0, 0, 0x0102)[8:10], bytes([0x02, 0x01]))  # little-endian
        self.assertEqual(firmware.STATUS & 0x80, 0x80)  # emulator -> hub types have the top bit set
        self.assertNotIn(firmware.STATUS, firmware.PAYLOAD_LENGTH)

    def test_heartbeat_and_changes(self):
        now = [0.0]
        reporter = firmware.StatusReporter(lambda: now[0])
        sent = []

        def poll(flags=3, leds=0, errors=0):
            frame = reporter.poll(flags, leds, errors)
            if frame:
                sent.append(frame)
            return frame

        self.assertIsNotNone(poll())  # the first one goes at once
        now[0] = 0.2
        self.assertIsNone(poll(errors=5))  # an error count alone waits for the heartbeat
        now[0] = 0.5
        self.assertIsNotNone(poll(errors=5))
        now[0] = 0.52
        self.assertIsNone(poll(leds=2))  # Caps Lock, but within the minimum gap
        now[0] = 0.56
        self.assertIsNotNone(poll(leds=2))  # reported without waiting for the heartbeat
        now[0] = 0.9
        self.assertIsNone(poll(leds=2))
        self.assertEqual([frame[3] for frame in sent], [0, 1, 2])  # sequence
        self.assertEqual(sent[2][5], 2)

        for _ in range(600):  # the sequence wraps
            now[0] += firmware.STATUS_INTERVAL_S
            poll(leds=2)
        self.assertEqual(sent[-1][3], (len(sent) - 1) & 0xFF)

    def test_lock_leds_follow_the_last_output_report(self):
        class CircuitPython8Keyboard:
            def __init__(self):
                self.pending = []

            def get_last_received_report(self):
                return self.pending.pop(0) if self.pending else None

        keyboard = CircuitPython8Keyboard()
        self.assertEqual(firmware.read_leds(keyboard, 0), 0)
        keyboard.pending.append(b"\x03")
        self.assertEqual(firmware.read_leds(keyboard, 0), 3)
        self.assertEqual(firmware.read_leds(keyboard, 3), 3)  # nothing new: keep the last
        keyboard.pending.append(b"\x00")
        self.assertEqual(firmware.read_leds(keyboard, 3), 0)

        older = types.SimpleNamespace(last_received_report=b"\x04")
        self.assertEqual(firmware.read_leds(older, 0), 4)
        self.assertEqual(firmware.read_leds(types.SimpleNamespace(last_received_report=None), 1), 1)


class BootConfigurationTest(unittest.TestCase):
    """boot.py, run against stand-ins for the CircuitPython modules."""

    def load_boot(self):
        enabled = {}

        class HidDevice:
            KEYBOARD = "keyboard"
            MOUSE = "mouse"

            def __init__(self, **options):
                self.options = options

        def enable(devices, boot_device=0):
            enabled.update(devices=devices, boot_device=boot_device)

        pin = types.SimpleNamespace(value=True, switch_to_input=lambda pull=None: None)
        modules = {
            "board": types.SimpleNamespace(GP15=15),
            "digitalio": types.SimpleNamespace(DigitalInOut=lambda _: pin, Pull=types.SimpleNamespace(UP=1)),
            "storage": types.SimpleNamespace(disable_usb_drive=lambda: None),
            "usb_cdc": types.SimpleNamespace(disable=lambda: None),
            "usb_hid": types.SimpleNamespace(Device=HidDevice, enable=enable),
            "usb_midi": types.SimpleNamespace(disable=lambda: None),
        }
        with mock.patch.dict(sys.modules, modules):
            boot_spec = importlib.util.spec_from_file_location("pico_hid_boot", FIRMWARE / "boot.py")
            boot = importlib.util.module_from_spec(boot_spec)
            boot_spec.loader.exec_module(boot)
        return boot, enabled

    def test_keyboard_first_then_relative_then_absolute_pointer(self):
        boot, enabled = self.load_boot()
        self.assertTrue(boot.ABSOLUTE_POINTER)
        devices = enabled["devices"]
        self.assertEqual(enabled["boot_device"], 1)
        self.assertEqual(devices[:2], ("keyboard", "mouse"))  # code.py relies on this order
        options = devices[2].options
        self.assertEqual((options["usage_page"], options["usage"]), (0x01, 0x02))
        self.assertEqual((options["report_ids"], options["in_report_lengths"]), ((4,), (6,)))

    def test_absolute_descriptor_matches_the_frame(self):
        boot, enabled = self.load_boot()
        descriptor = enabled["devices"][2].options["report_descriptor"]
        report_size = report_count = report_id = 0
        input_bits = depth = 0
        index = 0
        while index < len(descriptor):
            prefix = descriptor[index]
            size = (0, 1, 2, 4)[prefix & 0x03]
            data = int.from_bytes(descriptor[index + 1:index + 1 + size], "little")
            kind, tag = (prefix >> 2) & 0x03, prefix >> 4
            if kind == 1 and tag == 7:
                report_size = data
            elif kind == 1 and tag == 9:
                report_count = data
            elif kind == 1 and tag == 8:
                report_id = data
            elif kind == 0 and tag == 8:  # Input
                input_bits += report_size * report_count
            elif kind == 0 and tag == 10:  # Collection
                depth += 1
            elif kind == 0 and tag == 12:  # End Collection
                depth -= 1
            index += 1 + size
        self.assertEqual(index, len(descriptor))
        self.assertEqual(depth, 0)
        self.assertEqual(report_id, 4)
        self.assertEqual(input_bits, 8 * firmware.PAYLOAD_LENGTH[firmware.MOUSE_ABSOLUTE])


if __name__ == "__main__":
    unittest.main()
