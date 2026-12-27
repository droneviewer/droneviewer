#!/usr/bin/env python3
"""Playlist HLS VOD sans copie pour les MP4 fragmentés de galerie.

Les enregistrements go2rtc sont des MP4 fragmentés : un en-tête
ftyp/moov puis des couples moof/mdat, souvent un échantillon par
fragment. Lus comme un MP4 progressif, certains navigateurs et le
récepteur Cast générique cherchent la durée en parcourant tout le
fichier avant de démarrer, voire restent figés. La même matière,
décrite en HLS VOD avec EXT-X-MAP et plages d'octets, démarre sur
les premiers segments : aucun transcodage, aucune copie, le fichier
d'origine est servi par Range.
"""
import math
import os
import struct

_cache = {}


def _boxes(f, end, start=0):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        head = f.read(16)
        if len(head) < 8:
            return
        size = struct.unpack(">I", head[:4])[0]
        typ = head[4:8].decode("latin1")
        header = 8
        if size == 1:
            if len(head) < 16:
                return
            size = struct.unpack(">Q", head[8:16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            return
        yield typ, pos, size, header
        pos += size


def _read(f, box):
    _typ, pos, size, header = box
    f.seek(pos + header)
    return f.read(size - header)


def _find(f, wanted, end, start=0):
    for box in _boxes(f, end, start):
        if box[0] == wanted:
            return box
    return None


def _track_info(f, moov):
    """{track_id: (timescale, est_video)} depuis moov/trak."""
    info = {}
    _t, pos, size, header = moov
    for trak in _boxes(f, pos + size, pos + header):
        if trak[0] != "trak":
            continue
        _t, tpos, tsize, theader = trak
        tkhd = _find(f, "tkhd", tpos + tsize, tpos + theader)
        mdia = _find(f, "mdia", tpos + tsize, tpos + theader)
        if not tkhd or not mdia:
            continue
        data = _read(f, tkhd)
        # tkhd : version/flags, dates (32 ou 64 bits), track_id.
        off = 4 + (16 if data[0] else 8)
        track_id = struct.unpack(">I", data[off:off + 4])[0]
        _t, mpos, msize, mheader = mdia
        mdhd = _find(f, "mdhd", mpos + msize, mpos + mheader)
        hdlr = _find(f, "hdlr", mpos + msize, mpos + mheader)
        if not mdhd:
            continue
        data = _read(f, mdhd)
        off = 4 + (16 if data[0] else 8)
        timescale = struct.unpack(">I", data[off:off + 4])[0]
        handler = b""
        if hdlr:
            handler = _read(f, hdlr)[8:12]
        if timescale:
            info[track_id] = (timescale, handler == b"vide")
    return info


def _trex_defaults(f, moov):
    defaults = {}
    _t, pos, size, header = moov
    mvex = _find(f, "mvex", pos + size, pos + header)
    if not mvex:
        return defaults
    _t, mpos, msize, mheader = mvex
    for box in _boxes(f, mpos + msize, mpos + mheader):
        if box[0] != "trex":
            continue
        track_id, _desc, duration, _size, flags = struct.unpack(
            ">IIIII", _read(f, box)[4:24])
        defaults[track_id] = (duration, flags)
    return defaults


def _fragment(f, moof, tracks, defaults):
    """(durée secondes, contient une image clé vidéo) d'un moof."""
    _t, pos, size, header = moof
    duration = 0.0
    keyframe = False
    for traf in _boxes(f, pos + size, pos + header):
        if traf[0] != "traf":
            continue
        _t, tpos, tsize, theader = traf
        tfhd_box = _find(f, "tfhd", tpos + tsize, tpos + theader)
        if not tfhd_box:
            continue
        tfhd = _read(f, tfhd_box)
        flags = int.from_bytes(tfhd[1:4], "big")
        track_id = struct.unpack(">I", tfhd[4:8])[0]
        if track_id not in tracks:
            continue
        timescale, is_video = tracks[track_id]
        default_duration, default_flags = defaults.get(
            track_id, (0, None))
        sample_duration = default_duration
        sample_flags = default_flags
        cursor = 8
        if flags & 0x000001:
            cursor += 8
        if flags & 0x000002:
            cursor += 4
        if flags & 0x000008:
            sample_duration = struct.unpack(
                ">I", tfhd[cursor:cursor + 4])[0]
            cursor += 4
        if flags & 0x000010:
            cursor += 4
        if flags & 0x000020:
            sample_flags = struct.unpack(
                ">I", tfhd[cursor:cursor + 4])[0]
            cursor += 4
        for trun_box in _boxes(f, tpos + tsize, tpos + theader):
            if trun_box[0] != "trun":
                continue
            trun = _read(f, trun_box)
            trun_flags = int.from_bytes(trun[1:4], "big")
            count = struct.unpack(">I", trun[4:8])[0]
            cursor = 8
            first_flags = None
            if trun_flags & 0x000001:
                cursor += 4
            if trun_flags & 0x000004:
                first_flags = struct.unpack(
                    ">I", trun[cursor:cursor + 4])[0]
                cursor += 4
            total = 0
            for index in range(count):
                this_duration = sample_duration
                this_flags = first_flags if (
                    index == 0 and first_flags is not None) \
                    else sample_flags
                if trun_flags & 0x000100:
                    this_duration = struct.unpack(
                        ">I", trun[cursor:cursor + 4])[0]
                    cursor += 4
                if trun_flags & 0x000200:
                    cursor += 4
                if trun_flags & 0x000400:
                    this_flags = struct.unpack(
                        ">I", trun[cursor:cursor + 4])[0]
                    cursor += 4
                if trun_flags & 0x000800:
                    cursor += 4
                total += this_duration
                if is_video and this_flags is not None and \
                        not this_flags & 0x00010000:
                    keyframe = True
            if timescale:
                duration = max(duration, total / timescale)
    return duration, keyframe


def segments(path):
    """[(début, longueur, durée)] HLS, ou None si MP4 classique.

    Le premier élément décrit l'initialisation ftyp/moov, les
    suivants des groupes moof/mdat d'environ quatre secondes,
    coupés seulement avant une image clé vidéo.
    """
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    if key in _cache:
        return _cache[key]
    result = None
    with open(path, "rb") as f:
        top = list(_boxes(f, st.st_size))
        moov = next((b for b in top if b[0] == "moov"), None)
        first_moof = next((b for b in top if b[0] == "moof"), None)
        if moov and first_moof and moov[1] < first_moof[1]:
            tracks = _track_info(f, moov)
            defaults = _trex_defaults(f, moov)
            init_end = first_moof[1]
            groups = []
            start = None
            length = 0
            duration = 0.0
            index = top.index(first_moof)
            while index < len(top):
                box = top[index]
                if box[0] != "moof":
                    index += 1
                    continue
                frag_duration, keyframe = _fragment(
                    f, box, tracks, defaults)
                frag_length = box[2]
                if index + 1 < len(top) and \
                        top[index + 1][0] == "mdat":
                    frag_length += top[index + 1][2]
                    index += 1
                if start is not None and duration >= 3.9 and keyframe:
                    groups.append((start, length, duration))
                    start, length, duration = None, 0, 0.0
                if start is None:
                    start = box[1]
                length += frag_length
                duration += frag_duration
                index += 1
            if start is not None and duration > 0:
                groups.append((start, length, duration))
            if groups:
                result = [(0, init_end, 0.0)] + groups
    if len(_cache) > 32:
        _cache.clear()
    _cache[key] = result
    return result


def duration(path):
    found = segments(path)
    if not found:
        return None
    return sum(item[2] for item in found[1:])


def playlist(path, media_url):
    """Playlist HLS VOD par plages d'octets, ou None."""
    found = segments(path)
    if not found:
        return None
    init, groups = found[0], found[1:]
    target = max(1, int(math.ceil(max(g[2] for g in groups))))
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:7",
        "#EXT-X-TARGETDURATION:%d" % target,
        "#EXT-X-PLAYLIST-TYPE:VOD",
        "#EXT-X-INDEPENDENT-SEGMENTS",
        '#EXT-X-MAP:URI="%s",BYTERANGE="%d@%d"'
        % (media_url, init[1], init[0]),
    ]
    for start, length, seconds in groups:
        lines.append("#EXTINF:%.3f," % seconds)
        lines.append("#EXT-X-BYTERANGE:%d@%d" % (length, start))
        lines.append(media_url)
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"
