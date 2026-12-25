#!/usr/bin/env python3
"""droneviewer Bluetooth pairing agent: accept every pairing.

The operator asked for easy and practical: pairing the phone
with the board must just work, no code, no confirmation on the
board (it has no screen or keyboard anyway). This service keeps
a BlueZ agent registered with NoInputNoOutput capability via
bluetoothctl, answers yes to any pairing prompt and 0000 to a
legacy PIN request, and keeps the adapter pairable.

Pairing alone gives no access: the board exposes no Bluetooth
service that reads or writes anything (recovery files are
pushed by the board after the Test Bluetooth confirmation, never
received). Journal lines never carry a full MAC address.

The same low-priority service also reconnects, on its own, to a
phone that is still paired, known from the local pairing
history and announcing the
file service. That only opens the Bluetooth link early so the
operator has less to manipulate and the status bar can show a
real signal; it never sends a file and never opens a recovery
window. One short scan every few minutes at most, one connect
attempt, exponential backoff after failures, and nothing while
a stream or a recovery sequence is running.
"""
import json
import os
import pty
import re
import select
import subprocess
import threading
import time

import dvconfig

CONF = dvconfig.CONF

MAC_RE = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){4}([0-9A-Fa-f]{2}:[0-9A-Fa-f]{2})\b")
# Prompts bluetoothctl may show while pairing: always accept.
YES_PROMPTS = ("accept pairing", "confirm passkey",
               "request confirmation", "accept service",
               "(yes/no)")
PIN_PROMPTS = ("enter pin", "request pin")


def log(*a):
    print("droneviewer-bt-agent:", *a, flush=True)


def clean(text):
    """Journal-safe text: MAC addresses truncated, no secrets."""
    return MAC_RE.sub(r"..:\1", text).strip()


def answer_for(buffer):
    """Reply for a pairing prompt in the output buffer, or None.
    Pure function, unit-tested."""
    low = buffer.lower()
    if any(p in low for p in PIN_PROMPTS):
        return "0000"
    if any(p in low for p in YES_PROMPTS):
        return "yes"
    return None


MAC_FULL_RE = re.compile(
    r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")
# Object Push: the phone service recovery files are pushed to.
FILE_SERVICE_UUID = "00001105"
_reconnect_failures = {}
_reconnect_started = False


def _run(cmd, timeout=10):
    """Bounded command, empty stdin (btmgmt/Bluetooth tools must
    never inherit a closed stdin), None on any failure."""
    try:
        return subprocess.run(cmd, capture_output=True, input="",
                              text=True, timeout=timeout)
    except Exception:
        return None


def _devices(output):
    """bluetoothctl devices output -> {MAC: announced name}."""
    devices = {}
    for line in (output or "").splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0] == "Device" \
                and MAC_FULL_RE.fullmatch(parts[1]):
            devices[parts[1].upper()] = \
                parts[2].strip() if len(parts) == 3 else ""
    return devices


def _name_norm(name):
    return " ".join(str(name or "").split()).casefold()[:40]


def eligible_paired(paired, connected, history):
    """MACs allowed for an automatic reconnect: still paired in
    BlueZ, known from the local history as already associated
    and still paired there, and not already connected. A merely
    seen or formerly paired device is never enough."""
    eligible = []
    for mac in paired:
        mac = mac.upper()
        rec = (history or {}).get(mac)
        if mac in connected or not isinstance(rec, dict):
            continue
        if rec.get("bt_pair_count") \
                and rec.get("bt_currently_paired"):
            eligible.append(mac)
    return sorted(eligible)


def reconnect_delay(failures, cap=None):
    """Backoff after failed connects: 5, 15, 30, then 60 min."""
    if cap is None:
        cap = dvconfig.get_int(
            "DV_BT_RECONNECT_BACKOFF_MAX_SEC", 3600)
    cap = max(300, cap)
    return min(cap, (300, 900, 1800, 3600)[
        min(max(failures, 1), 4) - 1])


