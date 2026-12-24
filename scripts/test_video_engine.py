#!/usr/bin/env python3
"""Moteur vidéo basculable et fermeture rapide des segments."""
import http.client
import os
import re
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import portal  # noqa: E402
import recorder  # noqa: E402


def render_template(path):
    text = open(path).read()
    text = re.sub(
        r"\{\{ droneviewer_(\w+)_port \| default\((\d+)\) \}\}",
        r"\2", text)
    text = text.replace("{{ droneviewer_stream_name }}", "DrVr")
    assert "{{" not in text, text
    return text


def test_mediamtx_config():
    text = render_template("roles/video/templates/mediamtx.yml.j2")
    # Sans ces lignes, MediaMTX cherche auto.crt dans le répertoire
    # courant protégé par systemd et refuse de démarrer.
    for needle in ("apiEncryption: false", 'rtspEncryption: "no"',
                   "rtspTransports: [tcp]", "moq: false",
                   'rtmpEncryption: "no"', "hlsEncryption: false",
                   "webrtcEncryption: false",
                   "apiAddress: 127.0.0.1:9997",
                   "rtspAddress: 127.0.0.1:8554",
                   "hlsAddress: 127.0.0.1:8888",
                   "webrtcAddress: :8889",
                   "webrtcLocalUDPAddress: :8189",
                   "paths:\n  DrVr:"):
        assert needle in text, needle
    assert "all_others" not in text
    for rel in ("scripts/install.sh", "roles/video/tasks/main.yml"):
        assert "mediamtx.yml" in open(rel).read(), rel
    print("MediaMTX sans auto.crt, API/RTSP/HLS locaux : OK")


def test_whep_target():
    assert portal.whep_target("go2rtc") == (
        1984, "/api/webrtc?src=DrVr")
    assert portal.whep_target("mediamtx") == (8889, "/DrVr/whep")
    assert portal.whep_target(None)[0] == 1984
    print("WHEP portail selon moteur : OK")


class FakeResponse:
    status = 200

    def __init__(self):
        self.closed = threading.Event()
        self.first = True

    def read(self, _size):
        if self.first:
            self.first = False
            return b"x" * 100000
        self.closed.wait(10)
        raise OSError("closed")


class FakeSocket:
    def __init__(self, response):
        self.response = response

    def shutdown(self, _how):
        self.response.closed.set()


class FakeConnection:
    response = None

    def __init__(self, *_args, **_kwargs):
        self.sock = FakeSocket(self.response)

    def request(self, *_args, **_kwargs):
        pass

    def getresponse(self):
        return self.response

    def close(self):
        self.response.closed.set()


def test_recorder_closes_when_stream_stops():
    with tempfile.TemporaryDirectory() as tmp:
        old = (recorder.MEDIA, recorder.producer_active,
               recorder._stop_reason, http.client.HTTPConnection)
        recorder.MEDIA = tmp
        recorder.producer_active = lambda: False
        recorder._stop_reason = lambda: ""
        FakeConnection.response = FakeResponse()
        http.client.HTTPConnection = FakeConnection
        try:
            started = time.monotonic()
            assert recorder.record_segment(
                {"enabled": True, "quota_gb": 0, "max_videos": 50,
                 "segment_sec": 120})
            elapsed = time.monotonic() - started
        finally:
            (recorder.MEDIA, recorder.producer_active,
             recorder._stop_reason,
             http.client.HTTPConnection) = old
        files = [n for n in os.listdir(tmp) if n.endswith(".mp4")]
        assert elapsed < 10, elapsed
        assert len(files) == 1 and not files[0].endswith(".part.mp4")
        assert os.path.getsize(os.path.join(tmp, files[0])) == 100000
    print("Enregistreur ferme dès arrêt du flux : OK")


if __name__ == "__main__":
    test_mediamtx_config()
    test_whep_target()
    test_recorder_closes_when_stream_stops()
    print("Moteur vidéo : tests OK.")
