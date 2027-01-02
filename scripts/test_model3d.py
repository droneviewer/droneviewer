#!/usr/bin/env python3
"""Post-production 3D : reprise, disque, décisions, galerie."""
import math
import os
import random
import sys
import tempfile
import time

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "roles", "app", "files"))
import gallery  # noqa: E402
import image_analysis as ia  # noqa: E402
import model3d  # noqa: E402

# Géométrie synthétique : deux caméras, points connus.
rng = random.Random(7)
first, second, matches = [], [], []
yaw = 0.08
rotation = [[math.cos(yaw), 0, math.sin(yaw)], [0, 1, 0],
            [-math.sin(yaw), 0, math.cos(yaw)]]
translation = [-0.4, 0, 0.05]
focal = model3d.FRAME_WIDTH * 1.15
for _ in range(180):
    point = [rng.uniform(-2, 2), rng.uniform(-1, 1),
             rng.uniform(4, 9)]
    moved = [sum(rotation[a][k] * point[k] for k in range(3))
             + translation[a] for a in range(3)]
    def project(v):
        return (160 + focal * v[0] / v[2],
                90 + focal * v[1] / v[2])
    x1, y1 = project(point)
    x2, y2 = project(moved)
    if not (0 < x1 < 320 and 0 < y1 < 180
            and 0 < x2 < 320 and 0 < y2 < 180):
        continue
    descriptor = [rng.uniform(-1, 1) for _ in range(25)]
    first.append({"x": x1, "y": y1, "d": descriptor,
                  "c": [200, 100, 50]})
    second.append({"x": x2, "y": y2, "d": descriptor,
                   "c": [200, 100, 50]})
    matches.append([len(first) - 1, len(second) - 1, 0])
cloud = model3d.pair_geometry(first, second, matches)
assert len(cloud) > 80, len(cloud)
assert all(0 < item["p"][2] < 30 for item in cloud)

# Budget d'images calculé depuis la durée : environ 3,2 images
# par seconde, 384 pour deux minutes, proportionnel ensuite.
assert model3d.frame_budget(120) == 384
assert model3d.frame_budget(60) == 192
assert model3d.frame_budget(240) == 768
times = model3d.frame_times(120)
assert len(times) == 384, len(times)

# Durée du flux vidéo, pas du conteneur : bande-son plus longue
# que l'image (46,0 s contre 71,5 s sur le premier vol réel),
# les images au-delà de la fin du flux sont illisibles.
probe_calls = []
class _ProbeResult:
    stdout = b"46.009\n"
def _fake_probe(args, **kwargs):
    probe_calls.append(args)
    return _ProbeResult()
_real_run = model3d.subprocess.run
model3d.subprocess.run = _fake_probe
try:
    assert model3d.video_duration("video.mp4") == 46.009
finally:
    model3d.subprocess.run = _real_run
assert "v:0" in probe_calls[0], probe_calls
# Chantier créé avec la durée du conteneur : ramené aux images
# existantes, points déjà calculés conservés.
checkpoint = {"times": [0.0, 10.0, 20.0, 46.066, 46.377, 70.0],
              "actual_times": [0.0, 10.0, 20.0, 45.946],
              "done": 4, "budget": 6, "duration": 71.467}
assert model3d._trim_times_to_duration(checkpoint, 46.009)
assert checkpoint["times"] == [0.0, 10.0, 20.0, 46.066]
assert checkpoint["done"] == 4 and checkpoint["budget"] == 4
assert not model3d._trim_times_to_duration(checkpoint, 46.009)
assert model3d.pair_offsets(times) == (4, 8)
assert model3d.MAX_WORK_BYTES >= 64 * 1024 * 1024
assert model3d.MAX_POINTS == 60000
assert model3d.MAX_MODEL_BYTES >= 4 * 1024 * 1024
assert "dense" in model3d.STAGES
assert set(model3d.AI_MODELS) == {"xfeat", "midas"}
for ai in model3d.AI_MODELS.values():
    assert ai["size"] > 0 and len(ai["sha256"]) == 64

# Pistes multi-vues : le même point suivi sur trois images.
tracks = model3d.build_tracks(
    {(0, 2): [[i, i, 0] for i in range(10)],
     (2, 2): [[i, i, 0] for i in range(10)]})
assert tracks[(0, 3)] == tracks[(4, 3)]
assert len(set(tracks.values())) == 10

# Paire quasi stationnaire rejetée : pas de parallaxe, pas de
# relief inventé.
still = [{"x": 100 + i, "y": 100, "d": [0] * 64,
          "c": [0, 0, 0]} for i in range(40)]
assert model3d.pair_geometry(
    still, still, [[i, i, 0] for i in range(40)]) == []

