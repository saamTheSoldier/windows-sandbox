"""Fast display path: Remote Desktop from the host to the guest.

The VM has no GPU, and SPICE moves every frame of the console as bitmaps. RDP
lets Windows send drawing operations and compressed tiles (GFX progressive
codec) instead, and resizes the desktop to the window, so it feels much faster.

Security, in addition to provisioning/windows/enable_rdp.ps1 (guest policy):
- Only the host can connect (nwfilter: host -> guest TCP 3389; guest firewall:
  the gateway only). The guest cannot open any connection to the host.
- Sound output is always on. Clipboard and microphone redirection follow
  their switches. Clipboard file transfer and other device redirection are off.
- The password comes from the keyring and reaches the client through a pipe on
  stdin, never argv, environment or disk.
- The server certificate is pinned: its SHA-256 is read from the guest through
  the guest agent (a channel the guest network cannot fake) right before each
  connection.
- When the window closes, the Windows session is moved back to the console, so
  the GUI worker, screenshots and the SPICE viewer keep seeing the desktop.
"""
from __future__ import annotations

import fcntl
import os
import select
import shutil
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from .errors import WinVMError
from .security import keyring_get, ps_quote

X11_CLIENTS = ("xfreerdp3", "xfreerdp")
CLIENTS = ("sdl-freerdp3", "sdl-freerdp", *X11_CLIENTS, "wlfreerdp3")
RDP_POLICY = r"HKLM:\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services"
VIEWER_TITLE = "/title:Windows Sandbox (RDP)"
# In FreeRDP 3.33, use-selection enables the channel when passing suboptions.
CLIPBOARD_ON = "/clipboard:use-selection:CLIPBOARD,direction-to:all,files-to:off"


def client_path(*, clipboard: bool = False) -> str | None:
    clients = CLIENTS
    if clipboard and os.environ.get("DISPLAY"):
        clients = (*X11_CLIENTS, *CLIENTS)
    for c in clients:
        bundled = Path(sys.executable).with_name(c)
        if bundled.is_file() and os.access(bundled, os.X_OK):
            return str(bundled)
        p = shutil.which(c)
        if p:
            return p
    return None


