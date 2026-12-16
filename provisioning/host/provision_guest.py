#!/usr/bin/env python3
"""Run guest provisioning stages through the QEMU guest agent, then finish host-side setup.

Usage: provision_guest.py <stage> [<stage> ...]
Stages: drivers apps harden automation finalize
  finalize: set the restricted user's password from the keyring, pin the guest's
            SSH host key (read through the guest agent, an authenticated channel),
            and verify key-based SSH.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from windows_sandbox import security  # noqa: E402
from windows_sandbox.ops import Sandbox  # noqa: E402

GUEST_STAGES = ("drivers", "apps", "harden", "automation")


def media_letter(sb: Sandbox) -> str:
    r = sb.ga.powershell("(Get-Volume | Where-Object FileSystemLabel -eq 'WSB_SOFTWARE').DriveLetter", timeout=60)
    letter = r["stdout"].strip()
    if len(letter) != 1:
        raise SystemExit("software ISO not visible in the guest")
    return letter


def ensure_ssh_key(sb: Sandbox) -> str:
    key = sb.cfg.ssh_key
    if not key.exists():
        key.parent.mkdir(mode=0o700, exist_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "windows-sandbox automation",
                        "-f", str(key)], check=True)
    return Path(str(key) + ".pub").read_text().strip()


def run_stage(sb: Sandbox, stage: str) -> None:
    letter = media_letter(sb)
    args = ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
            f"{letter}:\\scripts\\provision.ps1", "-Stage", stage,
            "-GatewayIp", sb.cfg.net["gateway"], "-User", sb.cfg.guest["user"]]
    if stage == "automation":
        args += ["-SshPublicKey", ensure_ssh_key(sb)]
    r = sb.ga.exec(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", args, timeout=3600)
    print(r["stdout"][-6000:])
    if r["exit_code"] != 0:
        print(r["stderr"][-4000:], file=sys.stderr)
        raise SystemExit(f"stage {stage} failed with exit code {r['exit_code']}")
    print(f"stage {stage}: ok in {r['seconds']}s")


def finalize(sb: Sandbox) -> None:
    user = sb.cfg.guest["user"]
    pw = security.ensure_password(sb.cfg.secrets["service"], user)
    sb.ga.set_password(user, pw)
    print(f"{user}: password set from keyring")
    pub = sb.ga.read_file(r"C:\ProgramData\ssh\ssh_host_ed25519_key.pub", 4096).decode().split()
    if len(pub) < 2 or pub[0] != "ssh-ed25519":
        raise SystemExit("unexpected guest host key")
    kh = sb.cfg.root / "config" / "known_hosts"
    kh.write_text(f"{sb.cfg.net['guest_ip']} {pub[0]} {pub[1]}\n")
    kh.chmod(0o600)
    print(f"pinned guest host key {pub[0]} {pub[1][:24]}...")
    r = sb.ssh.run_powershell("\"$env:USERNAME on $env:COMPUTERNAME, pwsh $($PSVersionTable.PSVersion)\"", timeout=60)
    print("ssh:", r["exit_code"], r["stdout"].strip(), r["stderr"].strip()[-500:])
    if r["exit_code"] != 0:
        raise SystemExit("SSH verification failed")


def main() -> int:
    sb = Sandbox()
    if not sb.lv.is_running():
        print(sb.start())
    sb.ga.wait_ready(600)
    for stage in sys.argv[1:]:
        if stage in GUEST_STAGES:
            run_stage(sb, stage)
        elif stage == "finalize":
            finalize(sb)
        else:
            raise SystemExit(f"unknown stage {stage}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
