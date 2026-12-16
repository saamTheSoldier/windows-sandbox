"""Host side of the GUI worker queue.

Requests are written into the worker's inbox through the QEMU guest agent (the
inbox is writable only by SYSTEM and Administrators); responses are read back
from the outbox. Everything the worker returns is untrusted guest data.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from .errors import WinVMError
from .guest_agent import GuestAgent

INBOX = r"C:\ProgramData\WinSandbox\gui\inbox"
OUTBOX = r"C:\ProgramData\WinSandbox\gui\outbox"


class GUIClient:
    def __init__(self, ga: GuestAgent):
        self.ga = ga

    def request(self, action: str, timeout: float = 30, **params) -> dict:
        rid = uuid.uuid4().hex
        req = {"action": action, **params}
        self.ga.write_file(f"{INBOX}\\{rid}.json", json.dumps(req).encode())
        t0 = time.monotonic()
        resp_path = f"{OUTBOX}\\{rid}.json"
        delay = 0.05
        try:
            while time.monotonic() - t0 < timeout:
                try:
                    data = self.ga.read_file(resp_path, 16 * 1024 * 1024)
                    resp = json.loads(data.decode("utf-8"))
                    break
                except (WinVMError, ValueError):
                    time.sleep(delay)
                    delay = min(delay * 1.5, 0.4)
            else:
                raise WinVMError("gui_timeout",
                                 "GUI worker did not answer: is the automation user signed in? (winvm login)")
        finally:
            self._cleanup(rid)
        resp["latency_s"] = round(time.monotonic() - t0, 3)
        if not resp.get("ok"):
            raise WinVMError("gui_action_failed", str(resp.get("error"))[:2000])
        return resp

    def _cleanup(self, rid: str) -> None:
        script = (f"Remove-Item -LiteralPath '{INBOX}\\{rid}.json','{OUTBOX}\\{rid}.json',"
                  f"'{OUTBOX}\\{rid}.png' -Force -ErrorAction SilentlyContinue")
        try:
            self.ga.powershell(script, timeout=20)
        except WinVMError:
            pass

    def screenshot(self, dest: Path, timeout: float = 30) -> dict:
        rid = uuid.uuid4().hex
        self.ga.write_file(f"{INBOX}\\{rid}.json", json.dumps({"action": "screenshot"}).encode())
        t0 = time.monotonic()
        try:
            while time.monotonic() - t0 < timeout:
                try:
                    resp = json.loads(self.ga.read_file(f"{OUTBOX}\\{rid}.json", 1 << 20))
                    break
                except (WinVMError, ValueError):
                    time.sleep(0.1)
            else:
                raise WinVMError("gui_timeout", "GUI worker did not answer")
            if not resp.get("ok"):
                raise WinVMError("gui_action_failed", str(resp.get("error")))
            png = self.ga.read_file(f"{OUTBOX}\\{rid}.png", 64 * 1024 * 1024)
            if not png.startswith(b"\x89PNG"):
                raise WinVMError("gui_bad_screenshot", "worker returned something that is not a PNG")
            dest.write_bytes(png)
        finally:
            self._cleanup(rid)
        return {"path": str(dest), "bytes": len(png), "seconds": round(time.monotonic() - t0, 3)}
