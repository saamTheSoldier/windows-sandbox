#!/usr/bin/env python3
"""Microphone end-to-end test: the laptop plays a tone through its speakers
while Windows records 6 s from its default microphone (tests/guest/record_mic.ps1,
run in the signed-in desktop). The recording is downloaded and the tone is looked
for. Needs `winvm mic on` and an open display window (winvm rdp or winvm viewer),
because the microphone reaches Windows through that window.

Usage: mic_test.py [HZ]      prints JSON, exit 0 when the tone is detected.
Note: the tone is audible.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from windows_sandbox.ops import Sandbox  # noqa: E402


def main() -> int:
    hz = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    sb = Sandbox()
    with tempfile.TemporaryDirectory() as td:
        tone = Path(td) / "tone.wav"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"sine=frequency={hz}:duration=5", "-af", "volume=0.6", str(tone)], check=True)
        res: dict = {}
        t = threading.Thread(target=lambda: res.update(
            sb.run_in_desktop((ROOT / "tests/guest/record_mic.ps1").read_text(), timeout=60)))
        t.start()
        time.sleep(9)  # task start-up (~6-8 s) before recording begins
        subprocess.run(["pw-play", str(tone)], check=False)
        t.join()
        out = {"record": res.get("untrusted_guest_data", {}).get("output", "").strip(), "exit": res.get("exit_code")}
        if res.get("exit_code") != 0:
            print(json.dumps(out))
            return 1
        d = sb.download("mic-test.wav")
        a = subprocess.run([sys.executable, str(ROOT / "tests/audio_analyze.py"), d["saved_to"], str(hz)],
                           capture_output=True, text=True)
        out["analysis"] = json.loads(a.stdout)
        out["file"] = d["saved_to"]
        print(json.dumps(out))
        return 0 if out["analysis"]["tone_detected"] else 1


if __name__ == "__main__":
    sys.exit(main())
