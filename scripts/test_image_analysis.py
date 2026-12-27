#!/usr/bin/env python3
"""Analyse image : modèles, fusion temporelle, WebVTT, admin."""
import os
import sys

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
for needle in ('name="image_analysis"', 'name="image_model"',
               "{rec_image_model_options}", "{rec_image_status}",
               "_image_model_choice", "_image_analysis_since"):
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
