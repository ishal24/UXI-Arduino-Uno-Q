#!/usr/bin/env python3
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from typing import Dict, Any, List, Optional, Tuple

def which(cmd: str) -> Optional[str]:
    return shutil.which(cmd)

def run(cmd: List[str], timeout: int = 4) -> Tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as e:
        return 255, "", str(e)

def list_wifi_interfaces() -> List[str]:
    # Wireless interfaces typically have /sys/class/net/<iface>/wireless/
    ifaces = []
    base = "/sys/class/net"
    if not os.path.isdir(base):
        return ifaces
    for name in os.listdir(base):
        wdir = os.path.join(base, name, "wireless")
        if os.path.isdir(wdir):
            ifaces.append(name)
    return sorted(ifaces)

def read_file(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read().strip()
    except Exception:
        return None

def get_operstate(iface: str) -> Optional[str]:
    return read_file(f"/sys/class/net/{iface}/operstate")

def get_mac(iface: str) -> Optional[str]:
    return read_file(f"/sys/class/net/{iface}/address")

def parse_iw_link(text: str) -> Dict[str, Any]:
    # Example:
    # Connected to aa:bb:cc:dd:ee:ff (on wlan0)
    # SSID: MyWifi
    # freq: 2412
    # RX: 12345 bytes (123 packets)
    # TX: 67890 bytes (456 packets)
    # signal: -52 dBm
    # tx bitrate: 72.2 MBit/s MCS 7 short GI
    out: Dict[str, Any] = {}
    if not text:
        return out
    m = re.search(r"Connected to\s+([0-9a-f:]{17})", text, re.IGNORECASE)
    if m:
        out["connected"] = True
        out["bssid"] = m.group(1).lower()
    else:
        out["connected"] = False

    m = re.search(r"SSID:\s*(.+)", text)
    if m:
        out["ssid"] = m.group(1).strip()

    m = re.search(r"freq:\s*(\d+)", text)
    if m:
        out["freq_mhz"] = int(m.group(1))

    m = re.search(r"signal:\s*(-?\d+)\s*dBm", text)
    if m:
        out["signal_dbm"] = int(m.group(1))

    m = re.search(r"tx bitrate:\s*([0-9.]+)\s*MBit/s", text)
    if m:
        out["tx_bitrate_mbps"] = float(m.group(1))

    m = re.search(r"rx bitrate:\s*([0-9.]+)\s*MBit/s", text)
    if m:
        out["rx_bitrate_mbps"] = float(m.group(1))

    return out

def parse_iw_station_dump(text: str) -> Dict[str, Any]:
    # Station dump often includes:
    # signal: -52 [-52] dBm
    # tx bitrate: 72.2 MBit/s ...
    # rx bitrate: 65.0 MBit/s ...
    # tx failed, retries, etc.
    out: Dict[str, Any] = {}
    if not text:
        return out

    # We try to find first signal and bitrates
    m = re.search(r"\bsignal:\s*(-?\d+)", text)
    if m:
        out["signal_dbm_station"] = int(m.group(1))

    m = re.search(r"\btx bitrate:\s*([0-9.]+)\s*MBit/s", text)
    if m:
        out["tx_bitrate_mbps_station"] = float(m.group(1))

    m = re.search(r"\brx bitrate:\s*([0-9.]+)\s*MBit/s", text)
    if m:
        out["rx_bitrate_mbps_station"] = float(m.group(1))

    # packet counters (optional)
    m = re.search(r"\brx packets:\s*(\d+)", text)
    if m:
        out["rx_packets_station"] = int(m.group(1))
    m = re.search(r"\btx packets:\s*(\d+)", text)
    if m:
        out["tx_packets_station"] = int(m.group(1))

    return out

def proc_net_wireless_signal(iface: str) -> Dict[str, Any]:
    # /proc/net/wireless:
    # Inter-| sta-|   Quality        |   Discarded packets               | Missed | WE
    #  face | tus | link level noise |  nwid  crypt   frag  retry   misc | beacon | 22
    #  wlan0: 0000   70.  -40.  -256        0      0      0      0      0        0
    out: Dict[str, Any] = {}
    txt = read_file("/proc/net/wireless")
    if not txt:
        return out
    for line in txt.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        if line.startswith(iface + ":"):
            parts = line.replace(":", " ").split()
            # Expected: iface status link level noise ...
            if len(parts) >= 5:
                # link quality is parts[2], level parts[3], noise parts[4]
                try:
                    out["link_quality"] = float(parts[2])
                except Exception:
                    pass
                try:
                    out["signal_level"] = float(parts[3])
                except Exception:
                    pass
                try:
                    out["noise_level"] = float(parts[4])
                except Exception:
                    pass
    return out

def ip_info(iface: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if not which("ip"):
        return out
    rc, stdout, _ = run(["ip", "-j", "addr", "show", "dev", iface])
    if rc == 0 and stdout:
        try:
            data = json.loads(stdout)
            if data and isinstance(data, list):
                addrs = []
                for a in data[0].get("addr_info", []):
                    if a.get("family") in ("inet", "inet6"):
                        addrs.append({
                            "family": a.get("family"),
                            "local": a.get("local"),
                            "prefixlen": a.get("prefixlen"),
                        })
                out["ip_addrs"] = addrs
        except Exception:
            pass

    # default route
    rc, stdout, _ = run(["ip", "route", "show", "default"])
    if rc == 0 and stdout:
        # default via 192.168.1.1 dev wlan0 ...
        m = re.search(r"default\s+via\s+(\S+)\s+dev\s+(\S+)", stdout)
        if m:
            gw, dev = m.group(1), m.group(2)
            if dev == iface:
                out["default_gateway"] = gw
    return out

def driver_info(iface: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if which("ethtool"):
        rc, stdout, _ = run(["ethtool", "-i", iface])
        if rc == 0 and stdout:
            # driver: xxx
            for key in ("driver", "version", "firmware-version", "bus-info"):
                m = re.search(rf"^{re.escape(key)}:\s*(.+)$", stdout, re.MULTILINE)
                if m:
                    out[key.replace("-", "_")] = m.group(1).strip()
    return out

def nmcli_info(iface: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if not which("nmcli"):
        return out
    # device show gives lots of info; parse SSID if present
    rc, stdout, _ = run(["nmcli", "-t", "-f", "GENERAL.DEVICE,GENERAL.STATE,GENERAL.CONNECTION,IP4.GATEWAY,IP4.ADDRESS", "device", "show", iface])
    if rc == 0 and stdout:
        for line in stdout.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            out[k.strip().lower().replace(".", "_")] = v.strip()
    return out

def capability_row(name: str, ok: bool, source: str, value: Any = None, note: str = "") -> Dict[str, Any]:
    row = {
        "metric": name,
        "status": "available" if ok else "unavailable",
        "source": source,
    }
    if value is not None:
        row["value"] = value
    if note:
        row["note"] = note
    return row

def build_report(iface: str) -> Dict[str, Any]:
    tools = {t: bool(which(t)) for t in ["iw", "iwconfig", "nmcli", "ethtool", "ip"]}
    report: Dict[str, Any] = {
        "timestamp": datetime.utcnow().isoformat() + "Z",
        "iface": iface,
        "tools": tools,
        "sys": {
            "operstate": get_operstate(iface),
            "mac": get_mac(iface),
        },
        "capabilities": [],
        "raw": {},
    }

    # Base: sysfs availability
    report["capabilities"].append(capability_row("operstate", report["sys"]["operstate"] is not None, "sysfs", report["sys"]["operstate"]))
    report["capabilities"].append(capability_row("mac_address", report["sys"]["mac"] is not None, "sysfs", report["sys"]["mac"]))

    # iw link
    iw_link = {}
    if tools["iw"]:
        rc, stdout, stderr = run(["iw", "dev", iface, "link"])
        report["raw"]["iw_link_rc"] = rc
        if rc == 0 and stdout:
            iw_link = parse_iw_link(stdout)
            report["raw"]["iw_link"] = stdout
        else:
            report["raw"]["iw_link_err"] = stderr

    connected = bool(iw_link.get("connected"))
    # record connectivity status
    report["capabilities"].append(capability_row("connected", True, "iw dev <iface> link", connected))

    # Metrics from iw link
    for key, metric, src in [
        ("ssid", "ssid", "iw link"),
        ("bssid", "bssid", "iw link"),
        ("freq_mhz", "frequency_mhz", "iw link"),
        ("signal_dbm", "signal_dbm", "iw link"),
        ("tx_bitrate_mbps", "tx_bitrate_mbps", "iw link"),
        ("rx_bitrate_mbps", "rx_bitrate_mbps", "iw link"),
    ]:
        val = iw_link.get(key)
        ok = val is not None and (connected or key in ("signal_dbm",))
        note = ""
        if not connected and val is None:
            note = "not connected"
        report["capabilities"].append(capability_row(metric, ok, src, val, note))

    # Station dump (often richer but may require sudo)
    station = {}
    if tools["iw"]:
        rc, stdout, stderr = run(["iw", "dev", iface, "station", "dump"])
        report["raw"]["iw_station_rc"] = rc
        if rc == 0 and stdout:
            station = parse_iw_station_dump(stdout)
            report["raw"]["iw_station_dump"] = stdout
        else:
            report["raw"]["iw_station_err"] = stderr

    for key, metric in [
        ("signal_dbm_station", "signal_dbm_station"),
        ("tx_bitrate_mbps_station", "tx_bitrate_mbps_station"),
        ("rx_bitrate_mbps_station", "rx_bitrate_mbps_station"),
        ("rx_packets_station", "rx_packets_station"),
        ("tx_packets_station", "tx_packets_station"),
    ]:
        val = station.get(key)
        ok = val is not None
        note = ""
        if tools["iw"] and report["raw"].get("iw_station_rc") != 0:
            note = "try sudo" if "Operation not permitted" in (report["raw"].get("iw_station_err") or "") else (report["raw"].get("iw_station_err") or "")
        report["capabilities"].append(capability_row(metric, ok, "iw station dump", val, note))

    # /proc/net/wireless (fallback signal)
    pnw = proc_net_wireless_signal(iface)
    report["raw"]["proc_net_wireless"] = pnw
    for k in ["link_quality", "signal_level", "noise_level"]:
        val = pnw.get(k)
        ok = val is not None
        report["capabilities"].append(capability_row(k, ok, "/proc/net/wireless", val))

    # IP info & gateway
    ipi = ip_info(iface)
    report["raw"]["ip_info"] = ipi
    report["capabilities"].append(capability_row("ip_addresses", bool(ipi.get("ip_addrs")), "ip -j addr", ipi.get("ip_addrs"), "not assigned" if not ipi.get("ip_addrs") else ""))
    report["capabilities"].append(capability_row("default_gateway", bool(ipi.get("default_gateway")), "ip route", ipi.get("default_gateway"), ""))

    # Driver info
    drv = driver_info(iface)
    report["raw"]["driver_info"] = drv
    for k in ["driver", "version", "firmware_version", "bus_info"]:
        val = drv.get(k)
        report["capabilities"].append(capability_row(k, val is not None, "ethtool -i", val))

    # nmcli info (if NetworkManager is used)
    nmi = nmcli_info(iface)
    report["raw"]["nmcli"] = nmi
    # We don’t force this; some systems don't use NM
    report["capabilities"].append(capability_row("nmcli_state", bool(nmi.get("general_state")), "nmcli", nmi.get("general_state"), "NetworkManager not used" if not nmi else ""))

    # High-level grouped view
    report["summary"] = {
        "connected": connected,
        "ssid": iw_link.get("ssid"),
        "bssid": iw_link.get("bssid"),
        "signal_dbm": iw_link.get("signal_dbm") or station.get("signal_dbm_station") or pnw.get("signal_level"),
        "tx_bitrate_mbps": iw_link.get("tx_bitrate_mbps") or station.get("tx_bitrate_mbps_station"),
        "rx_bitrate_mbps": iw_link.get("rx_bitrate_mbps") or station.get("rx_bitrate_mbps_station"),
        "ip_addrs": ipi.get("ip_addrs"),
        "gateway": ipi.get("default_gateway"),
    }
    return report

def print_matrix(report: Dict[str, Any]) -> None:
    print(f"=== Wi-Fi Capability Check ===")
    print(f"Time (UTC): {report['timestamp']}")
    print(f"Interface : {report['iface']}")
    print(f"Connected : {report['summary'].get('connected')}")
    print()

    # Tools
    print("Tools:")
    for t, ok in report["tools"].items():
        print(f"  - {t:8s}: {'OK' if ok else 'MISSING'}")
    print()

    # Matrix
    print("Capability matrix:")
    # nicer columns
    rows = report["capabilities"]
    col1 = max(len(r["metric"]) for r in rows) if rows else 10
    col2 = 11
    col3 = 18
    for r in rows:
        metric = r["metric"]
        status = r["status"]
        source = r["source"]
        value = r.get("value")
        note = r.get("note", "")
        vstr = "" if value is None else str(value)
        print(f"  {metric:<{col1}}  {status:<{col2}}  {source:<{col3}}  {vstr} {(' | ' + note) if note else ''}")

    print("\nSummary:")
    for k, v in report["summary"].items():
        print(f"  - {k}: {v}")

def main():
    ap = argparse.ArgumentParser(description="Wi-Fi capability check (metrics availability) for Linux/UNO Q.")
    ap.add_argument("--iface", help="Wi-Fi interface name (e.g., wlan0). If omitted, auto-detect.")
    ap.add_argument("--out", help="Write JSON report to this file.")
    args = ap.parse_args()

    iface = args.iface
    if not iface:
        ifaces = list_wifi_interfaces()
        if not ifaces:
            print("No wireless interface found under /sys/class/net/*/wireless", file=sys.stderr)
            sys.exit(2)
        iface = ifaces[0]

    report = build_report(iface)
    print_matrix(report)

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        print(f"\nSaved JSON report to: {args.out}")

if __name__ == "__main__":
    main()