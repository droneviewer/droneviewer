#!/usr/bin/env python3
"""Analyse image : modèles, fusion temporelle, WebVTT, admin."""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import image_analysis as ia

# Catalogue : quatre PP-PicoDet objets et un Places365 scènes.
assert set(ia.MODELS) == {"picodet-xs-320", "picodet-s-320",
                          "picodet-xs-416", "picodet-s-416",
                          "places365-resnet18"}
for model in ia.MODELS.values():
    assert model["label"] and model["width"] > 0
    assert model["height"] > 0 and model["classes"]
    assert len(model["sha256"]) == 64 and model["size"] > 0
places = ia.MODELS["places365-resnet18"]
assert places["kind"] == "places365"
assert (places["width"], places["height"]) == (224, 224)
assert places["usage"] == ("postproduction",)
assert "scènes" in places["label"]
assert ia.DEFAULT_MODEL == "picodet-s-320"
# Tri par usage : les PP-PicoDet légers et rapides sont proposés en
# live ; S 416 et Places365, plus lents, restent en post-production.
assert set(ia.LIVE_MODELS) == {"picodet-xs-320", "picodet-s-320",
                               "picodet-xs-416"}
assert "picodet-s-416" not in ia.LIVE_MODELS
assert "places365-resnet18" not in ia.LIVE_MODELS
assert set(ia.POSTPRODUCTION_MODELS) == set(ia.MODELS)
assert ia.DEFAULT_LIVE_MODEL == "picodet-xs-320"
assert ia.DEFAULT_POSTPRODUCTION_MODEL == "picodet-s-320"
assert "direct rapide" in ia.MODELS["picodet-xs-320"]["label"]
assert "post-production" in ia.MODELS["picodet-s-416"]["label"]
# Inactivité complète : aucun modèle filtré, même le plus lent.
assert "places365-resnet18" in ia.POSTPRODUCTION_MODELS
# Cycles : chaque cycle échantillonne à une autre phase.
assert [ia.sampling_phase(c) for c in range(1, 9)] == [
    0.0, 0.5, 0.25, 0.75, 0.125, 0.625, 0.375, 0.875]
assert len({ia.sampling_phase(c) for c in range(1, 33)}) == 32
assert ia.UNCHANGED_CYCLES_TO_TREAT == 4

# File de galerie : toutes les vidéos, tous les modèles, par cycles.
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
        cfg = {}
        state = {"version": 2, "videos": {}}
        tasks = ia.pending_tasks(cfg, state)
        assert [task["name"] for task in tasks] == ["ancien.mp4"] * len(ia.MODELS)
        assert [task["model_id"] for task in tasks] == list(ia.MODELS)
        assert {task["cycle"] for task in tasks} == {1}
        assert {task["phase"] for task in tasks} == {0.0}
        identity = tasks[0]["identity"]
        # Quatre cycles complets sans changement : traitée, exclue.
        for cycle in range(1, 5):
            tasks = ia.pending_tasks(cfg, state)
            assert {task["cycle"] for task in tasks} == {cycle}
            assert {task["phase"] for task in tasks} == {
                ia.sampling_phase(cycle)}
            for task in tasks:
                ia.ensure_current_cycle(state, task, "hash-stable")
                summary = ia.record_task_success(
                    state, task, "hash-stable")
            assert summary["cycle"] == cycle
            assert not summary["changed"] and not summary["failed"]
            assert summary["unchanged_cycles"] == cycle
            assert summary["treated"] == (cycle == 4)
        # Traitee sans manifeste de captures v2 : un cycle de
        # rattrapage unique, puis exclue pour de bon.
        tasks = ia.pending_tasks(cfg, state)
        assert {task["cycle"] for task in tasks} == {5}
        for task in tasks:
            ia.ensure_current_cycle(state, task, "hash-stable")
            ia.record_task_success(state, task, "hash-stable")
        assert ia.pending_tasks(cfg, state) == []
        assert state["videos"][identity]["treated"]
        assert state["videos"][identity]["capture_v2_done"]
        # Un changement remet le compteur à zéro.
        state["videos"][identity].update({
            "treated": False, "cycles_completed": 4,
            "unchanged_cycles": 3, "current": None})
        tasks = ia.pending_tasks(cfg, state)
        assert {task["cycle"] for task in tasks} == {5}
        for task in tasks:
            ia.ensure_current_cycle(state, task, "avant")
            summary = ia.record_task_success(state, task, "apres")
        assert summary["changed"] and summary["unchanged_cycles"] == 0
        assert not summary["treated"]
        # Un modèle en échec net clôt le cycle sans compter comme
        # cycle sans changement, et sera retenté au cycle suivant.
        tasks = ia.pending_tasks(cfg, state)
        first, rest = tasks[0], tasks[1:]
        for task in tasks:
            ia.ensure_current_cycle(state, task, "hash-stable")
        for _ in range(3):
            attempts, summary = ia.record_task_failure(
                state, first, "RuntimeError", "hash-stable")
        assert attempts == 3 and summary is None
        for task in rest:
            summary = ia.record_task_success(state, task, "hash-stable")
        assert summary["failed"] and summary["unchanged_cycles"] == 0
        assert not summary["treated"]
        assert first["model_id"] in {
            task["model_id"] for task in ia.pending_tasks(cfg, state)}
    finally:
        ia.MEDIA = old_media

