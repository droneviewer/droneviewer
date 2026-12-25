#!/usr/bin/env python3
"""droneviewer demo mode: loop a gallery MP4 into the DrVr stream,
locally on the board, regular pacing, no transcoding, no ffmpeg.

Pure-stdlib MP4 demux (avc1 samples) -> FLV tags pushed over HTTP to
go2rtc (/api/stream.flv?dst=DrVr). Both ordinary MP4 files and the
fragmented MP4 files written by the recorder are supported; the
audio track, when present, is ignored as before. Yields to a real
stream: if a second producer appears on DrVr, the demo stops itself.
"""
import json
import os
import signal
import socket
import struct
import threading
import time
import urllib.request
from collections import namedtuple

import dvconfig

CONF = dvconfig.CONF  # URL/parametres : config/droneviewer.conf

MEDIA = CONF["DV_MEDIA_DIR"]
CONFIG = CONF["DV_ETC_DIR"] + "/demo.json"
STATE = CONF["DV_RUN_DIR"] + "/demo-state.json"

# decode, composition and duration are in track timescale ticks.
# composition is the CTS-DTS offset; keyframe is None when the file
# does not say and the first video NAL must be inspected instead.
Sample = namedtuple(
    "Sample", "offset size decode composition duration keyframe")


def log(*a):
    print("droneviewer-demo:", *a, flush=True)


