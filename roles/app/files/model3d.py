#!/usr/bin/env python3
"""Modèle 3D de post-production, calculé lentement sur la carte.

Après les sous-titres, en silence complet seulement, les vidéos
sont traitées une par une, plus anciennes d'abord. Le calcul est
découpé en passes persistantes : extraction d'images, points
caractéristiques, appariements, géométrie par paires, fusion et
export. Chaque sous-étape terminée est écrite atomiquement dans un
répertoire de travail borné ; une sortie de veille, un arrêt brutal
ou un redémarrage reprend donc là où le calcul en était, sans
reprendre depuis le début.

Le frontal principal est XFeat (Apache-2.0), petit réseau appris
de points et descripteurs 64 dimensions, exécuté par ONNX Runtime
déjà présent pour l'analyse d'image ; son post-traitement et les
appariements cosinus mutuels tournent en C optimisé NEON. Si le
modèle ou le binaire est indisponible, le frontal historique
FAST/BRIEF, puis un repli Python pur, gardent la fonctionnalité.
Le GPU Mali-400 (OpenGL ES 2.0, sans calcul général) n'est pas
utilisé : il ne peut ni apparier ni trianguler.

Après la géométrie par paires, les appariements sont chaînés en
pistes multi-vues et un ajustement épars alterne recalage des
paires et moyenne robuste des points de piste, pour limiter la
dérive d'échelle entre paires. Enfin, MiDaS v2.1 Small (MIT)
densifie quelques images clés : sa profondeur inverse relative
est ancrée, par ajustement robuste échelle+décalage, sur les
points réellement triangulés de la paire ; sans ancrage suffisant,
la densification est sautée. La géométrie reste donc celle de la
parallaxe réelle, la profondeur monoculaire ne fait que densifier.

Le résultat est un nuage de points coloré au format PLY, pas un
maillage : la carte (512 Mio, ARMv7) ne peut pas faire tourner un
reconstructeur complet type COLMAP. La géométrie est une
triangulation par paires d'images recalées entre elles, honnête
sur ses limites : une vidéo sans parallaxe (stationnaire, rotation
pure, sujet plat) donne un modèle pauvre ou échoue proprement.

Disque maîtrisé : un seul chantier à la fois, répertoire de
travail plafonné, images supprimées dès leurs points extraits,
modèle final plafonné, plafond global et réserve d'espace libre
vérifiés avant chaque passe. Un modèle validé n'est jamais
recalculé ; un modèle invalidé est supprimé et ne sera pas
recalculé ; supprimer pour recalculer efface modèle et chantier.
"""
import gzip
import hashlib
import html
import json
import math
import os
import random
import re
import shutil
import subprocess
import time
import urllib.request

import dvconfig

CONF = dvconfig.CONF
MEDIA = CONF["DV_MEDIA_DIR"]
WORK_ROOT = os.path.join(MEDIA, ".model3d")
FRAME_WIDTH = 640
FRAME_HEIGHT = 360
# Budget d'images calculé depuis la durée de la vidéo.
# le 2026-12-30, et non plafond figé : environ 3,2 images par
# seconde de vidéo, soit 384 images et de l'ordre de six heures
# pour la Bebop de deux minutes. Une vidéo deux fois plus longue
# reçoit deux fois plus d'images ; les bornes ci-dessous ne sont
# que des garde-fous disque et mémoire, pas le budget courant.
FRAMES_PER_SECOND = 3.2
MIN_FRAMES = 48
MAX_FRAMES = 1536
MAX_FEATURES = 1200
# Images voisines examinées autour de chaque instant visé pour
# garder la plus nette : décalages en secondes, bornés par la
# moitié de l'espacement pour ne pas empiéter sur l'instant voisin.
SHARPNESS_OFFSETS = (-0.12, -0.06, 0.0, 0.06, 0.12)
HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "model3d-helper-armhf")
DETECTOR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "image-detector-armhf")
MODEL_DIR = os.path.join(os.path.dirname(MEDIA.rstrip("/")), "models")
# Modèles IA téléchargés une fois, taille et empreinte vérifiées,
# comme les modèles d'analyse d'image. XFeat : conversion ONNX
# 640x480 des poids officiels Apache-2.0. MiDaS : ONNX officiel
# Intel ISL v2.1 small, MIT, entrée 256x256.
AI_MODELS = {
    "xfeat": {
        "file": "xfeat_cpu.onnx", "size": 2761136,
        "sha256": "85912f6fbc838bc1f01c55b2bf95493def40fd781cc"
                  "bab19a07a71c72e9f4fff",
        "url_key": "DV_XFEAT_MODEL_BASE_URL",
    },
    "midas": {
        "file": "model-small.onnx", "size": 66764249,
        "sha256": "2d8c6cb8f415229daf1eb041024208e2608c9f98e17c"
                  "81cc7c6ecb449c56fd58",
        "url_key": "DV_MIDAS_MODEL_BASE_URL",
    },
}
DENSE_KEYFRAMES = 24
DENSE_GRID = (96, 54)
# Bases temporelles des paires, en secondes : l'échantillonnage
# plus dense ne doit pas réduire la parallaxe, les décalages en
# images sont donc recalculés depuis l'espacement réel.
PAIR_BASELINES = (1.25, 2.5)
MAX_POINTS = 60000
# Chantier relevé avec le plafond d'images : les points de
# 384 images pèsent environ 17 Mio à eux seuls.
MAX_WORK_BYTES = 192 * 1024 * 1024
MAX_MODEL_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MIN_FREE_BYTES = 1024 * 1024 * 1024
STAGES = ("frames", "features", "matches", "geometry",
          "dense", "export")
STAGE_LABELS = {
    "frames": "extraction des images les plus nettes",
    "features": "points caractéristiques XFeat",
    "matches": "appariements",
    "geometry": "géométrie par paires et pistes",
    "dense": "densification profondeur ancrée",
    "export": "fusion et export du modèle",
}
# Poids de chaque passe dans la progression affichée.
STAGE_WEIGHTS = {"frames": 10, "features": 22, "matches": 22,
                 "geometry": 28, "dense": 10, "export": 8}


def log(*a):
    print("droneviewer-model3d:", *a, flush=True)


def stem_of(name):
    return os.path.basename(name)[:-4]


def model_path(name):
    return os.path.join(MEDIA, stem_of(name) + ".ply")


def work_dir(name):
    return os.path.join(WORK_ROOT, stem_of(name))