# Modèles cochés : la file et la clôture de cycle ne portent que
# sur la sélection ; sans choix, tous les modèles passent.
assert ia.selected_postproduction_models({}) == list(ia.MODELS)
assert ia.selected_postproduction_models(
    {"image_postproduction_models": []}) == list(ia.MODELS)
assert ia.selected_postproduction_models(
    {"image_postproduction_models": ["places365-resnet18",
                                     "picodet-xs-320", "inconnu"]}) == [
    "picodet-xs-320", "places365-resnet18"]
with tempfile.TemporaryDirectory() as tmp:
    old_media = ia.MEDIA
    ia.MEDIA = tmp
    try:
        path = os.path.join(tmp, "selection.mp4")
        open(path, "wb").write(b"video")
        past = time.time() - 3600
        os.utime(path, (past, past))
        cfg = {"image_postproduction_models": ["picodet-s-320"]}
        state = {"version": 2, "videos": {}}
        tasks = ia.pending_tasks(cfg, state)
        assert [task["model_id"] for task in tasks] == ["picodet-s-320"]
        ia.ensure_current_cycle(state, tasks[0], "hash-stable")
        summary = ia.record_task_success(
            state, tasks[0], "hash-stable",
            selected_models=cfg["image_postproduction_models"])
        assert summary["cycle"] == 1 and summary["unchanged_cycles"] == 1
    finally:
        ia.MEDIA = old_media

# Complétude galerie admin : vers l'état traitée, modèles du
# cycle en cours compris, 100 % seulement quand traitée.
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "progression.mp4")
    open(path, "wb").write(b"video")
    stat = os.stat(path)
    identity = ia.video_identity("progression.mp4", stat)
    cfg = {"image_unchanged_cycles": 4,
           "audio_transcription": False}
    progress = ia.postproduction_progress(
        "progression.mp4", stat, cfg, {"videos": {}})
    assert progress["percent"] == 0, progress
    assert "cycle 1" in progress["label"]
    assert "0/5 modèles" in progress["label"]
    state = {"videos": {identity: {
        "cycles_completed": 2, "unchanged_cycles": 1,
        "treated": False,
        "current": {"cycle": 3,
                    "models_done": ["picodet-xs-320",
                                    "picodet-s-320"],
                    "failed": {}}}}}
    progress = ia.postproduction_progress(
        "progression.mp4", stat, cfg, state)
    assert progress["percent"] == 35, progress
    assert "cycle 3" in progress["label"]
    assert "2/5 modèles" in progress["label"]
    assert "1/4 cycles sans changement" in progress["label"]
    state["videos"][identity].update({
        "treated": True, "unchanged_cycles": 4, "current": None})
    progress = ia.postproduction_progress(
        "progression.mp4", stat, cfg, state)
    assert progress["percent"] == 100, progress
    assert "traitée" in progress["label"]

