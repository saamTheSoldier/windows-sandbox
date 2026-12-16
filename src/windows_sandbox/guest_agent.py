"""QEMU guest agent (org.qemu.guest_agent.0) client over libvirt.

Commands run as SYSTEM inside the guest. This module is only reachable through
the explicit operations of the CLI and the MCP server: it is never exposed as a
raw passthrough.
"""
from __future__ import annotations

import base64
import html
import json
import re
import time

import libvirt
import libvirt_qemu

from .errors import WinVMError
from .libvirt_client import LibvirtClient

POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
PS_PRELUDE = ("$ProgressPreference='SilentlyContinue';$ErrorActionPreference='Stop';"
              "[Console]::OutputEncoding=[Text.Encoding]::UTF8;")
CHUNK = 48 * 1024
MAX_OUTPUT = 8 * 1024 * 1024


def clean_clixml(text: str) -> str:
    """powershell.exe reports errors as CLIXML when its output is redirected; make it plain text."""
    if not text.startswith("#< CLIXML"):
        return text
    parts = re.findall(r'<S S="Error">(.*?)</S>', text, re.S)
    out = "".join(html.unescape(p) for p in parts)
    return re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m.group(1), 16)), out)


class GuestAgent:
    def __init__(self, lv: LibvirtClient):
        self.lv = lv

    # -- transport
    def command(self, execute: str, arguments: dict | None = None, timeout: int = 10, retries: int = 2):
        msg = {"execute": execute}
        if arguments is not None:
            msg["arguments"] = arguments
        dom = self.lv.require_running()
        last = None
        for attempt in range(retries + 1):
            try:
                raw = libvirt_qemu.qemuAgentCommand(dom, json.dumps(msg), timeout, 0)
                return json.loads(raw).get("return")
            except libvirt.libvirtError as e:
                last = e
                text = str(e)
                transient = any(s in text for s in ("not connected", "not responding", "timed out",
                                                    "Guest agent is not", "resync"))
                if not transient or attempt == retries:
                    break
                time.sleep(1.5 * (attempt + 1))
        raise WinVMError("guest_agent", f"{execute} failed: {last}")

    def ping(self) -> bool:
        try:
            self.command("guest-ping", timeout=5, retries=0)
            return True
        except WinVMError:
            return False

    def wait_ready(self, timeout: int = 600) -> float:
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if self.lv.is_running() and self.ping():
                return round(time.monotonic() - t0, 1)
            time.sleep(3)
        raise WinVMError("guest_agent_timeout", f"guest agent did not answer within {timeout}s")

    def osinfo(self) -> dict:
        return self.command("guest-get-osinfo")

    # -- process execution
    def exec(self, path: str, args: list[str], timeout: int = 120, input_data: bytes | None = None) -> dict:
        a: dict = {"path": path, "arg": args, "capture-output": True}
        if input_data is not None:
            a["input-data"] = base64.b64encode(input_data).decode()
        t0 = time.monotonic()
        pid = self.command("guest-exec", a)["pid"]
        delay = 0.05
        while True:
            st = self.command("guest-exec-status", {"pid": pid})
            if st.get("exited"):
                break
            if time.monotonic() - t0 > timeout:
                self._kill(pid)
                raise WinVMError("exec_timeout", f"guest command exceeded {timeout}s and was terminated",
                                 details={"pid": pid})
            time.sleep(delay)
            delay = min(delay * 1.5, 0.5)
        out = base64.b64decode(st.get("out-data", "")) if st.get("out-data") else b""
        err = base64.b64decode(st.get("err-data", "")) if st.get("err-data") else b""
        return {
            "exit_code": st.get("exitcode", st.get("signal", -1)),
            "stdout": out[:MAX_OUTPUT].decode("utf-8", errors="replace"),
            "stderr": clean_clixml(err[:MAX_OUTPUT].decode("utf-8", errors="replace")),
            "truncated": bool(st.get("out-truncated") or st.get("err-truncated") or len(out) > MAX_OUTPUT),
            "seconds": round(time.monotonic() - t0, 3),
        }

    def _kill(self, pid: int) -> None:
        try:
            self.command("guest-exec", {"path": r"C:\Windows\System32\taskkill.exe",
                                        "arg": ["/PID", str(pid), "/T", "/F"]})
        except WinVMError:
            pass

    def powershell(self, script: str, timeout: int = 120) -> dict:
        """Run a PowerShell script as SYSTEM. The script travels as -EncodedCommand
        (UTF-16LE Base64), so no quoting or interpolation happens on the way."""
        full = PS_PRELUDE + script
        enc = base64.b64encode(full.encode("utf-16-le")).decode()
        if len(enc) > 30000:
            # Too long for a command line: send it on stdin instead.
            return self.exec(POWERSHELL, ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                          "-Command", "-"], timeout, input_data=full.encode("utf-8"))
        return self.exec(POWERSHELL, ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                      "-EncodedCommand", enc], timeout)

    def powershell_json(self, script: str, timeout: int = 120):
        r = self.powershell(script + " | ConvertTo-Json -Depth 6 -Compress", timeout)
        if r["exit_code"] != 0:
            raise WinVMError("guest_command_failed", "PowerShell command failed",
                             details={"exit_code": r["exit_code"], "stderr": r["stderr"][-4000:]})
        txt = r["stdout"].strip()
        return json.loads(txt) if txt else None

    # -- files
    def write_file(self, guest_path: str, data: bytes) -> dict:
        t0 = time.monotonic()
        h = self.command("guest-file-open", {"path": guest_path, "mode": "wb"})
        try:
            for i in range(0, len(data), CHUNK):
                self.command("guest-file-write",
                             {"handle": h, "buf-b64": base64.b64encode(data[i:i + CHUNK]).decode()}, timeout=30)
        finally:
            self.command("guest-file-close", {"handle": h})
        return {"path": guest_path, "bytes": len(data), "seconds": round(time.monotonic() - t0, 3)}

    def read_file(self, guest_path: str, max_bytes: int) -> bytes:
        h = self.command("guest-file-open", {"path": guest_path, "mode": "rb"})
        out = bytearray()
        try:
            while True:
                r = self.command("guest-file-read", {"handle": h, "count": 1 << 20}, timeout=30)
                out += base64.b64decode(r.get("buf-b64", ""))
                if len(out) > max_bytes:
                    raise WinVMError("file_too_large", f"guest file exceeds {max_bytes} bytes")
                if r.get("eof") or not r.get("count"):
                    break
        finally:
            self.command("guest-file-close", {"handle": h})
        return bytes(out)

    def set_password(self, user: str, password: str) -> None:
        self.command("guest-set-user-password",
                     {"username": user, "password": base64.b64encode(password.encode()).decode(), "crypted": False})
