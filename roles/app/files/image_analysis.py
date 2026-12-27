#!/usr/bin/env python3
"""Analyse d'image locale des segments enregistrés.

Post-traitement seulement : un segment fermé, aucun spectateur sur le
direct, température et charge basses, service en priorité basse. Le
direct n'est jamais analysé et l'analyse s'arrête dès qu'un spectateur
arrive ; elle reprendra plus tard, elle n'est pas urgente.

Modèles PP-PicoDet officiels PaddlePaddle/PaddleDetection (Apache-2.0),
téléchargés une fois depuis la source officielle, empreinte SHA-256
vérifiée, puis utilisés hors ligne. Détections COCO utiles au récit du
vol seulement ; ni maison ni château, absents de COCO. Aucune personne
n'est identifiée : la classe dit seulement « personne ».
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

import dvconfig

CONF = dvconfig.CONF
MEDIA = CONF["DV_MEDIA_DIR"]
CONFIG = CONF["DV_ETC_DIR"] + "/recording.json"
STATE = os.path.join(os.path.dirname(MEDIA.rstrip("/")),
                     "image-analysis-state.json")
MODEL_DIR = os.path.join(os.path.dirname(MEDIA.rstrip("/")), "models")
DETECTOR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "image-detector-armhf")
GO2RTC = ("127.0.0.1", dvconfig.get_int("DV_GO2RTC_PORT", 1984))
MAX_TEMP_C = float(CONF.get("DV_IMAGE_ANALYSIS_MAX_TEMP_C", "70"))
MAX_LOAD = float(CONF.get("DV_IMAGE_ANALYSIS_MAX_LOAD", "2"))
THRESHOLD = 0.45
STRONG = 0.75

MODELS = {
    "picodet-xs-320": {
        "label": "PP-PicoDet-XS 320 — le plus léger, objets nets",
        "side": 320, "interval": 4,
        "file": "picodet_xs_320_lcnet_postprocessed.onnx",
        "size": 2871062,
        "sha256": "3b8e7687122d70b1615734827b19f28e24cde83cb59b4d27845a3566da4b8510",
    },
    "picodet-s-320": {
        "label": "PP-PicoDet-S 320 — équilibré, recommandé",
        "side": 320, "interval": 4,
        "file": "picodet_s_320_lcnet_postprocessed.onnx",
        "size": 4792914,
        "sha256": "09fc88131be8ad224f13739a5cf8fc838600d76a77539af7f0400fa90506c5f3",
    },
    "picodet-xs-416": {
        "label": "PP-PicoDet-XS 416 — petits sujets, léger",
        "side": 416, "interval": 6,
        "file": "picodet_xs_416_lcnet_postprocessed.onnx",
        "size": 2888740,
        "sha256": "4fcf5f88f1d72a3b07f9b365c359c4b9624aa57f4e68b789110bcdf9ff29f408",
    },
    "picodet-s-416": {
        "label": "PP-PicoDet-S 416 — le plus précis, plus lent",
        "side": 416, "interval": 8,
        "file": "picodet_s_416_lcnet_postprocessed.onnx",
        "size": 4810592,
        "sha256": "4b717e3f68f170fafd922c3c7978e52b6ad2ab3615d26b407e7d9aba44eb790f",
    },
}
MODEL_BASE = CONF["DV_IMAGE_MODEL_BASE_URL"]
DEFAULT_MODEL = "picodet-s-320"

# Classes COCO utiles au récit d'un vol, en français. Le mobilier et
# les petits objets d'intérieur sont volontairement exclus : vus du
# ciel, ils donnent surtout de fausses mentions.
CLASSES = {
    0: "une personne", 1: "un vélo", 2: "une voiture", 3: "une moto",
    4: "un avion", 5: "un bus", 6: "un train", 7: "un camion",
    8: "un bateau", 13: "un banc", 14: "un oiseau", 15: "un chat",
    16: "un chien", 17: "un cheval", 18: "un mouton", 19: "une vache",
}


def log(*a):
    print("droneviewer-image-analysis:", *a, flush=True)


def load_config():
    cfg = {}
    try:
        with open(CONFIG) as f:
            cfg = json.load(f)
    except Exception:
        pass
    if cfg.get("image_model") not in MODELS:
        cfg["image_model"] = DEFAULT_MODEL
    return cfg


def load_state():
    try:
        with open(STATE) as f:
            state = json.load(f)
        if isinstance(state, dict):
            state.setdefault("done", {})
            return state
    except Exception:
        pass
    return {"done": {}, "status": "en attente"}


def save_state(state):
    tmp = STATE + ".tmp"
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, STATE)
    except OSError:
        pass


def temperature():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return int(f.read().strip()) / 1000.0
    except Exception:
        return None


def spectators():
    """Spectateurs du direct, ou None si l'API locale ne répond pas.

    Les consommateurs WebRTC/HLS sont des spectateurs ; l'enregistreur
    (MP4) et le relais ne le sont pas. API muette = incertain = on
    n'analyse pas, le direct passe d'abord.
    """
    try:
        conn = http.client.HTTPConnection(*GO2RTC, timeout=2)
        conn.request("GET", "/api/streams")
        data = json.loads(conn.getresponse().read() or b"{}")
        conn.close()
    except Exception:
        return None
    stream = data.get(CONF["DV_STREAM_NAME"]) or {}
    count = 0
    for consumer in stream.get("consumers") or []:
        fmt = str(consumer.get("format_name", "")).lower()
        if any(k in fmt for k in ("webrtc", "hls", "mjpeg")):
            count += 1
    return count


def idle_reason():
    """Chaîne vide si l'analyse peut tourner, sinon la raison d'attendre."""
    cfg = load_config()
    if not cfg.get("image_analysis"):
        return "analyse désactivée"
    temp = temperature()
    if temp is not None and temp >= MAX_TEMP_C:
        return "carte chaude (%.0f °C)" % temp
    try:
        if os.getloadavg()[0] >= MAX_LOAD:
            return "carte occupée"
    except OSError:
        pass
    count = spectators()
    if count is None:
        return "état du direct incertain"
    if count > 0:
        return "%d spectateur(s) sur le direct" % count
    return ""


def ensure_model(model_id):
    """Modèle présent et vérifié, téléchargé une fois si besoin."""
    model = MODELS[model_id]
    path = os.path.join(MODEL_DIR, model["file"])
    if os.path.isfile(path) and os.path.getsize(path) == model["size"]:
        digest = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(262144), b""):
                digest.update(chunk)
        if digest.hexdigest() == model["sha256"]:
            return path
    os.makedirs(MODEL_DIR, exist_ok=True)
    tmp = path + ".tmp"
    digest = hashlib.sha256()
    total = 0
    request = urllib.request.Request(
        MODEL_BASE + model["file"],
        headers={"User-Agent": CONF.get("DV_USER_AGENT", "droneviewer")})
    with urllib.request.urlopen(request, timeout=60) as resp, \
            open(tmp, "wb") as f:
        while True:
            chunk = resp.read(262144)
            if not chunk:
                break
            total += len(chunk)
            if total > model["size"]:
                raise ValueError("modèle plus gros qu'annoncé")
            digest.update(chunk)
            f.write(chunk)
        f.flush()
        os.fsync(f.fileno())
    if total != model["size"] or digest.hexdigest() != model["sha256"]:
        os.unlink(tmp)
        raise ValueError("empreinte du modèle différente, refusé")
    os.replace(tmp, path)
    log("modèle téléchargé et vérifié", model["file"])
    return path


def pending_videos(cfg, state):
    """Segments fermés à analyser, plus ancien d'abord, file bornée."""
    since = float(cfg.get("image_analysis_since") or 0)
    out = []
    try:
        names = os.listdir(MEDIA)
    except OSError:
        return out
    for name in sorted(names):
        if not name.endswith(".mp4") or name.endswith(".part.mp4") \
                or name.startswith("demo-"):
            continue
        path = os.path.join(MEDIA, name)
        vtt = path[:-4] + ".vtt"
        if not os.path.isfile(vtt):
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue
        if since and st.st_mtime < since:
            continue
        key = "%s|%s|%d|%d" % (name, cfg["image_model"],
                               int(st.st_mtime), st.st_size)
        if key in state["done"]:
            continue
        out.append((st.st_mtime, name, key))
    return sorted(out)[:10]


