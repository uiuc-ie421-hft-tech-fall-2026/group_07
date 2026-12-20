#!/usr/bin/env python3
"""Bounded level and spectrum measurements from the hub webcam's published audio."""

import cmath
from collections import deque
import json
import math
import os
from pathlib import Path
import select
import signal
import struct
import subprocess
import tempfile
import time


SAMPLE_RATE = 16000
FFT_SIZE = 512
BAND_COUNT = 64
BAND_HZ = SAMPLE_RATE // 2 // BAND_COUNT
HISTORY_SECONDS = 300
DB_FLOOR = -90.0
WINDOW = [0.5 - 0.5 * math.cos(2 * math.pi * i / (FFT_SIZE - 1)) for i in range(FFT_SIZE)]
FFT_BITS = FFT_SIZE.bit_length() - 1
ORDER = [int(format(i, f"0{FFT_BITS}b")[::-1], 2) for i in range(FFT_SIZE)]
TWIDDLES = {size: [cmath.exp(-2j * math.pi * i / size) for i in range(size // 2)]
            for size in (2, 4, 8, 16, 32, 64, 128, 256, FFT_SIZE)}
POWER_SCALE = (2.0 / sum(WINDOW)) ** 2


def dbfs(power):
    return max(DB_FLOOR, min(0.0, 10.0 * math.log10(max(power, 1e-12))))


def spectrum_power(samples):
    """Hann-windowed, one-sided FFT power, accumulated into equal-width Hz bands."""
    average = sum(samples) / FFT_SIZE
    values = [complex((samples[i] - average) * WINDOW[i], 0.0) for i in ORDER]
    for size, twiddles in TWIDDLES.items():
        half = size // 2
        for start in range(0, FFT_SIZE, size):
            for offset, twiddle in enumerate(twiddles):
                even = values[start + offset]
                odd = twiddle * values[start + offset + half]
                values[start + offset] = even + odd
                values[start + offset + half] = even - odd

    bands = [0.0] * BAND_COUNT
    for index in range(1, FFT_SIZE // 2):
        band = index * BAND_COUNT // (FFT_SIZE // 2)
        bands[band] += abs(values[index]) ** 2 * POWER_SCALE
    return bands


def measure(pcm):
    """One second of mono signed 16-bit PCM, converted to dBFS and band power."""
    if len(pcm) != SAMPLE_RATE * 2:
        raise ValueError("expected one second of PCM")
    samples = [sample / 32768.0 for sample in struct.unpack(f"<{SAMPLE_RATE}h", pcm)]
    rms = dbfs(sum(sample * sample for sample in samples) / len(samples))
    peak = dbfs(max(abs(sample) for sample in samples) ** 2)
    power = [0.0] * BAND_COUNT
    count = 0
    for start in range(0, len(samples) - FFT_SIZE + 1, FFT_SIZE):
        for band, value in enumerate(spectrum_power(samples[start:start + FFT_SIZE])):
            power[band] += value
        count += 1
    return round(rms, 1), round(peak, 1), [round(dbfs(value / count)) for value in power]


def publish(path, history, state, now):
    while history and history[0][0] <= now - HISTORY_SECONDS:
        history.popleft()
    data = {"updated_at": now, "status": state, "band_hz": BAND_HZ,
            "history_seconds": HISTORY_SECONDS, "samples": list(history)}
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".webcam-audio-", delete=False) as output:
            temporary = Path(output.name)
            json.dump(data, output, separators=(",", ":"), allow_nan=False)
        temporary.chmod(0o644)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_block(stream, timeout=6.0):
    """Read exactly one second of PCM or return an empty block on timeout/EOF."""
    data = bytearray()
    deadline = time.monotonic() + timeout
    while len(data) < SAMPLE_RATE * 2:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([stream], [], [], remaining)[0]:
            return b""
        chunk = os.read(stream.fileno(), SAMPLE_RATE * 2 - len(data))
        if not chunk:
            return b""
        data.extend(chunk)
    return bytes(data)


def stop_decoder(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    process.stdout.close()


def monitor(path):
    history = deque(maxlen=HISTORY_SECONDS)
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
               "-rtsp_transport", "tcp", "-timeout", "5000000",
               "-i", "rtsp://127.0.0.1:8554/webcam", "-map", "0:a:0", "-vn",
               "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "pipe:1"]
    try:
        while True:
            publish(path, history, "waiting", time.time())
            decoder = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                while pcm := read_block(decoder.stdout):
                    timestamp = time.time()
                    history.append([timestamp, *measure(pcm)])
                    publish(path, history, "live", timestamp)
            finally:
                stop_decoder(decoder)
            publish(path, history, "waiting", time.time())
            time.sleep(3)
    finally:
        path.unlink(missing_ok=True)


def interrupt(_signum, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    if os.environ.get("KVM_CAPTURE_MODE") == "webcam" and os.environ.get("KVM_AUDIO_DEVICE"):
        signal.signal(signal.SIGTERM, interrupt)
        try:
            monitor(Path(os.environ.get("KVM_WEBCAM_AUDIO_HISTORY", "/run/kvm/webcam_audio.json")))
        except KeyboardInterrupt:
            pass