class RDP:
    def __init__(self, sb):
        self.sb = sb
        self.cfg = sb.cfg

    # ---------------------------------------------------------------- guest side
    def fingerprint(self) -> str:
        r = self.sb.ga.powershell(
            "$c = Get-ChildItem 'Cert:\\LocalMachine\\Remote Desktop' | Sort-Object NotAfter -Descending | "
            "Select-Object -First 1; if (-not $c) { exit 3 };"
            "-join ([Security.Cryptography.SHA256]::Create().ComputeHash($c.RawData) | ForEach-Object { $_.ToString('x2') })",
            timeout=30)
        fp = r["stdout"].strip().lower()
        if r["exit_code"] != 0 or len(fp) != 64 or any(ch not in "0123456789abcdef" for ch in fp):
            raise WinVMError("rdp_cert", "could not read the guest RDP certificate (is RDP enabled?)")
        return fp

    def set_mic_policy(self, on: bool) -> None:
        self.sb.ga.powershell(
            "New-ItemProperty -Path 'HKLM:\\SOFTWARE\\Policies\\Microsoft\\Windows NT\\Terminal Services' "
            f"-Name fDisableAudioCapture -Value {0 if on else 1} -PropertyType DWord -Force | Out-Null", timeout=30)

    def clipboard_policy(self) -> bool:
        r = self.sb.ga.powershell(
            f"(Get-ItemProperty -LiteralPath '{RDP_POLICY}').fDisableClip", timeout=10)
        if r["exit_code"] != 0:
            raise WinVMError("rdp_clipboard", "Could not read the Windows clipboard policy")
        return r["stdout"].strip() == "0"

    def set_clipboard_policy(self, on: bool) -> None:
        value = int(not on)
        r = self.sb.ga.powershell(
            f"$ErrorActionPreference='Stop'; New-ItemProperty -LiteralPath '{RDP_POLICY}' "
            f"-Name fDisableClip -Value {value} -PropertyType DWord -Force | Out-Null; "
            f"(Get-ItemProperty -LiteralPath '{RDP_POLICY}').fDisableClip", timeout=15)
        if r["exit_code"] != 0 or r["stdout"].strip() != str(value):
            raise WinVMError("rdp_clipboard", "Could not apply the Windows clipboard policy")

    @contextmanager
    def viewer_lock(self):
        self.cfg.log_dir.mkdir(parents=True, exist_ok=True)
        with (self.cfg.log_dir / ".rdp.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    @property
    def target(self) -> str:
        return f"/v:{self.cfg.net['guest_ip']}:{self.cfg.guest.get('rdp_port', 3389)}"

    def clipboard(self, mode: str | None = None) -> dict:
        self.sb.lv.require_running()
        if mode is None:
            return {"clipboard": "on" if self.clipboard_policy() else "off"}
        if mode not in {"on", "off"}:
            raise ValueError("clipboard mode must be on or off")

        on = mode == "on"
        with self.viewer_lock():
            changed = self.clipboard_policy() != on
            if changed:
                self.set_clipboard_policy(on)
            fullscreen = self.close_mismatched_viewers(on)
            try:
                if changed:
                    # TermService caches the computer policy across client reconnects.
                    result = self.sb.ga.powershell(
                        "$ErrorActionPreference='Stop'; Restart-Service TermService -Force", timeout=40)
                    if result["exit_code"] != 0:
                        raise WinVMError("rdp_clipboard", "Could not reload the Remote Desktop clipboard policy")
            finally:
                if fullscreen is not None:
                    self.open_detached(fullscreen=fullscreen)
        return {"clipboard": mode, "reconnecting": fullscreen is not None}

    def close_mismatched_viewers(self, clipboard: bool) -> bool | None:
        """Close managed viewers whose clipboard setting differs, including their cleanup."""
        reopen = None
        for proc in Path("/proc").iterdir():
            if not proc.name.isdecimal():
                continue
            try:
                if proc.stat().st_uid != os.getuid():
                    continue
                # Open the pidfd before checking argv so a reused PID cannot receive the signal.
                with os.fdopen(os.pidfd_open(int(proc.name)), "rb") as client:
                    argv = (proc / "cmdline").read_text(errors="replace").split("\0")
                    has_clipboard = any(arg == "+clipboard" or arg.startswith("/clipboard") for arg in argv)
                    if (Path(argv[0]).name not in CLIENTS or self.target not in argv
                            or VIEWER_TITLE not in argv or has_clipboard == clipboard):
                        continue
                    parent_pid = (proc / "stat").read_text().rsplit(")", 1)[1].split()[1]
                    with os.fdopen(os.pidfd_open(int(parent_pid)), "rb") as helper:
                        parent_argv = (Path("/proc") / parent_pid / "cmdline").read_bytes().split(b"\0")
                        signal.pidfd_send_signal(client.fileno(), signal.SIGTERM)
                        reopen = bool(reopen or "/f" in argv)
                        # The helper returns the guest to the console after FreeRDP exits.
                        waiter = helper if b"windows_sandbox.rdp" in parent_argv else client
                        if not select.select([waiter], [], [], 25)[0]:
                            raise WinVMError("rdp_reconnect", "The previous Remote Desktop window is still closing")
            except (FileNotFoundError, PermissionError, ProcessLookupError):
                continue
        return reopen

    def return_to_console(self) -> dict:
        """Move the user's disconnected session back to the console (unlocked)."""
        user = self.cfg.guest["user"]
        r = self.sb.ga.powershell(
            f"$u={ps_quote(user)};"
            "$line = (quser.exe 2>$null) | Where-Object { $_ -match \"^\\s*>?$u\\s\" } | Select-Object -First 1;"
            "if (-not $line) { 'no session'; exit 0 };"
            "$id = ($line -split '\\s+' | Where-Object { $_ -match '^\\d+$' } | Select-Object -First 1);"
            "if ($line -match 'Active' -and $line -match 'console') { 'already on console'; exit 0 };"
            "tscon.exe $id /dest:console; \"session $id -> console exit $LASTEXITCODE\"", timeout=30)
        return {"detail": r["stdout"].strip(), "exit_code": r["exit_code"]}

    def enable(self) -> dict:
        """Apply provisioning/windows/enable_rdp.ps1 in the guest (idempotent)."""
        from .config import PROJECT_ROOT
        script = (PROJECT_ROOT / "provisioning" / "windows" / "enable_rdp.ps1").read_text()
        mic = self.sb.audio.status().get("mic", "off")
        r = self.sb.ga.powershell(
            "& { " + script + " } -User " + ps_quote(self.cfg.guest["user"]) + " -HostIp "
            + ps_quote(self.cfg.net["gateway"]) + " -Mic " + mic, timeout=180)
        if r["exit_code"] != 0:
            raise WinVMError("rdp_enable", r["stderr"][-500:] or "enable_rdp.ps1 failed")
        import json
        return json.loads(r["stdout"].strip().splitlines()[-1])

    # ---------------------------------------------------------------- host side
    def command(self, fingerprint: str, mic: bool, fullscreen: bool = False, *, clipboard: bool = False) -> list[str]:
        client = client_path(clipboard=clipboard)
        if not client:
            raise WinVMError("missing_tool", "no FreeRDP client; install it with: sudo apt install freerdp3-sdl")
        g = self.cfg.guest
        args = [client,
                self.target,
                f"/u:{g['user']}", "/d:.", "/from-stdin:force",
                f"/cert:fingerprint:sha256:{fingerprint}",
                "/sec:nla", "/auth-pkg-list:!kerberos", "/gfx:progressive", "/network:lan", "/bpp:32",
                "+dynamic-resolution", "/size:1600x900", "+auto-reconnect",
                CLIPBOARD_ON if clipboard else "-clipboard",
                "/sound:sys:pulse", "/audio-mode:0",
                VIEWER_TITLE, "/log-level:WARN"]
        if mic:
            args.append("/microphone:sys:pulse")
        if fullscreen:
            args.append("/f")
        return args

    def session(self, fullscreen: bool = False) -> dict:
        """Run one RDP session in the foreground and clean up afterwards."""
        self.sb.lv.require_running()
        t0 = time.monotonic()
        with self.viewer_lock():
            mic = self.sb.audio.status().get("mic") == "on"
            self.set_mic_policy(mic)
            clipboard = self.clipboard_policy()
            fp = self.fingerprint()
            pw = keyring_get(self.cfg.secrets["service"], self.cfg.guest["user"])
            if not pw:
                raise WinVMError("no_secret", "no keyring entry for the sandbox user")
            command = self.command(fp, mic, fullscreen, clipboard=clipboard)
            env = os.environ.copy()
            if clipboard and env.get("DISPLAY") and Path(command[0]).name.startswith("sdl-"):
                # GNOME bridges its clipboard to XWayland. SDL's Wayland backend
                # receives selection updates only while the viewer has keyboard focus.
                env["SDL_VIDEO_DRIVER"] = "x11"
                env["SDL_VIDEODRIVER"] = "x11"
            p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.PIPE, text=True, env=env)
            try:
                # /from-stdin asks only for a password when the user and domain are given.
                p.stdin.write(pw + "\n")
                p.stdin.close()
            except BrokenPipeError:
                pass
            del pw
        err = p.stderr.read()
        rc = p.wait()
        back = self.return_to_console()
        return {"exit_code": rc, "seconds": round(time.monotonic() - t0, 1), "mic_redirected": mic,
                "clipboard_redirected": clipboard,
                "returned_to_console": back, "client_errors": [l for l in err.splitlines() if "[ERROR]" in l][-5:]}

    def open_detached(self, fullscreen: bool = False) -> dict:
        """Start a session helper in the background (used by the CLI and GUI)."""
        if not client_path():
            raise WinVMError("missing_tool", "no FreeRDP client; install it with: sudo apt install freerdp3-sdl")
        self.sb.lv.require_running()
        log = self.cfg.log_dir / "rdp.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "-m", "windows_sandbox.rdp"] + (["--fullscreen"] if fullscreen else [])
        env = dict(os.environ)
        if os.environ.get("WINVM_CONFIG"):
            env["WINVM_CONFIG"] = os.environ["WINVM_CONFIG"]
        with open(log, "a") as fh:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=fh, stderr=fh, start_new_session=True, env=env)
        return {"rdp": "started", "log": str(log)}


def _main() -> int:
    import json

    from .ops import Sandbox
    try:
        r = RDP(Sandbox()).session(fullscreen="--fullscreen" in sys.argv)
        print(time.strftime("%F %T"), json.dumps(r), flush=True)
        return 0
    except WinVMError as e:
        print(time.strftime("%F %T"), json.dumps(e.to_dict()), flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(_main())
