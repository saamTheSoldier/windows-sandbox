"""Secrets, input validation and path confinement.

Secrets live in the desktop keyring through secret-tool (libsecret), never in
files, logs, argv or the environment. secret-tool reads the secret from stdin.
"""
from __future__ import annotations

import re
import secrets
import string
import subprocess
from pathlib import Path, PureWindowsPath


class SecurityError(Exception):
    """An input was refused by a safety check."""


# ---------------------------------------------------------------- secrets

def keyring_get(service: str, account: str) -> str | None:
    r = subprocess.run(["secret-tool", "lookup", "service", service, "account", account],
                       capture_output=True, text=True, timeout=30)
    if r.returncode != 0 or not r.stdout:
        return None
    return r.stdout.rstrip("\n")


def keyring_set(service: str, account: str, secret: str, label: str) -> None:
    r = subprocess.run(["secret-tool", "store", f"--label={label}", "service", service, "account", account],
                       input=secret, capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise SecurityError(f"secret-tool store failed: {r.stderr.strip()}")


def generate_password(length: int = 24) -> str:
    """Strong password that satisfies Windows complexity rules and types safely over QMP."""
    alphabet = string.ascii_letters + string.digits + "-_.+=@#%"
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if (any(c.islower() for c in pw) and any(c.isupper() for c in pw)
                and any(c.isdigit() for c in pw) and any(c in "-_.+=@#%" for c in pw)):
            return pw


def ensure_password(service: str, account: str) -> str:
    pw = keyring_get(service, account)
    if pw:
        return pw
    pw = generate_password()
    keyring_set(service, account, pw, f"windows-sandbox Windows account {account}")
    if keyring_get(service, account) != pw:
        raise SecurityError("password did not round-trip through the keyring")
    return pw


# ---------------------------------------------------------------- validation

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def safe_name(value: str, what: str = "name") -> str:
    if not _NAME_RE.fullmatch(value or ""):
        raise SecurityError(f"invalid {what}: only letters, digits, '.', '_' and '-' (max 64)")
    return value


def host_path_in(root: Path, candidate: str | Path, must_exist: bool = False) -> Path:
    """Resolve candidate and require it to stay inside root (symlinks resolved)."""
    root = root.resolve()
    p = Path(candidate)
    if not p.is_absolute():
        p = root / p
    p = p.resolve()
    if p != root and root not in p.parents:
        raise SecurityError(f"path {candidate!r} is outside the approved directory {root}")
    if must_exist and not p.exists():
        raise SecurityError(f"path {p} does not exist")
    return p


def guest_path_in(root: str, candidate: str) -> str:
    """Normalise a Windows path and require it to stay inside the guest root."""
    if not candidate or "\0" in candidate:
        raise SecurityError("empty or NUL-containing guest path")
    if candidate.startswith(("\\\\", "//")):
        raise SecurityError("UNC paths are not allowed")
    if re.search(r"[<>\"|?*]", candidate.replace(":", "", 1) if re.match(r"^[A-Za-z]:", candidate) else candidate):
        raise SecurityError("guest path contains reserved characters")
    r = PureWindowsPath(root)
    p = PureWindowsPath(candidate)
    if not p.is_absolute():
        p = r / p
    parts = []
    for part in p.parts[1:]:
        if part in ("", "."):
            continue
        if part == "..":
            raise SecurityError("'..' is not allowed in guest paths")
        if ":" in part:
            raise SecurityError("alternate data streams are not allowed")
        parts.append(part)
    norm = PureWindowsPath(p.anchor, *parts)
    if p.anchor.lower() != r.anchor.lower() or [x.lower() for x in norm.parts[: len(r.parts)]] != \
            [x.lower() for x in r.parts]:
        raise SecurityError(f"guest path {candidate!r} is outside {root}")
    return str(norm)


def ps_quote(value: str) -> str:
    """Quote a value as a PowerShell single-quoted literal (no interpolation)."""
    return "'" + value.replace("'", "''") + "'"
