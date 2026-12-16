"""Domain definition and installation media for the sandbox VM."""
from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import netpolicy
from .config import Config

OVMF_VARS_TEMPLATE = "/usr/share/OVMF/OVMF_VARS_4M.ms.fd"
DRIVERS = ["vioscsi", "viostor", "NetKVM", "Balloon", "vioserial", "viogpudo", "vioinput", "viorng"]
DRIVE_LETTERS = "DEFGHIJ"


def paths(cfg: Config) -> dict[str, Path]:
    p = cfg.pool_path
    n = cfg.vm_name
    return {
        "disk": p / f"{n}.qcow2",
        "nvram": p / f"{n}_VARS.fd",
        "tpm": p / "tpm",
        "win_iso": next(iter(sorted((p / "downloads").glob("*CLIENT_LTSC_EVAL_x64FRE_en-us.iso"))), p / "missing.iso"),
        "virtio_iso": next(iter(sorted((p / "downloads").glob("virtio-win-*.iso"))), p / "missing.iso"),
        "unattend_iso": p / "wsb-unattend.iso",
        "software_iso": p / "wsb-software.iso",
        "software_dir": p / "software",
    }


def _cdrom(dev: str, path: Path | None) -> str:
    src = f"<source file='{path}'/>" if path else ""
    return (f"<disk type='file' device='cdrom'><driver name='qemu' type='raw'/>{src}"
            f"<target dev='{dev}' bus='sata'/><readonly/></disk>")


def domain_xml(cfg: Config, *, install: bool, online: bool = False, cdroms: list[Path | None] | None = None,
               tpm_source: bool = False, uuid: str | None = None) -> str:
    v = cfg.vm
    pt = paths(cfg)
    mem = v["memory_mib"]
    maxmem = mem if install else v["max_memory_mib"]
    if cdroms is None:
        cdroms = [pt["win_iso"], pt["virtio_iso"], pt["unattend_iso"]] if install else [None]
    cd_xml = "\n    ".join(_cdrom(f"sd{chr(ord('b') + i)}", c) for i, c in enumerate(cdroms))
    # Ubuntu's swtpm AppArmor profile only allows /var/lib/libvirt/swtpm, so the
    # vTPM state stays in libvirt's default location unless tpm_source is set.
    tpm_src = f"<source type='dir' path='{pt['tpm']}'/>" if tpm_source else ""
    return f"""<domain type='kvm'>
  <name>{cfg.vm_name}</name>{f"<uuid>{uuid}</uuid>" if uuid else ""}
  <title>Windows 11 Enterprise LTSC 2024 sandbox</title>
  <description>Managed by ~/tools/windows-sandbox (winvm). Isolated network {cfg.net['name']}.</description>
  <memory unit='MiB'>{maxmem}</memory>
  <currentMemory unit='MiB'>{mem}</currentMemory>
  <vcpu placement='static'>{v['vcpus']}</vcpu>
  <os firmware='efi'>
    <type arch='x86_64' machine='q35'>hvm</type>
    <firmware>
      <feature enabled='yes' name='enrolled-keys'/>
      <feature enabled='yes' name='secure-boot'/>
    </firmware>
    <loader readonly='yes' secure='yes' type='pflash'/>
    <nvram>{pt['nvram']}</nvram>
    <boot dev='hd'/>
    <boot dev='cdrom'/>
    <bootmenu enable='no'/>
  </os>
  <features>
    <acpi/>
    <apic/>
    <hyperv mode='custom'>
      <relaxed state='on'/>
      <vapic state='on'/>
      <spinlocks state='on' retries='8191'/>
      <vpindex state='on'/>
      <runtime state='on'/>
      <synic state='on'/>
      <stimer state='on'/>
      <reset state='on'/>
      <frequencies state='on'/>
      <tlbflush state='on'/>
      <ipi state='on'/>
    </hyperv>
    <vmport state='off'/>
    <smm state='on'/>
  </features>
  <cpu mode='host-passthrough' check='none' migratable='on'>
    <topology sockets='1' dies='1' clusters='1' cores='{v['vcpus']}' threads='1'/>
    <feature policy='disable' name='vmx'/>
  </cpu>
  <clock offset='localtime'>
    <timer name='rtc' tickpolicy='catchup'/>
    <timer name='pit' tickpolicy='delay'/>
    <timer name='hpet' present='no'/>
    <timer name='hypervclock' present='yes'/>
  </clock>
  <on_poweroff>destroy</on_poweroff>
  <on_reboot>restart</on_reboot>
  <on_crash>destroy</on_crash>
  <pm>
    <suspend-to-mem enabled='no'/>
    <suspend-to-disk enabled='no'/>
  </pm>
  <devices>
    <controller type='scsi' index='0' model='virtio-scsi'/>
    <controller type='usb' index='0' model='qemu-xhci' ports='4'/>
    <disk type='file' device='disk'>
      <driver name='qemu' type='qcow2' cache='none' io='native' discard='unmap' detect_zeroes='unmap'/>
      <source file='{pt['disk']}'/>
      <target dev='sda' bus='scsi'/>
    </disk>
    {cd_xml}
    {netpolicy.interface_xml(cfg, online).strip()}
    <channel type='unix'>
      <target type='virtio' name='org.qemu.guest_agent.0'/>
    </channel>
    <input type='tablet' bus='virtio'/>
    <input type='keyboard' bus='ps2'/>
    <input type='mouse' bus='ps2'/>
    <graphics type='spice'>
      <listen type='none'/>
      <clipboard copypaste='no'/>
      <filetransfer enable='no'/>
      <gl enable='no'/>
      <!-- local socket only: compression and video streaming would only add CPU and latency -->
      <image compression='off'/>
      <jpeg compression='never'/>
      <zlib compression='never'/>
      <playback compression='off'/>
      <streaming mode='off'/>
    </graphics>
    <sound model='ich9'><codec type='output'/><audio id='1'/></sound>
    <audio id='1' type='spice'/>
    <video>
      <model type='virtio' heads='1' primary='yes'/>
    </video>
    <tpm model='tpm-crb'>
      <backend type='emulator' version='2.0'>{tpm_src}</backend>
    </tpm>
    <memballoon model='virtio' autodeflate='on' freePageReporting='on'>
      <stats period='5'/>
    </memballoon>
    <rng model='virtio'>
      <backend model='random'>/dev/urandom</backend>
    </rng>
  </devices>
</domain>
"""


