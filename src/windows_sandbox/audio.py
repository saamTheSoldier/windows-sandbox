"""Sound for the guest: output always on, microphone off unless switched on.

Output: one ich9 (Intel HDA) sound card whose audio backend is SPICE, so sound
plays on the laptop through the SPICE client (winvm viewer / virt-viewer). With
no viewer connected the sound is discarded.

Microphone: the HDA codec decides whether Windows sees an input at all.
  mic off -> <codec type='output'/>  (hda-output: speaker only, no input device)
  mic on  -> <codec type='micro'/>   (hda-micro: speaker plus microphone input)
While the mic is on, the SPICE client sends the laptop microphone to the guest
whenever a program in Windows records. The codec cannot change on a running VM,
so set_mic() edits the persistent definition and, when the VM is running and a
restart is allowed, shuts it down cleanly and starts it again.
"""
from __future__ import annotations

from xml.etree import ElementTree as ET

import libvirt

from .config import Config
from .errors import WinVMError
from .libvirt_client import LibvirtClient

MIC_CODEC = {False: "output", True: "micro"}
SOUND_MODEL = "ich9"
AUDIO_ID = "1"


def sound_xml(mic: bool) -> str:
    return (f"<sound model='{SOUND_MODEL}'><codec type='{MIC_CODEC[mic]}'/>"
            f"<audio id='{AUDIO_ID}'/></sound>")


def _mic_of(devices: ET.Element | None) -> bool | None:
    """True/False for the mic state of a <devices> element, None without sound."""
    if devices is None:
        return None
    snd = devices.findall("sound")
    if not snd:
        return None
    return any(c.get("type") in ("micro", "duplex") for s in snd for c in s.findall("codec"))


class Audio:
    def __init__(self, cfg: Config, lv: LibvirtClient):
        self.cfg = cfg
        self.lv = lv

    def _inactive(self) -> ET.Element:
        return ET.fromstring(self.lv.dom().XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))

    def status(self) -> dict:
        pers = self._inactive().find("devices")
        mic_cfg = _mic_of(pers)
        backend = pers.find("audio")
        s = {"output": mic_cfg is not None and backend is not None and backend.get("type") == "spice",
             "mic": "on" if mic_cfg else "off"}
        if self.lv.is_running():
            mic_live = _mic_of(ET.fromstring(self.lv.xml()).find("devices"))
            s["mic_live"] = "on" if mic_live else "off"
            s["output_live"] = mic_live is not None
            s["restart_pending"] = (mic_live != mic_cfg)
        return s

    def define(self, mic: bool) -> bool:
        """Write sound + SPICE audio into the persistent definition. Returns True if it changed."""
        root = self._inactive()
        dev = root.find("devices")
        before = ET.tostring(dev)
        for s in dev.findall("sound"):
            dev.remove(s)
        for a in dev.findall("audio"):
            dev.remove(a)
        dev.append(ET.fromstring(sound_xml(mic)))
        dev.append(ET.fromstring(f"<audio id='{AUDIO_ID}' type='spice'/>"))
        if ET.tostring(dev) == before:
            return False
        uuid = root.findtext("uuid")
        self.lv.conn.defineXML(ET.tostring(root, encoding="unicode"))
        if self.lv.dom().UUIDString() != uuid:
            raise WinVMError("redefine_mismatch", "domain UUID changed while redefining")
        return True

    def set_mic(self, on: bool, restart: bool, start_fn, shutdown_fn) -> dict:
        changed = self.define(on)
        r: dict = {"mic": "on" if on else "off", "definition_changed": changed}
        st = self.status()
        if self.lv.is_running() and st.get("restart_pending"):
            if not restart:
                r["restart_pending"] = True
                r["detail"] = "takes effect at the next start of the VM"
                return r
            r["shutdown"] = shutdown_fn()
            r["start"] = start_fn()
        r |= {k: v for k, v in self.status().items() if k != "mic"}
        return r