# Toutes les classes des modèles : aucun mot clé restrictif.
assert len(ia.CLASSES) == 80 and set(ia.CLASSES) == set(range(80))
assert len(ia.SCENE_CLASSES) == 365
assert set(ia.SCENE_CLASSES) == set(range(365))
# Maison et château absents de COCO, présents en scènes Places365.
assert "maison" not in " ".join(ia.CLASSES.values())
assert "château" not in " ".join(ia.CLASSES.values())
for label in ("une maison", "un château", "un immeuble",
              "un village", "une forêt", "un champ", "des arbres"):
    assert label in ia.SCENE_CLASSES.values(), label
for label in ("une personne", "un vélo", "une voiture", "un chat",
              "un chien"):
    assert label in ia.CLASSES.values()

# Fusion : deux échantillons voisins ou score fort, sinon silence.
samples = [(0, {15: 0.50}), (4, {15: 0.52, 2: 0.46}),
           (8, {2: 0.48}), (12, {16: 0.50}), (16, {0: 0.90})]
cues = ia.fuse(samples, 4)
assert cues == [(0, 4, "[image : un chat]"),
                (4, 8, "[image : une voiture, un chat]"),
                (8, 12, "[image : une voiture]"),
                (16, 20, "[image : une personne]")], cues
# Scènes : seuil et score fort propres au modèle, voisin confirmé.
scene_samples = [(0, {183: 0.12}), (8, {183: 0.11, 348: 0.40}),
                 (16, {150: 0.09})]
scene_cues = ia.fuse(scene_samples, 8, ia.SCENE_CLASSES, 0.35)
assert scene_cues == [(0, 4, "[image : une maison]"),
                      (8, 12, "[image : une maison, un village]")], \
    scene_cues

# Captures de post-production : zone de chaque sujet confirmé,
# répertoire du même nom que le fichier sous-titres, image nommée
# par l'instant dans la vidéo.
capture_samples = [
    (0, {15: 0.60}, [{"class": 15, "score": 0.60,
                       "box": [140, 140, 180, 180]}]),
    (4, {15: 0.62, 2: 0.50},
     [{"class": 15, "score": 0.62, "box": [150, 140, 190, 180]},
      {"class": 2, "score": 0.50, "box": [20, 20, 60, 60]}]),
]
confirmed = ia.confirmed_detections(capture_samples)
assert [(d["instant"], d["class"]) for d in confirmed] == [
    (0.0, 15), (4.0, 15)], confirmed
# Boîte lettreboxée 320 ramenée dans une vidéo 1920x1080, élargie.
crop = ia._capture_crop(ia.MODELS["picodet-s-320"], confirmed[0],
                        (1920, 1080))
assert crop[0] >= 345 and crop[1] >= 194, crop
assert 0 <= crop[2] < 960 < crop[2] + crop[0], crop
assert ia._capture_crop(ia.MODELS["places365-resnet18"],
                        {"box": None}, (1920, 1080)) == (
    1080, 1080, 420, 0)
