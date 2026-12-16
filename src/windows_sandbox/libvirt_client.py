"""Host-side VM control through libvirt (qemu:///system)."""
from __future__ import annotations

import struct
import time
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET

import libvirt

from . import netpolicy
from .config import Config
from .errors import WinVMError

libvirt.registerErrorHandler(lambda *_: None, None)

STATES = {
    libvirt.VIR_DOMAIN_NOSTATE: "nostate", libvirt.VIR_DOMAIN_RUNNING: "running",
    libvirt.VIR_DOMAIN_BLOCKED: "blocked", libvirt.VIR_DOMAIN_PAUSED: "paused",
    libvirt.VIR_DOMAIN_SHUTDOWN: "shutting-down", libvirt.VIR_DOMAIN_SHUTOFF: "shut-off",
    libvirt.VIR_DOMAIN_CRASHED: "crashed", libvirt.VIR_DOMAIN_PMSUSPENDED: "suspended",
}


# ---------------------------------------------------------------- host memory

def host_memory() -> dict:
    mi = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v = line.split(":", 1)
        mi[k] = int(v.split()[0]) // 1024  # MiB
    vm = dict(line.split() for line in Path("/proc/vmstat").read_text().splitlines())
    psi = Path("/proc/pressure/memory").read_text().split("\n")[0]
    return {
        "total_mib": mi["MemTotal"], "available_mib": mi["MemAvailable"],
        "swap_total_mib": mi["SwapTotal"], "swap_used_mib": mi["SwapTotal"] - mi["SwapFree"],
        "pswpin": int(vm.get("pswpin", 0)), "pswpout": int(vm.get("pswpout", 0)),
        "psi_some": psi,
    }


def host_memory_ok(cfg: Config) -> tuple[bool, dict]:
    m = host_memory()
    need = cfg.vm["memory_mib"] + cfg.vm["min_host_available_mib_after_start"]
    m["required_available_mib"] = need
    return m["available_mib"] >= need, m


# ---------------------------------------------------------------- PNG

def ppm_to_png(ppm: bytes) -> tuple[bytes, int, int]:
    """Convert a binary PPM (P6, maxval 255) screendump to PNG without dependencies."""
    if not ppm.startswith(b"P6"):
        raise WinVMError("screenshot_format", "unexpected screendump format")
    fields, pos = [], 2
    while len(fields) < 3:
        while ppm[pos:pos + 1].isspace():
            pos += 1
        if ppm[pos:pos + 1] == b"#":
            pos = ppm.index(b"\n", pos) + 1
            continue
        end = pos
        while not ppm[end:end + 1].isspace():
            end += 1
        fields.append(int(ppm[pos:end]))
        pos = end
    w, h, maxval = fields
    pos += 1
    if maxval != 255:
        raise WinVMError("screenshot_format", "unsupported PPM maxval")
    pix = ppm[pos:pos + w * h * 3]
    stride = w * 3
    raw = b"".join(b"\x00" + pix[y * stride:(y + 1) * stride] for y in range(h))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
    return png, w, h


# ---------------------------------------------------------------- client

