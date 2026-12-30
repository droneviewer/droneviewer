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
4. fichier .env personnel (voir .env.example, aucune valeur
   versionnee) : DRONEVIEWER_ENV_FILE explicite, sinon .env a
   cote du module, a la racine du depot, dans le repertoire
   courant ou /etc/droneviewer/.env sur la carte ;
5. variable d'environnement DRONEVIEWER_CONF (fichier explicite),
   puis chaque variable d'environnement DV_* surcharge sa cle.

Les valeurs vides du .env sont ignorees : copier .env.example
sans le remplir ne change rien. Les cles DRONEVIEWER_* du .env
sont aussi exposees dans os.environ (sans ecraser le processus)
pour le serveur social et les services qui les lisent ainsi.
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
    return value.split(" #", 1)[0].strip().strip('\"').strip("'")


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


def _env_candidates():
    explicit = os.environ.get("DRONEVIEWER_ENV_FILE")
    if explicit:
        return [explicit]
    return [
        os.path.join(_HERE, ".env"),
        os.path.join(_HERE, "..", "..", "..", ".env"),
        os.path.join(_HERE, "..", ".env"),
        os.path.join(os.getcwd(), ".env"),
        "/etc/droneviewer/.env",
    ]


def _read_env(path, values):
    """Lit un .env personnel ; valeurs vides ignorees."""
    try:
        with open(path) as f:
            lines = f.readlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = _parse_value(value)
        if not key or not value:
            continue
        values[key] = value
        if key.startswith(("DV_", "DRONEVIEWER_")):
            os.environ.setdefault(key, value)


def load():
    """Toutes les cles DV_* connues, surcharges comprises."""
    values = {}
    for path in _CANDIDATES:
        _read(path, values)
    for path in _env_candidates():
        _read_env(path, values)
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