# Ancrage profondeur : pente positive corrélée acceptée, pente
# inverse ou corrélation faible refusées.
anchors = [(i / 100, 0.05 + 0.2 * i / 100) for i in range(100)]
fitted = model3d._fit_inverse_depth(anchors)
assert fitted and abs(fitted[0] - 0.2) < 0.01
assert model3d._fit_inverse_depth(
    [(i / 100, 0.3 - 0.2 * i / 100) for i in range(100)]) is None

# Netteté : un damier net écrase une image plate.
with tempfile.TemporaryDirectory() as sharp_tmp:
    scores = {}
    for label, value in (
            ("flat", lambda x, y: 128),
            ("sharp", lambda x, y: 255 if (x // 4 + y // 4) % 2
             else 0)):
        path = os.path.join(sharp_tmp, label + ".ppm")
        with open(path, "wb") as handle:
            handle.write(b"P6\n640 360\n255\n")
            handle.write(bytes(
                component
                for y in range(360) for x in range(640)
                for component in (value(x, y),) * 3))
        scores[label] = model3d.sharpness_score(path)
    assert scores["sharp"] > scores["flat"] * 1000 + 1000

with tempfile.TemporaryDirectory() as tmp:
    old_media, old_work = model3d.MEDIA, model3d.WORK_ROOT
    old_ia_media = ia.MEDIA
    model3d.MEDIA = tmp
    model3d.WORK_ROOT = os.path.join(tmp, ".model3d")
    ia.MEDIA = tmp
    model3d.MIN_FREE_BYTES = 0
    try:
        name = "ancien.mp4"
        video = os.path.join(tmp, name)
        open(video, "wb").write(b"video")
        past = time.time() - 7200
        os.utime(video, (past, past))
        entry = {}
        # Pause avant la première passe : checkpoint conservé.
        result, reason = model3d.run_one_pass(
            name, entry, lambda: "administration prioritaire")
        assert (result, reason) == (
            "paused", "administration prioritaire")
        checkpoint = model3d.load_checkpoint(name)
        assert checkpoint["stage"] == "frames"
        assert checkpoint["done"] == 0
        assert entry["model3d"]["percent"] == 0
        # Reprise : les images déjà là ne sont pas refaites.
        directory = model3d.work_dir(name)
        frame = os.path.join(directory, "features-000.json.gz")
        with open(frame, "wb") as f:
            f.write(b"P6\n320 180\n255\n" + bytes([120]) * 320 * 180 * 3)
        stamp = os.path.getmtime(frame)
        result, _ = model3d.run_one_pass(name, entry, lambda: "")
        assert result == "running"
        assert model3d.load_checkpoint(name)["done"] == 1
        assert os.path.getmtime(frame) == stamp
        # Décisions : valider, supprimer-recalculer, invalider.
        model3d.export_ply(
            name, [([0.0, 0.0, 1.0], [255, 0, 0])] * 100)
        entry["model3d"] = {"status": "ready", "percent": 100}
        model3d.apply_action(name, entry, "validate")
        assert entry["model3d"]["status"] == "validated"
        assert os.path.isfile(model3d.model_path(name))
        model3d.apply_action(name, entry, "delete")
        assert entry["model3d"]["status"] == "waiting"
        assert not os.path.exists(model3d.model_path(name))
        assert not os.path.exists(directory)
        model3d.export_ply(
            name, [([0.0, 0.0, 1.0], [255, 0, 0])] * 100)
        model3d.apply_action(name, entry, "invalidate")
        assert entry["model3d"]["status"] == "invalidated"
        assert not os.path.exists(model3d.model_path(name))
        # File : plus ancienne d'abord, sous-titres traités exigés.
        newer = os.path.join(tmp, "recent.mp4")
        open(newer, "wb").write(b"video")
        os.utime(newer, (past + 3600, past + 3600))
        cfg = {"model3d_postproduction": True,
               "audio_transcription": False}
        state = {"version": 2, "videos": {}}
        assert ia.pending_model3d_task(cfg, state) is None
        for video_name in (name, "recent.mp4"):
            stat = os.stat(os.path.join(tmp, video_name))
            item = ia._video_state(
                state, ia.video_identity(video_name, stat),
                video_name, stat)
            item["treated"] = True
            item["capture_v2_done"] = True
        task = ia.pending_model3d_task(cfg, state)
        assert task["name"] == name, task
        # Case décochée : cette vidéo est sautée, la suivante
        # passe ; recochée, elle reprend son rang d'ancienneté.
        stat = os.stat(video)
        identity = ia.video_identity(name, stat)
        model3d.set_disabled(name, identity, True)
        assert model3d.is_disabled(name, identity)
        task = ia.pending_model3d_task(cfg, state)
        assert task["name"] == "recent.mp4", task
        disabled_progress = model3d.progress(
            name,
            {"model3d": {"status": "running", "percent": 42,
                         "stage": "matches"}},
            disabled=True)
        assert disabled_progress["disabled"] is True
        assert disabled_progress["percent"] == 42
        assert "désactivé pour cette vidéo" in \
            disabled_progress["label"]
        model3d.set_disabled(name, identity, False)
        assert not model3d.is_disabled(name, identity)
        task = ia.pending_model3d_task(cfg, state)
        assert task["name"] == name, task
        # Invalidée : jamais recalculée, la suivante passe.
        stat = os.stat(video)
        state["videos"][ia.video_identity(name, stat)][
            "model3d"] = {"status": "invalidated"}
        task = ia.pending_model3d_task(cfg, state)
        assert task["name"] == "recent.mp4", task
        # Galerie admin : deux barres, lien 3D, icône barrée.
        progress = {name: {
            "percent": 100, "label": "Sous-titres traités",
            "model3d": {"percent": 42, "status": "running",
                        "label": "Modèle 3D : 42 %"}}}
        cards = gallery.cards_html(tmp, admin=True,
                                   progress=progress)
        assert cards.count("<progress") >= 2
        assert "Modèle 3D : 42 %" in cards
        assert "/media/model3d/ancien.mp4" in cards
        assert "action='/media/model3d-enabled'" in cards
        assert "Calculer le modèle 3D pour cette vidéo" in cards
        assert "name='enabled' value='1' checked" in cards
        progress[name]["model3d"] = disabled_progress
        cards = gallery.cards_html(tmp, admin=True,
                                   progress=progress)
        assert "désactivé pour cette vidéo" in cards
        assert "name='enabled' value='1' checked" not in cards
        assert "model3d-enabled" not in gallery.cards_html(tmp)
        assert "Supprimer l'IA</button>" not in cards
        assert "aria-label='Supprimer les sous-titres IA'" in cards
        assert "<svg" in cards and "M10 56L56 8" in cards
        # Cube barré : suppression du modèle depuis la galerie,
        # seulement quand un modèle existe, jamais en public ni
        # pendant le calcul.
        assert "gallery-delete-model3d" not in cards
        progress[name]["model3d"] = {
            "percent": 100, "status": "ready",
            "label": "Modèle 3D : prêt à valider · 100 %"}
        cards = gallery.cards_html(tmp, admin=True,
                                   progress=progress)
        assert "class='gallery-delete-model3d'" in cards
        assert "action='/media/model3d-action'" in cards
        assert "name='action' value='delete'" in cards
        assert ("aria-label='Supprimer le modèle 3D et le "
                "recalculer'") in cards
        assert "M32 6l22 12v28L32 58 10 46V18z" in cards
        assert "gallery-delete-model3d" not in \
            gallery.cards_html(tmp)
        # Restitution : menu labellisé complet.
        page = model3d.viewer_html(
            name, {"model3d": {"status": "ready", "points": 100}})
        for needle in ("three.min.js", "Valider le modèle",
                       "Supprimer et recalculer",
                       "Invalider sans recalcul",
                       "model3d-file/ancien.mp4",
                       "location.pathname.indexOf('/admin')",
                       "mediaBase+'/model3d-file/ancien.mp4'"):
            assert needle in page, needle
        # Sous /admin, un fetch absolu /media recevrait la
        # redirection du portail public : nuage noir et vide.
        assert "fetch('/media/model3d-file" not in page
        # Zoom : molette, pincement deux doigts et boutons.
        for needle in ('id="zoom-in"', 'id="zoom-out"',
                       "zoomBy(0.75)", "zoomBy(1.33)",
                       "pinchDist/gap", "pointercancel",
                       "#scene canvas{display:block;touch-action:none}",
                       "cloudRadius*0.12", "cloudRadius*8"):
            assert needle in page, needle
        # Restitution double : nuage et maillage, bascules.
        for needle in ("id=\"show-cloud\"", "id=\"show-mesh\"",
                       "Nuage de points", "Modèle 3D",
                       "buildMesh(pos,col,cloudRadius)",
                       "THREE.Mesh", "applyLayers()",
                       "maillage de surface"):
            assert needle in page, needle
        page = model3d.viewer_html(
            name, {"model3d": {"status": "running"}},
            disabled=True)
        assert "désactivé pour cette vidéo" in page
    finally:
        model3d.MEDIA, model3d.WORK_ROOT = old_media, old_work
        ia.MEDIA = old_ia_media

print("modèle 3D post-production : OK")


# Une extraction ou une inférence trop lente écarte la candidate
# ou le frontal, sans faire échouer tout le chantier 3D.
_real_run = model3d.subprocess.run
def _timeout_run(*args, **kwargs):
    raise model3d.subprocess.TimeoutExpired(args[0], kwargs.get("timeout"))
model3d.subprocess.run = _timeout_run
try:
    assert model3d._extract_frame("video.mp4", 1.0, "/tmp/dv-frame.ppm") is False
    with open("/tmp/dv-frame-test.ppm", "wb") as f:
        f.write(b"P6\n640 360\n255\n" + bytes(640 * 360 * 3))
    assert model3d._run_midas("/tmp/dv-frame-test.ppm") is None
finally:
    model3d.subprocess.run = _real_run
