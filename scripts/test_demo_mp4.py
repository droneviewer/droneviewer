#!/usr/bin/env python3
"""Mode démo : MP4 classique et MP4 fragmenté des enregistrements."""
import os
import struct
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import demo  # noqa: E402


def box(kind, payload):
    return struct.pack(">I4s", len(payload) + 8, kind) + payload


def full_box(kind, version, flags, payload):
    return box(kind, bytes([version]) + flags.to_bytes(3, "big")
               + payload)


AVCC = bytes.fromhex("01640028ffe1000167640028ac"
                     "01000468ee0d8b")
SAMPLES = [
    struct.pack(">I", 5) + b"\x65key!",
    struct.pack(">I", 4) + b"\x41pic",
    struct.pack(">I", 4) + b"\x41img",
]


def stsd():
    avc1 = (b"\0" * 6 + struct.pack(">H", 1) + b"\0" * 16
            + struct.pack(">HH", 1280, 720) + b"\0" * 50)
    return full_box(
        b"stsd", 0, 0,
        struct.pack(">I", 1)
        + box(b"avc1", avc1 + box(b"avcC", AVCC)
              + box(b"pasp", struct.pack(">II", 1, 1))))


def moov(stbl, fragmented=False):
    tkhd = full_box(
        b"tkhd", 0, 3,
        struct.pack(">IIIII", 0, 0, 1, 0, 0) + b"\0" * 52)
    mdhd = full_box(
        b"mdhd", 0, 0,
        struct.pack(">IIIIHH", 0, 0, 90000, 0, 0x55c4, 0))
    trak = box(b"trak", tkhd + box(
        b"mdia", mdhd + box(b"minf", box(b"stbl", stbl))))
    payload = trak
    if fragmented:
        trex = full_box(
            b"trex", 0, 0,
            struct.pack(">IIIII", 1, 1, 3000, 0, 0x01010000))
        payload += box(b"mvex", trex)
    return box(b"moov", payload)


def empty_table(kind, extra=b""):
    return full_box(kind, 0, 0, struct.pack(">I", 0) + extra)


def classic_mp4():
    sizes = [len(sample) for sample in SAMPLES]
    stbl = b"".join([
        stsd(),
        full_box(b"stts", 0, 0, struct.pack(
            ">IIIII", 2, 2, 3000, 1, 6000)),
        full_box(b"stsc", 0, 0, struct.pack(
            ">IIII", 1, 1, 3, 1)),
        full_box(b"stsz", 0, 0, struct.pack(
            ">IIIII", 0, 3, *sizes)),
        full_box(b"stco", 0, 0, struct.pack(">II", 1, 0)),
        full_box(b"ctts", 1, 0, struct.pack(
            ">IIiIi", 2, 1, 6000, 2, -3000)),
        full_box(b"stss", 0, 0, struct.pack(">II", 1, 1)),
    ])
    movie = moov(stbl)
    data_offset = 20 + len(movie) + 8  # ftyp, moov, mdat header
    stbl = stbl.replace(
        full_box(b"stco", 0, 0, struct.pack(">II", 1, 0)),
        full_box(b"stco", 0, 0, struct.pack(">II", 1, data_offset)))
    return (box(b"ftyp", b"isom\0\0\0\0isom")
            + moov(stbl) + box(b"mdat", b"".join(SAMPLES)))


def fragment(sequence, decode, sample, duration, flags,
             composition=None):
    tfhd = full_box(
        b"tfhd", 0, 0x020038,
        struct.pack(">IIII", 1, duration, len(sample), flags))
    tfdt = full_box(b"tfdt", 1, 0, struct.pack(">Q", decode))
    if composition is None:
        trun = full_box(
            b"trun", 0, 0x000001,
            struct.pack(">Ii", 1, 0))  # offset patched below
    else:
        trun = full_box(
            b"trun", 1, 0x000F01,
            struct.pack(">IiIIIi", 1, 0, duration, len(sample),
                        flags, composition))
    moof = box(b"moof", full_box(
        b"mfhd", 0, 0, struct.pack(">I", sequence))
        + box(b"traf", tfhd + tfdt + trun))
    data_offset = len(moof) + 8
    moof = moof.replace(
        struct.pack(">Ii", 1, 0),
        struct.pack(">Ii", 1, data_offset), 1)
    return moof + box(b"mdat", sample)


def fragmented_mp4():
    stbl = b"".join([
        stsd(),
        empty_table(b"stts"),
        empty_table(b"stsc"),
        full_box(b"stsz", 0, 0, struct.pack(">II", 0, 0)),
        empty_table(b"stco"),
    ])
    return b"".join([
        box(b"ftyp", b"isom\0\0\0\0isomiso6"),
        moov(stbl, fragmented=True),
        fragment(1, 90000, SAMPLES[0], 3000, 0x02000000),
        fragment(2, 93000, SAMPLES[1], 6000, 0x01010000,
                 composition=-3000),
        fragment(3, 99000, SAMPLES[2], 3000, 0x01010000),
    ])


def parse(data):
    with tempfile.NamedTemporaryFile(suffix=".mp4") as tmp:
        tmp.write(data)
        tmp.flush()
        f, parsed = demo.parse_mp4(tmp.name)
        try:
            timescale, avcc, samples = parsed
            payloads = []
            for sample in samples:
                f.seek(sample.offset)
                payloads.append(f.read(sample.size))
            return timescale, avcc, samples, payloads
        finally:
            f.close()


def check(data, label):
    timescale, avcc, samples, payloads = parse(data)
    assert timescale == 90000, timescale
    assert avcc == AVCC, avcc.hex()
    assert payloads == SAMPLES, (label, payloads)
    expected_decode = [0, 3000, 6000] if label == "classique" \
        else [0, 3000, 9000]
    expected_duration = [3000, 3000, 6000] \
        if label == "classique" else [3000, 6000, 3000]
    assert [s.decode for s in samples] == expected_decode, samples
    assert [s.duration for s in samples] == expected_duration
    assert [s.composition for s in samples] == [6000, -3000, -3000] \
        if label == "classique" else \
        [s.composition for s in samples] == [0, -3000, 0]
    assert [s.keyframe for s in samples] == [True, False, False]
    print("Démo MP4 %s : OK" % label)


if __name__ == "__main__":
    check(classic_mp4(), "classique")
    check(fragmented_mp4(), "fragmenté")
    print("Mode démo : tests OK.")