with tempfile.TemporaryDirectory() as tmp:
    old_media = ia.MEDIA
    ia.MEDIA = tmp
    old_dimensions = ia._video_dimensions
    old_run = ia._run_capture_command
    ia._video_dimensions = lambda video, watchdog=None: (1920, 1080)
    def fake_capture(command, watchdog=None):
        with open(command[-1], "wb") as f:
            f.write(b"jpeg")
        return 0, b""
    ia._run_capture_command = fake_capture
    try:
        open(os.path.join(tmp, "vol.mp4"), "wb").write(b"video")
        created, failed = ia.save_detection_captures(
            "vol.mp4", "picodet-s-320", capture_samples, 4,
            force=True)
        assert (created, failed) == (2, 0), (created, failed)
        directory = os.path.join(tmp, "vol")
        assert os.path.isdir(directory)
        jpgs = sorted(f for f in os.listdir(directory)
                      if f.endswith(".jpg"))
        assert len(jpgs) == 2 and jpgs[0].startswith(
            "000000.000s-picodet-s-320-un-chat-"), jpgs
        assert os.path.isfile(os.path.join(directory,
                                           "candidates.json"))
        assert os.path.isfile(os.path.join(directory,
                                           "manifest.json"))
        # Même passage rejoué : aucun doublon, aucun écrasement.
        created, failed = ia.save_detection_captures(
            "vol.mp4", "picodet-s-320", capture_samples, 4,
            force=True)
        assert (created, failed) == (0, 0)
    finally:
        ia.MEDIA = old_media
        ia._video_dimensions = old_dimensions
        ia._run_capture_command = old_run

# Chaînage borné : des mentions voisines sur toute une vidéo ne
# doivent plus fusionner en un seul sous-titre de deux minutes.
long_samples = [(t, {0: 0.90}) for t in range(0, 120, 4)]
long_cues = ia.fuse(long_samples, 4)
assert long_cues and all(finish - begin <= ia.MAX_IMAGE_CUE_SECONDS
                         for begin, finish, _ in long_cues), long_cues
assert len(long_cues) > 4, long_cues
# Bateau et avion, trompeurs en vue aérienne : seuil haut et
# voisin obligatoire, un score fort isolé ne suffit pas.
assert ia.fuse([(0, {8: 0.60}), (4, {8: 0.62})], 4) == []
assert ia.fuse([(0, {8: 0.95})], 4) == []
assert ia.fuse([(0, {8: 0.80}), (4, {8: 0.82})], 4)
assert ia.THRESHOLD >= 0.55 and ia.STRONG >= 0.85
# Mention effondrée héritée : retirée à la fusion, pas affichée
# sur toute la vidéo.
collapsed = ("WEBVTT\n\n00:00:00.000 --> 00:02:00.000 "
             "line:92% position:50% align:center\n"
             "[image : une personne, un bateau]\n")
assert "bateau" not in ia.merge_image_cues(collapsed, [])
# Plafond de cycles : au triple du nombre demandé, traitée même
# si le dernier cycle a encore changé les sous-titres.
with tempfile.TemporaryDirectory() as tmp:
    old_media = ia.MEDIA
    ia.MEDIA = tmp
    try:
        path = os.path.join(tmp, "plafond.mp4")
        open(path, "wb").write(b"video")
        past = time.time() - 3600
        os.utime(path, (past, past))
        identity = ia.video_identity("plafond.mp4", os.stat(path))
        state = {"videos": {identity: {
            "name": "plafond.mp4", "treated": False,
            "cycles_completed": 11, "unchanged_cycles": 0,
            "current": None}}}
        cfg = {"image_postproduction_models": ["picodet-xs-320"]}
        tasks = ia.pending_tasks(cfg, state)
        ia.ensure_current_cycle(state, tasks[0], "avant")
        summary = ia.record_task_success(
            state, tasks[0], "apres", unchanged_cycles=4,
            selected_models=["picodet-xs-320"])
        assert summary["cycle"] == 12 and summary["treated"], summary
        # Réparation : mention effondrée retirée, vidéo rouverte.
        with open(os.path.join(tmp, "plafond.vtt"), "w") as f:
            f.write(collapsed)
        state["videos"][identity].update(
            {"treated": True, "unchanged_cycles": 4})
        repaired = ia.repair_collapsed_image_cues(state)
        assert repaired == ["plafond.mp4"], repaired
        assert not state["videos"][identity]["treated"]
        assert "bateau" not in open(
            os.path.join(tmp, "plafond.vtt")).read()
        # Mentions verbeuses superposées des cycles décalés :
        # fusionnées en mentions courtes, vidéo traitée non rouverte.
        verbose = ["WEBVTT", ""]
        for step in range(41):
            begin = step * 0.25
            verbose.append(
                "%s --> %s line:92%% position:50%% align:center"
                % (ia._vtt_time(begin), ia._vtt_time(begin + 16)))
            verbose.append("[image : une personne, une voiture]")
            verbose.append("")
        with open(os.path.join(tmp, "plafond.vtt"), "w") as f:
            f.write("\n".join(verbose))
        state["videos"][identity].update(
            {"treated": True, "unchanged_cycles": 4})
        repaired = ia.repair_image_cues(state)
        assert repaired == ["plafond.mp4"], repaired
        assert state["videos"][identity]["treated"]
        light = open(os.path.join(tmp, "plafond.vtt")).read()
        assert light.count("[image :") == 2, light
        assert ia.merge_image_cues(light, []) == light
    finally:
        ia.MEDIA = old_media