def _dir_bytes(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for filename in files:
            try:
                total += os.path.getsize(os.path.join(root, filename))
            except OSError:
                pass
    return total


def disk_status(name=None):
    """Espace du chantier et du modèle, plafonds et réserve.

    Rend (ok, raison). Le plafond global couvre tous les modèles
    et chantiers ; la réserve protège l'enregistrement et le
    système avant tout confort 3D.
    """
    try:
        usage = shutil.disk_usage(MEDIA)
    except OSError:
        return False, "disque illisible"
    reserve = max(MIN_FREE_BYTES, usage.total // 5)
    if usage.free < reserve:
        return False, "espace libre insuffisant pour la 3D"
    total = _dir_bytes(WORK_ROOT)
    try:
        for filename in os.listdir(MEDIA):
            if filename.endswith(".ply"):
                total += os.path.getsize(
                    os.path.join(MEDIA, filename))
    except OSError:
        pass
    cap = min(MAX_TOTAL_BYTES, max(64 * 1024 * 1024,
                                   usage.total // 10))
    if total > cap:
        return False, "plafond disque des modèles 3D atteint"
    if name is not None and _dir_bytes(work_dir(name)) > MAX_WORK_BYTES:
        return False, "chantier 3D trop gros, passe refusée"
    return True, ""


def _save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _save_gzip_json(path, data):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def _load_gzip_json(path, default=None):
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def load_checkpoint(name):
    try:
        with open(os.path.join(work_dir(name), "checkpoint.json"),
                  encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def disabled_path():
    """Choix par vidéo, hors état de post-production.

    Le processus de calcul garde son état en mémoire et le
    réécrit à chaque passe : un choix rangé dans cet état
    pourrait être écrasé par une passe déjà en cours. Ce petit
    fichier séparé, écrit atomiquement par l'administration et
    relu à chaque tour de file, rend la désactivation effective
    dès la passe suivante, sans interrompre celle en cours et
    sans perdre ni modèle ni chantier déjà calculés.
    """
    return os.path.join(WORK_ROOT, "disabled.json")


def load_disabled():
    """Vidéos dont le calcul 3D est désactivé, par identité."""
    try:
        with open(disabled_path(), encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    videos = data.get("videos") if isinstance(data, dict) else None
    if not isinstance(videos, dict):
        return {}
    return {identity: item for identity, item in videos.items()
            if isinstance(identity, str) and isinstance(item, dict)
            and item.get("disabled")}


def is_disabled(name, identity=None, disabled=None):
    """Vrai si cette vidéo précise est désactivée pour la 3D."""
    choices = load_disabled() if disabled is None else disabled
    if identity is not None:
        return identity in choices
    name = os.path.basename(name)
    return any(item.get("name") == name
               for item in choices.values())


def set_disabled(name, identity, disabled):
    """Enregistre le choix de la case de la galerie admin.

    Décocher ne supprime rien : modèle existant et chantier
    reprenable sont conservés, seule la file saute la vidéo.
    Recocher la rend à nouveau candidate, à son rang
    d'ancienneté. Le choix survit à la purge des sous-titres
    IA, comme les décisions validé et invalidé.
    """
    name = os.path.basename(name)
    if not name.endswith(".mp4") or not identity:
        raise ValueError("vidéo inconnue")
    choices = load_disabled()
    # Une vidéo remplacée sous le même nom repart à zéro : son
    # ancien choix ne doit pas désactiver la nouvelle.
    for old_identity, item in list(choices.items()):
        if item.get("name") == name and old_identity != identity:
            del choices[old_identity]
    if disabled:
        choices[identity] = {"name": name, "disabled": True,
                             "at": int(time.time())}
    else:
        choices.pop(identity, None)
    os.makedirs(WORK_ROOT, exist_ok=True)
    _save_json(disabled_path(),
               {"version": 1, "videos": choices})
    return bool(disabled)


def progress(name, entry, disabled=False):
    """Progression 3D d'une vidéo pour la galerie admin."""
    model = (entry or {}).get("model3d") or {}
    status = model.get("status") or "waiting"
    if status in ("validated", "ready"):
        percent = 100
    elif status in ("invalidated", "failed"):
        percent = 0
    else:
        percent = max(0, min(100, int(model.get("percent", 0)
                                      or 0)))
    if disabled:
        if status in ("ready", "validated"):
            detail = "modèle conservé"
        elif percent:
            detail = "%d %% conservés" % percent
        else:
            detail = "aucun calcul"
        return {"percent": percent, "status": status,
                "disabled": True,
                "label": "Modèle 3D : désactivé pour cette "
                         "vidéo · %s" % detail}
    if status == "validated":
        label = "Modèle 3D : validé · 100 %"
    elif status == "ready":
        label = "Modèle 3D : prêt à valider · 100 %"
    elif status == "invalidated":
        label = "Modèle 3D : invalidé, sans recalcul"
    elif status == "failed":
        label = ("Modèle 3D : échec, %s"
                 % (model.get("error") or "géométrie pauvre"))
    elif status == "blocked":
        label = ("Modèle 3D : en pause, %s"
                 % (model.get("error") or "disque"))
    elif status == "running":
        stage = STAGE_LABELS.get(model.get("stage"), "calcul")
        label = "Modèle 3D : %d %% · %s" % (percent, stage)
    else:
        status = "waiting"
        label = "Modèle 3D : en attente des sous-titres"
    return {"percent": percent, "status": status,
            "disabled": False, "label": label}


def _percent(stage, done, total):
    base = 0
    for item in STAGES:
        if item == stage:
            break
        base += STAGE_WEIGHTS[item]
    fraction = (done / total) if total else 0
    return min(99, int(base + STAGE_WEIGHTS[stage] * fraction))


def video_duration(path):
    """Durée du flux vidéo, pas celle du conteneur.

    Un enregistrement peut porter une bande-son plus longue que
    l'image (premier vol réel : 46,0 s d'image, 71,5 s de son) :
    la durée du conteneur demanderait alors des images au-delà
    de la fin du flux, toutes illisibles. Repli sur le conteneur
    si le flux ne déclare pas sa durée.
    """
    for entries in (["-select_streams", "v:0", "-show_entries",
                     "stream=duration"],
                    ["-show_entries", "format=duration"]):
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "error"] + entries
                + ["-of", "csv=p=0", path],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=20)
            value = float(out.stdout.decode().strip())
        except Exception:
            continue
        if value > 0:
            return value
    return 0.0


def _trim_times_to_duration(checkpoint, duration):
    """Ramène un chantier aux images qui existent vraiment.

    Répare les chantiers créés avec la durée du conteneur quand
    la bande-son dépasse l'image : les instants au-delà de la
    fin du flux vidéo sont retirés, les points déjà calculés
    sont conservés. La fenêtre de netteté cherche jusqu'à
    0,12 s en arrière, un instant légèrement au-delà de la fin
    peut donc encore donner une image et est gardé.
    """
    times = checkpoint.get("times") or []
    if duration <= 0 or not times \
            or max(times) <= duration + 0.12:
        return False
    kept = [t for t in times if t <= duration + 0.12]
    if len(kept) < 2:
        return False
    checkpoint["times"] = kept
    checkpoint["budget"] = len(kept)
    checkpoint["duration"] = duration
    actual = checkpoint.get("actual_times") or []
    checkpoint["actual_times"] = actual[:len(kept)]
    checkpoint["done"] = min(int(checkpoint.get("done", 0)),
                             len(kept))
    return True


def frame_budget(duration):
    """Nombre d'images calculé depuis la durée de la vidéo.

    Environ 3,2 images par seconde : 384 pour deux minutes, de
    l'ordre de six heures de calcul en veille utile. Le budget
    suit la durée ; seules des bornes de garde-fou le contiennent
    pour les vidéos extrêmes.
    """
    if duration <= 0:
        return MIN_FRAMES
    return int(max(MIN_FRAMES, min(MAX_FRAMES,
                                   round(duration
                                         * FRAMES_PER_SECOND))))


def frame_times(duration):
    count = frame_budget(duration)
    if duration <= 0:
        return [float(i) for i in range(count)]
    span = max(0.0, duration - 0.5)
    return [round(span * i / (count - 1), 3)
            for i in range(count)]


def focal_factor_from_metadata(path):
    """Focale relative lue dans les métadonnées, ou None.

    Équivalent 35 mm ou focale réelle et largeur capteur : le
    facteur rend focal_px / largeur_image. Pour un équivalent
    35 mm, focal_px = largeur * f35 / 36. Sans métadonnée
    exploitable, la géométrie essaie ses hypothèses habituelles.
    """
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream_tags:format_tags", "-of", "json", path],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=20)
        data = json.loads(out.stdout.decode() or "{}")
    except Exception:
        return None
    tags = {}
    for stream in data.get("streams", []):
        tags.update(stream.get("tags") or {})
    tags.update((data.get("format") or {}).get("tags") or {})
    lowered = {str(k).lower().replace(" ", "_"): str(v)
               for k, v in tags.items()}

    def number(*names):
        for name in names:
            value = lowered.get(name)
            if not value:
                continue
            match = re.search(r"[0-9]+(?:[.,][0-9]+)?", value)
            if match:
                return float(match.group(0).replace(",", "."))
        return None

    f35 = number("focal_length_in_35mm_film",
                 "focallengthin35mmfilm", "focal_length_35mm",
                 "35mm_focal_length")
    if f35 and 8 <= f35 <= 200:
        return round(f35 / 36.0, 4)
    focal = number("focal_length", "focallength")
    sensor = number("sensor_width", "sensorwidth",
                    "focal_plane_x_resolution")
    if focal and sensor and sensor > focal:
        factor = focal / sensor
        if 0.2 <= factor <= 4.0:
            return round(factor, 4)
    return None


_AI_MODEL_CACHE = {}


def ensure_ai_model(kind):
    """Modèle IA présent et vérifié, téléchargé une fois si besoin.

    Même discipline que l'analyse d'image : taille et empreinte
    SHA-256 exactes, refus sinon. Rend le chemin ou None ; un
    échec réseau ne bloque pas le modèle, le repli prend le relais.
    """
    if kind in _AI_MODEL_CACHE:
        return _AI_MODEL_CACHE[kind]
    model = AI_MODELS[kind]
    path = os.path.join(MODEL_DIR, model["file"])
    try:
        if os.path.isfile(path) \
                and os.path.getsize(path) == model["size"]:
            digest = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(262144), b""):
                    digest.update(chunk)
            if digest.hexdigest() == model["sha256"]:
                _AI_MODEL_CACHE[kind] = path
                return path
        base = CONF.get(model["url_key"], "")
        if not base:
            return None
        os.makedirs(MODEL_DIR, exist_ok=True)
        tmp = path + ".tmp"
        digest = hashlib.sha256()
        total = 0
        request = urllib.request.Request(
            base + model["file"],
            headers={"User-Agent": CONF.get("DV_USER_AGENT",
                                            "droneviewer")})
        with urllib.request.urlopen(request, timeout=120) as resp, \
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
        if total != model["size"] \
                or digest.hexdigest() != model["sha256"]:
            os.unlink(tmp)
            log("modèle IA refusé, empreinte différente",
                model["file"])
            return None
        os.replace(tmp, path)
        log("modèle IA téléchargé et vérifié", model["file"])
        _AI_MODEL_CACHE[kind] = path
        return path
    except Exception as exc:
        log("modèle IA indisponible", kind, exc)
        return None


def pair_offsets(times):
    """Décalages en images pour les bases temporelles visées.

    À 384 images sur une vidéo de deux minutes, l'espacement
    vaut environ 0,31 s et les décalages 4 et 8 retrouvent les
    bases de 1,25 s et 2,5 s du plafond initial ; sur une vidéo
    longue échantillonnée plus lentement, ils redescendent vers
    1 et 2. La parallaxe par paire reste donc comparable, seul
    le nombre de paires augmente.
    """
    if len(times) < 3:
        return (1,)
    spacing = (times[-1] - times[0]) / (len(times) - 1)
    if spacing <= 0:
        return (1, 2)
    offsets = []
    for baseline in PAIR_BASELINES:
        offset = max(1, int(round(baseline / spacing)))
        offset = min(offset, len(times) - 1)
        if offset not in offsets:
            offsets.append(offset)
    return tuple(offsets)


# --- Petite algèbre linéaire, lisible et sans dépendance ---

def _mat_vec(m, v):
    return [sum(row[i] * v[i] for i in range(len(v))) for row in m]


def _transpose(m):
    return [list(row) for row in zip(*m)]


def _mat_mul(a, b):
    bt = _transpose(b)
    return [[sum(x * y for x, y in zip(row, col)) for col in bt]
            for row in a]


def _jacobi_eigen(matrix, sweeps=60):
    """Valeurs et vecteurs propres d'une matrice symétrique."""
    n = len(matrix)
    a = [row[:] for row in matrix]
    v = [[1.0 if i == j else 0.0 for j in range(n)]
         for i in range(n)]
    for _ in range(sweeps):
        off = math.sqrt(sum(a[p][q] ** 2
                            for p in range(n)
                            for q in range(n) if p != q))
        if off < 1e-12:
            break
        for p in range(n - 1):
            for q in range(p + 1, n):
                if abs(a[p][q]) < 1e-15:
                    continue
                theta = 0.5 * math.atan2(2 * a[p][q],
                                         a[q][q] - a[p][p])
                c, s = math.cos(theta), math.sin(theta)
                for k in range(n):
                    akp, akq = a[k][p], a[k][q]
                    a[k][p] = c * akp - s * akq
                    a[k][q] = s * akp + c * akq
                for k in range(n):
                    apk, aqk = a[p][k], a[q][k]
                    a[p][k] = c * apk - s * aqk
                    a[q][k] = s * apk + c * aqk
                for k in range(n):
                    vkp, vkq = v[k][p], v[k][q]
                    v[k][p] = c * vkp - s * vkq
                    v[k][q] = s * vkp + c * vkq
    values = [a[i][i] for i in range(n)]
    vectors = [[v[row][i] for row in range(n)] for i in range(n)]
    return values, vectors


def _smallest_eigenvector(matrix):
    values, vectors = _jacobi_eigen(matrix)
    index = min(range(len(values)), key=lambda i: values[i])
    return vectors[index]


def _svd3(matrix):
    """SVD 3x3 par décomposition propre de A^T A."""
    ata = _mat_mul(_transpose(matrix), matrix)
    values, vectors = _jacobi_eigen(ata)
    order = sorted(range(3), key=lambda i: -values[i])
    singular = [math.sqrt(max(0.0, values[i])) for i in order]
    v_rows = [vectors[i] for i in order]
    u_cols = []
    for i in range(3):
        if singular[i] > 1e-12:
            col = _mat_vec(matrix, v_rows[i])
            u_cols.append([x / singular[i] for x in col])
        else:
            u_cols.append([0.0, 0.0, 0.0])
    # Compléter U si un vecteur manque (produit vectoriel).
    for i in range(3):
        if any(abs(x) > 1e-9 for x in u_cols[i]):
            continue
        a, b = u_cols[(i + 1) % 3], u_cols[(i + 2) % 3]
        cross = [a[1] * b[2] - a[2] * b[1],
                 a[2] * b[0] - a[0] * b[2],
                 a[0] * b[1] - a[1] * b[0]]
        norm = math.sqrt(sum(x * x for x in cross)) or 1.0
        u_cols[i] = [x / norm for x in cross]
    u = [[u_cols[col][row] for col in range(3)] for row in range(3)]
    vt = v_rows
    return u, singular, vt


def _det3(m):
    return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
            - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))


# --- Passes du calcul ---

def _extract_frame(video, instant, target):
    tmp = target + ".tmp.ppm"
    try:
        result = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-threads", "1",
             "-filter_threads", "1", "-ss", "%.3f" % instant,
             "-i", video, "-frames:v", "1",
             "-vf", "scale=%d:%d" % (FRAME_WIDTH, FRAME_HEIGHT),
             "-y", tmp],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        # Carte lente ou charge voisine : cette candidate est
        # simplement écartée, le chantier reprend aux suivantes.
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False
    if result.returncode != 0 or not os.path.isfile(tmp) \
            or os.path.getsize(tmp) == 0:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False
    os.replace(tmp, target)
    return True


