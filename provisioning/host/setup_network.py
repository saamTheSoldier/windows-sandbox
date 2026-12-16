#!/usr/bin/env python3
"""Define the isolated sandbox network and nwfilters. Idempotent.

Needs only membership of the libvirt group: libvirtd applies the rules.
Usage: setup_network.py [--print]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import libvirt  # noqa: E402

from windows_sandbox import config, netpolicy  # noqa: E402


def main() -> int:
    cfg = config.load()
    if "--print" in sys.argv:
        print(netpolicy.network_xml(cfg))
        for _, xml in netpolicy.all_filters(cfg):
            print(xml)
        return 0
    conn = libvirt.open(cfg.uri)
    # nwfilterDefineXML replaces an existing filter of the same name when the XML carries
    # its UUID, and libvirt re-applies it to running guests that reference it.
    for name, xml in netpolicy.all_filters(cfg):
        try:
            uuid = conn.nwfilterLookupByName(name).UUIDString()
            xml = xml.replace(">", f"><uuid>{uuid}</uuid>", 1)
        except libvirt.libvirtError:
            pass
        conn.nwfilterDefineXML(xml)
        print(f"nwfilter {name}: defined")
    name = cfg.net["name"]
    try:
        net = conn.networkLookupByName(name)
        print(f"network {name}: exists (left unchanged)")
    except libvirt.libvirtError:
        net = conn.networkDefineXML(netpolicy.network_xml(cfg))
        print(f"network {name}: defined")
    if not net.isActive():
        net.create()
        print(f"network {name}: started")
    net.setAutostart(False)
    print(f"network {name}: active={bool(net.isActive())} autostart={bool(net.autostart())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
