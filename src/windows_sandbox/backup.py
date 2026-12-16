"""Offline recovery points and full backups.

libvirt cannot take internal snapshots of this VM (UEFI pflash NVRAM in raw
format), and external snapshots do not cover NVRAM. So a recovery point is
taken with the VM shut off and consists of:

  * a qcow2 internal snapshot named wsb-<name> inside the VM disk (copy-on-write:
    no full disk duplication),
  * a copy of the UEFI NVRAM (Secure Boot variables, boot entries),
  * the domain XML.

The vTPM state stays in libvirt's default directory, which only root can read
(Ubuntu's swtpm AppArmor profile forbids other locations), so it is not part of a
recovery point. Device encryption is disabled in the guest, so nothing in the
guest depends on rolling the TPM back.

A full backup (backup) exports the current disk to a separate compressed qcow2.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from xml.etree import ElementTree as ET

from . import provision
from .config import Config
from .errors import WinVMError
from .libvirt_client import LibvirtClient
from .security import safe_name

TAG_PREFIX = "wsb-"


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


class BackupManager:
    def __init__(self, cfg: Config, lv: LibvirtClient):
        self.cfg = cfg
        self.lv = lv
        self.root = cfg.backup_dir
        self.pt = provision.paths(cfg)

    def _require_off(self) -> None:
        if self.lv.is_running():
            raise WinVMError("vm_running", "shut the VM down first (winvm shutdown)")

    def _disk_snapshots(self) -> dict[str, dict]:
        if self.lv.is_running():
            # While running, libvirt hands the image to the qemu user: ask QEMU itself.
            from .qmp_client import QMPClient
            out = {}
            for dev in QMPClient(self.lv).command("query-block") or []:
                img = (dev.get("inserted") or {}).get("image") or {}
                if img.get("filename") == str(self.pt["disk"]):
                    for sn in img.get("snapshots") or []:
                        if sn["name"].startswith(TAG_PREFIX):
                            out[sn["name"]] = {"vm_state_size": sn.get("vm-state-size"),
                                               "date": time.strftime("%Y-%m-%d %H:%M:%S",
                                                                     time.localtime(sn.get("date-sec", 0)))}
            return out
        r = subprocess.run(["qemu-img", "snapshot", "-l", "-U", "--output=json", str(self.pt["disk"])],
                           capture_output=True, text=True)
        if r.returncode != 0:
            # Older qemu-img has no --output for snapshot -l; parse the table.
            r = subprocess.run(["qemu-img", "snapshot", "-l", "-U", str(self.pt["disk"])],
                               capture_output=True, text=True, check=True)
            out = {}
            for line in r.stdout.splitlines():
                m = re.match(r"^\s*\d+\s+(\S+)\s+(\S+\s*\S*)\s+(\S+ \S+)", line)
                if m and m.group(1).startswith(TAG_PREFIX):
                    out[m.group(1)] = {"vm_state_size": m.group(2), "date": m.group(3)}
            return out
        return {s["name"]: s for s in json.loads(r.stdout or "[]") if s["name"].startswith(TAG_PREFIX)}

    def list(self) -> list[dict]:
        snaps = self._disk_snapshots()
        out = []
        if self.root.exists():
            for d in sorted(self.root.iterdir()):
                meta = d / "meta.json"
                if meta.exists():
                    m = json.loads(meta.read_text())
                    m["disk_snapshot_present"] = m.get("tag") in snaps if m.get("kind") == "point" else None
                    out.append(m)
        return out

    def snapshot(self, name: str, description: str = "") -> dict:
        name = safe_name(name, "recovery point name")
        self._require_off()
        dest = self.root / name
        tag = TAG_PREFIX + name
        if dest.exists() or tag in self._disk_snapshots():
            raise WinVMError("exists", f"recovery point {name!r} already exists; it is never overwritten")
        self.root.mkdir(mode=0o700, exist_ok=True)
        t0 = time.monotonic()
        subprocess.run(["qemu-img", "snapshot", "-c", tag, str(self.pt["disk"])], check=True)
        dest.mkdir(mode=0o700)
        try:
            shutil.copyfile(self.pt["nvram"], dest / "nvram.fd")
            (dest / "domain.xml").write_text(self.lv.xml())
            meta = {"name": name, "kind": "point", "tag": tag, "description": description,
                    "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "nvram_sha256": _sha256(dest / "nvram.fd"),
                    "disk": str(self.pt["disk"]), "tpm_included": False}
            (dest / "meta.json").write_text(json.dumps(meta, indent=2))
        except Exception:
            subprocess.run(["qemu-img", "snapshot", "-d", tag, str(self.pt["disk"])])
            shutil.rmtree(dest, ignore_errors=True)
            raise
        meta["seconds"] = round(time.monotonic() - t0, 2)
        return meta

    def restore(self, name: str) -> dict:
        name = safe_name(name, "recovery point name")
        self._require_off()
        src = self.root / name
        meta_p = src / "meta.json"
        if not meta_p.exists():
            raise WinVMError("not_found", f"recovery point {name!r} not found")
        meta = json.loads(meta_p.read_text())
        if meta.get("kind") != "point":
            raise WinVMError("wrong_kind", "use restore-backup for full backups")
        if _sha256(src / "nvram.fd") != meta["nvram_sha256"]:
            raise WinVMError("corrupt", "stored NVRAM does not match its recorded checksum")
        if meta["tag"] not in self._disk_snapshots():
            raise WinVMError("corrupt", f"disk snapshot {meta['tag']} is missing from the qcow2 image")
        t0 = time.monotonic()
        subprocess.run(["qemu-img", "snapshot", "-a", meta["tag"], str(self.pt["disk"])], check=True)
        shutil.copyfile(src / "nvram.fd", self.pt["nvram"])
        self._redefine(src / "domain.xml")
        return {"restored": name, "seconds": round(time.monotonic() - t0, 2)}

    def _redefine(self, xml_path: Path) -> None:
        xml = xml_path.read_text()
        root = ET.fromstring(xml)
        cur = self.lv.dom().UUIDString()
        u = root.find("uuid")
        if u is not None and u.text != cur:
            raise WinVMError("uuid_mismatch", "stored domain XML belongs to a different VM")
        self.lv.conn.defineXML(xml)

    def delete(self, name: str) -> dict:
        name = safe_name(name, "recovery point name")
        self._require_off()
        src = self.root / name
        meta = json.loads((src / "meta.json").read_text()) if (src / "meta.json").exists() else {}
        if meta.get("kind") == "point" and meta.get("tag") in self._disk_snapshots():
            subprocess.run(["qemu-img", "snapshot", "-d", meta["tag"], str(self.pt["disk"])], check=True)
        if src.exists():
            shutil.rmtree(src)
        return {"deleted": name}

    def full_backup(self, name: str | None = None) -> dict:
        self._require_off()
        name = safe_name(name or time.strftime("full-%Y%m%d-%H%M%S"), "backup name")
        dest = self.root / name
        if dest.exists():
            raise WinVMError("exists", f"backup {name!r} already exists; it is never overwritten")
        self.root.mkdir(mode=0o700, exist_ok=True)
        dest.mkdir(mode=0o700)
        t0 = time.monotonic()
        try:
            subprocess.run(["qemu-img", "convert", "-p" if False else "-q", "-c", "-O", "qcow2",
                            str(self.pt["disk"]), str(dest / "disk.qcow2")], check=True)
            subprocess.run(["qemu-img", "check", "-q", str(dest / "disk.qcow2")], check=True)
            shutil.copyfile(self.pt["nvram"], dest / "nvram.fd")
            (dest / "domain.xml").write_text(self.lv.xml())
            meta = {"name": name, "kind": "full", "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "disk_sha256": _sha256(dest / "disk.qcow2"), "nvram_sha256": _sha256(dest / "nvram.fd"),
                    "size_gib": round((dest / "disk.qcow2").stat().st_size / 2**30, 2), "tpm_included": False}
            (dest / "meta.json").write_text(json.dumps(meta, indent=2))
        except Exception:
            shutil.rmtree(dest, ignore_errors=True)
            raise
        meta["seconds"] = round(time.monotonic() - t0, 1)
        return meta

    def restore_full(self, name: str) -> dict:
        name = safe_name(name, "backup name")
        self._require_off()
        src = self.root / name
        meta = json.loads((src / "meta.json").read_text())
        if meta.get("kind") != "full":
            raise WinVMError("wrong_kind", "not a full backup")
        if _sha256(src / "disk.qcow2") != meta["disk_sha256"]:
            raise WinVMError("corrupt", "backup disk does not match its recorded checksum")
        disk = self.pt["disk"]
        tmp = disk.with_suffix(".restore.qcow2")
        subprocess.run(["qemu-img", "convert", "-q", "-O", "qcow2", str(src / "disk.qcow2"), str(tmp)], check=True)
        tmp.chmod(0o600)
        # Keep the replaced disk (and its recovery points) instead of deleting it.
        keep = disk.with_suffix(f".before-restore-{time.strftime('%Y%m%d-%H%M%S')}.qcow2")
        disk.rename(keep)
        tmp.rename(disk)
        shutil.copyfile(src / "nvram.fd", self.pt["nvram"])
        self._redefine(src / "domain.xml")
        return {"restored": name, "previous_disk_kept_at": str(keep)}
