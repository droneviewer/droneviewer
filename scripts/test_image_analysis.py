#!/usr/bin/env python3
"""Analyse image : modèles, fusion temporelle, WebVTT, admin."""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import image_analysis as ia

# Catalogue : quatre modèles légers officiels, spécialité affichée.
assert set(ia.MODELS) == {"picodet-xs-320", "picodet-s-320",
                          "picodet-xs-416", "picodet-s-416"}
for model in ia.MODELS.values():
    assert model["label"] and model["side"] in (320, 416)
    assert len(model["sha256"]) == 64 and model["size"] > 0
assert ia.DEFAULT_MODEL == "picodet-s-320"
# Tri par usage : seul XS 320 est assez léger pour un direct rapide ;
# les modèles 416 et S 320 sont réservés à la post-production.
assert set(ia.LIVE_MODELS) == {"picodet-xs-320"}
assert set(ia.POSTPRODUCTION_MODELS) == set(ia.MODELS)
assert ia.DEFAULT_LIVE_MODEL == "picodet-xs-320"
assert ia.DEFAULT_POSTPRODUCTION_MODEL == "picodet-s-320"
assert "direct rapide" in ia.MODELS["picodet-xs-320"]["label"]
assert "post-production" in ia.MODELS["picodet-s-416"]["label"]
# Charge constante : petits écarts acceptés, saut refusé.
assert ia.constant_load([(0, 0.4), (10, 0.6), (20, 0.5)])
assert not ia.constant_load([(0, 0.4), (10, 0.5), (20, 1.8)])
# File de galerie : ancienne vidéo sans .vtt incluse, récente et
# déjà traitée exclues.
with tempfile.TemporaryDirectory() as tmp:
    old_media = ia.MEDIA
    ia.MEDIA = tmp
    try:
        old = os.path.join(tmp, "ancien.mp4")
        recent = os.path.join(tmp, "recent.mp4")
        open(old, "wb").write(b"video")
        open(recent, "wb").write(b"video")
        past = time.time() - 3600
        os.utime(old, (past, past))
        cfg = {"image_postproduction_model": "picodet-s-320"}
        pending = ia.pending_videos(cfg, {"done": {}, "attempts": {}})
        assert [name for _when, name, _key in pending] == ["ancien.mp4"]
        key = pending[0][2]
        assert ia.pending_videos(
            cfg, {"done": {key: {}}, "attempts": {}}) == []
    finally:
        ia.MEDIA = old_media
# Maison et château absents de COCO : aucune classe inventée.
assert "maison" not in " ".join(ia.CLASSES.values())
assert "château" not in " ".join(ia.CLASSES.values())
for label in ("une personne", "un vélo", "une voiture", "un chat",
              "un chien"):
    assert label in ia.CLASSES.values()

# Fusion : deux échantillons voisins ou score fort, sinon silence.
samples = [(0, {15: 0.50}), (4, {15: 0.52, 2: 0.46}),
           (8, {2: 0.48}), (12, {16: 0.50}), (16, {0: 0.90})]
cues = ia.fuse(samples, 4)
assert cues == [(0, 12, "[image : une voiture, un chat]"),
                (16, 20, "[image : une personne]")], cues

# WebVTT : la mention remplace le contexte, garde la parole, et
# réanalyser ne duplique pas.
vtt = """WEBVTT

00:00:00.000 --> 00:00:04.000
droneviewer — 27/12/2026
Heure 18:00:00 · début 18:00:00

00:00:04.000 --> 00:00:08.000
On décolle maintenant

00:00:08.000 --> 00:00:12.000
Flux enregistré : H264 1920x1080
débit moyen 5.0 Mbit/s
"""
merged = ia.merge_image_cues(vtt, [(0, 4, "[image : un chien]"),
                                   (4, 8, "[image : un chat]")])
assert "[image : un chien]" in merged
assert "[image : un chat]" not in merged  # parole prioritaire
assert "On décolle maintenant" in merged
assert "Flux enregistré" in merged
again = ia.merge_image_cues(merged, [(0, 4, "[image : un chien]")])
assert again.count("[image : un chien]") == 1

# Admin : case, liste déroulante et statut dans Enregistrement SD.
admin = open(os.path.join(os.path.dirname(__file__), "..", "roles",
                          "app", "files", "admin.py"),
             encoding="utf-8").read()
for needle in ('name="image_postproduction"',
               'name="image_live_model"',
               'name="image_postproduction_model"',
               "{rec_image_live_model_options}",
               "{rec_image_postproduction_model_options}",
               "{rec_image_status}", "_image_model_choice"):
    assert needle in admin, needle

# Service séparé en priorité basse, paquets et installation cohérents.
unit = open(os.path.join(os.path.dirname(__file__), "..", "roles",
                         "app", "templates",
                         "droneviewer-image-analysis.service.j2"),
            encoding="utf-8").read()
for needle in ("Nice=19", "CPUWeight=10", "IOSchedulingClass=idle",
               "image_analysis.py"):
    assert needle in unit, needle
for rel in ("roles/base/tasks/main.yml", "scripts/install.sh",
            "roles/app/tasks/main.yml", "roles/app/files/updater.py"):
    text = open(os.path.join(os.path.dirname(__file__), "..", rel),
                encoding="utf-8").read()
    assert "image" in text, rel
assert "ffmpeg" in open(os.path.join(
    os.path.dirname(__file__), "..", "roles", "base", "tasks",
    "main.yml"), encoding="utf-8").read()
assert "libonnxruntime1.21" in open(os.path.join(
    os.path.dirname(__file__), "..", "scripts", "install.sh"),
    encoding="utf-8").read()

print("analyse image OK")
