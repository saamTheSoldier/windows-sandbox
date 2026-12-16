#!/usr/bin/env python3
"""Download official Windows installers on the host and record provenance.

The guest stays offline during provisioning: everything it installs comes from
this directory, packed into an ISO. Each item resolves the latest stable
version from its vendor's own release channel, downloads over HTTPS (through
the host's configured proxy, if any) and checks the vendor's published SHA-256
where one exists. Inside Windows the provisioning script also checks the
Authenticode signature and publisher of every installer before running it.

Resumable: a file whose SHA-256 already matches is not downloaded again.
Usage: fetch_software.py <dest-dir>
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

UA = {"User-Agent": "windows-sandbox-provisioner/1.0"}


def get(url: str, accept: str | None = None) -> bytes:
    h = dict(UA)
    if accept:
        h["Accept"] = accept
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60) as r:
        return r.read()


def get_json(url: str):
    return json.loads(get(url, "application/json"))


def final_url(url: str) -> str:
    req = urllib.request.Request(url, headers=UA, method="HEAD")
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.geturl()


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def download(url: str, dest: Path) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    # curl: resumable, retries, honours the host proxy environment.
    subprocess.run(["curl", "-fL", "-sS", "-C", "-", "--retry", "8", "--retry-all-errors",
                    "--proto", "=https", "--proto-redir", "=https", "-o", str(tmp), url], check=True)
    tmp.rename(dest)


def gh_asset(repo: str, pattern: str) -> dict:
    rel = get_json(f"https://api.github.com/repos/{repo}/releases/latest")
    rx = re.compile(pattern)
    for a in rel["assets"]:
        if rx.fullmatch(a["name"]):
            digest = (a.get("digest") or "").removeprefix("sha256:") or None
            return {"version": rel["tag_name"], "url": a["browser_download_url"], "sha256": digest,
                    "source": f"github.com/{repo} release {rel['tag_name']}"}
    raise RuntimeError(f"{repo}: no asset matching {pattern}")


def resolve() -> dict[str, dict]:
    items: dict[str, dict] = {}

    vsc = get_json("https://update.code.visualstudio.com/api/update/win32-x64/stable/latest")
    items["vscode.exe"] = {"version": vsc["productVersion"], "url": vsc["url"], "sha256": vsc["sha256hash"],
                           "source": "update.code.visualstudio.com (system installer)"}

    items["git.exe"] = gh_asset("git-for-windows/git", r"Git-[0-9.]+-64-bit\.exe")
    items["notepadpp.exe"] = gh_asset("notepad-plus-plus/notepad-plus-plus", r"npp\.[0-9.]+\.Installer\.x64\.exe")
    try:
        items["pwsh.msi"] = gh_asset("PowerShell/PowerShell", r"PowerShell-[0-9.]+-win-x64\.msi")
    except RuntimeError:
        items["pwsh.zip"] = gh_asset("PowerShell/PowerShell", r"PowerShell-[0-9.]+-win-x64\.zip")
    # Fallback only: the guest first tries the inbox OpenSSH.Server capability.
    # Microsoft labels every Win32-OpenSSH GitHub release "Preview" or "Beta".
    items["openssh.msi"] = gh_asset("PowerShell/Win32-OpenSSH", r"OpenSSH-Win64-v[0-9.]+\.msi")
    items["terminal-preinstallkit.zip"] = gh_asset(
        "microsoft/terminal", r"Microsoft\.WindowsTerminal_[0-9.]+_8wekyb3d8bbwe\.msixbundle_Windows10_PreinstallKit\.zip")

    # NekoBox proxy client (qr243vbi/nekobox, latest non-prerelease). Optional in the guest.
    nb = next(r for r in get_json("https://api.github.com/repos/qr243vbi/nekobox/releases?per_page=20")
              if not r["prerelease"] and not r["draft"])
    a = next(x for x in nb["assets"] if re.fullmatch(r"nekobox-[0-9.]+-windows64\.zip", x["name"]))
    items["nekobox.zip"] = {"version": nb["tag_name"], "url": a["browser_download_url"],
                            "sha256": (a.get("digest") or "").removeprefix("sha256:") or None,
                            "source": f"github.com/qr243vbi/nekobox release {nb['tag_name']} (unsigned; digest pinned)"}

    # Python 3.14: latest 3.14.x from python.org, with python.org's own SHA-256.
    rels = get_json("https://www.python.org/api/v2/downloads/release/?is_published=true&pre_release=false")
    py = sorted((r for r in rels if re.fullmatch(r"Python 3\.14\.\d+", r["name"])),
                key=lambda r: tuple(int(x) for x in r["name"].split()[1].split(".")))[-1]
    rid = py["resource_uri"].rstrip("/").rsplit("/", 1)[-1]
    files = get_json(f"https://www.python.org/api/v2/downloads/release_file/?release={rid}")
    f = next(x for x in files if re.search(r"/python-3\.14\.\d+-amd64\.exe$", x["url"]))
    items["python.exe"] = {"version": py["name"].split()[1], "url": f["url"], "sha256": f.get("sha256_sum") or None,
                           "source": "python.org release API"}

    # Firefox MSI: version from the redirect, SHA-256 from Mozilla's SHA256SUMS.
    ff_url = final_url("https://download.mozilla.org/?product=firefox-msi-latest-ssl&os=win64&lang=en-US")
    m = re.search(r"/releases/([0-9.]+)/win64/en-US/", ff_url)
    ff_ver = m.group(1) if m else "unknown"
    ff_sha = None
    if m:
        sums = get(f"https://archive.mozilla.org/pub/firefox/releases/{ff_ver}/SHA256SUMS").decode()
        name = urllib.request.unquote(ff_url.split(f"/releases/{ff_ver}/", 1)[1])
        for line in sums.splitlines():
            digest, _, path = line.partition(" ")
            if path.strip() == name:
                ff_sha = digest
    items["firefox.msi"] = {"version": ff_ver, "url": ff_url, "sha256": ff_sha,
                            "source": "download.mozilla.org + archive.mozilla.org SHA256SUMS"}

    # Vendors that publish no checksum: verified by Authenticode inside Windows.
    items["chrome.msi"] = {"version": "latest", "sha256": None, "source": "dl.google.com enterprise MSI",
                           "url": "https://dl.google.com/dl/chrome/install/googlechromestandaloneenterprise64.msi"}
    # 7-zip.org/download.html lags behind; ip7z/7zip is the author's official repository.
    items["7zip.msi"] = gh_asset("ip7z/7zip", r"7z\d+-x64\.msi")
    items["vc_redist.x64.exe"] = {"version": "latest 14.x", "url": "https://aka.ms/vs/17/release/vc_redist.x64.exe",
                                  "sha256": None, "source": "aka.ms Microsoft Visual C++ Redistributable"}
    items["webview2-x64.exe"] = {"version": "evergreen standalone", "sha256": None,
                                 "url": "https://go.microsoft.com/fwlink/?linkid=2124701",
                                 "source": "Microsoft WebView2 Evergreen standalone x64 (installed only if absent)"}
    items["SysinternalsSuite.zip"] = {"version": "latest", "sha256": None,
                                      "url": "https://download.sysinternals.com/files/SysinternalsSuite.zip",
                                      "source": "download.sysinternals.com"}
    return items


def main() -> int:
    dest = Path(sys.argv[1])
    dest.mkdir(parents=True, exist_ok=True)
    manifest_path = dest / "manifest.json"
    old = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    items = resolve()
    ok = True
    for name, it in items.items():
        p = dest / name
        prev = old.get(name, {})
        if p.exists() and prev.get("url") == it["url"] and prev.get("sha256_actual") == sha256(p):
            it.update({k: prev[k] for k in ("sha256_actual", "verified") if k in prev})
            print(f"= {name} {it['version']} (cached)")
            continue
        if p.exists():
            p.unlink()
        print(f"> {name} {it['version']} <- {it['url']}", flush=True)
        download(it["url"], p)
        actual = sha256(p)
        it["sha256_actual"] = actual
        it["size"] = p.stat().st_size
        if it["sha256"]:
            it["verified"] = "sha256-match" if actual == it["sha256"].lower() else "SHA256-MISMATCH"
            if it["verified"] != "sha256-match":
                ok = False
                p.rename(p.with_suffix(p.suffix + ".rejected"))
                print(f"! {name}: checksum mismatch, rejected", file=sys.stderr)
        else:
            it["verified"] = "no-published-checksum (Authenticode checked in guest)"
        print(f"  {it['verified']} {actual}")
    manifest_path.write_text(json.dumps(items, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