def fuse(samples, interval):
    """Échantillons (instant, {classe: score}) -> mentions datées.

    Une classe est retenue si elle apparaît sur deux échantillons
    voisins ou avec un score fort ; les apparitions proches fusionnent
    en une seule mention de quelques secondes.
    """
    kept = []
    for index, (instant, found) in enumerate(samples):
        for class_id, score in found.items():
            neighbour = False
            for other in (index - 1, index + 1):
                if 0 <= other < len(samples) and \
                        class_id in samples[other][1]:
                    neighbour = True
            if score >= STRONG or neighbour:
                kept.append((instant, class_id))
    mentions = []
    for instant, class_id in sorted(kept):
        if mentions and instant - mentions[-1][3] <= interval * 1.5:
            mentions[-1][1] = instant + interval
            mentions[-1][2].add(class_id)
            mentions[-1][3] = instant
        else:
            mentions.append([instant, instant + interval,
                             {class_id}, instant])
    cues = []
    for begin, finish, classes, _last in mentions:
        labels = [CLASSES[c] for c in sorted(classes) if c in CLASSES]
        if labels:
            cues.append((begin, finish,
                         "[image : %s]" % ", ".join(labels)))
    return cues


def _vtt_seconds(text):
    parts = text.strip().split(":")
    try:
        if len(parts) == 3:
            return (int(parts[0]) * 3600 + int(parts[1]) * 60
                    + float(parts[2]))
        return int(parts[0]) * 60 + float(parts[1])
    except ValueError:
        return None