def _read_ppm(path):
    with open(path, "rb") as f:
        data = f.read()
    parts = data.split(None, 4)
    if len(parts) < 5 or parts[0] != b"P6":
        raise ValueError("image illisible")
    width, height = int(parts[1]), int(parts[2])
    pixels = parts[4]
    if len(pixels) < width * height * 3:
        raise ValueError("image tronquée")
    return width, height, pixels


def sharpness_score(path):
    """Variance du laplacien, mesure de netteté bon marché.

    Échantillonnée un pixel sur deux : une image floue de
    mouvement a des contours étalés et un score nettement plus
    faible qu'une image nette du même instant.
    """
    width, height, pixels = _read_ppm(path)
    total = 0.0
    total_sq = 0.0
    count = 0
    for y in range(1, height - 1, 2):
        row = y * width
        for x in range(1, width - 1, 2):
            i = row + x
            center = pixels[3 * i + 1]
            lap = (pixels[3 * (i - width) + 1]
                   + pixels[3 * (i + width) + 1]
                   + pixels[3 * (i - 1) + 1]
                   + pixels[3 * (i + 1) + 1] - 4 * center)
            total += lap
            total_sq += lap * lap
            count += 1
    if not count:
        return 0.0
    mean = total / count
    return total_sq / count - mean * mean


def _extract_sharpest_frame(video, instant, spacing, target):
    """Image la plus nette parmi les voisines de l'instant visé.

    Trois candidates au plus, décalées sans empiéter sur les
    instants voisins : le flou de mouvement rend les points
    inappariables, autant choisir l'image nette du même moment.
    Rend l'instant réellement retenu, ou None.
    """
    limit = max(0.02, min(0.12, spacing * 0.45)) if spacing else 0.12
    offsets = [o for o in SHARPNESS_OFFSETS if abs(o) <= limit]
    if 0.0 not in offsets:
        offsets.append(0.0)
    best = None
    for offset in offsets:
        candidate = target + ".cand.ppm"
        moment = max(0.0, instant + offset)
        if not _extract_frame(video, moment, candidate):
            continue
        try:
            score = sharpness_score(candidate)
        except Exception:
            score = -1.0
        if best is None or score > best[0]:
            if best is not None:
                try:
                    os.unlink(best[2])
                except OSError:
                    pass
            kept = target + ".best.ppm"
            os.replace(candidate, kept)
            best = (score, moment, kept)
        else:
            try:
                os.unlink(candidate)
            except OSError:
                pass
    if best is None:
        return None
    os.replace(best[2], target)
    return round(best[1], 3)


def _read_binary_features(path):
    """Lit les formats binaires BRIEF (DV3DF1) et XFeat (DV3DX1)."""
    import struct
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 10 or data[:6] not in (b"DV3DF1", b"DV3DX1"):
        raise ValueError("points illisibles")
    count = struct.unpack_from("<I", data, 6)[0]
    if data[:6] == b"DV3DX1":
        record = struct.Struct("<ffiBBBB64b")
        features = []
        offset = 10
        for _ in range(count):
            x, y, score, r, g, b, _pad, *desc = \
                record.unpack_from(data, offset)
            offset += record.size
            features.append({"x": x, "y": y, "score": score,
                             "d": list(desc), "c": [r, g, b]})
        return features
    record = struct.Struct("<ff i BBBB 32s".replace(" ", ""))
    features = []
    offset = 10
    for _ in range(count):
        x, y, score, r, g, b, _pad, desc = record.unpack_from(
            data, offset)
        offset += record.size
        features.append({"x": x, "y": y, "score": score,
                         "d": list(desc), "c": [r, g, b]})
    return features


def _extract_features_xfeat(path, binary_path):
    """Points XFeat par ONNX Runtime, ou None si indisponible.

    L'image 640x360 est centrée dans le 640x480 fixe du modèle,
    bandes noires en haut et en bas ; le binaire natif fait le
    post-traitement (heatmap, suppression des non-maxima,
    fiabilité, descripteurs quantifiés) et rend les coordonnées
    déjà ramenées dans l'image 640x360.
    """
    model = ensure_ai_model("xfeat")
    if not model or not os.path.isfile(DETECTOR) \
            or not os.access(DETECTOR, os.X_OK):
        return None
    width, height, pixels = _read_ppm(path)
    if (width, height) != (FRAME_WIDTH, FRAME_HEIGHT):
        return None
    pad = (480 - FRAME_HEIGHT) // 2
    raw = bytes(pad * FRAME_WIDTH * 3) + bytes(pixels) \
        + bytes(pad * FRAME_WIDTH * 3)
    try:
        result = subprocess.run(
            [DETECTOR, model, "640", "480", "0.05", "xfeat"],
            input=raw, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=180)
    except (OSError, subprocess.TimeoutExpired):
        return None
    data = result.stdout or b""
    if result.returncode != 0 or len(data) < 10 \
            or data[:6] != b"DV3DX1":
        return None
    import struct
    count = struct.unpack_from("<I", data, 6)[0]
    if count < 20 or len(data) != 10 + count * 80:
        return None
    tmp = binary_path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, binary_path)
    return _read_binary_features(binary_path)


