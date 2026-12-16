#!/usr/bin/env python3
"""Measure a test tone in a WAV file: RMS level and the Goertzel power at the
tone frequency compared with nearby frequencies. Usage: audio_analyze.py file.wav HZ"""
import json
import math
import struct
import sys
import wave


def goertzel(x, rate, f):
    k = 2 * math.cos(2 * math.pi * f / rate)
    s1 = s2 = 0.0
    for v in x:
        s1, s2 = v + k * s1 - s2, s1
    return (s1 * s1 + s2 * s2 - k * s1 * s2) / max(len(x), 1) ** 2


def main():
    path, hz = sys.argv[1], float(sys.argv[2])
    with wave.open(path) as w:
        ch, sw, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    if sw == 2:
        vals = struct.unpack(f"<{len(raw)//2}h", raw); scale = 32768.0
    elif sw == 4:
        vals = struct.unpack(f"<{len(raw)//4}i", raw); scale = 2147483648.0
    else:
        vals = [b - 128 for b in raw]; scale = 128.0
    mono = [vals[i] / scale for i in range(0, len(vals), ch)]
    # strongest 1-second window
    win = rate
    best = max(range(0, max(1, len(mono) - win), win // 4), key=lambda i: sum(v * v for v in mono[i:i + win]))
    seg = mono[best:best + win]
    rms = math.sqrt(sum(v * v for v in seg) / max(len(seg), 1))
    p = goertzel(seg, rate, hz)
    ref = [goertzel(seg, rate, hz * m) for m in (0.71, 0.83, 1.19, 1.37)]
    ratio = p / (sum(ref) / len(ref) + 1e-20)
    print(json.dumps({"rate": rate, "channels": ch, "seconds": round(n / rate, 2), "rms_dbfs":
                      round(20 * math.log10(rms + 1e-12), 1), "tone_hz": hz, "tone_to_neighbours": round(ratio, 1),
                      "tone_detected": ratio > 20 and rms > 1e-4}))


main()
