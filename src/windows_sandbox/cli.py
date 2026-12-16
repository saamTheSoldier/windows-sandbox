"""winvm: control the windows-sandbox VM from the host.

Exit codes: 0 success, 1 operation failed, 2 usage error, 3 refused by a safety check.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import time

from . import config as config_mod
from .errors import WinVMError
from .security import SecurityError

log = logging.getLogger("winvm")


def _setup_logging(cfg) -> None:
    cfg.log_dir.mkdir(parents=True, exist_ok=True)
    h = logging.FileHandler(cfg.log_dir / "winvm.log")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)
    log.setLevel(logging.INFO)


def _human(obj, indent: int = 0) -> str:
    pad = "  " * indent
    if isinstance(obj, dict):
        lines = []
        for k, v in obj.items():
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{pad}{k}:")
                lines.append(_human(v, indent + 1))
            else:
                lines.append(f"{pad}{k}: {v}")
        return "\n".join(lines)
    if isinstance(obj, list):
        return "\n".join(f"{pad}- " + _human(i, indent + 1).lstrip() for i in obj)
    return f"{pad}{obj}"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="winvm", description="Control the windows-sandbox VM")
    p.add_argument("--json", action="store_true", help="machine-readable JSON output")
    p.add_argument("--vm", help="libvirt domain name (default from config)")
    p.add_argument("--uri", help="libvirt connection URI (default qemu:///system)")
    p.add_argument("--config", help="path to sandbox.toml")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def add(name, help_, **kw):
        return sub.add_parser(name, help=help_, **kw)

    s = add("status", "VM state, resources and host memory")
    s = add("start", "start the VM (checks host memory first)")
    s.add_argument("--force-memory", action="store_true", help="start even if host memory is low")
    s.add_argument("--no-wait", action="store_true", help="do not wait for the guest agent")
    s = add("shutdown", "graceful shutdown (guest agent, then ACPI)")
    s.add_argument("--timeout", type=int, default=180)
    s = add("force-off", "hard power-off (may lose guest data)")
    s.add_argument("--yes", action="store_true", required=True)
    add("reboot", "graceful reboot")
    s = add("screenshot", "save the guest display as PNG")
    s.add_argument("name", nargs="?")
    add("viewer", "open the SPICE console window (clipboard and USB sharing disabled)")
    s = add("rdp", "open the fast Remote Desktop window")
    s.add_argument("--fullscreen", action="store_true")
    s.add_argument("--setup", action="store_true", help="(re)apply the RDP configuration inside Windows")
    s = add("clipboard", "show or switch bidirectional clipboard sharing in Remote Desktop")
    s.add_argument("mode", nargs="?", choices=["on", "off"])
    s = add("net", "show or switch the guest network mode")
    s.add_argument("mode", nargs="?", choices=["online", "offline"])
    s = add("camera", "show, attach (on) or detach (off) the laptop webcam")
    s.add_argument("mode", nargs="?", choices=["on", "off"])
    s = add("mic", "show or switch microphone input (needs a VM restart; sound output is always on)")
    s.add_argument("mode", nargs="?", choices=["on", "off"])
    s.add_argument("--yes", action="store_true", help="allow the clean shutdown and start a running VM needs")
    add("hardware", "virtual hardware via QMP")
    add("health", "quick end-to-end health check")
    add("diagnose", "host and VM configuration checks")
    s = add("metrics", "measure resource use and latencies")
    s.add_argument("--sample", type=int, default=10)
    add("login", "sign the automation user in at the console")
    s = add("exec", "run PowerShell in the guest")
    s.add_argument("command")
    s.add_argument("--system", action="store_true", help="run as SYSTEM via the guest agent")
    s.add_argument("--desktop", action="store_true",
                   help="run as the restricted user inside the signed-in desktop (sound, mic, camera, UI)")
    s.add_argument("--timeout", type=int, default=120)
    s = add("upload", "copy a file from artifacts/transfer/upload into C:\\Sandbox")
    s.add_argument("file")
    s.add_argument("--as", dest="as_name")
    s = add("download", "copy a file from C:\\Sandbox into artifacts/transfer/download")
    s.add_argument("guest_path")
    add("processes", "list guest processes")
    s = add("logs", "read a known guest log")
    s.add_argument("name")
    s.add_argument("--lines", type=int, default=200)
    add("windows", "list desktop windows")
    s = add("ui-tree", "UI Automation tree of a window")
    s.add_argument("--title")
    s.add_argument("--depth", type=int, default=3)
    s.add_argument("--max-nodes", type=int, default=400)
    s = add("click", "click at screen coordinates")
    s.add_argument("x", type=int)
    s.add_argument("y", type=int)
    s.add_argument("--button", default="left", choices=["left", "right", "middle"])
    s.add_argument("--clicks", type=int, default=1)
    s.add_argument("--via", default="auto", choices=["auto", "worker", "qmp"])
    s = add("click-element", "click a UI element by name or automation id")
    s.add_argument("--title", required=True)
    s.add_argument("--name")
    s.add_argument("--automation-id")
    s.add_argument("--control-type")
    s = add("type", "type text into the focused window")
    s.add_argument("text")
    s.add_argument("--via", default="auto", choices=["auto", "worker", "qmp"])
    s = add("press", "press a key combination, e.g. CTRL+L")
    s.add_argument("keys")
    s.add_argument("--via", default="auto", choices=["auto", "worker", "qmp"])
    s = add("launch", "launch an allow-listed application")
    s.add_argument("app")
    s = add("close", "close a window by title")
    s.add_argument("title")
    s = add("focus", "focus a window by title")
    s.add_argument("title")
    add("worker-restart", "restart the GUI worker task")
    s = add("snapshot", "create a recovery point (VM must be off)")
    s.add_argument("name")
    s.add_argument("--description", default="")
    add("snapshots", "list recovery points and backups")
    s = add("restore", "restore a recovery point (discards current state)")
    s.add_argument("name")
    s.add_argument("--yes", action="store_true", required=True)
    s = add("delete-snapshot", "delete a recovery point")
    s.add_argument("name")
    s.add_argument("--yes", action="store_true", required=True)
    s = add("backup", "full compressed backup of the disk, NVRAM and XML (VM must be off)")
    s.add_argument("name", nargs="?")
    s = add("restore-backup", "restore a full backup (keeps the replaced disk)")
    s.add_argument("name")
    s.add_argument("--yes", action="store_true", required=True)
    return p


def dispatch(sb, a) -> object:
    c = a.cmd
    if c == "status":
        return sb.status()
    if c == "start":
        return sb.start(wait_agent=not a.no_wait, force_memory=a.force_memory)
    if c == "shutdown":
        return sb.shutdown(a.timeout)
    if c == "force-off":
        return sb.force_off()
    if c == "reboot":
        return sb.reboot()
    if c == "screenshot":
        return sb.screenshot(a.name)
    if c == "viewer":
        if not shutil.which("virt-viewer"):
            raise WinVMError("missing_tool", "virt-viewer is not installed")
        subprocess.Popen(["virt-viewer", "--reconnect", "--connect", sb.cfg.uri, "--attach", sb.cfg.vm_name],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        return {"viewer": "started"}
    if c == "rdp":
        from .rdp import RDP
        r = RDP(sb)
        return r.enable() if a.setup else r.open_detached(fullscreen=a.fullscreen)
    if c == "clipboard":
        from .rdp import RDP
        return RDP(sb).clipboard(a.mode)
    if c == "net":
        return sb.net(a.mode)
    if c == "camera":
        return sb.camera(a.mode)
    if c == "mic":
        if a.mode and sb.lv.is_running() and not a.yes:
            st = sb.mic()
            if st["mic"] != a.mode or st.get("restart_pending") or not st.get("output_live"):
                raise SecurityError(
                    f"the VM is running: switching the microphone {a.mode} shuts Windows down cleanly and starts "
                    "it again (unsaved work in the VM is lost). Re-run with --yes to do that.")
        return sb.mic(a.mode, restart=a.yes)
    if c == "hardware":
        return sb.hardware()
    if c == "health":
        return sb.health()
    if c == "diagnose":
        return sb.diagnose()
    if c == "metrics":
        return sb.metrics(a.sample)
    if c == "login":
        return sb.login()
    if c == "exec":
        if a.desktop and a.system:
            raise SecurityError("--desktop and --system are exclusive")
        if a.desktop:
            return sb.run_in_desktop(a.command, timeout=a.timeout)
        return sb.exec(a.command, timeout=a.timeout, as_system=a.system)
    if c == "upload":
        return sb.upload(a.file, a.as_name)
    if c == "download":
        return sb.download(a.guest_path)
    if c == "processes":
        return sb.processes()
    if c == "logs":
        return sb.read_log(a.name, a.lines)
    if c == "windows":
        return sb.windows()
    if c == "ui-tree":
        return sb.ui_tree(a.title, a.depth, a.max_nodes)
    if c == "click":
        return sb.click(a.x, a.y, a.button, a.clicks, a.via)
    if c == "click-element":
        return sb.click_element(a.title, a.name, a.automation_id, a.control_type)
    if c == "type":
        return sb.type_text(a.text, a.via)
    if c == "press":
        return sb.press(a.keys, a.via)
    if c == "launch":
        return sb.launch(a.app)
    if c == "close":
        return sb.close(a.title)
    if c == "focus":
        return sb.focus(a.title)
    if c == "worker-restart":
        return sb.worker_restart()
    if c == "snapshot":
        return sb.snapshot(a.name, a.description)
    if c == "snapshots":
        return sb.snapshots()
    if c == "restore":
        return sb.restore(a.name)
    if c == "delete-snapshot":
        return sb.delete_snapshot(a.name)
    if c == "backup":
        return sb.backup(a.name)
    if c == "restore-backup":
        return sb.restore_backup(a.name)
    raise WinVMError("usage", f"unknown command {c}")


# Commands whose arguments may carry text that should not be logged verbatim.
_REDACT = {"type": "text", "exec": "command"}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    a = parser.parse_args(argv)
    if a.vm:
        os.environ["WINVM_NAME"] = a.vm
    if a.uri:
        os.environ["WINVM_URI"] = a.uri
    try:
        cfg = config_mod.load(a.config)
    except config_mod.ConfigMissingError as e:
        if a.json:
            print(json.dumps({"ok": False, "command": a.cmd, "error": {"code": "no_config", "message": str(e)}},
                             indent=2))
        else:
            print(f"error (no_config): {e}", file=sys.stderr)
        return 1
    _setup_logging(cfg)
    from .ops import Sandbox  # imported late so --help works without libvirt

    logged = {k: v for k, v in vars(a).items() if k not in ("json",)}
    if a.cmd in _REDACT:
        logged[_REDACT[a.cmd]] = f"<{len(str(logged.get(_REDACT[a.cmd], '')))} chars>"
    t0 = time.monotonic()
    try:
        result = dispatch(Sandbox(cfg), a)
        out = {"ok": True, "command": a.cmd, "result": result}
        code = 0
        if a.cmd == "exec" and isinstance(result, dict) and result.get("exit_code") not in (0, None):
            code = 1
    except SecurityError as e:
        out = {"ok": False, "command": a.cmd, "error": {"code": "refused", "message": str(e)}}
        code = 3
    except WinVMError as e:
        out = {"ok": False, "command": a.cmd, "error": e.to_dict()}
        code = 1
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # unexpected: still structured
        out = {"ok": False, "command": a.cmd, "error": {"code": "internal", "message": f"{type(e).__name__}: {e}"}}
        code = 1
    log.info("cmd=%s args=%s ok=%s code=%s %.2fs", a.cmd, json.dumps(logged, default=str), out["ok"], code,
             time.monotonic() - t0)
    if a.json:
        print(json.dumps(out, indent=2, default=str))
    else:
        if out["ok"]:
            r = out["result"]
            if a.cmd == "exec" and isinstance(r, dict):
                data = r.get("untrusted_guest_data", {})
                sys.stdout.write(data.get("stdout", ""))
                if data.get("stderr"):
                    sys.stderr.write(data["stderr"])
                if r.get("exit_code"):
                    print(f"[exit code {r['exit_code']}]", file=sys.stderr)
            else:
                print(_human(r))
        else:
            print(f"error ({out['error']['code']}): {out['error']['message']}", file=sys.stderr)
            if out["error"].get("details"):
                print(_human(out["error"]["details"]), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
