"""On-demand webcam passthrough as a live, non-persistent libvirt USB hostdev.

camera on  -> attachDeviceFlags(AFFECT_LIVE): QEMU claims the device, the host
              loses it (uvcvideo is unbound) until camera off.
camera off -> detachDeviceFlags(AFFECT_LIVE): the host driver binds again.
Nothing is written to the persistent domain definition, so every fresh start of
the VM begins with the camera detached. A reboot from inside Windows keeps the
same QEMU process and therefore keeps the camera; winvm reboot detaches first.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from xml.etree import ElementTree as ET

import libvirt

from .config import Config
from .errors import WinVMError
from .libvirt_client import LibvirtClient


def _hex(v: str) -> int:
    return int(v, 16)


class Camera:
    def __init__(self, cfg: Config, lv: LibvirtClient):
        self.cfg = cfg
        self.lv = lv
        c = cfg.raw.get("camera") or {}
        if not c:
            raise WinVMError("no_camera", "no [camera] section in config")
        self.vendor = _hex(c["vendor"])
        self.product = _hex(c["product"])
        self.name = c.get("name", "camera")

    def hostdev_xml(self) -> str:
        return (f"<hostdev mode='subsystem' type='usb' managed='yes'>"
                f"<source startupPolicy='optional'><vendor id='0x{self.vendor:04x}'/>"
                f"<product id='0x{self.product:04x}'/></source></hostdev>")

    def matches(self, hd: ET.Element) -> bool:
        v = hd.find("source/vendor")
        p = hd.find("source/product")
        return (hd.get("type") == "usb" and v is not None and p is not None
                and _hex(v.get("id")) == self.vendor and _hex(p.get("id")) == self.product)

    def host_device(self) -> dict | None:
        for d in Path("/sys/bus/usb/devices").iterdir():
            try:
                if (int((d / "idVendor").read_text(), 16) == self.vendor
                        and int((d / "idProduct").read_text(), 16) == self.product):
                    drivers = sorted({os.path.basename(os.path.realpath(i / "driver"))
                                      for i in d.parent.glob(d.name + ":*") if (i / "driver").exists()})
                    return {"sysfs": d.name, "bus": int((d / "busnum").read_text()),
                            "device": int((d / "devnum").read_text()), "host_drivers": drivers}
            except (OSError, ValueError):
                continue
        return None

    def attached(self) -> bool:
        d = self.lv.dom()
        if not d.isActive():
            return False
        root = ET.fromstring(d.XMLDesc(0))
        return any(self.matches(h) for h in root.findall("devices/hostdev"))

    def status(self) -> dict:
        hd = self.host_device()
        return {"camera": "on" if self.attached() else "off", "device": self.name,
                "id": f"{self.vendor:04x}:{self.product:04x}", "present_on_host": hd is not None,
                "host_side": hd}

    def on(self) -> dict:
        d = self.lv.require_running()
        if self.attached():
            return self.status() | {"detail": "already attached"}
        if self.host_device() is None:
            raise WinVMError("camera_missing", f"{self.name} is not connected to the host")
        try:
            d.attachDeviceFlags(self.hostdev_xml(), libvirt.VIR_DOMAIN_AFFECT_LIVE)
        except libvirt.libvirtError as e:
            raise WinVMError("camera_attach", f"attach failed: {e}") from e
        time.sleep(1)
        return self.status()

    def off(self) -> dict:
        d = self.lv.dom()
        if not d.isActive() or not self.attached():
            return self.status() | {"detail": "not attached"}
        try:
            d.detachDeviceFlags(self.hostdev_xml(), libvirt.VIR_DOMAIN_AFFECT_LIVE)
        except libvirt.libvirtError as e:
            raise WinVMError("camera_detach", f"detach failed: {e}") from e
        for _ in range(20):
            if not self.attached():
                break
            time.sleep(0.5)
        time.sleep(1.5)  # let the host re-bind uvcvideo
        return self.status()
