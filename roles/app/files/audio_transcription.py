#!/usr/bin/env python3
"""Transcription locale de la bande-son d'origine des vidéos.

Moteur Vosk (Apache-2.0) et modèle français léger
``vosk-model-small-fr-0.22`` (Apache-2.0, environ 41 Mio),
téléchargés une fois depuis les sources officielles, empreintes
SHA-256 vérifiées, puis utilisés hors ligne sur la carte. Rien
ne part sur le réseau : ffmpeg extrait la piste audio en
16 kHz mono, le reconnaisseur la lit par morceaux et rend des
phrases horodatées mot à mot.

La transcription tourne dans un processus fils séparé, pour que
la post-production puisse le suspendre dès que l'administration
ou un spectateur a besoin de la carte, comme elle suspend
ffmpeg et le détecteur d'image. Sans piste audio, ou sans
parole reconnue avec assez de confiance, le résultat est
simplement vide : aucune phrase n'est inventée.
"""
import ctypes
import hashlib
import json
import os
import struct
import subprocess
import sys
import urllib.request
import zipfile

import dvconfig

CONF = dvconfig.CONF
MEDIA = CONF["DV_MEDIA_DIR"]
MODEL_DIR = os.path.join(os.path.dirname(MEDIA.rstrip("/")), "models")

MODEL_ID = "vosk-small-fr-0.22"
MODEL_LABEL = "Vosk français léger — bande-son d'origine, sur la carte"
ENGINE = {
    "file": "vosk-linux-armv7l-0.3.45.zip",
    "size": 2382564,
    "sha256": "10b795ae478ef1d530fcbfbbea9ccbbbf3b7e7c244bd5"
              "fd3176f4a6af32f3c8c",
    "url_key": "DV_VOSK_ENGINE_BASE_URL",
    "directory": "vosk-linux-armv7l-0.3.45",
    "library": "libvosk.so",
}
MODEL = {
    "file": "vosk-model-small-fr-0.22.zip",
    "size": 42233323,
    "sha256": "cabf6180e177eb9b3a9a9d43a437bd5e549f3a7d095"
              "25e5d69a3fed787be12ad",
    "url_key": "DV_VOSK_MODEL_BASE_URL",
    "directory": "vosk-model-small-fr-0.22",
}
# Confiance minimale d'un mot, et moyenne minimale d'une phrase :
# le bruit de vent et de moteurs ne doit pas devenir des phrases.
MIN_WORD_CONFIDENCE = 0.45
MIN_CUE_CONFIDENCE = 0.60
MAX_CUE_SECONDS = 7.0
MAX_CUE_CHARS = 84


def log(*a):
    print("droneviewer-audio-transcription:", *a, flush=True)


def _download_verified(spec):
    """Archive officielle présente et vérifiée, chemin rendu."""
    os.makedirs(MODEL_DIR, exist_ok=True)
    path = os.path.join(MODEL_DIR, spec["file"])
    if os.path.isfile(path) and os.path.getsize(path) == spec["size"]:
        digest = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(262144), b""):
                digest.update(chunk)
        if digest.hexdigest() == spec["sha256"]:
            return path
    base = CONF[spec["url_key"]]
    tmp = path + ".tmp"
    digest = hashlib.sha256()
    total = 0
    request = urllib.request.Request(
        base + spec["file"],
        headers={"User-Agent": CONF.get("DV_USER_AGENT",
                                         "droneviewer")})
    with urllib.request.urlopen(request, timeout=120) as resp, \
            open(tmp, "wb") as f:
        while True:
            chunk = resp.read(262144)
            if not chunk:
                break
            total += len(chunk)
            if total > spec["size"]:
                raise ValueError("archive plus grosse qu'annoncé")
            digest.update(chunk)
            f.write(chunk)
        f.flush()
        os.fsync(f.fileno())
    if total != spec["size"] or digest.hexdigest() != spec["sha256"]:
        os.unlink(tmp)
        raise ValueError("empreinte de l'archive différente, refusée")
    os.replace(tmp, path)
    log("archive téléchargée et vérifiée", spec["file"])
    return path