def _load_json(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def reconnect_busy(now=None):
    """No scan and no connect while a stream is running or a
    recovery window/sequence owns Bluetooth."""
    now = time.time() if now is None else now
    run_dir = CONF.get("DV_RUN_DIR", "/run/droneviewer")
    if _load_json(run_dir + "/state.json").get("stream_active"):
        return True
    if _load_json(run_dir + "/recovery-window.json").get(
            "until", 0) > now:
        return True
    for name in ("recovery-bt-test.json", "recovery-send.json"):
        state = _load_json(run_dir + "/" + name)
        if state.get("state") == "running" \
                and now - state.get("at", 0) < 420:
            return True
    return False


def _device_info(runner, mac):
    result = runner(["bluetoothctl", "info", mac], 5)
    return result.stdout if result else ""


def reconnect_once(now=None, runner=None, history=None, busy=None):
    """One bounded reconnect check. Returns seconds to wait
    before the next check. Pure enough to test with a fake
    runner: no file is sent, only `bluetoothctl connect` to a
    known, still-paired phone with the file service. A phone
    seen far away is skipped; a paired Android phone is often
    invisible to scans, so no RSSI alone does not block one
    bounded direct attempt to its known address."""
    runner = runner or _run
    scan_every = max(60, dvconfig.get_int(
        "DV_BT_RECONNECT_SCAN_SEC", 300))
    if busy is None:
        busy = reconnect_busy(now)
    if busy:
        return 60
    paired = _devices((runner(
        ["bluetoothctl", "devices", "Paired"], 10)
        or _Empty()).stdout)
    if not paired:
        return scan_every
    connected = _devices((runner(
        ["bluetoothctl", "devices", "Connected"], 10)
        or _Empty()).stdout)
    if history is None:
        history = _load_json(CONF.get(
            "DV_MAC_HISTORY_FILE",
            "/var/lib/droneviewer/mac-history.json"))
    history = {str(mac).upper(): rec
               for mac, rec in history.items()}
    eligible = eligible_paired(paired, connected, history)
    if not eligible:
        return scan_every
    # One short scan, only when an eligible phone is not already
    # connected: a few seconds every scan_every seconds at most.
    scan_timeout = min(8, max(2, dvconfig.get_int(
        "DV_BT_RECONNECT_SCAN_TIMEOUT_SEC", 4)))
    runner(["bluetoothctl", "--timeout", str(scan_timeout),
            "scan", "on"], scan_timeout + 5)
    seen = _devices((runner(["bluetoothctl", "devices"], 10)
                     or _Empty()).stdout)
    min_rssi = min(-50, max(-90, dvconfig.get_int(
        "DV_BT_RECONNECT_MIN_RSSI", -80)))
    candidates = []
    for mac in eligible:
        info = _device_info(runner, mac)
        match = re.search(r"RSSI:.*?\((-?\d+)\)", info)
        rssi = int(match.group(1)) if match else None
        if rssi is not None and rssi < min_rssi:
            continue  # seen, but too far: do not page it
        if FILE_SERVICE_UUID not in info.lower():
            continue  # no file service announced: nothing to open
        known_name = _name_norm(history[mac].get("bt_name"))
        announced = _name_norm(seen.get(mac))
        if not announced:
            name_match = re.search(
                r"^\s*(?:Name|Alias):\s*(.+)$", info, re.M)
            announced = _name_norm(
                name_match.group(1) if name_match else "")
        if known_name and announced and announced != known_name:
            continue  # same address, different name: stay out
        # Seen phones first (real RSSI), unseen paired phones
        # after: still one attempt only, then backoff.
        candidates.append((rssi if rssi is not None else -999,
                           mac, rssi))
    if not candidates:
        return scan_every
    _rank, mac, rssi = max(candidates)  # strongest, one attempt
    result = runner(["bluetoothctl", "connect", mac], 20)
    connected_now = mac in _devices((runner(
        ["bluetoothctl", "devices", "Connected"], 10)
        or _Empty()).stdout)
    # The board exposes no connectable profile, so BlueZ may
    # report profile-unavailable right after the authenticated
    # link and service discovery succeeded, then drop the link.
    # That still proves the known phone answered nearby.
    output = ((getattr(result, "stdout", "") or "") + " " +
              (getattr(result, "stderr", "") or "")).lower()
    link_opened = connected_now or "connected: yes" in output \
        or "servicesresolved: yes" in output \
        or "connection successful" in output
    if link_opened:
        _reconnect_failures.pop(mac, None)
        log("known paired phone link opened ..%s, RSSI %s, "
            "file service available" % (
                mac[-5:], ("%d dBm" % rssi) if rssi is not None
                else "not seen in scan"))
        return scan_every
    failures = _reconnect_failures.get(mac, 0) + 1
    _reconnect_failures[mac] = failures
    delay = reconnect_delay(failures)
    log("known paired phone reconnect failed ..%s, attempt %d, "
        "next check in %d s" % (mac[-5:], failures, delay))
    return delay


class _Empty:
    stdout = ""
    stderr = ""
    returncode = 1


def _reconnect_worker():
    # First check soon after boot/service start, then whatever
    # bounded delay reconnect_once returns. Low priority comes
    # from the systemd unit (Nice/CPUWeight).
    delay = 20
    while True:
        time.sleep(delay)
        try:
            delay = reconnect_once()
        except Exception as exc:  # never kill the pairing agent
            log("known paired phone reconnect check failed (%s)"
                % type(exc).__name__)
            delay = reconnect_delay(1)


def start_reconnect_worker():
    global _reconnect_started
    if _reconnect_started:
        return
    _reconnect_started = True
    threading.Thread(target=_reconnect_worker, daemon=True,
                     name="bt-reconnect").start()


def adapter_ready():
    for cmd in (["bluetoothctl", "power", "on"],
                ["bluetoothctl", "pairable", "on"],
                ["bluetoothctl", "discoverable", "on"]):
        try:
            subprocess.run(cmd, capture_output=True, timeout=5)
        except Exception:
            pass


def serve():
    adapter_ready()
    master, slave = pty.openpty()
    proc = subprocess.Popen(
        ["bluetoothctl"], stdin=slave, stdout=slave,
        stderr=slave, close_fds=True)
    os.close(slave)
    # bluetoothctl auto-registers its own KeyboardDisplay agent
    # on startup: replace it with NoInputNoOutput so pairing is
    # Just Works, no code on either side. Delays let each
    # command land before the next.
    time.sleep(2)
    os.write(master, b"agent off\n")
    time.sleep(1)
    os.write(master, b"agent NoInputNoOutput\n")
    time.sleep(1)
    os.write(master, b"default-agent\n")
    log("agent NoInputNoOutput registered, pairing auto-accepted")
    buffer = ""
    last_answer = 0.0
    last_ready = time.time()
    try:
        while proc.poll() is None:
            ready, _, _ = select.select([master], [], [], 5)
            now = time.time()
            if now - last_ready > 60:
                # Pairable may have been turned off elsewhere
                # (recovery window closing used to do it).
                last_ready = now
                adapter_ready()
            if not ready:
                continue
            try:
                chunk = os.read(master, 4096).decode(
                    "utf-8", "replace")
            except OSError:
                break
            buffer = (buffer + chunk)[-2000:]
            for line in chunk.splitlines():
                line = clean(line)
                if line and ("agent" in line.lower()
                             or "pair" in line.lower()):
                    log(line[:160])
            reply = answer_for(buffer)
            if reply and now - last_answer > 2:
                last_answer = now
                buffer = ""
                os.write(master, (reply + "\n").encode())
                log("pairing prompt auto-accepted")
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
        os.close(master)


def main():
    start_reconnect_worker()
    while True:
        try:
            serve()
        except Exception as exc:
            log("agent interrupted (%s), restarting" % exc)
        time.sleep(3)


if __name__ == "__main__":
    main()
