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
"""
import os
import pty
import re
import select
import subprocess
import time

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
    while True:
        try:
            serve()
        except Exception as exc:
            log("agent interrupted (%s), restarting" % exc)
        time.sleep(3)


if __name__ == "__main__":
    main()
