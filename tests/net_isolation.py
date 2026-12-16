#!/usr/bin/env python3
"""End-to-end network isolation test. Runs tests/guest/net_probe.ps1 inside the
guest (as the restricted user, over SSH) in offline and in online mode and
checks every result against its expectation. Host addresses (LAN IP, corporate
DNS, Tailscale IP) are discovered at run time, never stored. The first entry of
extra_blocked_cidrs (or a reserved documentation address) is probed as well. Leaves the guest
in the mode it found it in. Exit code 0 = all as expected.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from windows_sandbox.ops import Sandbox  # noqa: E402

PROBE = Path(__file__).with_name("guest") / "net_probe.ps1"


def host_addrs(cfg) -> dict:
    route = subprocess.run(["ip", "-4", "route", "get", "1.1.1.1"], capture_output=True, text=True).stdout
    lan = re.search(r"src (\S+)", route).group(1)
    dev = re.search(r"dev (\S+)", route).group(1)
    dns = subprocess.run(["resolvectl", "dns", dev], capture_output=True, text=True).stdout.split(":")[-1].split()
    ts = subprocess.run(["ip", "-4", "-o", "addr", "show", "tailscale0"], capture_output=True, text=True).stdout
    ts_ip = ts.split()[3].split("/")[0] if ts.strip() else "100.64.0.1"
    extra = cfg.net.get("extra_blocked_cidrs") or ["203.0.113.10/32"]
    return {"__HOSTLAN__": lan, "__CORPDNS__": dns[0] if dns else "10.0.0.1", "__TS__": ts_ip,
            "__EXTRA__": extra[0].partition("/")[0]}


def run_probe(sb: Sandbox, subst: dict) -> dict:
    script = PROBE.read_text()
    for k, v in subst.items():
        script = script.replace(k, v)
    r = sb.ssh.run_powershell(script, timeout=180)
    return json.loads(r["stdout"].strip().splitlines()[-1])


def main() -> int:
    sb = Sandbox()
    start_mode = sb.lv.network_mode()
    subst = host_addrs(sb.cfg)
    bad = 0
    try:
        for mode in ("offline", "online"):
            sb.net(mode)
            res = run_probe(sb, subst)
            print(f"== {mode}")
            for name, r in res.items():
                expect_open = r["expect"] == "online" and mode == "online"
                ok = r["open"] == expect_open
                bad += not ok
                print(f"  {'PASS' if ok else 'FAIL'}  {name:32} {'open' if r['open'] else 'blocked'}"
                      f"{' ' + r['detail'] if r.get('detail') else ''}")
    finally:
        sb.net(start_mode)
    print(f"restored mode: {sb.lv.network_mode()}; failures: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