# Nouveau modèle au catalogue : une vidéo traitée repasse pour lui
# seul, les anciens modèles marqués faits, compteur remis à zéro.
with tempfile.TemporaryDirectory() as tmp:
    old_media = ia.MEDIA
    ia.MEDIA = tmp
    try:
        path = os.path.join(tmp, "traitee.mp4")
        open(path, "wb").write(b"video")
        past = time.time() - 3600
        os.utime(path, (past, past))
        identity = ia.video_identity("traitee.mp4", os.stat(path))
        old_ids = sorted(m for m in ia.POSTPRODUCTION_MODELS
                         if m != "places365-resnet18")
        state = {"version": 2, "model_ids": old_ids, "videos": {
            identity: {"name": "traitee.mp4", "treated": True,
                       "cycles_completed": 6, "unchanged_cycles": 4,
                       "current": None}}}
        ia._migrate_model_set(state)
        entry = state["videos"][identity]
        assert not entry["treated"] and entry["unchanged_cycles"] == 0
        assert entry["current"]["models_done"] == old_ids
        tasks = ia.pending_tasks({}, state)
        assert [task["model_id"] for task in tasks] == [
            "places365-resnet18"], tasks
        # Catalogue inchangé : la migration ne rouvre rien.
        entry["treated"] = True
        entry["current"] = None
        ia._migrate_model_set(state)
        assert entry["treated"]
    finally:
        ia.MEDIA = old_media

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
assert all(line.endswith("line:92% position:50% align:center")
           for line in merged.splitlines() if " --> " in line)
# Union entre modèles et cycles : rien ne s'efface, les mentions qui
# se recouvrent fusionnent avec l'union des étiquettes.
union = ia.merge_image_cues(
    again, [(2, 4, "[image : une voiture]"),
            (8, 12, "[image : un chat]")])
assert "[image : un chien, une voiture]" in union, union
assert "[image : un chat]" in union
assert ia.merge_image_cues(union, []) == union
assert ia.subtitle_hash(union) == ia.subtitle_hash(
    ia.merge_image_cues(union, []))
assert ia.subtitle_hash(union) != ia.subtitle_hash(again)
# Doublons décalés des cycles : une seule mention à la fois,
# quatre secondes au plus, silence entre deux, trois étiquettes max.
shifted = [(step * 0.25, step * 0.25 + 16,
            "[image : une personne, une voiture]")
           for step in range(41)]
canonical = ia._union_image_cues([], shifted)
assert canonical == [[0.0, 4.0, "[image : une personne, une voiture]"],
                     [6.0, 10.0,
                      "[image : une personne, une voiture]"]], canonical
many = ia._union_image_cues(
    [], [(0, 4, "[image : un, deux, trois, quatre, cinq]")])
assert many == [[0, 4, "[image : un, deux, trois]"]], many

