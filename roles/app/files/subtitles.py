#!/usr/bin/env python3
"""Priorités des enrichissements dans l'unique fichier WebVTT.

Ordre demandé, du plus fort au plus faible quand deux mentions
se recouvrent :

1. bande-son d'origine de la vidéo, transcrite sur la carte ;
2. commentaires des spectateurs, transcrits par leur navigateur ;
3. métadonnées ponctuelles issues des autres sources ;
4. enrichissement par les modèles d'IA d'image.

Les pages de contexte télétexte en boucle sont le fond du
sous-titre : elles remplissent les silences et s'effacent devant
tout le reste, sinon leur boucle couvrirait toute la vidéo et
aucune mention d'image ne paraîtrait jamais. Une métadonnée
ponctuelle, elle, garde son rang 3 : elle est reconnue à son
identifiant de cue ``metadata-…``.

La bande-son d'origine est reconnue à son identifiant de cue
``audio-…`` : le texte affiché reste la phrase seule, sans
préfixe, et la purge comme la régénération savent la retrouver.
Les anciennes phrases sans identifiant sont des commentaires
spectateurs, les mentions ``[image : …]`` de l'IA d'image, et
les pages de contexte connues du fond télétexte.
"""
import re

# Dernière ligne de l'image, centrée. Pas de pourcentage :
# line:92% désactive l'alignement sur les lignes et certains
# navigateurs rendent alors la cue au milieu ou la rognent.
CUE_SETTINGS = "line:-1 position:50% align:center"

# Rang de priorité : plus petit = plus fort.
PRIORITIES = {
    "audio": 0,
    "spectator": 1,
    "metadata": 2,
    "image": 3,
    "context": 4,
}

# Premières lignes des pages de contexte télétexte de
# l'enregistreur. La page lieu/pseudo a une première ligne libre ;
# elle est reconnue à sa seconde ligne.
_CONTEXT_STARTS = (
    "droneviewer —", "Coordonnées du lieu", "Flux enregistré",
    "Wi-Fi cliente", "point d'accès", "Relais RTMP", "Carte :",
    "Session de vol",
)


def vtt_seconds(text):
    parts = text.strip().split(":")
    try:
        if len(parts) == 3:
            return (int(parts[0]) * 3600 + int(parts[1]) * 60
                    + float(parts[2]))
        return int(parts[0]) * 60 + float(parts[1])
    except ValueError:
        return None