def _vtt_time(seconds):
    seconds = max(0.0, float(seconds))
    whole = int(seconds)
    return "%02d:%02d:%02d.%03d" % (
        whole // 3600, (whole // 60) % 60, whole % 60,
        int(round((seconds - whole) * 1000)) % 1000)


def merge_image_cues(vtt_text, cues):
    """Fusionne les mentions image dans le WebVTT existant.

    Les anciennes mentions [image : ...] sont retirées d'abord, donc
    réanalyser ne duplique pas. Une mention image remplace le contexte
    télétexte sur son intervalle ; les phrases transcrites sont
    conservées et gagnent en cas de chevauchement.
    """
    blocks = []
    for block in re.split(r"\n\s*\n", vtt_text.strip()):
        lines = [line for line in block.splitlines() if line.strip()]
        if not lines or lines[0].startswith("WEBVTT"):
            continue
        timing = None
        for index, line in enumerate(lines):
            if "-->" in line:
                timing = index
                break
        if timing is None:
            continue
        begin_text, finish_text = lines[timing].split("-->", 1)
        begin = _vtt_seconds(begin_text)
        finish = _vtt_seconds(finish_text.split()[0])
        text = "\n".join(lines[timing + 1:])
        if begin is None or finish is None or finish <= begin:
            continue
        if text.startswith("[image :"):
            continue
        blocks.append([begin, finish, text])
    duration = max([b[1] for b in blocks] + [c[1] for c in cues] + [1.0])
    context_starts = ("droneviewer —", "Coordonnées du lieu",
                      "Flux enregistré", "Wi-Fi cliente",
                      "point d'accès", "Relais RTMP", "Carte :",
                      "Session de vol", "lieu de la session")
    spoken = [b for b in blocks
              if not b[2].startswith(context_starts)
              and not b[2].endswith("lieu de la session")]
    result = []
    for begin, finish, text in cues:
        begin = max(0.0, begin)
        finish = min(duration, max(finish, begin + 2.0))
        if any(begin < b[1] and finish > b[0] for b in spoken):
            continue
        result.append([begin, finish, text])
    for begin, finish, text in blocks:
        pieces = [[begin, finish]]
        for cue_begin, cue_finish, _ in result:
            next_pieces = []
            for piece_begin, piece_finish in pieces:
                if cue_finish <= piece_begin or cue_begin >= piece_finish:
                    next_pieces.append([piece_begin, piece_finish])
                    continue
                if cue_begin > piece_begin:
                    next_pieces.append([piece_begin, cue_begin])
                if cue_finish < piece_finish:
                    next_pieces.append([cue_finish, piece_finish])
            pieces = next_pieces
        for piece_begin, piece_finish in pieces:
            if piece_finish - piece_begin >= 0.5:
                result.append([piece_begin, piece_finish, text])
    result.sort(key=lambda item: (item[0], item[1]))
    out = ["WEBVTT", ""]
    for begin, finish, text in result:
        out.append("%s --> %s" % (_vtt_time(begin), _vtt_time(finish)))
        out.append(text)
        out.append("")
    return "\n".join(out)


