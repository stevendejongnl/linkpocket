# SPDX-License-Identifier: AGPL-3.0-only
"""Read network state and parse tool output. No Qt code in this module."""

import ipaddress
import json
import os
import re
import subprocess
from pathlib import Path

SYS_NET = Path("/sys/class/net")
COUNTERS = ("rx_errors", "rx_crc_errors", "rx_dropped", "tx_errors", "tx_carrier_errors")


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:  # speed and duplex raise EINVAL when there is no link
        return ""


def wired_interfaces() -> list[str]:
    return sorted(
        p.name for p in SYS_NET.iterdir()
        if (p / "device").exists() and not (p / "wireless").exists()
    )


def is_wireless(iface: str) -> bool:
    return (SYS_NET / iface / "wireless").exists()


def wireless_interfaces() -> list[str]:
    return sorted(p.name for p in SYS_NET.iterdir() if is_wireless(p.name))


def port_kind(iface: str) -> str:
    if is_wireless(iface):
        return "Wi-Fi"
    # A dock or a dongle has its network port on the USB bus.
    return "USB" if "/usb" in str((SYS_NET / iface / "device").resolve()) else "built-in"


def default_port(ports: list[dict]) -> str | None:
    """Prefer a port with a link and a gateway. Keep the list order if ports are equal."""
    best = min(ports, key=lambda p: (not p["up"], not p["gateway"]), default=None)
    return best["name"] if best else None


def _iw(*args: str) -> str:
    env = os.environ | {"LC_ALL": "C"}
    try:
        return subprocess.run(["iw", "dev", *args], capture_output=True, text=True,
                              errors="replace", timeout=5, env=env).stdout
    except OSError:
        return ""


def channel(mhz: int) -> int | None:
    if mhz == 2484:
        return 14
    if 2412 <= mhz <= 2472:
        return (mhz - 2407) // 5
    if mhz == 5935:
        return 2
    if 5955 <= mhz <= 7115:  # 6 GHz
        return (mhz - 5950) // 5
    if 5160 <= mhz <= 5885:
        return (mhz - 5000) // 5
    return None


def parse_wifi_link(text: str) -> dict | None:
    """Parse `iw dev X link`. Return None if the interface is not connected."""
    if not text.startswith("Connected to"):
        return None

    def field(pattern: str) -> str | None:
        found = re.search(pattern, text, re.MULTILINE)
        return found[1].strip() if found else None

    freq, signal = field(r"^\s*freq: ([\d.]+)"), field(r"^\s*signal: (-?\d+)")
    return {
        "ssid": field(r"^\s*SSID: (.*)$") or "(hidden)",
        "bssid": field(r"^Connected to ([0-9a-f:]{17})"),
        "freq": int(float(freq)) if freq else None,
        "signal": int(signal) if signal else None,
        "rx_rate": field(r"rx bitrate: ([\d.]+)"),
        "tx_rate": field(r"tx bitrate: ([\d.]+)"),
    }


def wifi_info(iface: str) -> dict | None:
    return parse_wifi_link(_iw(iface, "link"))


def parse_station(text: str) -> dict:
    result = {}
    for key in ("tx retries", "tx failed", "beacon loss"):
        found = re.search(rf"{key}:\s*(\d+)", text)
        result[key.replace(" ", "_")] = int(found[1]) if found else 0
    return result


def tx_retries(iface: str) -> int:
    """Retries are normal on Wi-Fi. Thus they are not part of the error counters."""
    return parse_station(_iw(iface, "station", "dump"))["tx_retries"]


def parse_wifi_list(text: str) -> list[dict]:
    """Parse `nmcli -t -f IN-USE,SSID,CHAN,FREQ,SIGNAL,SECURITY dev wifi list`."""
    networks = []
    for line in text.splitlines():
        # nmcli puts a backslash before each colon that is part of a value.
        fields = [re.sub(r"\\(.)", r"\1", f) for f in re.split(r"(?<!\\):", line)]
        if len(fields) != 6 or not fields[2].isdigit() or not fields[4].isdigit():
            continue
        used, ssid, chan, freq, signal, security = fields
        networks.append({
            "in_use": used == "*", "ssid": ssid or "(hidden)", "channel": int(chan),
            "freq": int(freq.split()[0]), "signal": int(signal), "security": security or "open",
        })
    return sorted(networks, key=lambda n: -n["signal"])


def _ip_json(*args: str) -> list:
    out = subprocess.run(["ip", "-j", *args], capture_output=True, text=True, timeout=5)
    return json.loads(out.stdout or "[]")


