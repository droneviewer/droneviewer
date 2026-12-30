#!/usr/bin/env python3
"""droneviewer lightweight analytics collector (all modes, low priority).

System timeline + portal client beacons on one time scale, for
troubleshooting after the fact (admin dashboard, calm mode).

Storage: JSONL append, chosen over SQLite for zero locking, trivial
FIFO rotation and free export. Hard cap: 4 MiB total
(analytics.jsonl + analytics.jsonl.1, 2 MiB each), writes batched
(flush every 30 s or 64 KiB) to spare the SD card. Local only, no
secrets ever (no Wi-Fi password, no hash) -- beacons are whitelisted
field by field in portal.py and re-whitelisted here.

Sampling: /proc and /sys only. 10 s while a stream/session is active,
60 s at rest. Portal beacons arrive on a Unix datagram socket.
"""
import json
import os
import re
import select
import signal
import socket
import subprocess
import time

import dvconfig
import statusbar

CONF = dvconfig.CONF

DATA_DIR = "/var/lib/droneviewer"
DATA = os.path.join(DATA_DIR, "analytics.jsonl")
SOCK = "/run/droneviewer/analytics.sock"
MAX_FILE = 2 * 1024 * 1024          # x2 files = 4 MiB hard cap
FLUSH_SEC = 30
FLUSH_BYTES = 65536
BEACON_FIELDS = ("sid", "ev", "screen", "viewport", "dpr", "orient",
                 "lang", "sbs", "fs", "vw", "vh", "rtc", "dur")


def log(*a):
    print("droneviewer-analytics:", *a, flush=True)


