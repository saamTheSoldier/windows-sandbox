"""Hypervisor-level input and inspection through libvirt's QMP passthrough.

QMP is reached only through libvirtd's private monitor socket (no TCP port).
Using qemuMonitorCommand marks the domain "custom-monitor" tainted in libvirt's
log; that is informational only. Keys go through virDomainSendKey where possible.
"""
from __future__ import annotations

import json
import time

import libvirt
import libvirt_qemu

from .errors import WinVMError
from .libvirt_client import LibvirtClient

# US layout: character -> (qcode, shift)
_SHIFTED = {'!': '1', '@': '2', '#': '3', '$': '4', '%': '5', '^': '6', '&': '7', '*': '8', '(': '9', ')': '0',
            '_': 'minus', '+': 'equal', '{': 'bracket_left', '}': 'bracket_right', '|': 'backslash',
            ':': 'semicolon', '"': 'apostrophe', '~': 'grave_accent', '<': 'comma', '>': 'dot', '?': 'slash'}
_PLAIN = {'-': 'minus', '=': 'equal', '[': 'bracket_left', ']': 'bracket_right', '\\': 'backslash',
          ';': 'semicolon', "'": 'apostrophe', '`': 'grave_accent', ',': 'comma', '.': 'dot', '/': 'slash',
          ' ': 'spc', '\n': 'ret', '\t': 'tab'}
NAMED = {'CTRL': 'ctrl', 'CONTROL': 'ctrl', 'ALT': 'alt', 'SHIFT': 'shift', 'WIN': 'meta_l', 'META': 'meta_l',
         'ENTER': 'ret', 'RETURN': 'ret', 'ESC': 'esc', 'ESCAPE': 'esc', 'TAB': 'tab', 'SPACE': 'spc',
         'BACKSPACE': 'backspace', 'DEL': 'delete', 'DELETE': 'delete', 'UP': 'up', 'DOWN': 'down',
         'LEFT': 'left', 'RIGHT': 'right', 'HOME': 'home', 'END': 'end', 'PGUP': 'pgup', 'PGDN': 'pgdn',
         'INSERT': 'insert', **{f'F{i}': f'f{i}' for i in range(1, 13)}}


def char_to_qcode(ch: str) -> tuple[str, bool]:
    if ch.isascii() and ch.isalpha():
        return ch.lower(), ch.isupper()
    if ch.isascii() and ch.isdigit():
        return ch, False
    if ch in _PLAIN:
        return _PLAIN[ch], False
    if ch in _SHIFTED:
        return _SHIFTED[ch], True
    raise WinVMError("unsupported_char", f"character {ch!r} cannot be typed over QMP (US layout, ASCII only)")


def parse_combo(combo: str) -> list[str]:
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    if not parts or len(parts) > 5:
        raise WinVMError("bad_keys", "key combination must look like CTRL+L or ALT+F4")
    out = []
    for p in parts:
        up = p.upper()
        if up in NAMED:
            out.append(NAMED[up])
        elif len(p) == 1:
            out.append(char_to_qcode(p)[0])
        else:
            raise WinVMError("bad_keys", f"unknown key {p!r}")
    return out


class QMPClient:
    def __init__(self, lv: LibvirtClient):
        self.lv = lv

    def command(self, execute: str, arguments: dict | None = None):
        msg = {"execute": execute}
        if arguments:
            msg["arguments"] = arguments
        d = self.lv.require_running()
        try:
            r = json.loads(libvirt_qemu.qemuMonitorCommand(d, json.dumps(msg), 0))
        except libvirt.libvirtError as e:
            raise WinVMError("qmp", f"{execute} failed: {e}") from e
        if "error" in r:
            raise WinVMError("qmp", f"{execute}: {r['error'].get('desc')}")
        return r.get("return")

    # -- inspection
    def status(self) -> dict:
        return self.command("query-status")

    def hardware(self) -> dict:
        return {
            "status": self.command("query-status"),
            "kvm": self.command("query-kvm"),
            "cpus": len(self.command("query-cpus-fast")),
            "machine": self.command("query-target"),
            "balloon": self.command("query-balloon"),
            "mice": self.command("query-mice"),
            "block": [{"device": b.get("qdev") or b.get("device"), "removable": b.get("removable"),
                       "file": (b.get("inserted") or {}).get("file")} for b in self.command("query-block")],
            "display": {"spice": self._safe("query-spice")},
        }

    def _safe(self, cmd: str):
        try:
            return self.command(cmd)
        except WinVMError as e:
            return {"error": e.message}

    # -- keyboard
    def send_qcodes(self, qcodes: list[str], hold_ms: int = 60) -> None:
        keys = [{"type": "qcode", "data": q} for q in qcodes]
        self.command("send-key", {"keys": keys, "hold-time": hold_ms})

    def press(self, combo: str) -> dict:
        q = parse_combo(combo)
        self.send_qcodes(q)
        return {"pressed": q}

    def type_text(self, text: str, delay: float = 0.02) -> dict:
        if len(text) > 2000:
            raise WinVMError("too_long", "text longer than 2000 characters")
        seq = [char_to_qcode(c) for c in text]  # validate everything before typing anything
        for q, shift in seq:
            self.send_qcodes(["shift", q] if shift else [q], hold_ms=30)
            time.sleep(delay)
        return {"typed_chars": len(text)}

    # -- pointer (absolute, through the virtio tablet)
    def click(self, x: int, y: int, width: int, height: int, button: str = "left", clicks: int = 1) -> dict:
        if button not in ("left", "right", "middle"):
            raise WinVMError("bad_button", "button must be left, right or middle")
        if not (0 <= x < width and 0 <= y < height):
            raise WinVMError("out_of_bounds", f"({x},{y}) is outside the {width}x{height} screen")
        ax = int(x * 32767 / max(1, width - 1))
        ay = int(y * 32767 / max(1, height - 1))
        move = [{"type": "abs", "data": {"axis": "x", "value": ax}},
                {"type": "abs", "data": {"axis": "y", "value": ay}}]
        self.command("input-send-event", {"events": move})
        time.sleep(0.05)
        for _ in range(max(1, min(clicks, 3))):
            for down in (True, False):
                self.command("input-send-event",
                             {"events": [{"type": "btn", "data": {"down": down, "button": button}}]})
                time.sleep(0.04)
        return {"clicked": [x, y], "button": button}
