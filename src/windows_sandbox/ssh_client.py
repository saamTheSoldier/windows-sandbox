"""OpenSSH client for the guest: key-only, pinned host key, no forwarding.

The user's ~/.ssh/config is ignored (-F none), the SSH agent is never offered
(IdentityAgent=none), and every forwarding is off, so the guest gets no route
back to the host's agent socket or to anything the host can reach.
"""
from __future__ import annotations

import base64
import subprocess
import time
from pathlib import Path

from .config import Config
from .errors import WinVMError


class SSHClient:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.known_hosts = cfg.root / "config" / "known_hosts"
        self.host = cfg.net["guest_ip"]
        self.user = cfg.guest["user"]

    def _opts(self) -> list[str]:
        return ["-F", "none", "-i", str(self.cfg.ssh_key),
                "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none", "-o", "BatchMode=yes",
                "-o", f"UserKnownHostsFile={self.known_hosts}", "-o", "GlobalKnownHostsFile=/dev/null",
                "-o", "StrictHostKeyChecking=yes", "-o", "HostKeyAlgorithms=ssh-ed25519",
                "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "ClearAllForwardings=yes",
                "-o", "PermitLocalCommand=no", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
                "-o", "ProxyCommand=none", "-o", "ProxyJump=none", "-o", "LogLevel=ERROR",
                "-p", str(self.cfg.guest["ssh_port"])]

    def ready(self) -> bool:
        return self.cfg.ssh_key.exists() and self.known_hosts.exists()

    def _check(self) -> None:
        if not self.ready():
            raise WinVMError("ssh_not_configured", "SSH key or pinned host key missing; run provisioning first")

    def run_powershell(self, script: str, timeout: int = 120) -> dict:
        """Run PowerShell in pwsh (the guest's default SSH shell). The script is sent
        Base64-encoded, so nothing in it is interpreted by any intermediate shell."""
        self._check()
        b64 = base64.b64encode(script.encode("utf-8")).decode()
        remote = ("$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                  f"& ([scriptblock]::Create([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}'))))")
        t0 = time.monotonic()
        try:
            r = subprocess.run(["ssh", *self._opts(), f"{self.user}@{self.host}", remote],
                               capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as e:
            raise WinVMError("ssh_timeout", f"SSH command exceeded {timeout}s") from e
        if r.returncode == 255:
            raise WinVMError("ssh_failed", r.stderr.decode(errors="replace").strip()[-2000:])
        return {"exit_code": r.returncode, "stdout": r.stdout.decode("utf-8", errors="replace"),
                "stderr": r.stderr.decode("utf-8", errors="replace"), "seconds": round(time.monotonic() - t0, 3)}

    def _scp(self, src: str, dst: str, timeout: int) -> dict:
        self._check()
        t0 = time.monotonic()
        try:
            r = subprocess.run(["scp", "-q", "-s", *[o if o != "-p" else "-P" for o in self._opts()], src, dst],
                               capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as e:
            raise WinVMError("scp_timeout", f"transfer exceeded {timeout}s") from e
        if r.returncode != 0:
            raise WinVMError("scp_failed", r.stderr.decode(errors="replace").strip()[-2000:])
        return {"seconds": round(time.monotonic() - t0, 3)}

    @staticmethod
    def _remote_path(win_path: str) -> str:
        return "/" + win_path.replace("\\", "/")

    def upload(self, local: Path, guest_path: str, timeout: int = 600) -> dict:
        return self._scp(str(local), f"{self.user}@{self.host}:{self._remote_path(guest_path)}", timeout)

    def download(self, guest_path: str, local: Path, timeout: int = 600) -> dict:
        return self._scp(f"{self.user}@{self.host}:{self._remote_path(guest_path)}", str(local), timeout)