class Store:
    def __init__(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        self.buf = []
        self.buf_bytes = 0
        self.last_flush = time.time()

    def add(self, rec):
        line = json.dumps(rec, separators=(",", ":")) + "\n"
        self.buf.append(line)
        self.buf_bytes += len(line)
        if self.buf_bytes >= FLUSH_BYTES:
            self.flush()

    def flush(self):
        if not self.buf:
            self.last_flush = time.time()
            return
        try:
            size = os.path.getsize(DATA) if os.path.exists(DATA) else 0
            f = open(DATA, "a")
            for line in self.buf:
                if size + len(line) > MAX_FILE:
                    f.close()
                    os.replace(DATA, DATA + ".1")  # FIFO: oldest dropped
                    f = open(DATA, "a")
                    size = 0
                f.write(line)
                size += len(line)
            f.close()
        except OSError as e:
            log("write failed", e)
        self.buf, self.buf_bytes = [], 0
        self.last_flush = time.time()


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return default


def cpu_times():
    out = {}
    for line in read("/proc/stat").splitlines():
        parts = line.split()
        if parts and re.fullmatch(r"cpu\d*", parts[0]):
            vals = [int(x) for x in parts[1:]]
            out[parts[0]] = (sum(vals), vals[3] + (vals[4] if len(vals) > 4
                                                   else 0))
    return out


def mem_info():
    info = {}
    for line in read("/proc/meminfo").splitlines():
        m = re.match(r"(\w+):\s+(\d+)", line)
        if m:
            info[m.group(1)] = int(m.group(2))
    return info


def net_dev(iface="wlan0"):
    for line in read("/proc/net/dev").splitlines():
        if line.strip().startswith(iface + ":"):
            f = line.split(":")[1].split()
            return int(f[0]), int(f[8])
    return None


def disk_io():
    for line in read("/proc/diskstats").splitlines():
        f = line.split()
        if len(f) > 13 and f[2] == "mmcblk0":
            return int(f[5]) * 512, int(f[9]) * 512
    return None


def state():
    try:
        with open("/run/droneviewer/state.json") as f:
            return json.load(f)
    except Exception:
        return {}


def stations():
    """AP stations via iw (best effort, only sampled when clients>0)."""
    out = {}
    try:
        r = subprocess.run(
            ["iw", "dev", CONF.get("DV_AP_IFACE", "wlan0ap"),
             "station", "dump"],
                           capture_output=True, text=True, timeout=5)
    except Exception:
        return out
    mac = None
    for line in r.stdout.splitlines():
        m = re.match(r"Station ([0-9a-f:]{17})", line)
        if m:
            mac = m.group(1)
            out[mac] = {}
        elif mac:
            m = re.search(r"signal:\s*(-?\d+)", line)
            if m:
                out[mac]["signal_dbm"] = int(m.group(1))
            m = re.search(r"tx bitrate:\s*([\d.]+)", line)
            if m:
                out[mac]["tx_phy_mbps"] = float(m.group(1))
            m = re.search(r"rx bitrate:\s*([\d.]+)", line)
            if m:
                out[mac]["rx_phy_mbps"] = float(m.group(1))
    return out


def leases():
    """ip -> (mac, hostname) from dnsmasq leases + ARP table."""
    out = {}
    lease_text = read("/run/droneviewer/dnsmasq.leases") or \
        read("/var/lib/misc/dnsmasq.leases")
    for line in lease_text.splitlines():
        f = line.split()
        if len(f) >= 4:
            out[f[2]] = (f[1].lower(), None if f[3] == "*" else f[3])
    for line in read("/proc/net/arp").splitlines()[1:]:
        f = line.split()
        if len(f) >= 4 and f[3] != "00:00:00:00:00:00":
            out.setdefault(f[0], (f[3].lower(), None))
    return out


class Collector:
    def __init__(self):
        self.store = Store()
        self.prev_cpu = cpu_times()
        self.prev_net = net_dev()
        self.prev_disk = disk_io()
        self.prev_t = time.time()
        self.prev_stations = set()
        self.lease_cache = {}
        self.lease_t = 0

    def enrich(self, rec):
        ip = rec.get("ip")
        if ip:
            if time.time() - self.lease_t > 30:
                self.lease_cache = leases()
                self.lease_t = time.time()
            mac, host = self.lease_cache.get(ip, (None, None))
            if mac:
                rec["mac"] = mac
            if host:
                rec["hostname"] = host
        return rec

    def sample(self):
        now = time.time()
        dt = max(0.1, now - self.prev_t)
        st = state()
        rec = {"t": int(now), "kind": "sys",
               "mode": st.get("mode"), "stream": bool(st.get("stream_active")),
               "clients": st.get("ap_clients", 0)}
        cur_cpu = cpu_times()
        cores = {}
        for name, (tot, idle) in cur_cpu.items():
            if name in self.prev_cpu:
                dtot = tot - self.prev_cpu[name][0]
                didle = idle - self.prev_cpu[name][1]
                if dtot > 0:
                    cores[name] = round(100 * (1 - didle / dtot), 1)
        self.prev_cpu = cur_cpu
        if "cpu" in cores:
            rec["cpu"] = cores.pop("cpu")
        if cores:
            rec["cores"] = [cores[k] for k in sorted(cores)]
        try:
            rec["load"] = [round(x, 2) for x in os.getloadavg()]
            # Estimation batterie greffee sur cet echantillon deja
            # pris : aucun minuteur ni sondage supplementaires.
            statusbar.battery_estimate_tick(rec["load"][0], dt, now)
        except OSError:
            pass
        mem = mem_info()
        if mem.get("MemTotal"):
            rec["ram_used_pct"] = round(
                100 * (1 - mem.get("MemAvailable", 0) / mem["MemTotal"]), 1)
            rec["ram_total_mb"] = mem["MemTotal"] // 1024
        zram = read("/sys/block/zram0/mm_stat").split()
        if len(zram) >= 3:
            rec["zram_mb"] = int(zram[2]) // 1048576
        temp = read("/sys/class/thermal/thermal_zone0/temp").strip()
        if temp.isdigit():
            rec["temp_c"] = round(int(temp) / 1000, 1)
        freq = read("/sys/devices/system/cpu/cpu0/cpufreq/"
                    "scaling_cur_freq").strip()
        if freq.isdigit():
            rec["freq_mhz"] = int(freq) // 1000
        net = net_dev()
        if net and self.prev_net:
            rec["rx_bps"] = int((net[0] - self.prev_net[0]) * 8 / dt)
            rec["tx_bps"] = int((net[1] - self.prev_net[1]) * 8 / dt)
        self.prev_net = net
        disk = disk_io()
        if disk and self.prev_disk:
            rec["sd_read_bps"] = int((disk[0] - self.prev_disk[0]) / dt)
            rec["sd_write_bps"] = int((disk[1] - self.prev_disk[1]) / dt)
        self.prev_disk = disk
        self.prev_t = now
        self.store.add(rec)
        # station connect/disconnect events + signal snapshot
        if rec["clients"]:
            sts = stations()
            cur = set(sts)
            lease_by_mac = {v[0]: (ip, v[1])
                            for ip, v in leases().items()}
            for mac in cur - self.prev_stations:
                ip, host = lease_by_mac.get(mac, (None, None))
                self.store.add({"t": int(now), "kind": "wifi",
                                "ev": "connect", "mac": mac, "ip": ip,
                                "hostname": host, **sts[mac]})
            for mac in self.prev_stations - cur:
                self.store.add({"t": int(now), "kind": "wifi",
                                "ev": "disconnect", "mac": mac})
            self.prev_stations = cur
            if sts:
                self.store.add({"t": int(now), "kind": "stations",
                                "stations": sts})
        elif self.prev_stations:
            for mac in self.prev_stations:
                self.store.add({"t": int(now), "kind": "wifi",
                                "ev": "disconnect", "mac": mac})
            self.prev_stations = set()
        return rec

    def beacon(self, raw):
        # Datagramme et champs bornes : un client bavard ou
        # malveillant ne gonfle ni le journal ni la memoire.
        if len(raw) > 8192:
            return
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            return
        if not isinstance(data, dict):
            return
        rec = {"t": int(time.time()), "kind": "client"}
        for k in BEACON_FIELDS + ("ip", "ua", "os", "browser", "ualang"):
            if k not in data:
                continue
            value = data[k]
            if isinstance(value, str):
                rec[k] = value[:300 if k == "ua" else 64]
            elif isinstance(value, bool) or value is None:
                rec[k] = value
            elif isinstance(value, (int, float)):
                rec[k] = max(-1000000, min(1000000, value))
            elif isinstance(value, list):
                rec[k] = [max(0, min(100000, int(v)))
                          for v in value[:2]
                          if isinstance(v, (int, float))]
            elif isinstance(value, dict) and k == "rtc":
                rec[k] = {
                    str(rk)[:24]: max(-1000000, min(1000000, rv))
                    for rk, rv in list(value.items())[:12]
                    if isinstance(rv, (int, float))
                    and not isinstance(rv, bool)}
        self.store.add(self.enrich(rec))


def main():
    os.makedirs("/run/droneviewer", exist_ok=True)
    try:
        os.unlink(SOCK)
    except OSError:
        pass
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(SOCK)
    os.chmod(SOCK, 0o666)
    sock.setblocking(False)
    col = Collector()
    running = [True]

    def stop(signum, frame):
        running[0] = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log("collecting, cap 4 MiB JSONL, adaptive 10s/60s")
    next_sample = 0
    while running[0]:
        timeout = max(0.2, min(5, next_sample - time.time()))
        r, _, _ = select.select([sock], [], [], timeout)
        if r:
            try:
                while True:
                    col.beacon(sock.recv(8193))
            except BlockingIOError:
                pass
        if time.time() >= next_sample:
            rec = col.sample()
            active = rec["stream"] or rec["clients"]
            next_sample = time.time() + (10 if active else 60)
        if time.time() - col.store.last_flush >= FLUSH_SEC:
            col.store.flush()
    col.store.flush()
    log("stopped")


if __name__ == "__main__":
    main()
