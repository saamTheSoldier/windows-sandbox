#!/usr/bin/env python3
"""Create the windows-sandbox VM and start the unattended Windows installation.

Idempotent: an existing domain is never redefined or touched. Refuses to start
when the host does not have enough available memory.

Usage: create_vm.py [--no-start]
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import libvirt  # noqa: E402

from windows_sandbox import config, provision  # noqa: E402
from windows_sandbox.libvirt_client import host_memory_ok  # noqa: E402

libvirt.registerErrorHandler(lambda *_: None, None)


def main() -> int:
    cfg = config.load()
    conn = libvirt.open(cfg.uri)
    try:
        conn.lookupByName(cfg.vm_name)
        print(f"domain {cfg.vm_name} already exists: not redefining it")
        return 0
    except libvirt.libvirtError:
        pass
    pt = provision.paths(cfg)
    for k in ("win_iso", "virtio_iso"):
        if not pt[k].exists():
            print(f"missing {k}: {pt[k]}", file=sys.stderr)
            return 1
    net = conn.networkLookupByName(cfg.net["name"])
    if not net.isActive():
        net.create()
    provision.ensure_disk(cfg)
    provision.ensure_nvram(cfg)
    provision.build_unattend_iso(cfg)
    conn.storagePoolLookupByName(cfg.vm["pool"]).refresh(0)
    xml = provision.domain_xml(cfg, install=True)
    dom = conn.defineXML(xml)
    dom.setAutostart(False)
    print(f"domain {cfg.vm_name} defined")
    if "--no-start" in sys.argv:
        return 0
    ok, info = host_memory_ok(cfg)
    print(f"host memory check: {info}")
    if not ok:
        print("not starting: not enough host memory available", file=sys.stderr)
        return 2
    dom.create()
    print("started; pressing Enter at the 'Press any key to boot from CD' prompt")
    t0 = time.time()
    while time.time() - t0 < 25:
        try:
            dom.sendKey(libvirt.VIR_KEYCODE_SET_LINUX, 0, [28], 1, 0)  # KEY_ENTER
        except libvirt.libvirtError:
            pass
        time.sleep(1.0)
    print("Windows Setup should be running")
    return 0


if __name__ == "__main__":
    sys.exit(main())
