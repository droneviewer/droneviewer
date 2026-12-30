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

Le frontal (coins FAST multi-échelle, descripteurs BRIEF binaires,
appariements Hamming) tourne dans un petit binaire C générique
optimisé pour le processeur (NEON sur Cortex-A7), avec repli
Python pur si le binaire est absent ou d'une autre architecture.
Le GPU Mali-400 (OpenGL ES 2.0, sans calcul général) n'est pas
utilisé : il ne peut ni apparier ni trianguler. Une profondeur
monoculaire IA (MiDaS/Depth Anything) a été écartée à ce stade :
80 à 100 Mio de modèle, mémoire d'inférence au-delà du plafond du
service et profondeur seulement relative, pour un gain de densité
sans gain de géométrie ; la géométrie vient de la parallaxe réelle.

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
import html
import json
import math
import os
import random
import shutil
import subprocess
import time

import dvconfig

CONF = dvconfig.CONF
MEDIA = CONF["DV_MEDIA_DIR"]
WORK_ROOT = os.path.join(MEDIA, ".model3d")
FRAME_WIDTH = 640
FRAME_HEIGHT = 360
# Plafond relevé à la demande d'Iztoo le 2026-12-30 : jusqu'à
# 384 images par vidéo, soit quatre fois le plafond initial de
# 96, pour un traitement de l'ordre de six heures par vidéo en
# veille utile plutôt qu'une à deux heures. L'échantillonnage
# monte à quatre images par seconde sur les vidéos courtes pour
# que le plafond soit réellement atteint dès environ 96 s.
MAX_FRAMES = 384
FRAME_INTERVAL = 0.25
MIN_FRAMES = 12
MAX_FEATURES = 900
HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "model3d-helper-armhf")
# Bases temporelles des paires, en secondes : l'échantillonnage
# plus dense ne doit pas réduire la parallaxe, les décalages en
# images sont donc recalculés depuis l'espacement réel.
PAIR_BASELINES = (1.25, 2.5)
MAX_POINTS = 60000
# Chantier relevé avec le plafond d'images : les points de
# 384 images pèsent environ 17 Mio à eux seuls.
MAX_WORK_BYTES = 64 * 1024 * 1024
MAX_MODEL_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MIN_FREE_BYTES = 1024 * 1024 * 1024
STAGES = ("frames", "features", "matches", "geometry", "export")
STAGE_LABELS = {
    "frames": "extraction des images",
    "features": "points caractéristiques",
    "matches": "appariements",
    "geometry": "géométrie par paires",
    "export": "fusion et export du modèle",
}
# Poids de chaque passe dans la progression affichée.
STAGE_WEIGHTS = {"frames": 10, "features": 25, "matches": 25,
                 "geometry": 30, "export": 10}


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


def progress(name, entry):
    """Progression 3D d'une vidéo pour la galerie admin."""
    model = (entry or {}).get("model3d") or {}
    status = model.get("status") or "waiting"
    if status == "validated":
        return {"percent": 100, "status": status,
                "label": "Modèle 3D : validé · 100 %"}
    if status == "ready":
        return {"percent": 100, "status": status,
                "label": "Modèle 3D : prêt à valider · 100 %"}
    if status == "invalidated":
        return {"percent": 0, "status": status,
                "label": "Modèle 3D : invalidé, sans recalcul"}
    if status == "failed":
        return {"percent": 0, "status": status,
                "label": "Modèle 3D : échec, %s"
                         % (model.get("error") or "géométrie pauvre")}
    if status == "blocked":
        return {"percent": int(model.get("percent", 0)),
                "status": status,
                "label": "Modèle 3D : en pause, %s"
                         % (model.get("error") or "disque")}
    if status == "running":
        percent = int(model.get("percent", 0))
        stage = STAGE_LABELS.get(model.get("stage"), "calcul")
        return {"percent": percent, "status": status,
                "label": "Modèle 3D : %d %% · %s"
                         % (percent, stage)}
    return {"percent": 0, "status": "waiting",
            "label": "Modèle 3D : en attente des sous-titres"}


def _percent(stage, done, total):
    base = 0
    for item in STAGES:
        if item == stage:
            break
        base += STAGE_WEIGHTS[item]
    fraction = (done / total) if total else 0
    return min(99, int(base + STAGE_WEIGHTS[stage] * fraction))


def video_duration(path):
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration", "-of", "csv=p=0", path],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=20)
        return float(out.stdout.decode().strip())
    except Exception:
        return 0.0