def _extract_safely(archive, directory):
    """Extraction bornée : rien ne sort du répertoire des modèles.

    L'extraction se fait dans un répertoire de passage, renommé
    seulement une fois complète : un arrêt brutal ne laisse pas
    un modèle à moitié extrait passer pour prêt.
    """
    import shutil
    target = os.path.join(MODEL_DIR, directory)
    if os.path.isdir(target):
        return target
    staging = target + ".staging"
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging)
    root = os.path.realpath(staging)
    try:
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                destination = os.path.realpath(
                    os.path.join(staging, member.filename))
                if destination != root and \
                        not destination.startswith(root + os.sep):
                    raise ValueError(
                        "archive hors répertoire, refusée")
                if member.is_dir():
                    os.makedirs(destination, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(destination),
                            exist_ok=True)
                with bundle.open(member) as source, \
                        open(destination, "wb") as out:
                    while True:
                        chunk = source.read(262144)
                        if not chunk:
                            break
                        out.write(chunk)
        extracted = os.path.join(staging, directory)
        if not os.path.isdir(extracted):
            raise ValueError(
                "répertoire attendu absent de l'archive")
        os.replace(extracted, target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return target


def _clear_executable_stack(path):
    """Retire le drapeau pile exécutable de la bibliothèque.

    Le binaire officiel armv7l le porte, et le noyau de la carte
    refuse alors de le charger. Le code n'a pas besoin d'une
    pile exécutable : seul l'en-tête ELF est corrigé, après
    vérification de l'empreinte de l'archive d'origine.
    """
    with open(path, "r+b") as f:
        data = bytearray(f.read())
    if data[:4] != b"\x7fELF" or data[4] != 1:
        raise ValueError("bibliothèque Vosk inattendue")
    phoff, = struct.unpack_from("<I", data, 28)
    entsize, = struct.unpack_from("<H", data, 42)
    count, = struct.unpack_from("<H", data, 44)
    changed = False
    for index in range(count):
        offset = phoff + index * entsize
        kind, = struct.unpack_from("<I", data, offset)
        if kind == 0x6474E551:  # PT_GNU_STACK
            flags, = struct.unpack_from("<I", data, offset + 24)
            if flags & 1:
                struct.pack_into("<I", data, offset + 24, flags & ~1)
                changed = True
    if changed:
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)


def ensure_engine_and_model():
    """(bibliothèque, modèle) prêts, téléchargés une fois."""
    engine_dir = _extract_safely(
        _download_verified(ENGINE), ENGINE["directory"])
    library = os.path.join(engine_dir, ENGINE["library"])
    _clear_executable_stack(library)
    model_dir = _extract_safely(
        _download_verified(MODEL), MODEL["directory"])
    return library, model_dir


def has_audio_track(video):
    """La vidéo porte-t-elle une piste audio ?"""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=index", "-of", "csv=p=0",
             video],
            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return bool(result.stdout.strip())


def cues_from_words(words):
    """Phrases bornées depuis les mots horodatés du moteur.

    Les mots peu sûrs sont écartés, une phrase dont la confiance
    moyenne est faible aussi, et une longue phrase est coupée
    aux frontières de mots pour rester lisible.
    """
    kept = []
    for word in words or []:
        try:
            begin = float(word["start"])
            finish = float(word["end"])
            confidence = float(word.get("conf", 0.0))
        except (KeyError, TypeError, ValueError):
            continue
        text = str(word.get("word") or "").strip()
        if text and finish > begin \
                and confidence >= MIN_WORD_CONFIDENCE:
            kept.append((begin, finish, text, confidence))
    cues = []
    chunk = []

    def flush():
        if not chunk:
            return
        confidence = sum(item[3] for item in chunk) / len(chunk)
        if confidence >= MIN_CUE_CONFIDENCE:
            text = " ".join(item[2] for item in chunk)
            text = text[:1].upper() + text[1:]
            if len(chunk) > 2 and text[-1] not in ".!?…":
                text += "."
            cues.append({
                "begin": chunk[0][0],
                "finish": max(chunk[-1][1], chunk[0][0] + 0.5),
                "text": text,
                "kind": "audio",
                "identifier": "audio-%d" % int(chunk[0][0] * 1000),
                "confidence": round(confidence, 3),
            })
        chunk.clear()

    for item in kept:
        if chunk and (item[1] - chunk[0][0] > MAX_CUE_SECONDS
                      or len(" ".join(x[2] for x in chunk))
                      + len(item[2]) + 1 > MAX_CUE_CHARS
                      or item[0] - chunk[-1][1] > 2.0):
            flush()
        chunk.append(item)
    flush()
    return cues