def extract_features(path, binary_path=None):
    """Points XFeat si possible, sinon FAST/BRIEF, sinon Python.

    XFeat est le frontal principal : descripteurs appris plus
    robustes aux changements d'échelle, de rotation et
    d'éclairage. Sans modèle ni binaire utilisable, les replis
    gardent la fonctionnalité, moins dense.
    """
    if binary_path:
        try:
            features = _extract_features_xfeat(path, binary_path)
            if features:
                return features
        except Exception:
            pass
    if binary_path and os.path.isfile(HELPER) \
            and os.access(HELPER, os.X_OK):
        try:
            result = subprocess.run(
                [HELPER, "features", path, binary_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=120)
            if result.returncode == 0:
                return _read_binary_features(binary_path)
        except Exception:
            pass
    return _extract_features_python(path)


def _extract_features_python(path):
    """Repli sans binaire : gradient, grille, patch normalisé."""
    width, height, pixels = _read_ppm(path)
    gray = [0] * (width * height)
    for i in range(width * height):
        r, g, b = pixels[3 * i], pixels[3 * i + 1], pixels[3 * i + 2]
        gray[i] = (r * 3 + g * 6 + b) // 10
    cell_w, cell_h = 16, 15
    best = {}
    for y in range(8, height - 8):
        row = y * width
        for x in range(8, width - 8):
            gx = gray[row + x + 1] - gray[row + x - 1]
            gy = gray[row + width + x] - gray[row - width + x]
            score = gx * gx + gy * gy
            if score < 900:
                continue
            key = (x // cell_w, y // cell_h)
            if score > best.get(key, (0,))[0]:
                best[key] = (score, x, y)
    features = []
    for score, x, y in sorted(best.values(), reverse=True):
        patch = []
        for dy in (-6, -3, 0, 3, 6):
            for dx in (-6, -3, 0, 3, 6):
                patch.append(gray[(y + dy) * width + x + dx])
        mean = sum(patch) / len(patch)
        spread = math.sqrt(
            sum((v - mean) ** 2 for v in patch) / len(patch)) or 1.0
        descriptor = [round((v - mean) / spread, 3) for v in patch]
        i = y * width + x
        features.append({
            "x": x, "y": y, "score": int(score),
            "d": descriptor,
            "c": [pixels[3 * i], pixels[3 * i + 1],
                  pixels[3 * i + 2]],
        })
        if len(features) >= MAX_FEATURES:
            break
    return features

def match_features(first, second, first_bin=None, second_bin=None):
    """Appariements mutuels, helper natif Hamming si disponible."""
    if first_bin and second_bin and os.path.isfile(HELPER) \
            and os.access(HELPER, os.X_OK) \
            and os.path.isfile(first_bin) \
            and os.path.isfile(second_bin):
        try:
            result = subprocess.run(
                [HELPER, "matches", first_bin, second_bin],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=120, text=True)
            if result.returncode == 0:
                matches = []
                for line in result.stdout.splitlines():
                    i, j, dist = line.split()
                    matches.append([int(i), int(j), int(dist)])
                return matches
        except Exception:
            pass
    binary = bool(first and len(first[0]["d"]) == 32
                  and max(first[0]["d"]) > 1)
    xfeat = bool(first and len(first[0]["d"]) == 64)
    def distance(a, b):
        if binary:
            return sum(bin(x ^ y).count("1")
                       for x, y in zip(a["d"], b["d"]))
        if xfeat:
            # Descripteurs quantifiés normalisés : distance
            # cosinus ramenée en millièmes, plus petit = mieux.
            dot = sum(x * y for x, y in zip(a["d"], b["d"]))
            return max(0, 1000 - dot * 1000 // (127 * 127))
        return sum(abs(x - y) for x, y in zip(a["d"], b["d"]))
    limit = 72 if binary else (220 if xfeat else 14)
    def best_for(source, targets):
        out = {}
        for i, a in enumerate(source):
            ranked = []
            for j, b in enumerate(targets):
                if abs(a["x"] - b["x"]) > 240 \
                        or abs(a["y"] - b["y"]) > 150:
                    continue
                ranked.append((distance(a, b), j))
            if not ranked:
                continue
            ranked.sort()
            dist, j = ranked[0]
            second_dist = ranked[1][0] if len(ranked) > 1 else 999
            ratio = 0.90 if xfeat else 0.82
            if dist < limit and dist < ratio * second_dist:
                out[i] = (j, round(dist, 3))
        return out
    forward = best_for(first, second)
    backward = best_for(second, first)
    return [[i, j, dist] for i, (j, dist) in sorted(forward.items())
            if backward.get(j, (None,))[0] == i]

def _normalized(point, focal_factor=1.15):
    focal = FRAME_WIDTH * focal_factor
    return ((point["x"] - FRAME_WIDTH / 2.0) / focal,
            (point["y"] - FRAME_HEIGHT / 2.0) / focal)


def _fundamental(pairs):
    rows = []
    for (x1, y1), (x2, y2) in pairs:
        rows.append([x2 * x1, x2 * y1, x2,
                     y2 * x1, y2 * y1, y2, x1, y1, 1.0])
    ata = [[sum(row[i] * row[j] for row in rows)
            for j in range(9)] for i in range(9)]
    vector = _smallest_eigenvector(ata)
    return [vector[0:3], vector[3:6], vector[6:9]]


def _epipolar_error(fundamental, pair):
    """Erreur de Sampson approchée, invariante à l'échelle de F."""
    (x1, y1), (x2, y2) = pair
    line = _mat_vec(fundamental, [x1, y1, 1.0])
    other = _mat_vec(_transpose(fundamental), [x2, y2, 1.0])
    denom = math.sqrt(line[0] ** 2 + line[1] ** 2
                      + other[0] ** 2 + other[1] ** 2)
    if denom <= 0:
        return 999.0
    return abs(x2 * line[0] + y2 * line[1] + line[2]) / denom


def _triangulate(rotation, translation, p1, p2):
    """Point 3D DLT, caméras [I|0] et [R|t], coordonnées normées."""
    rows = [
        [-1.0, 0.0, p1[0], 0.0],
        [0.0, -1.0, p1[1], 0.0],
    ]
    for axis, coord in ((0, p2[0]), (1, p2[1])):
        row = [coord * rotation[2][k] - rotation[axis][k]
               for k in range(3)]
        row.append(coord * translation[2] - translation[axis])
        rows.append(row)
    ata = [[sum(row[i] * row[j] for row in rows)
            for j in range(4)] for i in range(4)]
    vector = _smallest_eigenvector(ata)
    if abs(vector[3]) < 1e-9:
        return None
    point = [vector[k] / vector[3] for k in range(3)]
    depth2 = sum(rotation[2][k] * point[k]
                 for k in range(3)) + translation[2]
    if point[2] <= 0 or depth2 <= 0:
        return None
    return point


def median_displacement(first, second, matches):
    """Déplacement médian des appariements, en pixels."""
    values = sorted(math.hypot(first[i]["x"] - second[j]["x"],
                               first[i]["y"] - second[j]["y"])
                    for i, j, _d in matches)
    if not values:
        return 0.0
    return values[len(values) // 2]


def _pair_geometry_focal(first, second, matches, focal_factor):
    """Triangulation d'une paire, RANSAC sur la géométrie épipolaire."""
    pairs = []
    for i, j, _dist in matches:
        pairs.append((i, j, _normalized(first[i], focal_factor),
                      _normalized(second[j], focal_factor)))
    if len(pairs) < 24:
        return []
    rng = random.Random(12345 + len(pairs))
    best = None
    for _trial in range(80):
        sample = rng.sample(pairs, min(24, len(pairs)))
        try:
            fundamental = _fundamental(
                [(p[2], p[3]) for p in sample])
        except Exception:
            continue
        inliers = [p for p in pairs
                   if _epipolar_error(fundamental, (p[2], p[3]))
                   < 0.005]
        if best is None or len(inliers) > len(best[1]):
            best = (fundamental, inliers)
    if best is None or len(best[1]) < 20:
        return []
    fundamental = _fundamental([(p[2], p[3]) for p in best[1]])
    inliers = [p for p in pairs
               if _epipolar_error(fundamental, (p[2], p[3]))
               < 0.005]
    if len(inliers) < 20:
        return []
    # Coordonnées normalisées : la matrice estimée est une
    # matrice essentielle approchée. La projeter sur les valeurs
    # singulières (1, 1, 0) avant décomposition donne une vraie
    # rotation et une translation unitaire, au lieu d'une pose
    # déformée par le bruit d'estimation.
    u, _singular, vt = _svd3(fundamental)
    essential = _mat_mul(
        u, _mat_mul([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0],
                     [0.0, 0.0, 0.0]], vt))
    u, _singular, vt = _svd3(essential)
    if _det3(u) < 0:
        u = [[-x for x in row] for row in u]
    if _det3(vt) < 0:
        vt = [[-x for x in row] for row in vt]
    w = [[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]
    rotations = [
        _mat_mul(_mat_mul(u, w), vt),
        _mat_mul(_mat_mul(u, _transpose(w)), vt),
    ]
    translation = [u[0][2], u[1][2], u[2][2]]
    candidates = []
    for rotation in rotations:
        if _det3(rotation) < 0:
            rotation = [[-x for x in row] for row in rotation]
        for sign in (1.0, -1.0):
            t = [sign * x for x in translation]
            points = []
            errors = []
            for i, j, p1, p2 in inliers:
                point = _triangulate(rotation, t, p1, p2)
                if point is None or point[2] >= 30:
                    continue
                # Reprojection dans les deux vues : un point qui
                # ne retombe pas sur ses observations est un faux
                # appariement, pas de la géométrie.
                proj1 = (point[0] / point[2],
                         point[1] / point[2])
                moved = [sum(rotation[a][k] * point[k]
                             for k in range(3)) + t[a]
                         for a in range(3)]
                if moved[2] <= 0:
                    continue
                proj2 = (moved[0] / moved[2], moved[1] / moved[2])
                error = max(
                    math.hypot(proj1[0] - p1[0], proj1[1] - p1[1]),
                    math.hypot(proj2[0] - p2[0], proj2[1] - p2[1]))
                if error > 0.01:
                    continue
                points.append((i, j, point))
                errors.append(error)
            median_error = (sorted(errors)[len(errors) // 2]
                            if errors else 1.0)
            candidates.append((len(points), -median_error, points))
    _count, _neg_error, points = max(candidates)
    if len(points) < 20:
        return []
    return [{"a": i, "b": j,
             "p": [round(v, 5) for v in point],
             "c": first[i]["c"]}
            for i, j, point in points]


def pair_geometry(first, second, matches, focal_factor=None):
    """Meilleure focale plausible, jugée aux points triangulés.

    La focale des métadonnées, quand elle existe, passe en
    premier ; sinon des hypothèses couvrent les champs habituels
    des drones, du grand-angle au téléobjectif léger, et celle
    qui triangule le plus de points cohérents gagne. C'est un
    ajustement frugal, pas une calibration.

    Une paire quasi stationnaire est rejetée d'emblée : sans
    déplacement, il n'y a pas de parallaxe et la triangulation
    inventerait du relief.
    """
    if len(matches) < 24:
        return []
    if median_displacement(first, second, matches) < 2.5:
        return []
    factors = []
    if focal_factor:
        factors.append(focal_factor)
    for factor in (0.67, 0.9, 1.15, 1.45):
        if all(abs(factor - known) > 0.05 for known in factors):
            factors.append(factor)
    best = []
    for factor in factors:
        cloud = _pair_geometry_focal(
            first, second, matches, factor)
        if len(cloud) > len(best):
            best = cloud
    return best


def _align_similarity(source, target):
    """Recalage similitude (échelle, rotation, translation)."""
    if len(source) < 6:
        return None
    cs = [sum(p[k] for p in source) / len(source) for k in range(3)]
    ct = [sum(p[k] for p in target) / len(target) for k in range(3)]
    cov = [[0.0] * 3 for _ in range(3)]
    var = 0.0
    for s, t in zip(source, target):
        ds = [s[k] - cs[k] for k in range(3)]
        dt = [t[k] - ct[k] for k in range(3)]
        var += sum(x * x for x in ds)
        for a in range(3):
            for b in range(3):
                cov[a][b] += dt[a] * ds[b]
    if var <= 0:
        return None
    u, singular, vt = _svd3(cov)
    rotation = _mat_mul(u, vt)
    if _det3(rotation) < 0:
        u = [row[:] for row in u]
        for row in u:
            row[2] = -row[2]
        rotation = _mat_mul(u, vt)
        singular = singular[:2] + [-singular[2]]
    scale = sum(singular) / var
    if not (0.05 < scale < 20):
        return None
    rotated = _mat_vec(rotation, cs)
    shift = [ct[k] - scale * rotated[k] for k in range(3)]
    return scale, rotation, shift


def _apply_similarity(transform, point):
    scale, rotation, shift = transform
    rotated = _mat_vec(rotation, point)
    return [scale * rotated[k] + shift[k] for k in range(3)]



def build_tracks(matches_by_pair):
    """Pistes multi-vues : union-find sur les appariements.

    Chaque appariement relie deux observations du même point
    physique ; les composantes connexes sont les pistes. Une
    piste vue par trois images ou plus contraint la géométrie
    bien mieux qu'une paire isolée. Rend {(image, point): piste}.
    """
    parent = {}

    def find(node):
        parent.setdefault(node, node)
        root = node
        while parent[root] != root:
            root = parent[root]
        while parent[node] != root:
            parent[node], node = root, parent[node]
        return root

    for (index, offset), matches in (matches_by_pair or {}).items():
        for i, j, _dist in matches:
            a, b = find((index, i)), find((index + offset, j))
            if a != b:
                parent[b] = a
    return {node: find(node) for node in list(parent)}


def _robust_mean(points):
    """Moyenne après rejet des points loin de la médiane."""
    if not points:
        return None
    median = [sorted(p[k] for p in points)[len(points) // 2]
              for k in range(3)]
    kept = [p for p in points
            if math.sqrt(sum((p[k] - median[k]) ** 2
                             for k in range(3))) < 0.5]
    if not kept:
        kept = points
    return [sum(p[k] for p in kept) / len(kept) for k in range(3)]


def merge_pairs_detailed(pair_clouds, frame_count,
                         matches_by_pair=None):
    """Fusion par pistes et ajustement épars alterné.

    Enregistrement séquentiel d'abord : chaque paire est recalée
    par similitude sur les pistes déjà placées. Puis ajustement
    épars léger, trois tours : les points de piste deviennent la
    moyenne robuste de leurs observations transformées, et chaque
    paire est recalée sur ses pistes. C'est l'équivalent frugal
    d'un ajustement de faisceaux sur les similitudes de paires ;
    il limite la dérive d'échelle sans solveur complet.

    Rend (points, paires_enregistrées, transforms, pistes) où
    transforms associe (image, décalage) à sa similitude et
    pistes associe chaque piste à son point global.
    """
    clouds = []
    for item_cloud in pair_clouds:
        if isinstance(item_cloud, tuple):
            clouds.append(item_cloud)
        else:
            clouds.append((pair_clouds.index(item_cloud), 2,
                           item_cloud))
    tracks = build_tracks(matches_by_pair)

    def track_of(frame, feature):
        return tracks.get((frame, feature), (frame, feature))

    placed = {}
    transforms = {}
    observations = []  # (clé paire, piste, point local, couleur)
    for index, offset, cloud in clouds:
        if not cloud:
            continue
        key = (index, offset)
        if not placed:
            transforms[key] = (1.0,
                               [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0],
                                [0.0, 0.0, 1.0]], [0.0, 0.0, 0.0])
        else:
            source, target = [], []
            for item in cloud:
                known = placed.get(track_of(index, item["a"]))
                if known is not None:
                    source.append(item["p"])
                    target.append(known)
            transform = _align_similarity(source, target)
            if transform is None:
                continue
            kept_source, kept_target = [], []
            for src, dst in zip(source, target):
                moved = _apply_similarity(transform, src)
                error = math.sqrt(sum((moved[k] - dst[k]) ** 2
                                      for k in range(3)))
                if error < 0.35:
                    kept_source.append(src)
                    kept_target.append(dst)
            refined = _align_similarity(kept_source, kept_target)
            if refined is not None:
                transform = refined
            transforms[key] = transform
        transform = transforms[key]
        for item in cloud:
            moved = _apply_similarity(transform, item["p"])
            if not all(abs(v) < 60 for v in moved):
                continue
            track = track_of(index, item["a"])
            observations.append((key, track, item["p"],
                                 item["c"]))
            placed.setdefault(track, moved)
    if not transforms:
        return [], 0, {}, {}
    # Ajustement épars alterné : points de piste, puis paires.
    for _tour in range(3):
        by_track = {}
        for key, track, local, _color in observations:
            moved = _apply_similarity(transforms[key], local)
            if all(abs(v) < 60 for v in moved):
                by_track.setdefault(track, []).append(moved)
        for track, points in by_track.items():
            mean = _robust_mean(points)
            if mean is not None:
                placed[track] = mean
        by_pair = {}
        for key, track, local, _color in observations:
            if track in placed:
                by_pair.setdefault(key, []).append(
                    (local, placed[track]))
        for key, pairs in by_pair.items():
            if len(pairs) < 6:
                continue
            transform = _align_similarity(
                [src for src, _dst in pairs],
                [dst for _src, dst in pairs])
            if transform is not None:
                transforms[key] = transform
    # Point final par piste, couleur moyenne de ses observations.
    by_track = {}
    colors = {}
    for key, track, local, color in observations:
        moved = _apply_similarity(transforms[key], local)
        if not all(abs(v) < 60 for v in moved):
            continue
        by_track.setdefault(track, []).append(moved)
        bucket = colors.setdefault(track, [0, 0, 0, 0])
        for k in range(3):
            bucket[k] += color[k]
        bucket[3] += 1
    points = []
    track_points = {}
    for track, candidates in by_track.items():
        mean = _robust_mean(candidates)
        if mean is None:
            continue
        track_points[track] = mean
        bucket = colors[track]
        points.append((mean,
                       [int(bucket[k] / bucket[3])
                        for k in range(3)]))
    # Déduplication par voxel : couverture gardée, bruit calmé,
    # fichier borné.
    voxels = {}
    for point, color in points:
        key = tuple(int(round(v / 0.05)) for v in point)
        bucket = voxels.setdefault(key, [0.0, 0.0, 0.0, 0, 0, 0, 0])
        for k in range(3):
            bucket[k] += point[k]
            bucket[3 + k] += color[k]
        bucket[6] += 1
    averaged = [
        ([bucket[k] / bucket[6] for k in range(3)],
         [int(bucket[3 + k] / bucket[6]) for k in range(3)])
        for bucket in voxels.values()]
    return averaged, len(transforms), transforms, track_points


def merge_pairs(pair_clouds, frame_count, matches_by_pair=None):
    """Fusion des nuages de paires, interface historique."""
    points, registered, _transforms, _tracks = \
        merge_pairs_detailed(pair_clouds, frame_count,
                             matches_by_pair)
    return points, registered



def _run_midas(frame_path):
    """Profondeur inverse MiDaS normalisée 0..1, ou None.

    L'image 640x360 est réduite en 256x256 en écrasant le
    rapport d'aspect, comme le script officiel du modèle ; le
    binaire natif rend la carte 256x256 en entiers 16 bits.
    """
    model = ensure_ai_model("midas")
    if not model or not os.path.isfile(DETECTOR) \
            or not os.access(DETECTOR, os.X_OK):
        return None
    width, height, pixels = _read_ppm(frame_path)
    if (width, height) != (FRAME_WIDTH, FRAME_HEIGHT):
        return None
    side = 256
    raw = bytearray(side * side * 3)
    for y in range(side):
        src_y = min(height - 1, int((y + 0.5) * height / side))
        for x in range(side):
            src_x = min(width - 1, int((x + 0.5) * width / side))
            src = (src_y * width + src_x) * 3
            dst = (y * side + x) * 3
            raw[dst:dst + 3] = pixels[src:src + 3]
    try:
        result = subprocess.run(
            [DETECTOR, model, "256", "256", "0.5", "midas"],
            input=bytes(raw), stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return None
    data = result.stdout or b""
    if result.returncode != 0 or len(data) < 10 \
            or data[:6] != b"DV3DD1":
        return None
    import struct
    map_w, map_h = struct.unpack_from("<HH", data, 6)
    if (map_w, map_h) != (side, side) \
            or len(data) != 10 + map_w * map_h * 2:
        return None
    values = struct.unpack_from("<%dH" % (map_w * map_h), data, 10)
    return [[values[y * map_w + x] / 65535.0
             for x in range(map_w)] for y in range(map_h)]


def _depth_at(depth, x, y):
    """Profondeur inverse normalisée au point image (x, y)."""
    map_h = len(depth)
    map_w = len(depth[0]) if map_h else 0
    if not map_w:
        return 0.0
    gx = min(map_w - 1, max(0, int(x * map_w / FRAME_WIDTH)))
    gy = min(map_h - 1, max(0, int(y * map_h / FRAME_HEIGHT)))
    return depth[gy][gx]


def _fit_inverse_depth(anchors):
    """Ajustement robuste 1/Z = a * profondeur + b, ou None.

    Ancres : (profondeur MiDaS normalisée, 1/Z triangulé).
    Moindres carrés, rejet des résidus aberrants, second
    ajustement. Sans pente positive nette, pas de densification :
    mieux vaut un nuage épars juste qu'un relief inventé.
    """
    if len(anchors) < 20:
        return None

    def fit(points):
        n = len(points)
        sx = sum(p[0] for p in points)
        sy = sum(p[1] for p in points)
        sxx = sum(p[0] ** 2 for p in points)
        sxy = sum(p[0] * p[1] for p in points)
        denom = n * sxx - sx * sx
        if abs(denom) < 1e-12:
            return None
        a = (n * sxy - sx * sy) / denom
        b = (sy - a * sx) / n
        return a, b

    fitted = fit(anchors)
    if fitted is None:
        return None
    a, b = fitted
    residuals = sorted(abs(y - (a * x + b)) for x, y in anchors)
    mad = residuals[len(residuals) // 2] or 1e-6
    kept = [(x, y) for x, y in anchors
            if abs(y - (a * x + b)) < 4.0 * mad + 0.01]
    if len(kept) < 20:
        kept = anchors
    if len(kept) >= 20:
        fitted = fit(kept) or fitted
        a, b = fitted
    if a <= 0.05:
        return None
    # Corrélation minimale : un ancrage faible produirait un
    # relief plausible mais faux, autant sauter la densification.
    mean_x = sum(x for x, _y in kept) / len(kept)
    mean_y = sum(y for _x, y in kept) / len(kept)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in kept)
    var_x = sum((x - mean_x) ** 2 for x, _y in kept)
    var_y = sum((y - mean_y) ** 2 for _x, y in kept)
    if var_x <= 0 or var_y <= 0 \
            or cov / math.sqrt(var_x * var_y) < 0.35:
        return None
    return a, b


def densify_pair(video, instant, spacing, cloud, features,
                 transform, focal_factor, frame=None):
    """Points denses d'une image clé, ancrés sur sa paire.

    La caméra de la première image de la paire est à l'origine du
    repère local : la profondeur MiDaS, ancrée sur les points
    triangulés, est rétroprojetée puis portée dans le repère
    global par la similitude de la paire. Rend [] si le modèle
    ou l'ancrage ne suit pas.
    """
    frame = frame or os.path.join(
        os.path.dirname(os.path.abspath(video)),
        ".model3d-dense-frame.ppm")
    try:
        if _extract_sharpest_frame(video, instant, spacing,
                                   frame) is None:
            return []
        depth = _run_midas(frame)
        if depth is None:
            return []
        anchors = []
        depths_z = []
        for item in cloud:
            feature = features[item["a"]] \
                if item["a"] < len(features) else None
            if feature is None or item["p"][2] <= 0:
                continue
            anchors.append((_depth_at(depth, feature["x"],
                                      feature["y"]),
                            1.0 / item["p"][2]))
            depths_z.append(item["p"][2])
        fitted = _fit_inverse_depth(anchors)
        if fitted is None:
            return []
        a, b = fitted
        depths_z.sort()
        z_low = depths_z[len(depths_z) // 10] * 0.5
        z_high = depths_z[(9 * len(depths_z)) // 10] * 2.0
        _w, _h, pixels = _read_ppm(frame)
        focal = FRAME_WIDTH * (focal_factor or 1.15)
        grid_w, grid_h = DENSE_GRID
        points = []
        for gy in range(grid_h):
            y = (gy + 0.5) * FRAME_HEIGHT / grid_h
            for gx in range(grid_w):
                x = (gx + 0.5) * FRAME_WIDTH / grid_w
                inv_z = a * _depth_at(depth, x, y) + b
                if inv_z <= 0:
                    continue
                z = 1.0 / inv_z
                if not (z_low <= z <= z_high):
                    continue
                local = [(x - FRAME_WIDTH / 2.0) / focal * z,
                         (y - FRAME_HEIGHT / 2.0) / focal * z, z]
                moved = _apply_similarity(transform, local)
                if not all(abs(v) < 60 for v in moved):
                    continue
                i = (int(y) * FRAME_WIDTH + int(x)) * 3
                points.append(
                    ([round(v, 5) for v in moved],
                     [pixels[i], pixels[i + 1], pixels[i + 2]]))
        return points
    except Exception:
        return []
    finally:
        try:
            os.unlink(frame)
        except OSError:
            pass


def export_ply(name, points):
    """PLY ASCII borné, écriture atomique, plafond vérifié."""
    if len(points) > MAX_POINTS:
        step = len(points) / float(MAX_POINTS)
        points = [points[int(i * step)] for i in range(MAX_POINTS)]
    lines = [
        "ply",
        "format ascii 1.0",
        "comment droneviewer post-production 3D, nuage de points",
        "element vertex %d" % len(points),
        "property float x",
        "property float y",
        "property float z",
        "property uchar red",
        "property uchar green",
        "property uchar blue",
        "end_header",
    ]
    for point, color in points:
        lines.append("%.5f %.5f %.5f %d %d %d" % (
            point[0], point[1], point[2],
            int(color[0]), int(color[1]), int(color[2])))
    text = "\n".join(lines) + "\n"
    if len(text.encode()) > MAX_MODEL_BYTES:
        raise ValueError("modèle trop gros")
    target = model_path(name)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)
    return len(points), os.path.getsize(target)


def _load_features(directory, index):
    binary = os.path.join(directory, "features-%03d.bin" % index)
    if os.path.isfile(binary):
        return _read_binary_features(binary), binary
    legacy = os.path.join(directory,
                          "features-%03d.json.gz" % index)
    return _load_gzip_json(legacy, []), None


def run_one_pass(name, entry, should_stop):
    """Une sous-étape du chantier, reprise exacte après pause.

    should_stop() rend une raison d'activité : la passe s'arrête
    avant la sous-étape suivante, checkpoint déjà écrit. Rend
    (état, raison) ; lève ValueError si le modèle est impossible.
    """
    ok, reason = disk_status(name)
    if not ok:
        entry["model3d"] = dict(entry.get("model3d") or {},
                                status="blocked", error=reason)
        return "blocked", reason
    directory = work_dir(name)
    os.makedirs(directory, exist_ok=True)
    checkpoint = load_checkpoint(name)
    video = os.path.join(MEDIA, name)
    if checkpoint.get("times") \
            and int(checkpoint.get("version", 0)) < 3 \
            and checkpoint.get("stage") != "export":
        # Chantier d'avant les améliorations 3D (XFeat, netteté,
        # pistes, densification) : repartir proprement plutôt que
        # mélanger anciens points et nouveau frontal. Aucun
        # modèle validé n'est concerné, la file ne sert que les
        # vidéos candidates.
        log(name, "chantier 3D ancien format, recalcul complet")
        for filename in os.listdir(directory):
            try:
                os.unlink(os.path.join(directory, filename))
            except OSError:
                pass
        checkpoint = {}
    if not checkpoint.get("times"):
        duration = video_duration(video)
        checkpoint = {
            "version": 3, "name": name,
            "duration": duration,
            "budget": frame_budget(duration),
            "times": frame_times(duration),
            "actual_times": [],
            "focal_factor": focal_factor_from_metadata(video),
            "stage": "frames", "done": 0,
            "started_at": int(time.time()),
        }
    if checkpoint.get("stage", "frames") == "frames" \
            and _trim_times_to_duration(
                checkpoint, video_duration(video)):
        log(name, "chantier 3D ramené à la durée vidéo :",
            checkpoint["duration"], "s,",
            len(checkpoint["times"]), "images")
    times = checkpoint["times"]
    count = len(times)
    pairs = [(i, offset) for offset in pair_offsets(times)
             for i in range(count - offset)]
    stage = checkpoint.get("stage", "frames")
    done = int(checkpoint.get("done", 0))

    def save(stage_name, done_count, percent=None):
        checkpoint["stage"] = stage_name
        checkpoint["done"] = done_count
        checkpoint["updated_at"] = int(time.time())
        _save_json(os.path.join(directory, "checkpoint.json"),
                   checkpoint)
        total = {"frames": count, "features": count,
                 "matches": max(1, len(pairs)),
                 "geometry": max(1, len(pairs)),
                 "dense": DENSE_KEYFRAMES + 1,
                 "export": 1}[stage_name]
        entry["model3d"] = {
            "status": "running", "stage": stage_name,
            "done": done_count, "total": total,
            "percent": (_percent(stage_name, done_count, total)
                        if percent is None else percent),
            "updated_at": int(time.time()),
        }

    reason = should_stop()
    if reason:
        save(stage, done)
        return "paused", reason

    if stage == "frames":
        if done >= count:
            save("features", 0)
            return "running", ""
        target = os.path.join(directory, "frame-%03d.ppm" % done)
        binary = os.path.join(directory,
                              "features-%03d.bin" % done)
        # Image extraite, points calculés, image supprimée dans la
        # même sous-étape : le chantier ne stocke jamais toutes
        # les images, une seule à la fois.
        legacy = os.path.join(directory,
                              "features-%03d.json.gz" % done)
        if not os.path.isfile(binary) \
                and not os.path.isfile(legacy):
            if not os.path.isfile(target):
                spacing = (times[1] - times[0]) if count > 1 else 0
                moment = _extract_sharpest_frame(
                    video, times[done], spacing, target)
                if moment is None:
                    raise ValueError("image %d illisible" % done)
                actual = checkpoint.setdefault("actual_times", [])
                while len(actual) <= done:
                    actual.append(None)
                actual[done] = moment
            features = extract_features(target, binary)
            if not os.path.isfile(binary):
                _save_gzip_json(
                    os.path.join(directory,
                                 "features-%03d.json.gz" % done),
                    features)
        try:
            os.unlink(target)
        except OSError:
            pass
        save("frames", done + 1)
        return "running", ""

    if stage == "features":
        if done >= count:
            save("matches", 0)
            return "running", ""
        binary = os.path.join(directory,
                              "features-%03d.bin" % done)
        legacy = os.path.join(directory,
                              "features-%03d.json.gz" % done)
        if not os.path.isfile(binary) \
                and not os.path.isfile(legacy):
            # Reprise d'un chantier interrompu entre extraction et
            # points : refaire cette seule image.
            frame = os.path.join(directory,
                                 "frame-%03d.ppm" % done)
            spacing = (times[1] - times[0]) if count > 1 else 0
            if _extract_sharpest_frame(
                    video, times[done], spacing, frame) is None:
                raise ValueError("image %d illisible" % done)
            features = extract_features(frame, binary)
            if not os.path.isfile(binary):
                _save_gzip_json(legacy, features)
            try:
                os.unlink(frame)
            except OSError:
                pass
        save("features", done + 1)
        return "running", ""

    if stage == "matches":
        if done >= len(pairs):
            save("geometry", 0)
            return "running", ""
        index, offset = pairs[done]
        target = os.path.join(
            directory,
            "matches-%03d-%d.json.gz" % (index, offset))
        if not os.path.isfile(target):
            first, first_bin = _load_features(directory, index)
            second, second_bin = _load_features(
                directory, index + offset)
            _save_gzip_json(target, match_features(
                first, second, first_bin, second_bin))
        save("matches", done + 1)
        return "running", ""

    if stage == "geometry":
        if done >= len(pairs):
            save("dense", 0)
            return "running", ""
        index, offset = pairs[done]
        target = os.path.join(
            directory, "pair-%03d-%d.json.gz" % (index, offset))
        if not os.path.isfile(target):
            first, _bin = _load_features(directory, index)
            second, _bin = _load_features(directory, index + offset)
            matches = _load_gzip_json(os.path.join(
                directory,
                "matches-%03d-%d.json.gz" % (index, offset)), [])
            _save_gzip_json(target, pair_geometry(
                first, second, matches,
                checkpoint.get("focal_factor")))
        save("geometry", done + 1)
        return "running", ""

    if stage == "dense":
        plan_path = os.path.join(directory, "dense-plan.json.gz")
        if done == 0 or not os.path.isfile(plan_path):
            clouds, matches_by_pair = [], {}
            for index, offset in pairs:
                clouds.append((index, offset, _load_gzip_json(
                    os.path.join(
                        directory,
                        "pair-%03d-%d.json.gz" % (index, offset)),
                    [])))
                matches_by_pair[(index, offset)] = \
                    _load_gzip_json(os.path.join(
                        directory,
                        "matches-%03d-%d.json.gz" % (index, offset)),
                        [])
            _points, _registered, transforms, _tracks = \
                merge_pairs_detailed(clouds, count, matches_by_pair)
            keys = sorted(transforms)
            if len(keys) > DENSE_KEYFRAMES:
                step = len(keys) / float(DENSE_KEYFRAMES)
                keys = [keys[int(i * step)]
                        for i in range(DENSE_KEYFRAMES)]
            plan = [{"index": index, "offset": offset,
                     "transform": transforms[(index, offset)]}
                    for index, offset in keys]
            _save_gzip_json(plan_path, plan)
            save("dense", 1)
            return "running", ""
        plan = _load_gzip_json(plan_path, [])
        if done > len(plan):
            save("export", 0)
            return "running", ""
        item = plan[done - 1]
        index, offset = item["index"], item["offset"]
        target = os.path.join(directory,
                              "dense-%02d.json.gz" % (done - 1))
        if not os.path.isfile(target):
            cloud = _load_gzip_json(os.path.join(
                directory,
                "pair-%03d-%d.json.gz" % (index, offset)), [])
            features, _bin = _load_features(directory, index)
            spacing = (times[1] - times[0]) if count > 1 else 0
            transform = item["transform"]
            transform = (transform[0], transform[1], transform[2])
            dense = densify_pair(
                video, times[index], spacing, cloud, features,
                transform, checkpoint.get("focal_factor"),
                frame=os.path.join(directory, "dense-frame.ppm"))
            _save_gzip_json(target, dense)
            log(name, "densification", done, "/", len(plan),
                len(dense), "points")
        save("dense", done + 1)
        return "running", ""

    if stage == "export":
        clouds, matches_by_pair = [], {}
        for index, offset in pairs:
            clouds.append((index, offset, _load_gzip_json(
                os.path.join(
                    directory,
                    "pair-%03d-%d.json.gz" % (index, offset)),
                [])))
            matches_by_pair[(index, offset)] = _load_gzip_json(
                os.path.join(
                    directory,
                    "matches-%03d-%d.json.gz" % (index, offset)),
                [])
        points, registered, _transforms, _tracks = \
            merge_pairs_detailed(clouds, count, matches_by_pair)
        dense_points = []
        for slot in range(DENSE_KEYFRAMES):
            dense_points.extend(_load_gzip_json(os.path.join(
                directory, "dense-%02d.json.gz" % slot), []))
        points = points + [(item[0], item[1])
                           for item in dense_points]
        if len(points) < 80 or registered < 2:
            raise ValueError(
                "parallaxe insuffisante (%d points, %d paires)"
                % (len(points), registered))
        # Recentrer et borner l'étendue pour l'affichage.
        center = [sorted(p[0][k] for p in points)[len(points) // 2]
                  for k in range(3)]
        points = [([p[0][k] - center[k] for k in range(3)], p[1])
                  for p in points
                  if all(abs(p[0][k] - center[k]) < 25
                         for k in range(3))]
        if len(points) < 80:
            raise ValueError("nuage trop dispersé")
        count_points, size = export_ply(name, points)
        shutil.rmtree(directory, ignore_errors=True)
        entry["model3d"] = {
            "status": "ready", "percent": 100,
            "points": count_points, "bytes": size,
            "pairs": registered, "frames": count,
            "dense_points": len(dense_points),
            "focal_factor": checkpoint.get("focal_factor"),
            "finished_at": int(time.time()),
        }
        log(name, "modèle 3D prêt :", count_points, "points,",
            registered, "paires,", size, "octets")
        return "ready", ""

    raise ValueError("passe inconnue %s" % stage)


def apply_action(name, entry, action):
    """Valider, supprimer pour recalculer, invalider sans recalcul."""
    name = os.path.basename(name)
    if action == "validate":
        if not os.path.isfile(model_path(name)):
            raise ValueError("aucun modèle à valider")
        model = dict(entry.get("model3d") or {})
        model.update(status="validated", percent=100,
                     validated_at=int(time.time()))
        entry["model3d"] = model
    elif action == "delete":
        # Suppression en vue d'un recalcul : modèle et chantier
        # partent, la vidéo redevient candidate, plus anciennes
        # d'abord comme les autres.
        for path in (model_path(name),):
            try:
                os.unlink(path)
            except OSError:
                pass
        shutil.rmtree(work_dir(name), ignore_errors=True)
        entry["model3d"] = {"status": "waiting", "percent": 0}
    elif action == "invalidate":
        # Invalidation : fichier supprimé et pierre tombale, la
        # post-production ne recalculera pas ce modèle.
        try:
            os.unlink(model_path(name))
        except OSError:
            pass
        shutil.rmtree(work_dir(name), ignore_errors=True)
        entry["model3d"] = {"status": "invalidated", "percent": 0,
                            "invalidated_at": int(time.time())}
    else:
        raise ValueError("action inconnue")
    return entry["model3d"]


def viewer_html(name, entry, disabled=False):
    """Restitution Three.js, menu labellisé de décision."""
    model = (entry or {}).get("model3d") or {}
    status = model.get("status") or "waiting"
    quoted = html.escape(name, quote=True)
    labels = {"ready": "prêt à valider", "validated": "validé",
              "invalidated": "invalidé, sans recalcul",
              "running": "calcul en cours",
              "waiting": "en attente", "failed": "échec",
              "blocked": "en pause disque"}
    if disabled:
        labels[status] = "désactivé pour cette vidéo"
    has_model = os.path.isfile(model_path(name))
    return """<!doctype html><html lang="fr"><head>
<meta charset="utf-8"><meta name="viewport"
content="width=device-width,initial-scale=1">
<title>Modèle 3D — %(name)s</title>
<style>
*{box-sizing:border-box}body{margin:0;font-family:system-ui,
-apple-system,'Segoe UI',Roboto,sans-serif;background:#0b0f14;
color:#eef4f9}header{display:flex;gap:.6rem;align-items:center;
flex-wrap:wrap;padding:.8rem 1rem;background:#121c26;
border-bottom:1px solid #22344a}h1{font-size:1.05rem;margin:0
auto 0 0;overflow-wrap:anywhere}.state{color:#9fb6c9}
#scene{position:relative;height:calc(100vh - 8.5rem);
min-height:20rem;touch-action:none}
#scene canvas{display:block;touch-action:none}
.zoom{position:absolute;right:.8rem;bottom:.8rem;z-index:2;
display:flex;gap:.5rem}
.layers{position:absolute;left:.8rem;top:.8rem;z-index:2;
display:flex;gap:.4rem;flex-wrap:wrap}
.layers button{min-height:2.5rem;padding:.45rem .8rem;
border-radius:999px;border:1px solid #2c4258;
background:rgba(18,28,38,.9);color:#9fb6c9;font:inherit;
font-weight:700;cursor:pointer}
.layers button[aria-pressed="true"]{color:#eef4f9;
border-color:#2f9e44;background:rgba(20,83,45,.92)}
.zoom button{width:2.75rem;height:2.75rem;border-radius:50%%;
border:1px solid #2c4258;background:rgba(18,28,38,.9);
color:#eef4f9;font:inherit;font-size:1.4rem;font-weight:700;
cursor:pointer}
.menu{display:flex;gap:.6rem;flex-wrap:wrap;padding:.8rem 1rem;
background:#121c26;border-top:1px solid #22344a}
.menu button,.menu a{display:inline-flex;align-items:center;gap:.45rem;
min-height:2.75rem;padding:.55rem .95rem;border-radius:999px;
border:1px solid #2c4258;background:#1c2a38;color:#eef4f9;
font:inherit;font-weight:700;text-decoration:none;cursor:pointer}
.menu .validate{border-color:#166534;color:#86efac}
.menu .delete{border-color:#92600a;color:#fcd34d}
.menu .invalidate{border-color:#7f2d2d;color:#fca5a5}
.hint{padding:0 1rem .8rem;color:#9fb6c9;background:#121c26;margin:0}
</style></head><body>
<header><h1>Modèle 3D · %(name)s</h1>
<span class="state">%(label)s%(points)s</span></header>
<div id="scene" aria-label="Nuage de points et modèle 3D">
<div class="layers" role="group" aria-label="Affichage 3D">
<button type="button" id="show-cloud" aria-pressed="true">
Nuage de points</button>
<button type="button" id="show-mesh" aria-pressed="true">
Modèle 3D</button></div>
<div class="zoom"><button type="button" id="zoom-out"
aria-label="Zoom arrière">−</button>
<button type="button" id="zoom-in"
aria-label="Zoom avant">+</button></div></div>
<nav class="menu" aria-label="Décision sur le modèle">
<form method="post" action="/media/model3d-action">
<input type="hidden" name="name" value="%(quoted)s">
<button class="validate" name="action" value="validate"
%(validate_disabled)s>✓ Valider le modèle</button></form>
<form method="post" action="/media/model3d-action"
onsubmit="return confirm('Supprimer ce modèle et le recalculer en post-production ?')">
<input type="hidden" name="name" value="%(quoted)s">
<button class="delete" name="action" value="delete">
↻ Supprimer et recalculer</button></form>
<form method="post" action="/media/model3d-action"
onsubmit="return confirm('Invalider ce modèle ? Le fichier 3D sera supprimé et ne sera pas recalculé.')">
<input type="hidden" name="name" value="%(quoted)s">
<button class="invalidate" name="action" value="invalidate">
⊘ Invalider sans recalcul</button></form>
<a href="/media">← Galerie</a></nav>
<p class="hint">Glisser pour tourner, pincer, molette ou boutons
+ et − pour zoomer.
Nuage de points et maillage de surface dérivé du nuage, calculés sur la carte. Boutons Nuage de points et Modèle 3D pour afficher l'un, l'autre ou les deux.</p>
<script src="/media/three.min.js"></script>
<script>
(function(){
  var box=document.getElementById('scene');
  var scene=new THREE.Scene();scene.background=new THREE.Color(0x0b0f14);
  var camera=new THREE.PerspectiveCamera(55,
    box.clientWidth/Math.max(1,box.clientHeight),0.01,200);
  camera.position.set(0,-6,4);
  var renderer=new THREE.WebGLRenderer({antialias:true});
  renderer.setSize(box.clientWidth,box.clientHeight);
  box.appendChild(renderer.domElement);
  var group=new THREE.Group();scene.add(group);
  // Sous le portail, l'admin vit sous /admin : l'URL du fichier
  // doit suivre le prefixe reel, sinon le portail public repond
  // une redirection HTML et le nuage reste noir et vide.
  var mediaBase=location.pathname.indexOf('/admin')===0
    ?'/admin/media':'/media';
  function buildMesh(pos,col,radius){
    var sizes=[80,56,40,28];
    for(var si=0;si<sizes.length;si++){
      var n=sizes[si],cells={},minX=1e9,maxX=-1e9,minY=1e9,maxY=-1e9;
      for(var i=0;i<pos.length;i+=3){
        if(pos[i]<minX)minX=pos[i];if(pos[i]>maxX)maxX=pos[i];
        if(pos[i+1]<minY)minY=pos[i+1];
        if(pos[i+1]>maxY)maxY=pos[i+1];
      }
      var span=Math.max(maxX-minX,maxY-minY,1e-6);
      for(var j=0;j<pos.length;j+=3){
        var cx=Math.min(n-1,Math.floor((pos[j]-minX)/span*n));
        var cy=Math.min(n-1,Math.floor((pos[j+1]-minY)/span*n));
        var key=cx+','+cy,cell=cells[key];
        if(!cell)cell=cells[key]={x:0,y:0,z:0,r:0,g:0,b:0,k:0};
        cell.x+=pos[j];cell.y+=pos[j+1];cell.z+=pos[j+2];
        cell.r+=col[j];cell.g+=col[j+1];cell.b+=col[j+2];cell.k++;
      }
      Object.keys(cells).forEach(function(key){
        var c=cells[key];
        c.x/=c.k;c.y/=c.k;c.z/=c.k;c.r/=c.k;c.g/=c.k;c.b/=c.k;
      });
      var mp=[],mc=[],limit=radius*0.35;
      function tri(a,b,c){
        if(!a||!b||!c)return;
        var zs=[a.z,b.z,c.z];
        if(Math.max.apply(null,zs)-Math.min.apply(null,zs)>limit)
          return;
        [a,b,c].forEach(function(v){
          mp.push(v.x,v.y,v.z);mc.push(v.r,v.g,v.b);
        });
      }
      for(var x=0;x<n-1;x++)for(var y=0;y<n-1;y++){
        var a=cells[x+','+y],b=cells[(x+1)+','+y];
        var c=cells[x+','+(y+1)],d=cells[(x+1)+','+(y+1)];
        tri(a,b,d);tri(a,d,c);
      }
      if(mp.length>=900||si===sizes.length-1){
        if(!mp.length)return null;
        var g=new THREE.BufferGeometry();
        g.setAttribute('position',
          new THREE.Float32BufferAttribute(mp,3));
        g.setAttribute('color',
          new THREE.Float32BufferAttribute(mc,3));
        g.computeVertexNormals();
        return new THREE.Mesh(g,new THREE.MeshBasicMaterial({
          vertexColors:true,side:THREE.DoubleSide,
          transparent:true,opacity:0.92}));
      }
    }
    return null;
  }
  var showCloud=true,showMesh=true;
  function applyLayers(){
    if(window.__cloudPoints)
      window.__cloudPoints.visible=showCloud;
    if(window.__cloudMesh)window.__cloudMesh.visible=showMesh;
    document.getElementById('show-cloud')
      .setAttribute('aria-pressed',showCloud?'true':'false');
    document.getElementById('show-mesh')
      .setAttribute('aria-pressed',showMesh?'true':'false');
  }
  document.querySelector('.layers').addEventListener(
    'pointerdown',function(e){e.stopPropagation();});
  document.getElementById('show-cloud').addEventListener(
    'click',function(){showCloud=!showCloud;applyLayers();});
  document.getElementById('show-mesh').addEventListener(
    'click',function(){showMesh=!showMesh;applyLayers();});
  fetch(mediaBase+'/model3d-file/%(quoted_url)s')
  .then(function(r){
    if(!r.ok)throw new Error('absent');return r.text();
  }).then(function(text){
    var lines=text.split('\\n'),start=lines.indexOf('end_header');
    if(start<0)throw new Error('format');
    var pos=[],col=[];
    for(var i=start+1;i<lines.length;i++){
      var p=lines[i].trim().split(/\\s+/);if(p.length<6)continue;
      var x=+p[0],y=+p[1],z=+p[2];
      if(!isFinite(x)||!isFinite(y)||!isFinite(z))continue;
      pos.push(x,y,z);
      col.push(p[3]/255,p[4]/255,p[5]/255);
    }
    if(!pos.length)throw new Error('vide');
    var geo=new THREE.BufferGeometry();
    geo.setAttribute('position',
      new THREE.Float32BufferAttribute(pos,3));
    geo.setAttribute('color',
      new THREE.Float32BufferAttribute(col,3));
    geo.computeBoundingBox();
    var ctr=new THREE.Vector3();
    geo.boundingBox.getCenter(ctr);
    for(var ci=0;ci<pos.length;ci+=3){
      pos[ci]-=ctr.x;pos[ci+1]-=ctr.y;pos[ci+2]-=ctr.z;
    }
    geo.center();
    geo.computeBoundingSphere();
    cloudRadius=geo.boundingSphere?geo.boundingSphere.radius:1;
    if(!isFinite(cloudRadius)||cloudRadius<=0)cloudRadius=1;
    var points=new THREE.Points(geo,new THREE.PointsMaterial({
      size:Math.max(0.02,cloudRadius/160),vertexColors:true}));
    group.add(points);
    window.__cloudPoints=points;
    // Maillage de surface derive du nuage, cote navigateur :
    // les modeles deja calcules s'affichent sans recalcul, et
    // la carte ne depense rien. Grille XY, hauteur moyenne par
    // cellule, triangles entre cellules voisines dont les
    // hauteurs restent compatibles (pas de falaise inventee).
    var mesh=buildMesh(pos,col,cloudRadius);
    if(mesh){group.add(mesh);window.__cloudMesh=mesh;}
    applyLayers();
    // Bornes relatives a la taille reelle du nuage : des bornes
    // fixes empechaient de zoomer sur un nuage tres grand ou
    // tres petit.
    dist=Math.max(2,cloudRadius*2.1);
    minDist=Math.max(0.05,cloudRadius*0.12);
    maxDist=Math.max(60,cloudRadius*8);
    place();
  }).catch(function(){
    box.innerHTML='<p style="padding:1rem">Aucun modèle 3D '+
      'disponible pour cette vidéo.</p>';
  });
  var drag=null,theta=0,phi=0.7,dist=8;
  var cloudRadius=1,minDist=0.2,maxDist=60;
  var pointers={},pinchDist=null;
  function zoomBy(factor){
    if(!isFinite(factor)||factor<=0)return;
    dist=Math.max(minDist,Math.min(maxDist,dist*factor));
    place();
  }
  document.querySelector('.zoom').addEventListener(
    'pointerdown',function(e){e.stopPropagation();});
  document.getElementById('zoom-in').addEventListener(
    'click',function(){zoomBy(0.75);});
  document.getElementById('zoom-out').addEventListener(
    'click',function(){zoomBy(1.33);});
  function place(){
    var r=dist;
    camera.position.set(r*Math.sin(phi)*Math.sin(theta),
      -r*Math.sin(phi)*Math.cos(theta),r*Math.cos(phi));
    camera.lookAt(0,0,0);
  }
  function pointerGap(){
    var ids=Object.keys(pointers);
    if(ids.length<2)return null;
    var a=pointers[ids[0]],b=pointers[ids[1]];
    return Math.hypot(a.x-b.x,a.y-b.y);
  }
  box.addEventListener('pointerdown',function(e){
    pointers[e.pointerId]={x:e.clientX,y:e.clientY};
    try{box.setPointerCapture(e.pointerId);}catch(err){}
    if(Object.keys(pointers).length>=2){
      pinchDist=pointerGap();drag=null;
    }else{
      drag={x:e.clientX,y:e.clientY};
    }
  });
  box.addEventListener('pointermove',function(e){
    if(!pointers[e.pointerId])return;
    pointers[e.pointerId]={x:e.clientX,y:e.clientY};
    if(Object.keys(pointers).length>=2){
      var gap=pointerGap();
      if(pinchDist&&gap)zoomBy(pinchDist/gap);
      pinchDist=gap;
      return;
    }
    if(!drag)return;
    theta-=(e.clientX-drag.x)*0.008;
    phi=Math.max(0.08,Math.min(2.8,phi-(e.clientY-drag.y)*0.008));
    drag={x:e.clientX,y:e.clientY};place();
  });
  function pointerEnd(e){
    delete pointers[e.pointerId];
    pinchDist=null;
    var ids=Object.keys(pointers);
    // Reprendre la rotation depuis le doigt restant, sans saut.
    drag=ids.length?pointers[ids[0]]:null;
  }
  box.addEventListener('pointerup',pointerEnd);
  box.addEventListener('pointercancel',pointerEnd);
  box.addEventListener('wheel',function(e){
    e.preventDefault();
    // deltaMode : 0 pixel, 1 ligne, 2 page selon le navigateur.
    var step=e.deltaY*(e.deltaMode===1?33:
      e.deltaMode===2?box.clientHeight:1);
    zoomBy(Math.exp(Math.max(-1,Math.min(1,step*0.0015))));
  },{passive:false});
  window.addEventListener('resize',function(){
    camera.aspect=box.clientWidth/Math.max(1,box.clientHeight);
    camera.updateProjectionMatrix();
    renderer.setSize(box.clientWidth,box.clientHeight);
  });
  (function animate(){
    requestAnimationFrame(animate);
    if(!drag&&!pinchDist)group.rotation.z+=0.0006;
    renderer.render(scene,camera);
  })();
})();
</script></body></html>""" % {
        "name": html.escape(name),
        "quoted": quoted,
        "quoted_url": html.escape(
            __import__("urllib.parse", fromlist=["quote"]).quote(name),
            quote=True),
        "label": labels.get(status, status),
        "points": (" · %d points" % model["points"]
                   if model.get("points") else ""),
        "validate_disabled": "" if has_model else "disabled",
    }
