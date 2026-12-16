"""windows-sandbox GUI automation worker.

Runs as the restricted local user in that user's interactive desktop session
(started by a logon scheduled task), because SSH and the guest agent run in
session 0 and cannot see or drive the desktop.

There is no network listener. Requests arrive as JSON files in INBOX, which only
SYSTEM and Administrators can write (the host writes them through the QEMU guest
agent). Responses go to OUTBOX. Only the fixed actions below exist; there is no
generic command execution.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path

BASE = Path(os.environ.get("WSB_WORKER_DIR", r"C:\ProgramData\WinSandbox"))
INBOX = BASE / "gui" / "inbox"
OUTBOX = BASE / "gui" / "outbox"
LOG = OUTBOX / "worker.log"  # the gui folder itself is read-only for this user
POLL = 0.1
ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")

LAUNCH = {
    "chrome": [r"C:\Program Files\Google\Chrome\Application\chrome.exe"],
    "firefox": [r"C:\Program Files\Mozilla Firefox\firefox.exe"],
    "vscode": [r"C:\Program Files\Microsoft VS Code\Code.exe"],
    "notepad": [r"C:\Windows\System32\notepad.exe"],
    "notepadpp": [r"C:\Program Files\Notepad++\notepad++.exe"],
    "explorer": [r"C:\Windows\explorer.exe", r"C:\Sandbox"],
    "pwsh": [r"C:\Program Files\PowerShell\7\pwsh.exe", "-NoLogo"],
    "powershell": [r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoLogo"],
    "cmd": [r"C:\Windows\System32\cmd.exe"],
    "terminal": ["wt.exe"],
    "taskmgr": [r"C:\Windows\System32\Taskmgr.exe"],
    "procexp": [r"C:\Tools\Sysinternals\procexp64.exe", "/accepteula"],
    "procmon": [r"C:\Tools\Sysinternals\Procmon64.exe", "/accepteula"],
    "tcpview": [r"C:\Tools\Sysinternals\tcpview64.exe", "/accepteula"],
    "nekobox": [r"C:\Tools\nekobox\nekobox.exe", "-appdata", r"C:\Tools\nekobox-data", "-tray"],
    "teams": [r"C:\Windows\explorer.exe", r"shell:AppsFolder\MSTeams_8wekyb3d8bbwe!MSTeams"],
    "autoruns": [r"C:\Tools\Sysinternals\Autoruns64.exe", "/accepteula"],
}
KEY_ALIASES = {"CTRL": "ctrl", "CONTROL": "ctrl", "ALT": "alt", "SHIFT": "shift", "WIN": "win",
               "ENTER": "enter", "RETURN": "enter", "ESC": "esc", "ESCAPE": "esc", "TAB": "tab",
               "SPACE": "space", "BACKSPACE": "backspace", "DEL": "delete", "DELETE": "delete",
               "UP": "up", "DOWN": "down", "LEFT": "left", "RIGHT": "right", "HOME": "home", "END": "end",
               "PGUP": "pageup", "PGDN": "pagedown", "PAGEUP": "pageup", "PAGEDOWN": "pagedown"}


def log(msg: str) -> None:
    try:
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def _desktop():
    from pywinauto import Desktop
    return Desktop(backend="uia")


def _win_info(w) -> dict:
    r = w.rectangle()
    try:
        pid = w.process_id()
    except Exception:
        pid = None
    return {"handle": w.handle, "title": w.window_text(), "class": w.class_name(), "pid": pid,
            "rect": [r.left, r.top, r.right, r.bottom], "visible": w.is_visible()}


def _find_window(handle=None, title=None):
    d = _desktop()
    for w in d.windows():
        if handle is not None and w.handle == int(handle):
            return w
        if title is not None and title.lower() in (w.window_text() or "").lower():
            return w
    raise LookupError("window not found")


def act_windows(_: dict) -> dict:
    import ctypes
    fg = ctypes.windll.user32.GetForegroundWindow()
    wins = [_win_info(w) | {"foreground": w.handle == fg} for w in _desktop().windows()
            if w.window_text() or w.is_visible()]
    return {"windows": wins}


def act_ui_tree(req: dict) -> dict:
    max_depth = max(1, min(int(req.get("depth", 3)), 8))
    max_nodes = max(10, min(int(req.get("max_nodes", 400)), 3000))
    w = _find_window(req.get("handle"), req.get("title")) if (req.get("handle") or req.get("title")) else None
    if w is None:
        import ctypes
        fg = ctypes.windll.user32.GetForegroundWindow()
        w = _find_window(handle=fg)
    count = 0

    def walk(el, depth):
        nonlocal count
        count += 1
        info = el.element_info
        r = info.rectangle
        node = {"name": info.name, "control_type": info.control_type, "automation_id": info.automation_id,
                "class": info.class_name, "rect": [r.left, r.top, r.right, r.bottom]}
        if depth < max_depth and count < max_nodes:
            kids = []
            for c in el.children():
                if count >= max_nodes:
                    break
                kids.append(walk(c, depth + 1))
            if kids:
                node["children"] = kids
        return node

    return {"window": _win_info(w), "tree": walk(w, 0), "nodes": count, "truncated": count >= max_nodes}


def act_click(req: dict) -> dict:
    import pyautogui
    button = req.get("button", "left")
    if button not in ("left", "right", "middle"):
        raise ValueError("bad button")
    clicks = max(1, min(int(req.get("clicks", 1)), 3))
    if "x" in req:
        x, y = int(req["x"]), int(req["y"])
        pyautogui.click(x, y, clicks=clicks, button=button)
        return {"clicked": [x, y]}
    w = _find_window(req.get("handle"), req.get("title"))
    crit = {k: req[k] for k in ("name", "automation_id", "control_type") if req.get(k)}
    if not crit:
        raise ValueError("x/y or an element selector is required")
    kw = {"title" if k == "name" else ("auto_id" if k == "automation_id" else k): v for k, v in crit.items()}
    spec = _desktop().window(handle=w.handle)
    el = spec.child_window(**kw).wrapper_object()
    r = el.rectangle()
    cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
    spec.set_focus()
    pyautogui.click(cx, cy, clicks=clicks, button=button)
    return {"clicked": [cx, cy], "element": crit}


def act_type(req: dict) -> dict:
    text = str(req.get("text", ""))
    if len(text) > 10000:
        raise ValueError("text too long")
    from pywinauto import keyboard
    # Escape pywinauto's special characters so the text is typed literally.
    esc = re.sub(r"([{}+^%~()\[\]])", r"{\1}", text)
    keyboard.send_keys(esc, with_spaces=True, with_tabs=True, with_newlines=True, pause=0.01)
    return {"typed_chars": len(text)}


def act_press(req: dict) -> dict:
    import pyautogui
    combo = str(req.get("keys", ""))
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    if not parts or len(parts) > 5:
        raise ValueError("keys must look like CTRL+L")
    keys = []
    for p in parts:
        k = KEY_ALIASES.get(p.upper(), p.lower())
        if k not in pyautogui.KEYBOARD_KEYS:
            raise ValueError(f"unknown key {p!r}")
        keys.append(k)
    pyautogui.hotkey(*keys)
    return {"pressed": keys}


def act_launch(req: dict) -> dict:
    app = str(req.get("app", ""))
    if app not in LAUNCH:
        raise ValueError(f"unknown app {app!r}; allowed: {sorted(LAUNCH)}")
    p = subprocess.Popen(LAUNCH[app], close_fds=True)
    return {"launched": app, "pid": p.pid}


def act_close(req: dict) -> dict:
    w = _find_window(req.get("handle"), req.get("title"))
    info = _win_info(w)
    w.close()
    return {"closed": info}


def act_focus(req: dict) -> dict:
    w = _find_window(req.get("handle"), req.get("title"))
    _desktop().window(handle=w.handle).set_focus()
    return {"focused": _win_info(w)}


def act_screenshot(req: dict) -> dict:
    import pyautogui
    out = OUTBOX / f"{req['id']}.png"
    pyautogui.screenshot().save(out)
    return {"file": str(out)}


def act_ping(_: dict) -> dict:
    import ctypes
    sid = ctypes.c_ulong()
    ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
    return {"pong": True, "user": os.environ.get("USERNAME"), "session": sid.value, "pid": os.getpid()}


ACTIONS = {"ping": act_ping, "windows": act_windows, "ui_tree": act_ui_tree, "click": act_click,
           "type": act_type, "press": act_press, "launch": act_launch, "close": act_close,
           "focus": act_focus, "screenshot": act_screenshot}


def handle(path: Path) -> None:
    rid = path.stem
    if not ID_RE.fullmatch(rid):
        path.unlink(missing_ok=True)
        return
    t0 = time.monotonic()
    try:
        req = json.loads(path.read_text(encoding="utf-8"))
        req["id"] = rid
        fn = ACTIONS.get(req.get("action"))
        if fn is None:
            raise ValueError(f"unknown action {req.get('action')!r}")
        res = {"ok": True, "result": fn(req)}
    except Exception as e:
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        log(f"{rid} error {traceback.format_exc(limit=3)}")
    res["seconds"] = round(time.monotonic() - t0, 3)
    tmp = OUTBOX / f"{rid}.tmp"
    tmp.write_text(json.dumps(res), encoding="utf-8")
    os.replace(tmp, OUTBOX / f"{rid}.json")
    try:
        path.unlink()
    except OSError:
        pass  # the inbox is read-only for this user; the host removes the request


def main() -> int:
    import pyautogui
    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.02
    OUTBOX.mkdir(parents=True, exist_ok=True)
    log(f"worker start pid={os.getpid()} user={os.environ.get('USERNAME')}")
    seen: set[str] = set()
    while True:
        try:
            for p in sorted(INBOX.glob("*.json")):
                if p.name in seen:
                    continue
                seen.add(p.name)
                handle(p)
            if len(seen) > 5000:
                seen = {p.name for p in INBOX.glob("*.json")}
        except Exception:
            log(traceback.format_exc(limit=3))
        time.sleep(POLL)


if __name__ == "__main__":
    sys.exit(main())
