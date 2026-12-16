"""libvirt network and nwfilter definitions for the isolated sandbox network.

The host has no br_netfilter, so iptables-level nwfilter rules (<tcp>, <all>)
would never see bridged guest traffic. Every rule here is an ebtables-level
<ip> rule, applied to each frame as it enters or leaves the guest's tap port,
whether it is bound for the host itself or routed onwards. ebtables is
stateless, so the rules are written per direction.

Two root filters exist:
  wsb-offline  DHCP and host-initiated SSH and RDP only. No DNS, no Internet.
  wsb-online   offline + DNS via the gateway + public Internet.
Both drop every private, CGNAT, link-local, loopback, multicast and reserved
destination, the host's own addresses included, and all non-IPv4 traffic.
"""
from __future__ import annotations

from xml.sax.saxutils import quoteattr

from .config import Config

# Ranges the guest may never reach (destination when outbound, source when inbound).
BLOCKED_RANGES = [
    ("0.0.0.0", 8),
    ("10.0.0.0", 8),
    ("100.64.0.0", 10),     # CGNAT: Tailscale lives here
    ("127.0.0.0", 8),
    ("169.254.0.0", 16),    # link-local and cloud metadata
    ("172.16.0.0", 12),     # includes Docker bridge networks
    ("192.0.0.0", 24),
    ("192.0.2.0", 24),
    ("192.168.0.0", 16),    # includes the sandbox gateway itself
    ("198.18.0.0", 15),     # benchmark range, used by proxy fake-IP modes
    ("198.51.100.0", 24),
    ("203.0.113.0", 24),
    ("224.0.0.0", 4),
    ("240.0.0.0", 4),
]

FILTER_GUARD_OFFLINE = "wsb-guard-offline"
FILTER_GUARD_ONLINE = "wsb-guard-online"
FILTER_OFFLINE = "wsb-offline"
FILTER_ONLINE = "wsb-online"


def _cidr(c: str) -> tuple[str, int]:
    addr, _, mask = c.partition("/")
    return addr, int(mask or 32)


def network_xml(cfg: Config) -> str:
    n = cfg.net
    fwd = "".join(f"<forwarder addr={quoteattr(a)}/>" for a in n["dns_forwarders"])
    return f"""<network>
  <name>{n['name']}</name>
  <forward mode='nat'><nat><port start='1024' end='65535'/></nat></forward>
  <bridge name='{n['bridge']}' stp='on' delay='0'/>
  <dns enable='yes'>{fwd}</dns>
  <ip address='{n['gateway']}' netmask='{n['netmask']}'>
    <dhcp>
      <range start='{n['gateway'].rsplit('.', 1)[0]}.100' end='{n['gateway'].rsplit('.', 1)[0]}.110'/>
      <host mac='{cfg.vm['mac']}' name='{cfg.vm_name}' ip='{n['guest_ip']}'/>
    </dhcp>
  </ip>
</network>
"""


def _guard_rules(cfg: Config, online: bool) -> list[str]:
    gw = cfg.net["gateway"]
    lo, hi = cfg.net["host_ephemeral_ports"]
    r: list[str] = []
    p = 200
    # Host-initiated SSH and RDP (TCP only): host -> guest:port, guest:port -> host ephemeral ports.
    # The guest cannot open a connection to the host: replies must come from these ports and
    # go to the host's ephemeral range, where no host service listens on the sandbox bridge.
    for port in (cfg.guest["ssh_port"], cfg.guest.get("rdp_port", 3389)):
        r.append(f"<rule action='accept' direction='in' priority='{p}'>"
                 f"<ip srcipaddr='{gw}' protocol='tcp' dstportstart='{port}'/></rule>")
        r.append(f"<rule action='accept' direction='out' priority='{p}'>"
                 f"<ip dstipaddr='{gw}' protocol='tcp' srcportstart='{port}' dstportstart='{lo}' dstportend='{hi}'/></rule>")
    p += 1
    if online:
        for proto in ("udp", "tcp"):
            r.append(f"<rule action='accept' direction='out' priority='{p}'>"
                     f"<ip dstipaddr='{gw}' protocol='{proto}' dstportstart='53'/></rule>")
            r.append(f"<rule action='accept' direction='in' priority='{p}'>"
                     f"<ip srcipaddr='{gw}' protocol='{proto}' srcportstart='53'/></rule>")
    p = 300
    ranges = BLOCKED_RANGES + [_cidr(c) for c in cfg.net.get("extra_blocked_cidrs", [])]
    for addr, mask in ranges:
        r.append(f"<rule action='drop' direction='out' priority='{p}'>"
                 f"<ip dstipaddr='{addr}' dstipmask='{mask}'/></rule>")
        r.append(f"<rule action='drop' direction='in' priority='{p}'>"
                 f"<ip srcipaddr='{addr}' srcipmask='{mask}'/></rule>")
    action = "accept" if online else "drop"
    r.append(f"<rule action='{action}' direction='out' priority='800'><ip/></rule>")
    r.append(f"<rule action='{action}' direction='in' priority='800'><ip/></rule>")
    return r


def guard_filter_xml(cfg: Config, online: bool) -> str:
    name = FILTER_GUARD_ONLINE if online else FILTER_GUARD_OFFLINE
    rules = "\n  ".join(_guard_rules(cfg, online))
    return f"<filter name='{name}' chain='ipv4' priority='-650'>\n  {rules}\n</filter>\n"


def root_filter_xml(online: bool) -> str:
    name = FILTER_ONLINE if online else FILTER_OFFLINE
    guard = FILTER_GUARD_ONLINE if online else FILTER_GUARD_OFFLINE
    return f"""<filter name='{name}' chain='root'>
  <filterref filter='no-mac-spoofing'/>
  <filterref filter='no-ip-spoofing'/>
  <filterref filter='no-arp-spoofing'/>
  <rule action='accept' direction='inout' priority='-500'><mac protocolid='arp'/></rule>
  <filterref filter='allow-dhcp'/>
  <filterref filter='{guard}'/>
  <filterref filter='no-other-l2-traffic'/>
</filter>
"""


def all_filters(cfg: Config) -> list[tuple[str, str]]:
    return [
        (FILTER_GUARD_OFFLINE, guard_filter_xml(cfg, False)),
        (FILTER_GUARD_ONLINE, guard_filter_xml(cfg, True)),
        (FILTER_OFFLINE, root_filter_xml(False)),
        (FILTER_ONLINE, root_filter_xml(True)),
    ]


def interface_xml(cfg: Config, online: bool) -> str:
    name = FILTER_ONLINE if online else FILTER_OFFLINE
    return f"""<interface type='network'>
  <mac address='{cfg.vm['mac']}'/>
  <source network='{cfg.net['name']}'/>
  <model type='virtio'/>
  <filterref filter='{name}'>
    <parameter name='IP' value='{cfg.net['guest_ip']}'/>
  </filterref>
</interface>
"""