# Réglages bornés du bloc dédié.
cfg = ia.load_config()
assert cfg["image_unchanged_cycles"] == 4
assert cfg["image_admin_quiet_sec"] == 20
assert cfg["image_pause_on_spectator"] is True
assert cfg["image_max_load"] <= 0.75
# Administration récente = post-production en pause.
with tempfile.TemporaryDirectory() as tmp:
    old_activity = ia.ADMIN_ACTIVITY
    ia.ADMIN_ACTIVITY = os.path.join(tmp, "admin-activity")
    try:
        assert ia.admin_activity_age() is None
        open(ia.ADMIN_ACTIVITY, "w").close()
        assert ia.admin_recent(cfg)
        assert ia.idle_reason() in (
            "post-production désactivée", "administration prioritaire")
    finally:
        ia.ADMIN_ACTIVITY = old_activity

# Admin : bloc repliable dédié, réglages adaptés et statut.
admin = open(os.path.join(os.path.dirname(__file__), "..", "roles",
                          "app", "files", "admin.py"),
             encoding="utf-8").read()
for needle in ('id="postproduction">Post-production',
               'action="/image-postproduction"',
               'name="image_postproduction"',
               'name="image_live_model"',
               'name="image_unchanged_cycles"',
               'name="image_sample_scale"',
               'name="image_admin_quiet_sec"',
               'name="image_max_temp_c"',
               'name="image_max_load"',
               'remplace la veille',
               'Toute activité suspend',
               'value="reset"',
               "{rec_image_live_model_options}",
               "{post_image_status}", "_image_model_choice",
               '"image_postproduction_models"',
               "touch_admin_activity"):
    assert needle in admin, needle
assert 'name="image_postproduction_model"' not in admin
# Le bloc Enregistrement SD ne porte que l'enrichissement live,
# avec la liste des modèles légers et rapides concernés ; la
# post-production garde son bloc et son réglage propres.
recording_block = admin.split('id="enregistrement">', 1)[1].split(
    'id="postproduction">', 1)[0]
post_block = admin.split('id="postproduction">', 1)[1].split(
    'id="relais">', 1)[0]
assert 'name="image_postproduction"' not in recording_block
assert "Enrichissement live des sous-titres par IA locale" in recording_block
assert "modèle léger et rapide" in recording_block
assert "en direct et en post-production" not in recording_block
assert 'name="image_live_model"' in recording_block
assert "{rec_image_live_model_options}" in recording_block
assert 'name="image_live_model"' not in post_block
assert 'name="image_postproduction_models"' in admin
assert "{post_image_model_checkboxes}" in post_block
assert "Modèles live concernés" in recording_block
assert 'name="image_live_enabled"' not in post_block
recording_handler = admin.split('elif path == "/recording":', 1)[1].split(
    'elif path == "/image-postproduction":', 1)[0]
assert '"image_live_enabled"' in recording_handler
assert '"image_live_model"' in recording_handler
assert '"image_postproduction"' not in recording_handler
assert '"image_analysis"' not in recording_handler
post_handler = admin.split('elif path == "/image-postproduction":', 1)[1].split(
    'elif path == "/relay":', 1)[0]
assert '"image_live_enabled"' not in post_handler
assert '"image_live_model"' not in post_handler
portal = open(os.path.join(os.path.dirname(__file__), "..", "roles",
                           "app", "files", "portal.py"),
              encoding="utf-8").read()
assert "touch_admin_activity()" in portal
assert "touch_portal_activity()" in portal
assert "timeout=30" in portal

# Service séparé en priorité basse, paquets et installation cohérents.
unit = open(os.path.join(os.path.dirname(__file__), "..", "roles",
                         "app", "templates",
                         "droneviewer-image-analysis.service.j2"),
            encoding="utf-8").read()
for needle in ("Nice=19", "CPUWeight=1", "CPUQuota=50%",
               "CPUAffinity=0 1", "IOWeight=1",
               "IOSchedulingClass=idle", "MemoryMax=224M", "image_analysis.py"):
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

