#!/usr/bin/env python3
"""Transcription navigateur spectateur vers l'unique WebVTT."""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, "roles/app/files")
import recorder
import transcription

portal = open("roles/app/files/portal/index.html", encoding="utf-8").read()
assert "rec.start(transcribeTrack)" in portal
assert "getUserMedia" not in portal
assert 'addTransceiver("audio"' in portal
assert "CriOS" in portal and ">= 135" in portal
assert "isSecureContext" in portal
assert "processLocally" in portal and "SR.available" in portal
assert "microphone n'est pas utilisé" in portal
assert "transcription locale n'est pas disponible" in portal
assert "Accepter ce repli" in portal
assert "[hidden] { display: none !important; }" in open("roles/app/files/portal/style.css",encoding="utf-8").read()
assert '/subtitles/live.vtt' in portal
assert "/api/transcription/logs" in portal
assert 'id="btnTranscribe"' in portal
admin = open("roles/app/files/admin.py", encoding="utf-8").read()
assert 'name="transcription_browser"' in admin
for path in ("scripts/install.sh", "roles/app/tasks/main.yml",
             "roles/app/files/updater.py"):
    assert "transcription.py" in open(path, encoding="utf-8").read(), path

with tempfile.TemporaryDirectory() as tmp:
    transcription.STORE = os.path.join(tmp, "cues.jsonl")
    transcription.RECORDING = os.path.join(tmp, "recording.json")
    now = time.time()
    event = {"start_ms": int((now - 5) * 1000),
             "end_ms": int((now - 2) * 1000),
             "text": "  On   décolle  --> maintenant "}
    code, _ = transcription.append_batch([event], now=now)
    assert code == 403
    with open(transcription.RECORDING, "w") as f:
        json.dump({"enabled": True, "subtitles": True,
                   "transcription_browser": True}, f)
    code, result = transcription.append_batch([event], now=now)
    assert code == 200 and result["accepted"] == 1
    code, _ = transcription.append_batch([dict(event)], now=now)
    assert code == 200
    cues = transcription.cues_between(now - 60, now + 60)
    assert len(cues) == 1, cues
    assert cues[0]["text"] == "On décolle -> maintenant"
    bad = dict(event, start_ms=int((now - 7200) * 1000),
               end_ms=int((now - 7190) * 1000))
    code, result = transcription.append_batch([bad], now=now)
    assert code == 200 and result["accepted"] == 0
    code, _ = transcription.append_batch([event] * 21, now=now)
    assert code == 400

started = time.mktime((2026, 12, 26, 9, 0, 0, 0, 0, -1))
ctx = {"name": "drone-test.mp4", "started": started, "mode": "ap",
       "ap_clients": 1, "place": "", "pseudo": "", "lat": None,
       "lon": None, "relay_state": "", "relay_host": "",
       "temp_c": None, "codec": "H264 1280x720", "audio": "AAC",
       "viewers": 1}
spoken = [{"start": started + 10, "end": started + 14,
           "text": "On décolle maintenant"}]
vtt = recorder.build_vtt(ctx, 30, 1000, spoken)
assert ("00:00:10.000 --> 00:00:14.000 "
        "line:92% position:50% align:center\n"
        "On décolle maintenant") in vtt
portal_py = open("roles/app/files/portal.py", encoding="utf-8").read()
assert portal_py.count("line:92%") >= 2
assert "droneviewer — 26/12/2026" in vtt
assert vtt.count("-->") >= 5
assert "On décolle" not in recorder.build_vtt(ctx, 30, 1000)
# Mentions image live : la même scène réémise à chaque échantillon
# ne doit pas couvrir le segment ; une étiquette nouvelle fusionne.
with tempfile.TemporaryDirectory() as tmp:
    transcription.STORE = os.path.join(tmp, "cues.jsonl")
    base = time.time()
    assert transcription.append_image_cue(
        base, base + 16, "[image : une personne, une voiture]",
        now=base)
    assert not transcription.append_image_cue(
        base + 4, base + 20, "[image : une personne, une voiture]",
        now=base + 4)
    assert transcription.append_image_cue(
        base + 2, base + 18, "[image : un chien]", now=base + 2)
    assert transcription.append_image_cue(
        base + 10, base + 26, "[image : une personne]", now=base + 10)
    image_cues = [c for c in transcription.cues_between(
        base - 60, base + 60) if c["text"].startswith("[image :")]
    assert [(round(c["start"] - base), round(c["end"] - base),
             c["text"]) for c in image_cues] == [
        (0, 4, "[image : une personne, une voiture, un chien]"),
        (10, 14, "[image : une personne]")], image_cues
print("transcription OK")