def analyse_video(name, cfg, force=False):
    """Analyse un segment fermé ; rend le nombre de mentions écrites.

    Lève InterruptedError si un spectateur arrive ou si la carte
    chauffe : le segment reste en file, rien n'est écrit.
    """
    model = MODELS[cfg["image_model"]]
    side = model["side"]
    interval = model["interval"]
    video = os.path.join(MEDIA, name)
    vtt_path = video[:-4] + ".vtt"
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg absent sur la carte")
    if not os.path.isfile(DETECTOR):
        raise RuntimeError("détecteur absent sur la carte")
    model_path = ensure_model(cfg["image_model"])
    frame_bytes = side * side * 3
    # Images clés seulement : le flux DJI en émet chaque seconde, donc
    # échantillonner ne décode pas toute la vidéo.
    extract = subprocess.Popen(
        ["ffmpeg", "-nostdin", "-v", "error", "-skip_frame", "nokey",
         "-i", video, "-vf",
         "fps=1/%d,scale=%d:%d:force_original_aspect_ratio=decrease,"
         "pad=%d:%d:(ow-iw)/2:(oh-ih)/2,format=bgr24"
         % (interval, side, side, side, side),
         "-f", "rawvideo", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    detector = subprocess.Popen(
        [DETECTOR, model_path, str(side), str(THRESHOLD)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True)
    samples = []
    try:
        index = 0
        while True:
            if not force:
                reason = idle_reason()
                if reason:
                    raise InterruptedError(reason)
            frame = extract.stdout.read(frame_bytes)
            if len(frame) < frame_bytes:
                break
            detector.stdin.buffer.write(frame)
            detector.stdin.buffer.flush()
            line = detector.stdout.readline()
            if not line:
                raise RuntimeError("détecteur arrêté")
            found = {}
            for item in json.loads(line):
                class_id = int(item.get("class", -1))
                if class_id in CLASSES:
                    found[class_id] = max(
                        found.get(class_id, 0.0),
                        float(item.get("score", 0.0)))
            samples.append((index * interval, found))
            index += 1
            if index > 200:
                break
    finally:
        for proc in (extract, detector):
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
    cues = fuse(samples, interval)
    with open(vtt_path, encoding="utf-8") as f:
        merged = merge_image_cues(f.read(), cues)
    tmp = vtt_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(merged)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, vtt_path)
    log(name, len(samples), "images,", len(cues), "mention(s)")
    return len(cues)


def main(argv):
    if len(argv) == 3 and argv[1] == "--video":
        cfg = load_config()
        cfg["image_analysis"] = True
        print(analyse_video(os.path.basename(argv[2]), cfg, force=True))
        return 0
    state = load_state()
    log("started, media", MEDIA)
    while True:
        cfg = load_config()
        reason = idle_reason()
        if reason:
            if state.get("status") != reason:
                state["status"] = reason
                save_state(state)
            time.sleep(15)
            continue
        pending = pending_videos(cfg, state)
        if not pending:
            if state.get("status") != "à jour":
                state["status"] = "à jour"
                save_state(state)
            time.sleep(15)
            continue
        _, name, key = pending[0]
        state["status"] = "analyse de %s" % name
        save_state(state)
        try:
            count = analyse_video(name, cfg)
        except InterruptedError as e:
            state["status"] = "en pause : %s" % e
            save_state(state)
            time.sleep(15)
            continue
        except Exception as e:
            log("échec", name, type(e).__name__, e)
            state["done"][key] = {"error": type(e).__name__,
                                  "at": int(time.time())}
            state["status"] = "échec sur %s" % name
            save_state(state)
            time.sleep(30)
            continue
        state["done"][key] = {"cues": count, "at": int(time.time()),
                              "model": cfg["image_model"]}
        # File bornée : oublier les segments disparus de la galerie.
        if len(state["done"]) > 200:
            for old in sorted(state["done"])[:-200]:
                del state["done"][old]
        state["status"] = "à jour"
        save_state(state)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