class LibvirtClient:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._conn: libvirt.virConnect | None = None

    @property
    def conn(self) -> libvirt.virConnect:
        if self._conn is None:
            try:
                self._conn = libvirt.open(self.cfg.uri)
            except libvirt.libvirtError as e:
                raise WinVMError("libvirt_connect", f"cannot connect to {self.cfg.uri}: {e}") from e
        return self._conn

    def dom(self) -> libvirt.virDomain:
        try:
            return self.conn.lookupByName(self.cfg.vm_name)
        except libvirt.libvirtError as e:
            raise WinVMError("no_domain", f"domain {self.cfg.vm_name!r} not found") from e

    def state(self) -> str:
        return STATES.get(self.dom().state()[0], "unknown")

    def is_running(self) -> bool:
        return self.dom().isActive() == 1

    def require_running(self) -> libvirt.virDomain:
        d = self.dom()
        if not d.isActive():
            raise WinVMError("not_running", "the VM is not running")
        return d

    # -- lifecycle
    def ensure_network(self) -> None:
        net = self.conn.networkLookupByName(self.cfg.net["name"])
        if not net.isActive():
            net.create()

    def start(self, force_memory: bool = False) -> dict:
        d = self.dom()
        if d.isActive():
            return {"started": False, "state": self.state(), "detail": "already running"}
        ok, mem = host_memory_ok(self.cfg)
        if not ok and not force_memory:
            raise WinVMError("host_memory", "not enough available host memory to start the VM safely",
                             details=mem)
        self.ensure_network()
        t0 = time.monotonic()
        d.create()
        return {"started": True, "state": self.state(), "host_memory_before": mem,
                "start_call_s": round(time.monotonic() - t0, 3)}

    def shutdown(self, timeout: int = 180, agent_first: bool = True) -> dict:
        d = self.dom()
        if not d.isActive():
            return {"stopped": True, "detail": "already shut off"}
        method = "acpi"
        try:
            if agent_first:
                d.shutdownFlags(libvirt.VIR_DOMAIN_SHUTDOWN_GUEST_AGENT)
                method = "guest-agent"
            else:
                raise libvirt.libvirtError("skip")
        except libvirt.libvirtError:
            d.shutdownFlags(libvirt.VIR_DOMAIN_SHUTDOWN_ACPI_POWER_BTN)
            method = "acpi"
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if not d.isActive():
                return {"stopped": True, "method": method, "seconds": round(time.monotonic() - t0, 1)}
            time.sleep(1)
        raise WinVMError("shutdown_timeout", f"guest did not shut down within {timeout}s (not forced)")

    def force_off(self) -> dict:
        d = self.dom()
        if d.isActive():
            d.destroy()
        return {"stopped": True, "method": "destroy"}

    def reboot(self) -> dict:
        d = self.require_running()
        try:
            d.reboot(libvirt.VIR_DOMAIN_REBOOT_GUEST_AGENT)
            return {"rebooting": True, "method": "guest-agent"}
        except libvirt.libvirtError:
            d.reboot(libvirt.VIR_DOMAIN_REBOOT_ACPI_POWER_BTN)
            return {"rebooting": True, "method": "acpi"}

    # -- inspection
    def info(self) -> dict:
        d = self.dom()
        st, maxmem, mem, ncpu, cputime = d.info()
        out: dict = {"name": self.cfg.vm_name, "state": STATES.get(st, "unknown"), "vcpus": ncpu,
                     "max_memory_mib": maxmem // 1024, "memory_mib": mem // 1024,
                     "persistent": bool(d.isPersistent()), "autostart": bool(d.autostart())}
        root = ET.fromstring(d.XMLDesc(0))
        out["network_mode"] = self.network_mode(root)
        out["kvm"] = root.get("type") == "kvm"
        if d.isActive():
            out["cpu_time_s"] = round(cputime / 1e9, 1)
            try:
                ms = d.memoryStats()
                out["memory_stats_mib"] = {k: v // 1024 for k, v in ms.items() if k != "last_update"}
            except libvirt.libvirtError:
                pass
        disk = root.find("./devices/disk[@device='disk']/source")
        if disk is not None:
            p = Path(disk.get("file"))
            try:
                st_ = p.stat()
                out["disk"] = {"path": str(p), "virtual_gib": self.cfg.vm["disk_gib"],
                               "allocated_gib": round(st_.st_blocks * 512 / 2**30, 2)}
            except OSError:
                try:
                    cap, alloc, phys = d.blockInfo("sda")
                    out["disk"] = {"path": str(p), "virtual_gib": round(cap / 2**30, 1),
                                   "allocated_gib": round(alloc / 2**30, 2)}
                except libvirt.libvirtError:
                    out["disk"] = {"path": str(p)}
        return out

    def cpu_percent(self, interval: float = 5.0) -> float:
        d = self.require_running()
        c0 = d.info()[4]
        t0 = time.monotonic()
        time.sleep(interval)
        c1 = d.info()[4]
        dt = time.monotonic() - t0
        return round((c1 - c0) / 1e9 / dt * 100 / d.info()[3], 2)  # % of the VM's vCPUs

    def network_mode(self, root: ET.Element | None = None) -> str:
        root = root if root is not None else ET.fromstring(self.dom().XMLDesc(0))
        fr = root.find("./devices/interface/filterref")
        name = fr.get("filter") if fr is not None else None
        return {netpolicy.FILTER_OFFLINE: "offline", netpolicy.FILTER_ONLINE: "online"}.get(name, f"UNKNOWN:{name}")

    def set_network_mode(self, online: bool) -> dict:
        d = self.dom()
        xml = netpolicy.interface_xml(self.cfg, online)
        flags = libvirt.VIR_DOMAIN_AFFECT_CONFIG
        if d.isActive():
            flags |= libvirt.VIR_DOMAIN_AFFECT_LIVE
        d.updateDeviceFlags(xml, flags)
        return {"network_mode": self.network_mode()}

    def screenshot(self, dest: Path) -> dict:
        d = self.require_running()
        t0 = time.monotonic()
        st = self.conn.newStream(0)
        d.screenshot(st, 0, 0)
        chunks = []
        while True:
            b = st.recv(1 << 20)
            if not b:
                break
            chunks.append(b)
        st.finish()
        data = b"".join(chunks)
        if data.startswith(b"\x89PNG"):
            png = data
            w, h = struct.unpack(">II", data[16:24])
        else:
            png, w, h = ppm_to_png(data)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(png)
        return {"path": str(dest), "width": w, "height": h, "seconds": round(time.monotonic() - t0, 3)}

    def xml(self) -> str:
        return self.dom().XMLDesc(libvirt.VIR_DOMAIN_XML_SECURE)