def link_info(iface: str) -> dict:
    base = SYS_NET / iface
    speed = _read(base / "speed")
    addr = next(
        (a for link in _ip_json("-4", "addr", "show", "dev", iface) for a in link.get("addr_info", [])),
        None,
    )
    gateway = next(
        (r.get("gateway") for r in _ip_json("-4", "route", "show", "default", "dev", iface)), None
    )
    return {
        "up": _read(base / "carrier") == "1",
        "speed": int(speed) if speed.isdigit() else None,
        "duplex": _read(base / "duplex"),
        "mac": _read(base / "address"),
        "ip": f"{addr['local']}/{addr['prefixlen']}" if addr else None,
        "gateway": gateway,
    }


TRAFFIC = ("rx_packets", "tx_packets", "rx_bytes", "tx_bytes")


def traffic(iface: str) -> dict:
    return {name: int(_read(SYS_NET / iface / "statistics" / name) or 0) for name in TRAFFIC}


def _dns_servers() -> list[str]:
    return re.findall(r"^nameserver\s+(\S+)", _read(Path("/etc/resolv.conf")), re.MULTILINE)


def details(iface: str) -> list[str]:
    """Return lines for the log that describe the port and its connection."""
    base = SYS_NET / iface
    info = link_info(iface)
    driver = base / "device" / "driver"
    speed = f"{info['speed']} Mb/s {info['duplex']} duplex" if info["up"] and info["speed"] else "-"
    lines = [
        f"port: {iface}, {port_kind(iface)}, driver {driver.resolve().name if driver.exists() else '?'}",
        f"link: {'up' if info['up'] else 'down'}, speed {speed}, MTU {_read(base / 'mtu') or '?'}",
        f"ip: {info['ip'] or '-'}, gateway {info['gateway'] or '-'}, MAC {info['mac']}",
        f"dns (system): {', '.join(_dns_servers()) or '-'}",
    ]
    if is_wireless(iface) and (wifi := wifi_info(iface)):
        lines.append(f"wifi: {wifi['ssid']}, AP {wifi['bssid']}, {wifi['freq']} MHz, "
                     f"{wifi['signal']} dBm, rx {wifi['rx_rate']} / tx {wifi['tx_rate']} Mb/s")
    return lines


def neighbours(iface: str) -> list[str]:
    """Return the address and MAC of each neighbour that the kernel knows on this port."""
    known = [n for n in _ip_json("-4", "neigh", "show", "dev", iface) if "lladdr" in n]
    known.sort(key=lambda n: ipaddress.ip_address(n["dst"]))
    return [f"{n['dst']}: MAC {n['lladdr']}" for n in known]


def ports(names: list[str]) -> list[dict]:
    return [{"name": n, "kind": port_kind(n), **link_info(n)} for n in names]


def counters(iface: str) -> dict:
    stats = SYS_NET / iface / "statistics"
    result = {name: int(_read(stats / name) or 0) for name in COUNTERS}
    result["link_changes"] = int(_read(SYS_NET / iface / "carrier_changes") or 0)
    if is_wireless(iface):
        station = parse_station(_iw(iface, "station", "dump"))
        result |= {k: station[k] for k in ("tx_failed", "beacon_loss")}
    return result


def counter_increase(before: dict, after: dict) -> tuple[dict, int]:
    """Return the fault counters that increased, and the number of dropped packets.

    rx_dropped is not a fault: Linux also counts frames that it ignores on purpose,
    for example an unknown protocol in a broadcast. It increases on a good network.
    """
    new = {k: after[k] - before.get(k, 0) for k in after if after[k] > before.get(k, 0)}
    dropped = new.pop("rx_dropped", 0)
    return new, dropped


def parse_ping(text: str) -> dict | None:
    loss = re.search(r"([\d.]+)% packet loss", text)
    if not loss:
        return None
    rtt = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms", text)
    return {
        "loss": float(loss[1]),
        "avg": float(rtt[2]) if rtt else None,
        "max": float(rtt[3]) if rtt else None,
        "jitter": float(rtt[4]) if rtt else None,
    }


def parse_iperf(text: str) -> dict | None:
    """Parse text output of `iperf3 -f m`. Return the receiver rate and the sender retries."""
    receiver = re.search(r"([\d.]+) Mbits/sec\s+receiver", text)
    if not receiver:
        return None
    retries = re.search(r"Mbits/sec\s+(\d+)\s+sender", text)
    return {"mbits": float(receiver[1]), "retries": int(retries[1]) if retries else None}


def scan_hosts(cidr: str) -> list[str]:
    """Return the hosts to scan. Limit large networks to the /24 around the own address."""
    interface = ipaddress.ip_interface(cidr)
    network = interface.network
    if network.prefixlen < 24:
        network = ipaddress.ip_network(f"{interface.ip}/24", strict=False)
    return [str(h) for h in network.hosts() if h != interface.ip]