def boxes(f, end, start=0):
    """Yield (type, start, size, header_size) for boxes in a range."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        hdr = f.read(8)
        if len(hdr) < 8:
            return
        size, typ = struct.unpack(">I4s", hdr)
        header = 8
        if size == 1:
            raw = f.read(8)
            if len(raw) < 8:
                raise ValueError("truncated large MP4 box")
            size = struct.unpack(">Q", raw)[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            raise ValueError("invalid MP4 box size")
        yield typ.decode("latin1"), pos, size, header
        pos += size


def find(f, path, start=0, end=None):
    if end is None:
        end = os.fstat(f.fileno()).st_size
    for typ, s, size, header in boxes(f, end, start):
        if typ == path[0]:
            if len(path) == 1:
                return s, size, header
            found = find(f, path[1:], s + header, s + size)
            if found:
                return found
    return None


def child_range(loc):
    start, size, header = loc
    return start + header, start + size


def read_box(f, loc):
    if loc is None:
        raise ValueError("missing MP4 box")
    start, end = child_range(loc)
    f.seek(start)
    data = f.read(end - start)
    if len(data) != end - start:
        raise ValueError("truncated MP4 box")
    return data


def unpack(fmt, data, offset=0):
    size = struct.calcsize(fmt)
    if offset < 0 or offset + size > len(data):
        raise ValueError("truncated MP4 table")
    return struct.unpack_from(fmt, data, offset)


def entries(data, fmt):
    """Entries of a full box: version/flags, count, then fixed rows."""
    count = unpack(">I", data, 4)[0]
    size = struct.calcsize(fmt)
    if len(data) < 8 + count * size:
        raise ValueError("truncated MP4 table")
    return [unpack(fmt, data, 8 + i * size) for i in range(count)]


def expand_runs(runs, count):
    values = []
    for run_count, value in runs:
        values.extend([value] * run_count)
        if len(values) >= count:
            break
    if len(values) < count:
        raise ValueError("MP4 sample table is shorter than the track")
    return values[:count]


def avc_track(f, moov):
    """Return (track id, timescale, avcC, sample table location)."""
    start, end = child_range(moov)
    for typ, s, size, header in boxes(f, end, start):
        if typ != "trak":
            continue
        trak = (s, size, header)
        trak_start, trak_end = child_range(trak)
        stbl = find(f, ["mdia", "minf", "stbl"], trak_start, trak_end)
        if not stbl:
            continue
        stbl_start, stbl_end = child_range(stbl)
        stsd = find(f, ["stsd"], stbl_start, stbl_end)
        if not stsd:
            continue
        data = read_box(f, stsd)
        if b"avc1" not in data[:32]:
            continue

        tkhd = read_box(
            f, find(f, ["tkhd"], trak_start, trak_end))
        track_id = unpack(
            ">I", tkhd, 12 if tkhd[0] == 0 else 20)[0]
        mdhd = read_box(
            f, find(f, ["mdia", "mdhd"], trak_start, trak_end))
        timescale = unpack(
            ">I", mdhd, 12 if mdhd[0] == 0 else 20)[0]
        if not timescale:
            raise ValueError("video track has no timescale")

        avcc_at = data.find(b"avcC")
        if avcc_at < 4:
            raise ValueError("video track has no avcC")
        avcc_size = unpack(">I", data, avcc_at - 4)[0]
        if avcc_size < 8 or avcc_at - 4 + avcc_size > len(data):
            raise ValueError("invalid avcC box")
        avcc = data[avcc_at + 4:avcc_at - 4 + avcc_size]
        return track_id, timescale, avcc, stbl
    raise ValueError("no avc1 track")


def trex_defaults(f, moov):
    """Default duration, size and flags by track, from moov/mvex."""
    defaults = {}
    start, end = child_range(moov)
    mvex = find(f, ["mvex"], start, end)
    if not mvex:
        return defaults
    start, end = child_range(mvex)
    for typ, s, size, header in boxes(f, end, start):
        if typ != "trex":
            continue
        data = read_box(f, (s, size, header))
        track_id, _desc, duration, sample_size, flags = unpack(
            ">IIIII", data, 4)
        defaults[track_id] = (duration, sample_size, flags)
    return defaults


def classic_samples(f, stbl):
    """Samples from an ordinary MP4 sample table, or None.

    A fragmented MP4 has the same boxes, but empty: its samples are
    described by the moof fragments instead (see below).
    """
    start, end = child_range(stbl)
    stts = read_box(f, find(f, ["stts"], start, end))
    runs = entries(stts, ">II")
    if not runs:
        return None
    durations = []
    for count, delta in runs:
        durations.extend([delta] * count)

    stsz = read_box(f, find(f, ["stsz"], start, end))
    uniform_size, count = unpack(">II", stsz, 4)
    if not count:
        return None
    if len(durations) < count:
        raise ValueError("MP4 timing table is shorter than the track")
    durations = durations[:count]
    if uniform_size:
        sizes = [uniform_size] * count
    else:
        if len(stsz) < 12 + 4 * count:
            raise ValueError("truncated MP4 sample sizes")
        sizes = list(struct.unpack_from(">%dI" % count, stsz, 12))

    stsc = entries(
        read_box(f, find(f, ["stsc"], start, end)), ">III")
    chunk_loc = find(f, ["stco"], start, end)
    if chunk_loc:
        chunks = [row[0] for row in entries(
            read_box(f, chunk_loc), ">I")]
    else:
        chunks = [row[0] for row in entries(
            read_box(f, find(f, ["co64"], start, end)), ">Q")]

    compositions = [0] * count
    ctts_loc = find(f, ["ctts"], start, end)
    if ctts_loc:
        ctts = read_box(f, ctts_loc)
        fmt = ">Ii" if ctts[0] else ">II"
        compositions = expand_runs(entries(ctts, fmt), count)

    keyframes = None
    stss_loc = find(f, ["stss"], start, end)
    if stss_loc:
        keyframes = {row[0] - 1 for row in entries(
            read_box(f, stss_loc), ">I")}

    positions = []
    index = 0
    for chunk_index, chunk_offset in enumerate(chunks):
        per_chunk = 1
        for first_chunk, samples_per_chunk, _desc in stsc:
            if chunk_index + 1 >= first_chunk:
                per_chunk = samples_per_chunk
        offset = chunk_offset
        for _ in range(per_chunk):
            if index >= count:
                break
            positions.append(offset)
            offset += sizes[index]
            index += 1
    if len(positions) != count:
        raise ValueError("MP4 chunks do not cover every sample")

    samples = []
    decode = 0
    for i in range(count):
        samples.append(Sample(
            positions[i], sizes[i], decode, compositions[i],
            durations[i],
            None if keyframes is None else i in keyframes))
        decode += durations[i]
    return samples


def fragmented_samples(f, track_id, defaults):
    """Samples from moof/traf/trun fragments of one track.

    This is the layout written by go2rtc for gallery recordings:
    one sample per fragment, with its duration, size and flags in
    tfhd and its decode time in tfdt.  The general trun fields are
    honoured too, so other fragmented files play as well.
    """
    file_size = os.fstat(f.fileno()).st_size
    default_duration, default_size, default_flags = defaults.get(
        track_id, (0, 0, None))
    samples = []
    next_decode = 0
    data_cursor = None
    last_data_end = None

    for typ, moof_start, moof_size, moof_header in boxes(
            f, file_size):
        if typ != "moof":
            continue
        moof_end = moof_start + moof_size

        # Where the following mdat payload starts, for fragments
        # whose trun carries no explicit data offset.
        mdat_payload = moof_end
        try:
            following = next(boxes(f, file_size, moof_end), None)
        except ValueError:
            following = None
        if following and following[0] == "mdat":
            mdat_payload = following[1] + following[3]

        for typ, s, size, header in boxes(
                f, moof_end, moof_start + moof_header):
            if typ != "traf":
                continue
            traf_start, traf_end = s + header, s + size
            tfhd_loc = find(f, ["tfhd"], traf_start, traf_end)
            if not tfhd_loc:
                continue
            tfhd = read_box(f, tfhd_loc)
            tfhd_flags = int.from_bytes(tfhd[1:4], "big")
            if unpack(">I", tfhd, 4)[0] != track_id:
                continue

            pos = 8
            base_offset = None
            duration = default_duration
            sample_size = default_size
            sample_flags = default_flags
            if tfhd_flags & 0x000001:      # base-data-offset
                base_offset = unpack(">Q", tfhd, pos)[0]
                pos += 8
            if tfhd_flags & 0x000002:      # sample-description-index
                pos += 4
            if tfhd_flags & 0x000008:      # default-sample-duration
                duration = unpack(">I", tfhd, pos)[0]
                pos += 4
            if tfhd_flags & 0x000010:      # default-sample-size
                sample_size = unpack(">I", tfhd, pos)[0]
                pos += 4
            if tfhd_flags & 0x000020:      # default-sample-flags
                sample_flags = unpack(">I", tfhd, pos)[0]
                pos += 4
            if base_offset is None:
                if tfhd_flags & 0x020000:  # default-base-is-moof
                    base_offset = moof_start
                elif last_data_end is not None:
                    base_offset = last_data_end
                else:
                    base_offset = moof_start

            tfdt_loc = find(f, ["tfdt"], traf_start, traf_end)
            if tfdt_loc:
                tfdt = read_box(f, tfdt_loc)
                fmt = ">Q" if tfdt[0] else ">I"
                decode = unpack(fmt, tfdt, 4)[0]
            else:
                decode = next_decode

            for typ, s, size, header in boxes(
                    f, traf_end, traf_start):
                if typ != "trun":
                    continue
                trun = read_box(f, (s, size, header))
                trun_flags = int.from_bytes(trun[1:4], "big")
                count = unpack(">I", trun, 4)[0]
                pos = 8
                data_offset = None
                first_flags = None
                if trun_flags & 0x000001:  # data-offset
                    data_offset = unpack(">i", trun, pos)[0]
                    pos += 4
                if trun_flags & 0x000004:  # first-sample-flags
                    first_flags = unpack(">I", trun, pos)[0]
                    pos += 4
                if data_offset is not None:
                    data_cursor = base_offset + data_offset
                elif data_cursor is None:
                    data_cursor = mdat_payload

                for i in range(count):
                    this_duration = duration
                    this_size = sample_size
                    this_flags = first_flags if (
                        i == 0 and first_flags is not None
                    ) else sample_flags
                    composition = 0
                    if trun_flags & 0x000100:  # sample-duration
                        this_duration = unpack(">I", trun, pos)[0]
                        pos += 4
                    if trun_flags & 0x000200:  # sample-size
                        this_size = unpack(">I", trun, pos)[0]
                        pos += 4
                    if trun_flags & 0x000400:  # sample-flags
                        this_flags = unpack(">I", trun, pos)[0]
                        pos += 4
                    if trun_flags & 0x000800:  # composition offset
                        fmt = ">i" if trun[0] else ">I"
                        composition = unpack(fmt, trun, pos)[0]
                        pos += 4
                    if not this_size or not this_duration:
                        raise ValueError(
                            "fragmented MP4 sample without "
                            "duration or size")
                    if (data_cursor < 0
                            or data_cursor + this_size > file_size):
                        raise ValueError(
                            "fragmented MP4 sample outside the file")
                    keyframe = None
                    if this_flags is not None:
                        # Bit 16 of the sample flags is
                        # sample_is_non_sync_sample.
                        keyframe = not (this_flags & 0x00010000)
                    samples.append(Sample(
                        data_cursor, this_size, decode, composition,
                        this_duration, keyframe))
                    data_cursor += this_size
                    decode += this_duration
                last_data_end = data_cursor
            next_decode = decode
    return samples


def parse_mp4(path):
    f = open(path, "rb")
    try:
        moov = find(f, ["moov"])
        if not moov:
            raise ValueError("no moov box")
        track_id, timescale, avcc, stbl = avc_track(f, moov)
        samples = classic_samples(f, stbl)
        if samples is None:
            samples = fragmented_samples(
                f, track_id, trex_defaults(f, moov))
        if not samples:
            raise ValueError("no video samples")
        samples.sort(key=lambda sample: sample.decode)
        first_decode = samples[0].decode
        if first_decode:
            samples = [
                sample._replace(decode=sample.decode - first_decode)
                for sample in samples]
        return f, (timescale, avcc, samples)
    except Exception:
        f.close()
        raise


def sample_is_keyframe(sample, data, avcc):
    if sample.keyframe is not None:
        return sample.keyframe
    length_size = (avcc[4] & 0x03) + 1 if len(avcc) > 4 else 4
    pos = 0
    while pos + length_size <= len(data):
        nal_size = int.from_bytes(
            data[pos:pos + length_size], "big")
        pos += length_size
        if nal_size <= 0 or pos + nal_size > len(data):
            break
        nal_type = data[pos] & 0x1F
        if nal_type == 5:      # IDR slice
            return True
        if nal_type == 1:      # ordinary slice
            return False
        pos += nal_size
    return False


def flv_tag(ts_ms, payload):
    return (bytes([9]) + len(payload).to_bytes(3, "big")
            + (ts_ms & 0xFFFFFF).to_bytes(3, "big")
            + bytes([(ts_ms >> 24) & 0xFF]) + b"\0\0\0" + payload
            + (11 + len(payload)).to_bytes(4, "big"))


_current_file = [""]


def write_state(state, name):
    _current_file[0] = name
    try:
        os.makedirs("/run/droneviewer", exist_ok=True)
        with open(STATE, "w") as f:
            json.dump({"state": state, "file": name,
                       "active": state.startswith("en cours"),
                       "at": int(time.time())}, f)
    except OSError:
        pass


def _on_stop(signum, frame):
    # Arret propre (admin, systemd) : l'etat publie repasse a
    # l'arret, sinon la barre de statut garderait ON AIR allume
    # sur une demo terminee.
    write_state("arrêtée", _current_file[0])
    raise SystemExit(0)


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
    signal.signal(signal.SIGTERM, _on_stop)
    signal.signal(signal.SIGINT, _on_stop)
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
    try:
        f, (timescale, avcc, samples) = parse_mp4(path)
    except (OSError, ValueError, struct.error) as exc:
        log("cannot read demo file", name, exc)
        write_state("arrêtée (fichier illisible)", name)
        return
    duration_s = (
        samples[-1].decode + samples[-1].duration) / timescale
    log("demo loop", name, len(samples), "samples, timescale",
        timescale, "duration", round(duration_s, 1), "s")

    try:
        sock = socket.create_connection(
            ("127.0.0.1", dvconfig.get_int("DV_GO2RTC_PORT", 1984)),
            timeout=5)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.sendall(("POST /api/stream.flv?dst=" + CONF["DV_STREAM_NAME"]
                      + " HTTP/1.1\r\n").encode()
                     + b"Host: 127.0.0.1\r\nContent-Type: video/x-flv\r\n"
                     b"Transfer-Encoding: chunked\r\n\r\n")
    except OSError as exc:
        log("cannot reach the video engine", exc)
        write_state("arrêtée (moteur vidéo injoignable)", name)
        f.close()
        return
    write_state("en cours", name)
    stop = threading.Event()

    def watchdog():
        while not stop.wait(5):
            if real_producer_present():
                log("real producer appeared, demo yields")
                write_state("arrêtée (flux réel)", name)
                os._exit(0)
    threading.Thread(target=watchdog, daemon=True).start()

    # Byte pacing: x264 keyframes reach ~300 KB (0.8 s of bitrate).
    # Sent in one burst they saturate the Wi-Fi/WebRTC path and the
    # picture stutters every GOP, although frame pacing is regular.
    # Send LEAD seconds ahead of DTS, rate-limited to ~1.4x the mean
    # bitrate, in small chunks: the receiver jitter buffer absorbs
    # the lead, the wire sees a smooth flow.
    LEAD = 0.6
    if duration_s <= 0:
        duration_s = len(samples) / 30.0
    sample_bytes = sum(sample.size for sample in samples)
    mean_bps = sample_bytes / duration_s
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
    duration_ms = max(1, round(duration_s * 1000))
    while True:
        for sample in samples:
            ts_ms = base_ms + round(
                sample.decode * 1000 / timescale)
            f.seek(sample.offset)
            data = f.read(sample.size)
            if len(data) != sample.size:
                log("demo file truncated at sample offset",
                    sample.offset)
                write_state("arrêtée (fichier illisible)", name)
                return
            cts_ms = round(sample.composition * 1000 / timescale)
            cts_ms = max(-0x800000, min(0x7FFFFF, cts_ms))
            key = b"\x17" if sample_is_keyframe(
                sample, data, avcc) else b"\x27"
            payload = (key + b"\x01"
                       + cts_ms.to_bytes(3, "big", signed=True)
                       + data)
            send(flv_tag(ts_ms, payload), t0 + ts_ms / 1000.0)
        base_ms += duration_ms
        log("loop restart at", base_ms, "ms")


if __name__ == "__main__":
    main()