def frame_times(duration):
    if duration <= 0:
        return [float(i) for i in range(MIN_FRAMES)]
    count = int(max(MIN_FRAMES,
                    min(MAX_FRAMES,
                        duration / FRAME_INTERVAL)))
    if count == 1:
        return [0.0]
    span = max(0.0, duration - 0.5)
    return [round(span * i / (count - 1), 3)
            for i in range(count)]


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
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-threads", "1",
         "-filter_threads", "1", "-ss", "%.3f" % instant,
         "-i", video, "-frames:v", "1",
         "-vf", "scale=%d:%d" % (FRAME_WIDTH, FRAME_HEIGHT),
         "-y", tmp],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=60)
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


def _read_binary_features(path):
    """Lit le format binaire du helper C, descripteurs BRIEF."""
    import struct
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 10 or data[:6] != b"DV3DF1":
        raise ValueError("points illisibles")
    count = struct.unpack_from("<I", data, 6)[0]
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


def extract_features(path, binary_path=None):
    """Points FAST/BRIEF par le helper natif, repli Python pur.

    Le helper C est le chemin normal : multi-échelle, descripteurs
    binaires, quelques dizaines de millisecondes par image là où
    Python prend des secondes. Sans binaire utilisable, le repli
    garde la fonctionnalité, plus lente et moins dense.
    """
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
    def distance(a, b):
        if binary:
            return sum(bin(x ^ y).count("1")
                       for x, y in zip(a["d"], b["d"]))
        return sum(abs(x - y) for x, y in zip(a["d"], b["d"]))
    limit = 72 if binary else 14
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
            if dist < limit and dist < 0.82 * second_dist:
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
    u, _singular, vt = _svd3(fundamental)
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
            for i, j, p1, p2 in inliers:
                point = _triangulate(rotation, t, p1, p2)
                if point is not None and point[2] < 30:
                    points.append((i, j, point))
            candidates.append(points)
    points = max(candidates, key=len)
    if len(points) < 20:
        return []
    # Reprojection : un point qui ne retombe pas sur ses deux
    # observations est un faux appariement, pas de la géométrie.
    rotation = None
    out = []
    for i, j, point in points:
        if point[2] <= 0:
            continue
        proj = (point[0] / point[2], point[1] / point[2])
        obs = _normalized(first[i], focal_factor)
        if math.hypot(proj[0] - obs[0],
                      proj[1] - obs[1]) > 0.01:
            continue
        color = first[i]["c"]
        out.append({"a": i, "b": j,
                    "p": [round(v, 5) for v in point],
                    "c": color})
    return out


def pair_geometry(first, second, matches):
    """Meilleure focale plausible, jugée aux points triangulés.

    La focale réelle du flux n'est pas connue de la carte : trois
    hypothèses couvrent les champs habituels, celle qui triangule
    le plus de points cohérents gagne. C'est un ajustement
    frugal, pas une calibration.
    """
    best = []
    for factor in (1.15, 0.9, 1.45):
        cloud = _pair_geometry_focal(
            first, second, matches, factor)
        if len(cloud) > len(best):
            best = cloud
        if len(best) >= 60:
            break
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


def merge_pairs(pair_clouds, frame_count):
    """Fusion des nuages de paires dans un repère commun.

    La première paire fixe le repère. Chaque paire suivante est
    recalée sur les points déjà placés de son image de départ,
    avec rejet des points aberrants, puis ses nouveaux points
    rejoignent le nuage. Échec de recalage : paire ignorée, le
    modèle garde ce qui est sûr.
    """
    placed = {}
    points = []
    registered = 0
    for item_cloud in pair_clouds:
        if isinstance(item_cloud, tuple):
            index, offset, cloud = item_cloud
        else:
            index, offset, cloud = pair_clouds.index(item_cloud), 2, item_cloud
        if not cloud:
            continue
        if not placed:
            for item in cloud:
                key = (index, item["a"])
                placed[key] = item["p"]
                points.append((item["p"], item["c"]))
                placed[(index + offset, item["b"])] = item["p"]
            registered += 1
            continue
        source, target = [], []
        for item in cloud:
            known = placed.get((index, item["a"]))
            if known is not None:
                source.append(item["p"])
                target.append(known)
        transform = _align_similarity(source, target)
        if transform is None:
            continue
        # Second recalage sans les aberrants du premier.
        kept_source, kept_target = [], []
        for s, t in zip(source, target):
            moved = _apply_similarity(transform, s)
            error = math.sqrt(sum((moved[k] - t[k]) ** 2
                                  for k in range(3)))
            if error < 0.35:
                kept_source.append(s)
                kept_target.append(t)
        refined = _align_similarity(kept_source, kept_target)
        if refined is not None:
            transform = refined
        added = 0
        for item in cloud:
            moved = _apply_similarity(transform, item["p"])
            if not all(abs(v) < 60 for v in moved):
                continue
            placed[(index, item["a"])] = moved
            placed[(index + offset, item["b"])] = moved
            points.append((moved, item["c"]))
            added += 1
        if added:
            registered += 1
    # Déduplication par voxel : les paires recouvrantes voient le
    # même point plusieurs fois, la moyenne calme le bruit et le
    # fichier reste borné sans perdre la couverture.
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
    return averaged, registered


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
    if not checkpoint.get("times"):
        checkpoint = {
            "version": 2, "name": name,
            "times": frame_times(video_duration(video)),
            "stage": "frames", "done": 0, "started_at": int(time.time()),
        }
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
                if not _extract_frame(video, times[done], target):
                    raise ValueError("image %d illisible" % done)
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
            if not _extract_frame(video, times[done], frame):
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
            save("export", 0)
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
            _save_gzip_json(target,
                            pair_geometry(first, second, matches))
        save("geometry", done + 1)
        return "running", ""

    if stage == "export":
        clouds = []
        for index, offset in pairs:
            clouds.append((index, offset, _load_gzip_json(
                os.path.join(
                    directory,
                    "pair-%03d-%d.json.gz" % (index, offset)),
                [])))
        points, registered = merge_pairs(clouds, count)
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


