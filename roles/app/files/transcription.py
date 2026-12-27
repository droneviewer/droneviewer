#!/usr/bin/env python3
"""Transcription deportee aux navigateurs spectateurs volontaires.

Le navigateur compatible recoit la piste audio du flux WebRTC et
la donne a SpeechRecognition.start(audioTrack) : ce n'est jamais
le microphone du spectateur. Les phrases finales reviennent par
lots JSON bornes, comme les journaux debug, et sont gardees en
memoire volatile (/run) le temps que l'enregistreur ferme le
segment et fusionne toutes les transcriptions recues dans
l'unique fichier WebVTT du segment, avec le contexte teletext
dans les silences. Aucune adresse, aucun identifiant spectateur
n'est conserve : seulement debut, fin et texte, plafonnes.
"""
import json
import os
import re
import threading
import time
import unicodedata

import dvconfig

CONF = dvconfig.CONF
STORE = CONF["DV_RUN_DIR"] + "/transcription-cues.jsonl"
RECORDING = CONF["DV_ETC_DIR"] + "/recording.json"
MAX_BATCH = 20
MAX_BYTES = 16384
MAX_TEXT = 300
MAX_CUES = 4000
KEEP_SEC = 2 * 3600
_lock = threading.Lock()


def allowed():
    """L'operateur autorise-t-il la transcription spectateur ?"""
    try:
        with open(RECORDING) as f:
            cfg = json.load(f)
    except Exception:
        return False
    return bool(cfg.get("enabled") and cfg.get("subtitles")
                and cfg.get("transcription_browser"))


def clean_text(text):
    text = unicodedata.normalize("NFC", str(text or ""))
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    # Une phrase ne doit pas pouvoir injecter de fausses cues SRT.
    text = text.replace("-->", "->")
    return text[:MAX_TEXT]


def _read_cues():
    cues = []
    try:
        with open(STORE, encoding="utf-8") as f:
            for line in f:
                try:
                    cue = json.loads(line)
                    cues.append({"start": float(cue["start"]),
                                 "end": float(cue["end"]),
                                 "text": clean_text(cue["text"])})
                except Exception:
                    continue
    except OSError:
        pass
    return [c for c in cues if c["text"]]


def _write_cues(cues):
    os.makedirs(os.path.dirname(STORE), exist_ok=True)
    tmp = STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for cue in cues[-MAX_CUES:]:
            f.write(json.dumps(cue, ensure_ascii=False) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, STORE)


def append_batch(events, now=None):
    """Ajoute un lot borne de phrases finales. (code, resultat)."""
    if not allowed():
        return 403, {"error": "transcription non autorisee"}
    if not isinstance(events, list) or len(events) > MAX_BATCH:
        return 400, {"error": "lot invalide"}
    now = time.time() if now is None else float(now)
    accepted = []
    for event in events:
        if not isinstance(event, dict):
            continue
        try:
            start = float(event["start_ms"]) / 1000.0
            end = float(event["end_ms"]) / 1000.0
        except (KeyError, TypeError, ValueError):
            continue
        text = clean_text(event.get("text"))
        # Horloge spectateur a peu pres juste exigee : hors de
        # dix minutes autour de l'heure de la carte, on refuse
        # plutot que de placer la phrase au mauvais endroit.
        if not text or end < start or end - start > 60:
            continue
        if abs(start - now) > 600 or abs(end - now) > 600:
            continue
        accepted.append({"start": start,
                         "end": max(end, start + 0.5),
                         "text": text})
    with _lock:
        cues = [c for c in _read_cues()
                if c["end"] >= now - KEEP_SEC]
        cues.extend(accepted)
        _write_cues(cues)
    return 200, {"accepted": len(accepted),
                 "server_time_ms": int(now * 1000)}


def append_image_cue(start, end, text, now=None):
    """Mention d'image live, même file que la parole spectateur."""
    now = time.time() if now is None else float(now)
    text = clean_text(text)
    if not text.startswith("[image :"):
        return False
    with _lock:
        cues = [c for c in _read_cues() if c["end"] >= now - KEEP_SEC]
        cues.append({"start": float(start),
                     "end": max(float(end), float(start) + 0.5),
                     "text": text})
        _write_cues(cues)
    return True


def cues_between(start, end):
    """Phrases recues pendant le segment, dedupliquees.

    Plusieurs spectateurs peuvent transcrire la meme phrase :
    a texte egal ou quasi egal dans une fenetre de trois
    secondes, une seule occurrence entre dans le WebVTT unique.
    """
    with _lock:
        cues = _read_cues()
    selected = [c for c in cues
                if c["end"] > start and c["start"] < end]
    selected.sort(key=lambda c: (c["start"], c["end"]))
    kept = []
    for cue in selected:
        key = re.sub(r"[^a-z0-9]+", "",
                     unicodedata.normalize("NFKD", cue["text"])
                     .encode("ascii", "ignore").decode().lower())
        duplicate = False
        for other in kept:
            other_key = re.sub(
                r"[^a-z0-9]+", "",
                unicodedata.normalize("NFKD", other["text"])
                .encode("ascii", "ignore").decode().lower())
            if key and key == other_key and \
                    abs(cue["start"] - other["start"]) <= 3:
                duplicate = True
                break
        if not duplicate:
            kept.append(cue)
    return kept