def _worker(video):
    """Processus fils : ffmpeg + Vosk, phrases en JSON sur stdout."""
    library, model_dir = ensure_engine_and_model()
    lib = ctypes.CDLL(library)
    lib.vosk_set_log_level(-1)
    lib.vosk_model_new.restype = ctypes.c_void_p
    lib.vosk_model_new.argtypes = [ctypes.c_char_p]
    lib.vosk_recognizer_new.restype = ctypes.c_void_p
    lib.vosk_recognizer_new.argtypes = [ctypes.c_void_p,
                                        ctypes.c_float]
    lib.vosk_recognizer_set_words.argtypes = [ctypes.c_void_p,
                                              ctypes.c_int]
    lib.vosk_recognizer_accept_waveform.restype = ctypes.c_int
    lib.vosk_recognizer_accept_waveform.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    lib.vosk_recognizer_result.restype = ctypes.c_char_p
    lib.vosk_recognizer_result.argtypes = [ctypes.c_void_p]
    lib.vosk_recognizer_final_result.restype = ctypes.c_char_p
    lib.vosk_recognizer_final_result.argtypes = [ctypes.c_void_p]
    lib.vosk_recognizer_free.argtypes = [ctypes.c_void_p]
    lib.vosk_model_free.argtypes = [ctypes.c_void_p]
    model = lib.vosk_model_new(model_dir.encode())
    if not model:
        raise RuntimeError("modèle Vosk illisible")
    words = []
    try:
        recognizer = lib.vosk_recognizer_new(model, 16000.0)
        if not recognizer:
            raise RuntimeError("reconnaisseur Vosk impossible")
        try:
            lib.vosk_recognizer_set_words(recognizer, 1)
            extract = subprocess.Popen(
                ["ffmpeg", "-nostdin", "-v", "error", "-threads", "1",
                 "-i", video, "-vn", "-ac", "1", "-ar", "16000",
                 "-f", "s16le", "-"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                while True:
                    # Une demi-seconde d'audio 16 kHz 16 bits mono.
                    data = extract.stdout.read(16000)
                    if not data:
                        break
                    if lib.vosk_recognizer_accept_waveform(
                            recognizer, data, len(data)):
                        result = json.loads(
                            lib.vosk_recognizer_result(
                                recognizer).decode("utf-8"))
                        words.extend(result.get("result") or [])
                result = json.loads(
                    lib.vosk_recognizer_final_result(
                        recognizer).decode("utf-8"))
                words.extend(result.get("result") or [])
            finally:
                try:
                    extract.kill()
                except Exception:
                    pass
                extract.wait(timeout=10)
        finally:
            lib.vosk_recognizer_free(recognizer)
    finally:
        lib.vosk_model_free(model)
    print(json.dumps({"cues": cues_from_words(words)},
                     ensure_ascii=False), flush=True)
    return 0


def transcribe_video(video, watchdog=None):
    """Phrases de la bande-son d'origine, liste éventuellement vide.

    Le travail réel est dans un processus fils que le watchdog
    de post-production peut suspendre : l'administration et les
    spectateurs gardent la priorité, sans perdre la tâche.
    """
    if not has_audio_track(video):
        return []
    ensure_engine_and_model()
    worker = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__),
         "--worker", video],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if watchdog is not None:
        watchdog.add(worker)
    try:
        out, err = worker.communicate()
    finally:
        if watchdog is not None:
            watchdog.remove(worker)
    if worker.returncode != 0:
        raise RuntimeError(
            "transcription bande-son en échec : %s"
            % (err.strip().splitlines() or ["sans détail"])[-1][:200])
    cues = json.loads(out).get("cues") or []
    return [cue for cue in cues
            if cue.get("text") and cue["finish"] > cue["begin"]]


def main(argv):
    if len(argv) == 3 and argv[1] == "--worker":
        return _worker(argv[2])
    raise SystemExit("usage : --worker VIDEO")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
