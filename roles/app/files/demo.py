#!/usr/bin/env python3
"""droneviewer demo mode: loop a gallery MP4 into the DrVr stream,
locally on the board, regular pacing, no transcoding, no ffmpeg.

Pure-stdlib MP4 demux (avc1 samples) -> FLV tags pushed over HTTP to
go2rtc (/api/stream.flv?dst=DrVr). Yields to a real stream: if a
second producer appears on DrVr, the demo stops itself.
"""
import json
import os
import socket
import struct
import sys
import threading
import time
import urllib.request

import dvconfig

CONF = dvconfig.CONF  # URL/parametres : config/droneviewer.conf

MEDIA = CONF["DV_MEDIA_DIR"]
CONFIG = CONF["DV_ETC_DIR"] + "/demo.json"
STATE = CONF["DV_RUN_DIR"] + "/demo-state.json"


def log(*a):
    print("droneviewer-demo:", *a, flush=True)


def boxes(f, end, start=0):
    f.seek(start)
    while f.tell() < end:
        hdr = f.read(8)
        if len(hdr) < 8:
            return
        size, typ = struct.unpack(">I4s", hdr)
        start = f.tell() - 8
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
        elif size == 0:
            size = end - start
        yield typ.decode("latin1"), start, size
        f.seek(start + size)


def find(f, path, start=0, end=None):
    if end is None:
        end = os.fstat(f.fileno()).st_size
    for typ, s, size in boxes(f, end, start):
        if typ == path[0]:
            if len(path) == 1:
                return s, size
            hdr = 16 if size > 0xFFFFFFFF else 8
            r = find(f, path[1:], s + hdr, s + size)
            if r:
                return r
    return None


def read_box(f, loc):
    s, size = loc
    f.seek(s + 8)
    return f.read(size - 8)


def parse_mp4(path):
    f = open(path, "rb")
    moov = find(f, ["moov"])
    # find avc1 trak
    samples = None
    for typ, s, size in boxes(f, moov[0] + moov[1], moov[0] + 8):
        if typ != "trak":
            continue
        f.seek(s + 8)
        stbl = find(f, ["mdia", "minf", "stbl"], s + 8, s + size)
        if not stbl:
            continue
        stsd = find(f, ["stsd"], stbl[0] + 8, stbl[0] + stbl[1])
        data = read_box(f, stsd)
        if b"avc1" not in data[:32]:
            continue
        mdhd = find(f, ["mdia", "mdhd"], s + 8, s + size)
        d = read_box(f, mdhd)
        timescale = struct.unpack(">I", d[12:16])[0] if d[0] == 0 \
            else struct.unpack(">I", d[20:24])[0]
        avcc_at = data.find(b"avcC")
        avcc = data[avcc_at + 4:]
        # stts
        d = read_box(f, find(f, ["stts"], stbl[0] + 8, stbl[0] + stbl[1]))
        count, delta = struct.unpack(">II", d[8:16])
        # stsz
        d = read_box(f, find(f, ["stsz"], stbl[0] + 8, stbl[0] + stbl[1]))
        ssize, scount = struct.unpack(">II", d[4:12])
        sizes = [ssize] * scount if ssize else list(
            struct.unpack(">%dI" % scount, d[12:12 + 4 * scount]))
        # stsc + stco/co64
        d = read_box(f, find(f, ["stsc"], stbl[0] + 8, stbl[0] + stbl[1]))
        n = struct.unpack(">I", d[4:8])[0]
        stsc = [struct.unpack(">III", d[8 + 12 * i:20 + 12 * i])
                for i in range(n)]
        co = find(f, ["stco"], stbl[0] + 8, stbl[0] + stbl[1])
        if co:
            d = read_box(f, co)
            n = struct.unpack(">I", d[4:8])[0]
            offsets = list(struct.unpack(">%dI" % n, d[8:8 + 4 * n]))
        else:
            d = read_box(f, find(f, ["co64"], stbl[0] + 8, stbl[0] + stbl[1]))
            n = struct.unpack(">I", d[4:8])[0]
            offsets = list(struct.unpack(">%dQ" % n, d[8:8 + 8 * n]))
        # ctts (composition offsets), optional
        ctts = [0] * scount
        ct = find(f, ["ctts"], stbl[0] + 8, stbl[0] + stbl[1])
        if ct:
            d = read_box(f, ct)
            n = struct.unpack(">I", d[4:8])[0]
            idx = 0
            for i in range(n):
                c, off = struct.unpack(">Ii", d[8 + 8 * i:16 + 8 * i])
                for _ in range(c):
                    if idx < scount:
                        ctts[idx] = off
                    idx += 1
        # sample file offsets from chunks
        pos = []
        si = 0
        for ci, coff in enumerate(offsets):
            per = 1
            for first, spp, _ in stsc:
                if ci + 1 >= first:
                    per = spp
            off = coff
            for _ in range(per):
                if si >= scount:
                    break
                pos.append((off, sizes[si]))
                off += sizes[si]
                si += 1
        samples = (timescale, delta, avcc, pos, ctts)
        break
    if not samples:
        raise ValueError("no avc1 track")
    return f, samples


