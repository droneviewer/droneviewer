#!/usr/bin/env python3
"""Bande-son d'origine transcrite sur la carte, priorités VTT."""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import audio_transcription as at
import image_analysis as ia
import subtitles

# Catalogue : moteur et modèle officiels, empreintes épinglées.
for spec in (at.ENGINE, at.MODEL):
    assert spec["size"] > 0 and len(spec["sha256"]) == 64
assert at.MODEL_ID == "vosk-small-fr-0.22"
conf = open(os.path.join(os.path.dirname(__file__), "..",
                         "config", "droneviewer.conf"),
            encoding="utf-8").read()
assert "DV_VOSK_ENGINE_BASE_URL" in conf
assert "DV_VOSK_MODEL_BASE_URL" in conf
for path in ("scripts/install.sh", "roles/app/tasks/main.yml",
             "roles/app/files/updater.py"):
    text = open(os.path.join(os.path.dirname(__file__), "..", path),
                encoding="utf-8").read()
    assert "audio_transcription.py" in text, path
    assert "subtitles.py" in text, path

# Mots -> phrases : confiance, bornes, capitalisation.
words = [
    {"start": 1.0, "end": 1.4, "word": "on", "conf": 0.95},
    {"start": 1.4, "end": 2.0, "word": "décolle", "conf": 0.90},
    {"start": 2.0, "end": 2.5, "word": "maintenant", "conf": 0.92},
    {"start": 3.0, "end": 3.4, "word": "bruit", "conf": 0.20},
    {"start": 9.0, "end": 9.4, "word": "vent", "conf": 0.50},
    {"start": 9.4, "end": 9.8, "word": "fort", "conf": 0.52},
]
cues = at.cues_from_words(words)
assert len(cues) == 1, cues
assert cues[0]["text"] == "On décolle maintenant."
assert cues[0]["kind"] == "audio"
assert cues[0]["identifier"] == "audio-1000"
long_words = [{"start": float(i), "end": float(i) + 0.8,
               "word": "mot%d" % i, "conf": 0.9}
              for i in range(20)]
long_cues = at.cues_from_words(long_words)
assert all(cue["finish"] - cue["begin"] <= 7.8
           for cue in long_cues), long_cues
assert len(long_cues) >= 3

# Priorités : bande-son > spectateurs > métadonnées > image,
# contexte télétexte en fond qui s'efface devant tout.
vtt = """WEBVTT

00:00:00.000 --> 00:00:10.000
droneviewer — 29/12/2026
Heure 22:00:00 · début 22:00:00

00:00:02.000 --> 00:00:06.000
Commentaire spectateur

metadata-3000
00:00:03.000 --> 00:00:07.000
Métadonnée ponctuelle

00:00:04.000 --> 00:00:08.000
[image : une maison]
"""
merged = ia.merge_audio_cues(vtt, [{
    "begin": 1.0, "finish": 5.0, "text": "Phrase de la bande-son.",
    "kind": "audio", "identifier": "audio-1000"}])
parsed = subtitles.parse_vtt(merged)
by_text = {cue["text"]: cue for cue in parsed}
assert by_text["Phrase de la bande-son."]["kind"] == "audio"
assert (by_text["Phrase de la bande-son."]["begin"],
        by_text["Phrase de la bande-son."]["finish"]) == (1.0, 5.0)
# Le spectateur ne garde que ce que la bande-son ne couvre pas.
spectator = [cue for cue in parsed if cue["kind"] == "spectator"]
assert [(cue["begin"], cue["finish"]) for cue in spectator] == \
    [(5.0, 6.0)], spectator
# La métadonnée passe après spectateur, avant image.
metadata = [cue for cue in parsed if cue["kind"] == "metadata"]
assert [(cue["begin"], cue["finish"]) for cue in metadata] == \
    [(6.0, 7.0)], metadata
image = [cue for cue in parsed if cue["kind"] == "image"]
assert [(cue["begin"], cue["finish"]) for cue in image] == \
    [(7.0, 8.0)], image
