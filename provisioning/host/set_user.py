#!/usr/bin/env python3
"""Rename the sandbox (non-admin) Windows user and/or set its password.

Usage:  printf '%s' 'NEW-PASSWORD' | set_user.py --name NEWNAME
        set_user.py --name NEWNAME            (prompts for the password, hidden)

Everything that refers to the user follows: the Windows account (renamed in
place, so SID, profile folder, group memberships and file permissions stay),
its password, sshd AllowUsers and authorized key file, the GUI worker's logon
task, the host keyring entry and config/sandbox.toml. The password is read from
stdin and goes only to the guest (guest agent) and to the GNOME keyring.
The VM must be running. Sign the user out and in again afterwards
(winvm shutdown + start, or Windows sign-out, then winvm login).
"""
from __future__ import annotations

import getpass
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from windows_sandbox.config import DEFAULT_CONFIG  # noqa: E402
from windows_sandbox.ops import Sandbox  # noqa: E402
from windows_sandbox.security import keyring_set, ps_quote  # noqa: E402


def main() -> int:
    if "--name" not in sys.argv:
        print(__doc__)
        return 2
    new = sys.argv[sys.argv.index("--name") + 1]
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]{0,19}", new) or new.lower() in (
            "administrator", "guest", "system", "defaultaccount", "wdagutilityaccount", "users", "administrators"):
        print("invalid or reserved user name")
        return 2
    pw = sys.stdin.read().rstrip("\n") if not sys.stdin.isatty() else getpass.getpass("new password: ")
    if not pw or len(pw) > 127 or "\n" in pw:
        print("invalid password")
        return 2
    sb = Sandbox()
    old = sb.cfg.guest["user"]
    svc = sb.cfg.secrets["service"]
    ps = f"""
$old = {ps_quote(old)}; $new = {ps_quote(new)}
if ($old -ne $new) {{
  if (Get-LocalUser -Name $new -ErrorAction SilentlyContinue) {{ throw "user $new already exists" }}
  Rename-LocalUser -Name $old -NewName $new
}}
Set-LocalUser -Name $new -FullName $new -PasswordNeverExpires $true
$cfg = 'C:\\ProgramData\\ssh\\sshd_config'
(Get-Content $cfg) -replace "^AllowUsers .*$", "AllowUsers $new" | Set-Content -Encoding ascii $cfg
$k = 'C:\\ProgramData\\ssh\\wsb_keys'
if ($old -ne $new -and (Test-Path "$k\\$old")) {{ Move-Item -Force "$k\\$old" "$k\\$new" }}
Restart-Service sshd
$t = New-ScheduledTaskTrigger -AtLogOn -User $new
$p = New-ScheduledTaskPrincipal -UserId $new -LogonType Interactive -RunLevel Limited
Set-ScheduledTask -TaskName 'WinSandbox GUI Worker' -Trigger $t -Principal $p | Out-Null
"renamed=$($old -ne $new) user=$((Get-LocalUser $new).Name) sid=$((Get-LocalUser $new).SID) ssh=$((Get-Content $cfg | Select-String '^AllowUsers').Line)"
"""
    r = sb.ga.powershell(ps, timeout=120)
    print(r["stdout"].strip(), r["stderr"][-400:])
    if r["exit_code"] != 0:
        return 1
    sb.ga.set_password(new, pw)
    keyring_set(svc, new, pw, f"Windows sandbox user {new}")
    del pw
    if old != new:
        subprocess.run(["secret-tool", "clear", "service", svc, "account", old], check=False)
        cfg = Path(DEFAULT_CONFIG)
        text = cfg.read_text()
        text = re.sub(r'(?m)^user = "[^"]*"$', f'user = "{new}"', text, count=1)
        cfg.write_text(text)
    print(f"done: guest user {old} -> {new}, password set, keyring and config updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
