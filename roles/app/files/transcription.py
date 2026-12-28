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
# Même sobriété qu'en post-production : une mention image live
# dure quatre secondes au plus, porte trois étiquettes au plus,
# et la suivante attend deux secondes de silence.
IMAGE_CUE_MAX_SECONDS = 4.0
IMAGE_CUE_GAP_SECONDS = 2.0
MAX_IMAGE_LABELS = 3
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


def _image_labels(text):
    match = re.match(r"\[image : (.+)\]$", str(text or "").strip())
    if not match:
        return []
    labels = []
    for label in match.group(1).split(","):
        label = label.strip()
        if label and label not in labels:
            labels.append(label)
    return labels


def _image_text(labels):
    return "[image : %s]" % ", ".join(labels[:MAX_IMAGE_LABELS])


def append_image_cue(start, end, text, now=None):
    """Mention d'image live, même file que la parole spectateur.

    L'analyse live réémet la même scène à chaque échantillon :
    sans déduplication, le segment fermé portait la même mention
    en continu. Un doublon qui recouvre la mention précédente ou
    tombe dans son silence est absorbé ; une étiquette nouvelle
    fusionne dans la mention en cours ou attend son tour.
    """
    now = time.time() if now is None else float(now)
    labels = _image_labels(clean_text(text))
    if not labels:
        return False
    start = float(start)
    end = min(max(float(end), start + 0.5),
              start + IMAGE_CUE_MAX_SECONDS)
    with _lock:
        cues = [c for c in _read_cues() if c["end"] >= now - KEEP_SEC]
        previous = None
        for cue in cues:
            if _image_labels(cue["text"]) \
                    and cue["start"] <= start \
                    and (previous is None
                         or cue["start"] >= previous["start"]):
                previous = cue
        if previous is not None \
                and start < previous["end"] + IMAGE_CUE_GAP_SECONDS:
            known = _image_labels(previous["text"])
            if set(labels) <= set(known):
                return False
            if start < previous["end"]:
                for label in labels:
                    if label not in known \
                            and len(known) < MAX_IMAGE_LABELS:
                        known.append(label)
                previous["text"] = _image_text(known)
                previous["end"] = min(
                    previous["start"] + IMAGE_CUE_MAX_SECONDS,
                    max(previous["end"], end))
                _write_cues(cues)
                return True
            start = previous["end"] + IMAGE_CUE_GAP_SECONDS
            end = min(max(end, start + 2.0),
                      start + IMAGE_CUE_MAX_SECONDS)
        cues.append({"start": start, "end": end,
                     "text": _image_text(labels)})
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
        labels = _image_labels(cue["text"])
        if labels:
            cue = dict(cue)
            cue["end"] = min(cue["end"],
                             cue["start"] + IMAGE_CUE_MAX_SECONDS)
            cue["text"] = _image_text(labels)
            previous = next(
                (c for c in reversed(kept)
                 if _image_labels(c["text"])), None)
            if previous is not None \
                    and cue["start"] < previous["end"] \
                    + IMAGE_CUE_GAP_SECONDS:
                known = _image_labels(previous["text"])
                if set(labels) <= set(known):
                    continue
                if cue["start"] < previous["end"]:
                    for label in labels:
                        if label not in known \
                                and len(known) < MAX_IMAGE_LABELS:
                            known.append(label)
                    previous["text"] = _image_text(known)
                    previous["end"] = min(
                        previous["start"] + IMAGE_CUE_MAX_SECONDS,
                        max(previous["end"], cue["end"]))
                    continue
                cue["start"] = previous["end"] + IMAGE_CUE_GAP_SECONDS
                cue["end"] = min(max(cue["end"], cue["start"] + 2.0),
                                 cue["start"]
                                 + IMAGE_CUE_MAX_SECONDS)
            kept.append(cue)
            continue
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
