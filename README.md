<div align="center">

# windows-sandbox

**A disposable, locked-down Windows 11 on your Linux desktop.**

Run Windows-only or untrusted programs in a KVM virtual machine that cannot see
your files, your local network or your devices, and drive it from one command,
a control panel, or an AI agent.

[![License: PolyForm NC / Small Business](https://img.shields.io/badge/license-PolyForm%20NC%20%2F%20Small%20Business-4b7bec)](LICENSE.md)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab)
![Host: Ubuntu + KVM](https://img.shields.io/badge/host-Ubuntu%20%2B%20KVM-e95420)
![Guest: Windows 11 LTSC](https://img.shields.io/badge/guest-Windows%2011%20LTSC-0078d4)
![MCP server](https://img.shields.io/badge/MCP-21%20tools-8a2be2)

[Website](https://saamthesoldier.github.io/windows-sandbox/) ·
[فارسی](README.fa.md) ·
[Quick start](#quick-start) ·
[Security model](#security-model) ·
[License](#license)

</div>

## What it is

windows-sandbox brings up an isolated Windows 11 virtual machine (VM) on an
Ubuntu host with libvirt and KVM, and gives you one command, `winvm`, to run it.
Use it to open Windows-only programs, or programs you do not trust, without
giving them your files, your local network, or your devices.

| | |
| --- | --- |
| 🔒 **Offline by default** | The guest starts with no Internet. `winvm net online` opens the public Internet only; private networks, the host, Tailscale and cloud metadata stay blocked in both modes. |
| 🧱 **Nothing shared** | No shared folders, no USB or drive redirection, and the RDP clipboard stays off until you turn it on. Files go in and out through one upload and one download folder. |
| ⏪ **Recovery points** | Snapshot the disk, UEFI variables and domain XML, and roll back after testing something risky. Full compressed backups too. |
| ⚡ **Fast desktop** | The VM has no GPU, so `winvm rdp` opens FreeRDP with the GFX progressive codec instead of SPICE bitmaps. The desktop resizes with the window. |
| 🎛️ **Three front ends** | The `winvm` command line, the `winvm-gui` GTK 4 control panel (English and Persian), and the `winvm-mcp` server for AI agents. |
| 🤖 **Agent ready** | The MCP server's `vm_*` and `windows_*` tools let an agent start the VM, click, type, read UI trees and take screenshots. Risky actions need `confirm=true`, and guest output comes back marked as untrusted. |
| 📦 **Repeatable build** | Unattended Windows Setup, installers downloaded from their vendors and checked by SHA-256 (and Authenticode where the vendor signs), and idempotent provisioning stages. |

The toolkit contains:

- Host scripts that define the isolated network, download verified installers,
  create the VM, and install Windows unattended.
- Guest scripts that install drivers and applications, harden Windows, and set
  up SSH, Remote Desktop (RDP) and a GUI automation worker.
- The `winvm` command line, the `winvm-gui` control panel (GTK 4), and the
  `winvm-mcp` Model Context Protocol (MCP) server for AI agents.

```mermaid
flowchart LR
    subgraph host["Ubuntu host"]
        cli["winvm CLI"]
        gui["winvm-gui"]
        mcp["winvm-mcp<br/>(AI agents)"]
        lv["libvirt / QEMU-KVM"]
        cli & gui & mcp --> lv
    end
    subgraph net["wsb-net + nwfilter"]
        fw["offline: DHCP, SSH, RDP from host<br/>online: + public Internet<br/>always blocked: LAN, host, CGNAT, link-local"]
    end
    subgraph guest["Windows 11 guest"]
        agent["QEMU guest agent"]
        ssh["OpenSSH + RDP"]
        worker["GUI worker"]
    end
    lv -- "guest agent channel" --> agent
    host -- "SSH / RDP (host-initiated only)" --> fw --> ssh
```

## Requirements

- Ubuntu 24.04 or later (tested on 26.04) on x86-64 with hardware virtualization
  enabled. The default VM uses 4 vCPUs, 4 GiB of RAM (up to 6 GiB with the
  balloon) and an 80 GiB thin-provisioned disk.
- Python 3.12 or later.
- About 10 GB of free disk space for installation media and installers, plus
  the space the guest disk grows to.
- A desktop session with a Secret Service keyring (GNOME Keyring). Passwords are
  stored there through `secret-tool`.

Install the host packages, and add your user to the `libvirt` and `kvm` groups:

```sh
sudo apt install qemu-system-x86 qemu-utils libvirt-daemon-system python3-libvirt \
  python3-venv ovmf swtpm swtpm-tools xorriso curl libsecret-tools openssh-client
sudo usermod -aG libvirt,kvm "$USER"   # sign out and in again afterwards
```

Optional packages:

| Package | Needed for |
| --- | --- |
| `freerdp3-sdl` | `winvm rdp`, the fast display path |
| `virt-viewer` | `winvm viewer`, the SPICE console and guest sound output |
| `python3-gi`, `gir1.2-adw-1` | `winvm-gui` |

## Quick start

The steps below build the VM from scratch. Run every command from the
repository root.

### Install the toolkit

The virtual environment uses the distribution's `python3-libvirt`, so create it
with `--system-site-packages`:

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e .
cp config/sandbox.example.toml config/sandbox.toml
```

Review `config/sandbox.toml`. The defaults work on most hosts. Change at least
`[guest] timezone` (a Windows time zone ID, as listed by `tzutil /l`), and add
any public addresses the guest must never reach to `[network] extra_blocked_cidrs`.
`winvm`, the GUI and the MCP server stop with a `no_config` error until this file
exists.

### Create the storage pool

The toolkit expects a libvirt directory pool named `windows-sandbox` at
`/var/lib/libvirt/images/windows-sandbox` (`[vm] pool` and `pool_path`), owned by
your user so that the host tools can manage recovery points. No script creates
it; create it once with:

```sh
sudo install -d -m 0711 -o "$USER" -g "$USER" /var/lib/libvirt/images/windows-sandbox
mkdir /var/lib/libvirt/images/windows-sandbox/downloads
virsh -c qemu:///system pool-define-as windows-sandbox dir \
  --target /var/lib/libvirt/images/windows-sandbox
virsh -c qemu:///system pool-start windows-sandbox
```

### Download the installation media

Put two ISO images in `/var/lib/libvirt/images/windows-sandbox/downloads`:

- The Windows 11 Enterprise LTSC 2024 evaluation ISO, English (United States),
  from the [Microsoft Evaluation Center](https://www.microsoft.com/evalcenter).
  The file name must end in `CLIENT_LTSC_EVAL_x64FRE_en-us.iso`.
- A stable `virtio-win-*.iso` from the
  [virtio-win project](https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/stable-virtio/).

### Define the isolated network

`setup_network.py` defines the `wsb-net` network and the four nwfilters that
isolate the guest. It is idempotent, and it re-applies changed filters to a
running guest:

```sh
.venv/bin/python provisioning/host/setup_network.py
```

To see the generated XML without changing anything, add `--print`.

### Download the Windows applications

`fetch_software.py` resolves the latest stable version of each installer from
its vendor, downloads it over HTTPS, checks the vendor's SHA-256 where one is
published, and writes `manifest.json`. The guest later checks every hash again,
and the Authenticode publisher where the vendor signs the file.

```sh
.venv/bin/python provisioning/host/fetch_software.py \
  /var/lib/libvirt/images/windows-sandbox/software
```

The list is Visual Studio Code, Git, Notepad++, PowerShell 7, Win32-OpenSSH
(fallback only), Windows Terminal, NekoBox, Python 3.14, Firefox, Chrome, 7-Zip,
the Visual C++ Redistributable, WebView2 and the Sysinternals Suite. Edit
`resolve()` in the script to change it. The command is resumable: files whose
hash already matches are not downloaded again.

### Create the VM and install Windows

`create_vm.py` creates the disk and the UEFI variable store, builds a small
unattend ISO with a single-use bootstrap password, defines the domain with
Secure Boot and a vTPM, and starts Windows Setup:

```sh
.venv/bin/python provisioning/host/create_vm.py
```

It never redefines an existing domain. It refuses to start the VM when the host
would have less than `min_host_available_mib_after_start` MiB available
(default 2048); pass `--no-start` to only define the VM.

Windows Setup runs unattended. At the end, `SetupComplete.cmd` installs the
VirtIO drivers and the QEMU guest agent. Setup is finished when
`winvm status` reports `guest_agent: True`.

### Swap the installation media for the software ISO

This step is not scripted yet. When Windows Setup has finished, shut the VM down
(`winvm shutdown`), pack the installers and guest scripts into a read-only ISO,
and redefine the domain without the installation media:

```sh
.venv/bin/python - <<'EOF'
import libvirt
from windows_sandbox import config, provision
cfg = config.load()
iso = provision.build_software_iso(cfg)
conn = libvirt.open(cfg.uri)
uuid = conn.lookupByName(cfg.vm_name).UUIDString()
conn.defineXML(provision.domain_xml(cfg, install=False, cdroms=[iso], uuid=uuid))
print("redefined with", iso)
EOF
rm /var/lib/libvirt/images/windows-sandbox/wsb-unattend.iso
```

The redefined VM starts offline, with the microphone off and the full
`max_memory_mib` available to the balloon.

### Provision the guest

`provision_guest.py` starts the VM if needed and runs the guest stages through
the QEMU guest agent:

```sh
.venv/bin/python provisioning/host/provision_guest.py drivers apps harden automation finalize
```

| Stage | What it does |
| --- | --- |
| `drivers` | Checks the VirtIO drivers, turns off Defender sample submission, prevents BitLocker. |
| `apps` | Installs the applications from the software ISO after the hash and signature checks. |
| `harden` | Blocks Microsoft accounts and consumer features, turns off browser sync, applies performance settings. |
| `automation` | Creates the restricted user, the OpenSSH server, the Python packages, the GUI worker and `C:\Sandbox`. |
| `finalize` | Sets the restricted user's password from the keyring, pins the guest SSH host key in `config/known_hosts`, and checks key-based SSH. |

The SSH key is created at `~/.ssh/windows-sandbox_ed25519` if it does not exist.
Each stage is idempotent, so you can re-run a stage that failed. Its log is
available with `winvm logs provision-STAGE`.

### Enable Remote Desktop and take a recovery point

```sh
.venv/bin/winvm login
.venv/bin/winvm rdp --setup
.venv/bin/winvm shutdown
.venv/bin/winvm snapshot 01-provisioned --description "clean install"
```

`winvm login` signs the restricted user in at the console, which starts the GUI
worker. `winvm rdp --setup` applies `provisioning/windows/enable_rdp.ps1` in the
guest.

### Optional: rename the user and tune performance

- To rename the restricted Windows user or set its password, run
  `provisioning/host/set_user.py --name NEWNAME` with the VM running. It reads
  the password from stdin or prompts for it, and updates the guest, the keyring
  and `config/sandbox.toml`. Sign the user out and in again afterwards.
- To turn off SPICE compression, select the High performance power plan and
  reduce desktop effects, run `provisioning/host/tune_performance.py`. Pass
  `--restart` to apply the graphics settings at once.

Check the result with `winvm health` and `winvm diagnose`.

## Daily use

All commands are under `.venv/bin/`. Add `--json` before the command for
machine-readable output. Exit codes are `0` for success, `1` for a failed
operation, `2` for a usage error and `3` when a safety check refuses the request.

| Task | Command |
| --- | --- |
| Show state, resources and host memory | `winvm status` |
| Start, shut down, reboot | `winvm start`, `winvm shutdown`, `winvm reboot` |
| Hard power-off | `winvm force-off --yes` |
| Open the fast Remote Desktop window | `winvm rdp` (add `--fullscreen`) |
| Open the SPICE console | `winvm viewer` |
| Sign the user in at the console | `winvm login` |
| Show or switch the network | `winvm net [online\|offline]` |
| Show or switch the clipboard in RDP | `winvm clipboard [on\|off]` |
| Show or switch the microphone | `winvm mic [on\|off] [--yes]` |
| Attach or detach the webcam | `winvm camera [on\|off]` |
| Copy a file into `C:\Sandbox` | `winvm upload FILE [--as NAME]` |
| Copy a file out of `C:\Sandbox` | `winvm download 'C:\Sandbox\NAME'` |
| Run PowerShell as the restricted user | `winvm exec 'COMMAND'` |
| Run PowerShell in the signed-in desktop | `winvm exec --desktop 'COMMAND'` |
| Take a screenshot | `winvm screenshot [NAME]` |
| Health and configuration checks | `winvm health`, `winvm diagnose`, `winvm metrics` |

`winvm upload` reads only from `artifacts/transfer/upload`, and `winvm download`
writes only to `artifacts/transfer/download`. Screenshots go to
`artifacts/screenshots`. Run `winvm --help` and `winvm COMMAND --help` for the
full list, which also covers GUI automation (`windows`, `ui-tree`, `click`,
`click-element`, `type`, `press`, `launch`, `close`, `focus`) and guest logs
(`logs`, `processes`).

### Remote Desktop

The VM has no GPU, so the SPICE console sends every frame as a bitmap. `winvm
rdp` opens FreeRDP with the GFX progressive codec instead, and the desktop
resizes with the window. Use RDP for normal work. When the RDP window closes,
the Windows session returns to the console, so screenshots, the GUI worker and
`winvm viewer` keep working.

### Control panel

`winvm-gui` is a GTK 4 window over the same operations: start and stop, the
Internet, camera and microphone switches, recovery points, and the RDP and SPICE
windows. Every switch that the CLI guards with `--yes` asks for confirmation.
The panel is in English; the header button switches it to Persian.

### MCP server

`winvm-mcp` is a stdio MCP server with no network listener. Register
`.venv/bin/winvm-mcp` as a stdio server in your MCP client. It exposes `vm_*`
tools that act on the VM from the host and `windows_*` tools that act inside
the guest.

## Security model

The guest is treated as hostile. The controls below are implemented in
`src/windows_sandbox/netpolicy.py`, `rdp.py`, `provision.py`, `camera.py`,
`audio.py` and `mcp_server.py`.

- **Network isolation.** The guest sits on its own NAT network, `wsb-net`, with
  an ebtables-level nwfilter on its port. `offline` (the default) allows only
  DHCP and host-initiated SSH and RDP. `online` adds DNS through the gateway and
  the public Internet. Both modes drop private (RFC 1918), CGNAT, link-local,
  loopback, multicast and reserved destinations, the host's own addresses, the
  entries in `extra_blocked_cidrs`, and all non-IPv4 traffic.
- **Host-only access.** Only the host can open SSH (port 22) and RDP (port 3389)
  connections to the guest. The guest cannot open any connection to the host.
  The SSH host key is pinned in `config/known_hosts`, and the RDP certificate
  fingerprint is read through the guest agent before each connection.
- **No sharing.** There are no shared folders and no USB redirection. SPICE has
  clipboard and file transfer turned off. The guest's RDP policy disables drive,
  printer, serial and parallel port, Plug and Play device and camera
  redirection.
- **Clipboard.** Clipboard sharing in RDP is off by default. `winvm clipboard on`
  turns on copy and paste in both directions; file copy stays off.
- **Microphone and camera.** Both are off by default. `winvm mic on` changes the
  sound codec and needs a clean restart of a running VM. `winvm camera on`
  attaches the webcam as a live USB device that the host loses until `winvm
  camera off`; it never survives a fresh VM start. Configure the camera in the
  `[camera]` section first.
- **Secrets.** Passwords live in the desktop keyring. They reach Windows through
  the guest agent or as console keystrokes (`winvm login`), and FreeRDP through
  stdin, never through files, arguments or the environment. `winvm` logs the length of `exec` and `type` input, not the
  text.
- **MCP confirmations.** Going online, attaching the camera, turning the
  microphone on (or switching it while the VM runs), a hard power-off, restoring
  a recovery point and running a command as SYSTEM all need `confirm=true` in
  addition to the client's own approval.
  Output from the guest comes back wrapped as `untrusted_guest_data`.

Sound output is always on. It plays through the RDP window or `winvm viewer`.

## Recovery points and backups

A recovery point is an internal qcow2 snapshot of the disk plus copies of the
UEFI variables and the domain XML. Take and restore it with the VM shut down:

```sh
winvm shutdown
winvm snapshot NAME --description "TEXT"
winvm snapshots
winvm restore NAME --yes
winvm delete-snapshot NAME --yes
```

A recovery point never overwrites an existing one. The vTPM state is not
included; BitLocker and device encryption are disabled in the guest, so nothing
depends on it.

`winvm backup [NAME]` writes a full compressed copy of the disk, the UEFI
variables and the domain XML to the `backups` directory of the pool.
`winvm restore-backup NAME --yes` restores it and keeps the replaced disk next
to it.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `error (no_config)` | `config/sandbox.toml` is missing. Copy it from `config/sandbox.example.toml`. |
| `error (host_memory)` on `winvm start` | The host would run low on memory. Close programs, or pass `--force-memory`. |
| `missing win_iso` from `create_vm.py` | The Windows ISO is not in `downloads/`, or its name does not end in `CLIENT_LTSC_EVAL_x64FRE_en-us.iso`. |
| `software ISO (label WSB_SOFTWARE) is not attached` | Do the media swap step before `provision_guest.py`. |
| `error (missing_tool)` on `winvm rdp` | Install `freerdp3-sdl`. |
| `could not read the guest RDP certificate` | Run `winvm rdp --setup`. |
| `error (not_signed_in)` or `login_timeout` | Run `winvm login`, then `winvm worker-restart`. Check `winvm screenshot`. |
| `error (no_secret)` | The keyring has no password for the user. Run `provision_guest.py finalize` or `set_user.py`. |
| `error (vm_running)` on a recovery point | Run `winvm shutdown` first. |
| `error (no_camera)` | Add the `[camera]` section to `config/sandbox.toml`. |

For more detail, run `winvm diagnose`, read `logs/winvm.log` and `logs/mcp.log`
on the host, and use `winvm logs NAME` for guest logs (`setupcomplete`,
`provision-*`, `gui-worker`, `system`, `application`, `defender`, `sshd`,
`powershell`).

## Tests

The tests under `tests/` run against a live VM and change its state:

- `tests/net_isolation.py` probes reachability from the guest in offline and
  online mode and restores the original mode.
- `tests/mic_test.py` plays a tone on the host and checks that Windows records
  it. The tone is audible.

## Limitations

- The Windows evaluation media must be activated online once. Connect it with
  `winvm net online` after provisioning.
- Live Captions needs the Windows speech language pack, which the offline
  provisioning does not install.
- There is no GPU passthrough or 3D acceleration. RDP is the fast display path;
  the SPICE console is slower.
- `create_vm.py` looks only for the English (United States) Windows 11
  Enterprise LTSC 2024 evaluation image.
- The storage pool and the media swap after Windows Setup are manual steps.

## License

windows-sandbox is source-available under your choice of the
[PolyForm Noncommercial 1.0.0](LICENSES/PolyForm-Noncommercial-1.0.0.md) or the
[PolyForm Small Business 1.0.0](LICENSES/PolyForm-Small-Business-1.0.0.md)
license. In short:

- **Free** for individuals, for study, research and hobby use, and for
  charities, schools, universities and public bodies of any size.
- **Free** for companies with fewer than 100 people and less than USD 1,000,000
  (2019, inflation-adjusted) revenue in the prior tax year.
- **Commercial license required** for any other company that uses it for the
  company's benefit. Email
  [soldier.mh.2001@gmail.com](mailto:soldier.mh.2001@gmail.com); see
  [COMMERCIAL.md](COMMERCIAL.md).

The license texts are the binding terms; [LICENSE.md](LICENSE.md) has the
summary and the required notice.

Bug reports and ideas are welcome in
[GitHub issues](https://github.com/saamTheSoldier/windows-sandbox/issues).
