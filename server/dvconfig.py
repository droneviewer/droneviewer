#!/usr/bin/env python3
"""Lecture de la configuration unique droneviewer.

Toutes les URL et les parametres partages vivent dans
config/droneviewer.conf du depot, installe sur la carte en
/usr/local/lib/droneviewer/droneviewer.conf. L'operateur peut
surcharger chaque cle dans /etc/droneviewer/droneviewer.conf,
jamais ecrase par une mise a jour. Aucun secret dans ces fichiers.

Ordre de lecture, du plus faible au plus fort :
1. droneviewer.conf a cote de ce module (valeurs de la version,
   ou copie deployee a cote de server.py pour le serveur social) ;
2. ../../config/droneviewer.conf (arbre du depot, developpement) ;
3. /etc/droneviewer/droneviewer.conf (surcharges operateur) ;
4. variable d'environnement DRONEVIEWER_CONF (fichier explicite),
   puis chaque variable d'environnement DV_* surcharge sa cle.
"""
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_CANDIDATES = [
    os.path.join(_HERE, "droneviewer.conf"),
    os.path.join(_HERE, "..", "..", "..", "config", "droneviewer.conf"),
    os.path.join(_HERE, "..", "config", "droneviewer.conf"),
    "/etc/droneviewer/droneviewer.conf",
]


def _parse_value(value):
    """Valeur de configuration sans commentaire ni guillemets.

    L'administration écrit par exemple :
    DV_ADMIN_EXPOSE_PORT="1" # acces admin...
    Le commentaire fait partie du format et doit donc être retiré
    avant de comparer la valeur, sinon "1" n'est jamais reconnu.
    """
    return value.split(" #", 1)[0].strip().strip('"')


def _read(path, values):
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                values[key.strip()] = _parse_value(value)
    except OSError:
        pass


def operator_value(key, default=None):
    """Relit une clé dans la surcharge opérateur, sans redémarrage.

    Retourne default si le fichier ou la clé est absent. La dernière
    occurrence gagne, comme lors du chargement initial.
    """
    path = CONF.get("DV_OPERATOR_CONF_FILE",
                    "/etc/droneviewer/droneviewer.conf")
    values = {}
    _read(path, values)
    return values.get(key, default)


def load():
    """Toutes les cles DV_* connues, surcharges comprises."""
    values = {}
    for path in _CANDIDATES:
        _read(path, values)
    explicit = os.environ.get("DRONEVIEWER_CONF")
    if explicit:
        _read(explicit, values)
    for key, value in os.environ.items():
        if key.startswith("DV_"):
            values[key] = value
    return values


CONF = load()


def get(key, default=""):
    return CONF.get(key, default)


def get_int(key, default=0):
    try:
        return int(CONF.get(key, default))
    except (TypeError, ValueError):
        return default


def fill(key, **fields):
    """Valeur gabarit {nom} remplacee par les champs fournis."""
    return get(key).format(**fields)