# Le contexte ne remplit que les silences restants.
context = [cue for cue in parsed if cue["kind"] == "context"]
assert [(cue["begin"], cue["finish"]) for cue in context] == \
    [(0.0, 1.0), (8.0, 10.0)], context
# Canonique et régénération sans doublon.
assert ia.merge_image_cues(merged, []) == merged
again = ia.merge_audio_cues(merged, [{
    "begin": 1.0, "finish": 5.0, "text": "Phrase corrigée.",
    "kind": "audio", "identifier": "audio-1000"}])
assert "Phrase de la bande-son." not in again
assert again.count("Phrase corrigée.") == 1

# File bande-son : un passage par vidéo, traitée comprise,
# trois échecs puis on n'insiste plus, réglage coupé = rien.
with tempfile.TemporaryDirectory() as tmp:
    old_media = ia.MEDIA
    ia.MEDIA = tmp
    try:
        path = os.path.join(tmp, "vol.mp4")
        open(path, "wb").write(b"video")
        past = time.time() - 3600
        os.utime(path, (past, past))
        state = {"version": 2, "videos": {}}
        cfg = {"audio_transcription": True}
        tasks = ia.pending_audio_tasks(cfg, state)
        assert [task["name"] for task in tasks] == ["vol.mp4"]
        identity = tasks[0]["identity"]
        state["videos"][identity]["treated"] = True
        assert ia.pending_audio_tasks(cfg, state)
        state["videos"][identity]["audio"] = {"status": "done"}
        assert ia.pending_audio_tasks(cfg, state) == []
        state["videos"][identity]["audio"] = {"attempts": 3}
        assert ia.pending_audio_tasks(cfg, state) == []
        assert ia.pending_audio_tasks(
            {"audio_transcription": False}, state) == []
        # Complétude : traitée image mais bande-son en attente,
        # jamais 100 %.
        state["videos"][identity]["audio"] = {}
        progress = ia.postproduction_progress(
            "vol.mp4", os.stat(path), cfg, state)
        assert progress["percent"] < 100
        assert "bande-son à transcrire" in progress["label"]
    finally:
        ia.MEDIA = old_media

# Purge IA : bande-son et image retirées, spectateur gardé.
with tempfile.TemporaryDirectory() as tmp:
    old_media, old_state = ia.MEDIA, ia.STATE
    ia.MEDIA = tmp
    ia.STATE = os.path.join(tmp, "state.json")
    try:
        video = os.path.join(tmp, "vol.mp4")
        open(video, "wb").write(b"video")
        open(os.path.join(tmp, "vol.vtt"), "w").write(
            "WEBVTT\n\n"
            "audio-1000\n"
            "00:00:01.000 --> 00:00:03.000\nPhrase bande-son.\n\n"
            "00:00:04.000 --> 00:00:06.000\n"
            "[image : une maison]\n\n"
            "00:00:07.000 --> 00:00:09.000\n"
            "Commentaire spectateur\n")
        assert ia.purge_ai_subtitles("vol.mp4") == 2
        cleaned = open(os.path.join(tmp, "vol.vtt")).read()
        assert "bande-son" not in cleaned
        assert "[image" not in cleaned
        assert "Commentaire spectateur" in cleaned
    finally:
        ia.MEDIA, ia.STATE = old_media, old_state

# Admin : case bande-son dans le bloc Post-production.
admin = open(os.path.join(os.path.dirname(__file__), "..",
                          "roles", "app", "files", "admin.py"),
             encoding="utf-8").read()
post_block = admin.split('id="postproduction">', 1)[1].split(
    'id="relais">', 1)[0]
assert 'name="audio_transcription"' in post_block
assert "bande-son d’origine" in post_block
assert "Priorités : bande-son" in post_block
assert '"audio_transcription"' in admin.split(
    'elif path == "/image-postproduction":', 1)[1].split(
        'elif path == "/relay":', 1)[0]

print("transcription bande-son OK")
