#!/usr/bin/env python3
"""Make the Windows desktop feel faster without weakening isolation.

1. SPICE runs over a local socket only, so image compression, JPEG/zlib and
   video streaming detection only cost CPU and latency: turn them off.
2. Guest power plan: High performance (no core parking or timer coalescing).
3. Desktop effects for the sandbox user (provisioning/windows/tune_desktop.ps1).
Graphics changes apply at the next start of the VM; pass --restart to do a
clean shutdown and start now. Idempotent.
"""
from __future__ import annotations

import sys
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import libvirt  # noqa: E402

from windows_sandbox.ops import Sandbox  # noqa: E402

SPICE_TUNING = [("image", "compression", "off"), ("jpeg", "compression", "never"),
                ("zlib", "compression", "never"), ("playback", "compression", "off"),
                ("streaming", "mode", "off")]


def tune_spice(sb: Sandbox) -> bool:
    root = ET.fromstring(sb.lv.dom().XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))
    g = root.find("devices/graphics[@type='spice']")
    before = ET.tostring(g)
    for tag, attr, val in SPICE_TUNING:
        for old in g.findall(tag):
            g.remove(old)
        el = ET.SubElement(g, tag)
        el.set(attr, val)
    if ET.tostring(g) == before:
        return False
    sb.lv.conn.defineXML(ET.tostring(root, encoding="unicode"))
    return True


def main() -> int:
    sb = Sandbox()
    print("spice definition changed:", tune_spice(sb))
    if sb.lv.is_running():
        r = sb.ga.powershell("powercfg /setactive SCHEME_MIN; (powercfg /getactivescheme)", timeout=30)
        print("power plan:", r["stdout"].strip())
        if sb.gui_ready():
            script = (Path(__file__).resolve().parents[1] / "windows" / "tune_desktop.ps1").read_text()
            r = sb.run_in_desktop(script, timeout=120)
            print("desktop:", r["untrusted_guest_data"]["output"].strip(), "exit", r["exit_code"])
        else:
            print("desktop: user not signed in; run winvm login and re-run")
        if "--restart" in sys.argv:
            print("restart:", sb.shutdown(), sb.start())
        else:
            print("graphics settings apply at the next start (or pass --restart)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