def flv_tag(ts_ms, payload):
    return (bytes([9]) + len(payload).to_bytes(3, "big")
            + (ts_ms & 0xFFFFFF).to_bytes(3, "big")
            + bytes([(ts_ms >> 24) & 0xFF]) + b"\0\0\0" + payload
            + (11 + len(payload)).to_bytes(4, "big"))


def write_state(state, name):
    try:
        os.makedirs("/run/droneviewer", exist_ok=True)
        with open(STATE, "w") as f:
            json.dump({"state": state, "file": name,
                       "at": int(time.time())}, f)
    except OSError:
        pass


def real_producer_present():
    try:
        with urllib.request.urlopen(
                CONF["DV_GO2RTC_API_STREAMS_URL"], timeout=3) as r:
            d = json.load(r)
        prods = (d.get(CONF["DV_STREAM_NAME"]) or {}).get("producers") or []
        return len(prods) > 1
    except Exception:
        return True  # incertain = ferme : la demo cede la place


def main():
    cfg = {}
    try:
        cfg = json.load(open(CONFIG))
    except Exception:
        pass
    name = os.path.basename(cfg.get("file", ""))
    path = os.path.join(MEDIA, name)
    if not name.endswith(".mp4") or not os.path.isfile(path):
        log("no demo file configured")
        write_state("arrêtée (aucun fichier)", name)
        return
    # Do not fight a real stream already present. Au demarrage,
    # go2rtc peut ne pas encore repondre : reessayer une
    # trentaine de secondes avant de conclure a l'incertain.
    verified = False
    for _attempt in range(15):
        try:
            with urllib.request.urlopen(
                    CONF["DV_GO2RTC_API_STREAMS_URL"],
                    timeout=3) as r:
                d = json.load(r)
            verified = True
            break
        except Exception:
            time.sleep(2)
    if not verified:
        # Impossible de verifier qu'aucun flux reel n'est la :
        # ne pas demarrer plutot que se battre avec lui.
        log("cannot verify stream state, demo not started")
        write_state("arrêtée (état du flux incertain)", name)
        return
    if (d.get(CONF["DV_STREAM_NAME"]) or {}).get("producers"):
        log("real stream present, demo not started")
        write_state("arrêtée (flux réel présent)", name)
        return
    f, (timescale, delta, avcc, pos, ctts) = parse_mp4(path)
    log("demo loop", name, len(pos), "samples, timescale", timescale)
    write_state("en cours", name)
    stop = threading.Event()

    def watchdog():
        while not stop.wait(5):
            if real_producer_present():
                log("real producer appeared, demo yields")
                write_state("arrêtée (flux réel)", name)
                os._exit(0)
    threading.Thread(target=watchdog, daemon=True).start()

    sock = socket.create_connection(("127.0.0.1", dvconfig.get_int("DV_GO2RTC_PORT", 1984)), timeout=5)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.sendall(("POST /api/stream.flv?dst=" + CONF["DV_STREAM_NAME"]
                  + " HTTP/1.1\r\n").encode()
                 + b"Host: 127.0.0.1\r\nContent-Type: video/x-flv\r\n"
                 b"Transfer-Encoding: chunked\r\n\r\n")

    # Byte pacing: x264 keyframes reach ~300 KB (0.8 s of bitrate).
    # Sent in one burst they saturate the Wi-Fi/WebRTC path and the
    # picture stutters every GOP, although frame pacing is regular.
    # Send LEAD seconds ahead of PTS, rate-limited to ~1.4x the mean
    # bitrate, in small chunks: the receiver jitter buffer absorbs
    # the lead, the wire sees a smooth flow.
    LEAD = 0.6
    dur_s = len(pos) * delta / timescale
    mean_bps = os.path.getsize(path) / dur_s if dur_s else 375000
    rate = max(mean_bps * 1.4, 500000)  # bytes/s
    log("byte pacing", int(rate * 8 / 1000), "kbit/s, lead", LEAD, "s")
    next_byte = [0.0]

    def send(data, deadline):
        # deadline: monotonic time the frame is due at the receiver
        for j in range(0, len(data), 8192):
            chunk = data[j:j + 8192]
            start = max(deadline - LEAD, next_byte[0])
            wait = start - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            sock.sendall(("%x\r\n" % len(chunk)).encode()
                         + chunk + b"\r\n")
            next_byte[0] = max(time.monotonic(), start) \
                + len(chunk) / rate

    t0 = time.monotonic() + LEAD
    send(b"FLV\x01\x01\0\0\0\x09\0\0\0\0", t0)
    send(flv_tag(0, b"\x17\x00\0\0\0" + avcc), t0)
    base_ms = 0
    dur_ms = len(pos) * delta * 1000 // timescale
    while True:
        for i, (off, size) in enumerate(pos):
            ts_ms = base_ms + i * delta * 1000 // timescale
            f.seek(off)
            data = f.read(size)
            cts = ctts[i] * 1000 // timescale
            nal_type = data[4] & 0x1F if len(data) > 4 else 1
            key = b"\x17" if nal_type == 5 else b"\x27"
            payload = key + b"\x01" + cts.to_bytes(3, "big", signed=True) + data
            send(flv_tag(ts_ms, payload), t0 + ts_ms / 1000.0)
        base_ms += dur_ms
        log("loop restart at", base_ms, "ms")


if __name__ == "__main__":
    main()