admin_unit = open(os.path.join(
    os.path.dirname(__file__), "..", "roles", "app", "templates",
    "droneviewer-admin.service.j2"), encoding="utf-8").read()
assert "Nice=-5" in admin_unit and "CPUWeight=500" in admin_unit
assert "CPUAffinity=2 3" in admin_unit
# Purge IA : mentions image, captures et cycles effacés, parole gardée.
with tempfile.TemporaryDirectory() as tmp:
    old_media, old_state = ia.MEDIA, ia.STATE
    ia.MEDIA = tmp
    ia.STATE = os.path.join(tmp, "state.json")
    try:
        video = os.path.join(tmp, "vol.mp4")
        open(video, "wb").write(b"video")
        open(os.path.join(tmp, "vol.vtt"), "w").write(
            "WEBVTT\n\n00:00:00.000 --> 00:00:04.000\n"
            "[image : une maison]\n\n"
            "00:00:05.000 --> 00:00:07.000\nBonjour.\n")
        os.makedirs(os.path.join(tmp, "vol"))
        open(os.path.join(tmp, "vol", "x.jpg"), "wb").write(b"jpg")
        stat = os.stat(video)
        ia.save_state({"version": 2, "videos": {
            ia.video_identity("vol.mp4", stat): {"treated": True}}})
        assert ia.purge_ai_subtitles("vol.mp4") == 1
        cleaned = open(os.path.join(tmp, "vol.vtt")).read()
        assert "[image" not in cleaned and "Bonjour." in cleaned
        assert not os.path.exists(os.path.join(tmp, "vol"))
        assert ia.load_state()["videos"] == {}
    finally:
        ia.MEDIA, ia.STATE = old_media, old_state

# Captures réparties : sujets nombreux au début, popup jusqu'au bout.
many = [(t, {0: 0.9, 2: 0.9, 15: 0.9, 16: 0.9},
         [{"class": c, "score": 0.9,
           "box": [c * 3, 0, c * 3 + 2, 10]}
          for c in (0, 2, 15, 16)])
        for t in range(0, 400, 4)]
with tempfile.TemporaryDirectory() as tmp:
    old_media = ia.MEDIA
    ia.MEDIA = tmp
    old_dimensions, old_run = ia._video_dimensions, ia._run_capture_command
    ia._video_dimensions = lambda video, watchdog=None: (1920, 1080)
    def fake_many(command, watchdog=None):
        with open(command[-1], "wb") as f:
            f.write(b"jpeg")
        return 0, b""
    ia._run_capture_command = fake_many
    try:
        open(os.path.join(tmp, "long.mp4"), "wb").write(b"video")
        created, failed = ia.save_detection_captures(
            "long.mp4", "picodet-s-320", many, 4, force=True)
        names = sorted(f for f in os.listdir(
            os.path.join(tmp, "long")) if f.endswith(".jpg"))
        assert created == len(names) <= ia.MAX_CAPTURES_PER_VIDEO
        assert names[-1].startswith("00039"), names[-3:]
        # Couverture : des vignettes dans toutes les tranches.
        buckets = {int(float(n.split("s-")[0])) // 10
                   for n in names}
        assert len(buckets) >= 35, len(buckets)
    finally:
        ia.MEDIA = old_media
        ia._video_dimensions, ia._run_capture_command = \
            old_dimensions, old_run

# Selection globale : couverture et diversite avant score brut.
cands = [{"instant": float(t), "label": "un chat",
          "model_id": "picodet-s-320", "score": 0.99,
          "class": 15, "box": None} for t in range(0, 20, 2)]
cands += [{"instant": float(t), "label": "une maison",
           "model_id": "places365-resnet18", "score": 0.30,
           "class": 183, "box": None} for t in (50, 90)]
chosen = ia.select_capture_candidates(cands, duration=100)
assert any(c["instant"] >= 90 for c in chosen), chosen
assert len({c["label"] for c in chosen}) == 2, chosen

print("analyse image OK")