def ensure_disk(cfg: Config) -> Path:
    disk = paths(cfg)["disk"]
    if not disk.exists():
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-o", "cluster_size=65536,lazy_refcounts=on",
                        str(disk), f"{cfg.vm['disk_gib']}G"], check=True)
        disk.chmod(0o600)
    return disk


def ensure_nvram(cfg: Config) -> Path:
    nv = paths(cfg)["nvram"]
    if not nv.exists():
        shutil.copyfile(OVMF_VARS_TEMPLATE, nv)
        nv.chmod(0o600)
    return nv


def _xorriso(src_dir: Path, out: Path, label: str) -> None:
    tmp = out.with_suffix(".iso.part")
    subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-iso-level", "3", "-J", "-joliet-long", "-R",
                    "-V", label, "-o", str(tmp), str(src_dir)], check=True)
    os.chmod(tmp, 0o600)
    tmp.rename(out)


def _crlf(text: str) -> bytes:
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode()


def build_unattend_iso(cfg: Config) -> Path:
    """Build the small unattend ISO with a fresh single-use bootstrap password.

    The password exists only in memory and inside this ISO, which is deleted after
    setup; the host then sets the real passwords from the keyring through QGA.
    """
    root = cfg.root / "provisioning" / "unattended"
    tpl = (root / "autounattend.xml.template").read_text()
    entries, key = [], 1
    for letter in DRIVE_LETTERS:
        for drv in DRIVERS:
            entries.append(f'        <PathAndCredentials wcm:action="add" wcm:keyValue="{key}">'
                           f"<Path>{letter}:\\{drv}\\w11\\amd64</Path></PathAndCredentials>")
            key += 1
    bootstrap = secrets.token_urlsafe(18) + "aA1-"
    xml = (tpl.replace("{{DRIVER_PATHS}}", "\n".join(entries))
              .replace("{{TIMEZONE}}", cfg.guest["timezone"])
              .replace("{{ADMIN_USER}}", cfg.guest["admin_user"])
              .replace("{{BOOTSTRAP_PASSWORD}}", bootstrap))
    out = paths(cfg)["unattend_iso"]
    with tempfile.TemporaryDirectory(prefix="wsb-unattend-", dir=os.environ.get("XDG_RUNTIME_DIR")) as td:
        t = Path(td)
        os.chmod(t, 0o700)
        (t / "autounattend.xml").write_bytes(xml.encode("utf-8"))
        (t / "wsb").mkdir()
        (t / "wsb" / "SetupComplete.cmd").write_bytes(_crlf((root / "SetupComplete.cmd").read_text()))
        _xorriso(t, out, "WSB_UNATTEND")
    return out


def build_software_iso(cfg: Config) -> Path:
    """Pack downloaded installers, wheels and guest scripts into a read-only ISO."""
    pt = paths(cfg)
    out = pt["software_iso"]
    with tempfile.TemporaryDirectory(prefix="wsb-software-", dir=str(cfg.pool_path)) as td:
        t = Path(td)
        shutil.copytree(pt["software_dir"], t / "software", copy_function=os.link
                        if os.stat(pt["software_dir"]).st_dev == os.stat(t).st_dev else shutil.copy2)
        scripts = t / "scripts"
        scripts.mkdir()
        for f in sorted((cfg.root / "provisioning" / "windows").iterdir()):
            if f.is_file():
                data = f.read_text()
                (scripts / f.name).write_bytes(_crlf(data) if f.suffix in (".ps1", ".cmd", ".bat") else data.encode())
        _xorriso(t, out, "WSB_SOFTWARE")
    return out