def vtt_time(seconds):
    seconds = max(0.0, float(seconds))
    whole = int(seconds)
    millis = int(round((seconds - whole) * 1000))
    if millis == 1000:
        whole += 1
        millis = 0
    return "%02d:%02d:%02d.%03d" % (
        whole // 3600, (whole // 60) % 60, whole % 60, millis)


def classify(text, identifier=""):
    """Nature d'une cue, pour appliquer les priorités."""
    identifier = str(identifier or "")
    if identifier.startswith("audio-"):
        return "audio"
    if identifier.startswith("metadata-"):
        return "metadata"
    if identifier.startswith("context-"):
        return "context"
    body = str(text or "").strip()
    if body.startswith("[image :"):
        return "image"
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if lines and lines[0].startswith(_CONTEXT_STARTS):
        return "context"
    if len(lines) >= 2 and (lines[1] == "lieu de la session"
                            or lines[1].startswith("avec ")):
        return "context"
    return "spectator"


def make_cue(begin, finish, text, kind=None, identifier=""):
    return {
        "begin": float(begin),
        "finish": float(finish),
        "text": str(text),
        "kind": kind or classify(text, identifier),
        "identifier": str(identifier or ""),
    }


def parse_vtt(vtt_text):
    """Cues d'un WebVTT, identifiants conservés, blocs ignorés."""
    cues = []
    for block in re.split(r"\n\s*\n", str(vtt_text or "").strip()):
        lines = [line for line in block.splitlines() if line.strip()]
        if not lines or lines[0].startswith("WEBVTT"):
            continue
        if lines[0].startswith(("NOTE", "STYLE", "REGION")):
            continue
        timing = next((i for i, line in enumerate(lines)
                       if "-->" in line), None)
        if timing is None:
            continue
        begin_text, finish_text = lines[timing].split("-->", 1)
        begin = vtt_seconds(begin_text)
        finish = vtt_seconds(finish_text.split()[0])
        text = "\n".join(lines[timing + 1:])
        if begin is None or finish is None or finish <= begin \
                or not text.strip():
            continue
        identifier = lines[timing - 1].strip() if timing else ""
        cues.append(make_cue(begin, finish, text,
                             identifier=identifier))
    return cues


def _subtract(pieces, begin, finish):
    """Retire [begin, finish] d'une liste de morceaux."""
    out = []
    for piece_begin, piece_finish in pieces:
        if finish <= piece_begin or begin >= piece_finish:
            out.append([piece_begin, piece_finish])
            continue
        if begin > piece_begin:
            out.append([piece_begin, begin])
        if finish < piece_finish:
            out.append([finish, piece_finish])
    return out


def apply_priorities(cues):
    """Découpe les cues faibles autour des cues plus fortes.

    À rang égal, la première venue garde sa place et la suivante
    est découpée : deux phrases ne se superposent jamais à
    l'écran. Un morceau trop court pour être lu est abandonné.
    """
    ordered = sorted(
        cues,
        key=lambda cue: (PRIORITIES.get(cue["kind"], 1),
                         cue["begin"], -cue["finish"]))
    accepted = []
    for cue in ordered:
        if cue["finish"] <= cue["begin"] or not cue["text"].strip():
            continue
        pieces = [[max(0.0, cue["begin"]), cue["finish"]]]
        for other in accepted:
            pieces = _subtract(pieces, other["begin"], other["finish"])
            if not pieces:
                break
        minimum = 1.0 if cue["kind"] == "image" else 0.5
        for index, (begin, finish) in enumerate(pieces):
            if finish - begin < minimum:
                continue
            piece = dict(cue)
            piece["begin"] = begin
            piece["finish"] = finish
            if index and piece["identifier"]:
                # Identifiant unique par cue, même découpée.
                piece["identifier"] = "%s-%d" % (
                    piece["identifier"], index + 1)
            accepted.append(piece)
    accepted.sort(key=lambda cue: (cue["begin"], cue["finish"],
                                   PRIORITIES.get(cue["kind"], 1)))
    return accepted


def render_vtt(cues):
    out = ["WEBVTT", ""]
    for cue in cues:
        if cue.get("identifier"):
            out.append(cue["identifier"])
        out.append("%s --> %s %s" % (
            vtt_time(cue["begin"]), vtt_time(cue["finish"]),
            CUE_SETTINGS))
        out.append(cue["text"])
        out.append("")
    return "\n".join(out)


def merge_cues(vtt_text, new_cues, replace_kinds=()):
    """Fusionne de nouvelles cues dans un WebVTT existant.

    ``replace_kinds`` retire d'abord les anciennes cues de ces
    natures : régénérer la bande-son ne duplique pas ses phrases.
    Le résultat est canonique : le refusionner sans nouveauté le
    rend à l'identique.
    """
    cues = [cue for cue in parse_vtt(vtt_text)
            if cue["kind"] not in replace_kinds]
    for cue in new_cues:
        if isinstance(cue, dict):
            cues.append(make_cue(
                cue["begin"], cue["finish"], cue["text"],
                kind=cue.get("kind"),
                identifier=cue.get("identifier", "")))
        else:
            begin, finish, text = cue[:3]
            kind = cue[3] if len(cue) > 3 else None
            identifier = cue[4] if len(cue) > 4 else ""
            cues.append(make_cue(begin, finish, text, kind=kind,
                                 identifier=identifier))
    return render_vtt(apply_priorities(cues))