def viewer_html(name, entry):
    """Restitution Three.js, menu labellisé de décision."""
    model = (entry or {}).get("model3d") or {}
    status = model.get("status") or "waiting"
    quoted = html.escape(name, quote=True)
    labels = {"ready": "prêt à valider", "validated": "validé",
              "invalidated": "invalidé, sans recalcul",
              "running": "calcul en cours",
              "waiting": "en attente", "failed": "échec",
              "blocked": "en pause disque"}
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
#scene{height:calc(100vh - 8.5rem);min-height:20rem;touch-action:none}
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
<div id="scene" aria-label="Nuage de points 3D"></div>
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
<p class="hint">Glisser pour tourner, pincer ou molette pour zoomer.
Nuage de points expérimental calculé sur la carte, pas un maillage.</p>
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
  fetch('/media/model3d-file/%(quoted_url)s').then(function(r){
    if(!r.ok)throw new Error('absent');return r.text();
  }).then(function(text){
    var lines=text.split('\\n'),start=lines.indexOf('end_header');
    var pos=[],col=[];
    for(var i=start+1;i<lines.length;i++){
      var p=lines[i].trim().split(/\\s+/);if(p.length<6)continue;
      pos.push(+p[0],+p[1],+p[2]);
      col.push(p[3]/255,p[4]/255,p[5]/255);
    }
    var geo=new THREE.BufferGeometry();
    geo.setAttribute('position',
      new THREE.Float32BufferAttribute(pos,3));
    geo.setAttribute('color',
      new THREE.Float32BufferAttribute(col,3));
    geo.computeBoundingSphere();
    var radius=geo.boundingSphere?geo.boundingSphere.radius:1;
    var points=new THREE.Points(geo,new THREE.PointsMaterial({
      size:Math.max(0.012,radius/220),vertexColors:true}));
    group.add(points);
    camera.position.set(0,-radius*1.7,radius*1.15);
    camera.lookAt(0,0,0);
  }).catch(function(){
    box.innerHTML='<p style="padding:1rem">Aucun modèle 3D '+
      'disponible pour cette vidéo.</p>';
  });
  var drag=null,theta=0,phi=0.7,dist=8;
  function place(){
    var r=dist;
    camera.position.set(r*Math.sin(phi)*Math.sin(theta),
      -r*Math.sin(phi)*Math.cos(theta),r*Math.cos(phi));
    camera.lookAt(0,0,0);
  }
  box.addEventListener('pointerdown',function(e){
    drag={x:e.clientX,y:e.clientY};box.setPointerCapture(e.pointerId);
  });
  box.addEventListener('pointermove',function(e){
    if(!drag)return;
    theta-=(e.clientX-drag.x)*0.008;
    phi=Math.max(0.08,Math.min(2.8,phi-(e.clientY-drag.y)*0.008));
    drag={x:e.clientX,y:e.clientY};place();
  });
  box.addEventListener('pointerup',function(){drag=null;});
  box.addEventListener('wheel',function(e){
    e.preventDefault();
    dist=Math.max(1.2,Math.min(60,dist*(e.deltaY>0?1.12:0.89)));
    place();
  },{passive:false});
  window.addEventListener('resize',function(){
    camera.aspect=box.clientWidth/Math.max(1,box.clientHeight);
    camera.updateProjectionMatrix();
    renderer.setSize(box.clientWidth,box.clientHeight);
  });
  (function animate(){
    requestAnimationFrame(animate);
    if(!drag)group.rotation.z+=0.0006;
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
