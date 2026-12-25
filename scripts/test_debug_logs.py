#!/usr/bin/env python3
"""Régression : la case Debug doit persister et afficher le bouton.

L'administration écrit DV_DEBUG_LOGS="1" suivi d'un commentaire.
Admin et portail doivent relire cette ligne exactement comme le
chargeur de configuration, sinon la case se décoche au rechargement
et le bouton public ne paraît jamais.
"""
import os
import sys
import tempfile

sys.path.insert(0, "roles/app/files")
import dvconfig


def check(value):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "droneviewer.conf")
        with open(path, "w") as f:
            f.write('DV_AUTRE="x" # ligne a conserver\n')
            f.write(
                'DV_DEBUG_LOGS="%s" # bouton public Copier les logs : '
                '1 = affiche, 0 = masque (defaut)\n' % value)
        old = dvconfig.CONF.get("DV_OPERATOR_CONF_FILE")
        dvconfig.CONF["DV_OPERATOR_CONF_FILE"] = path
        try:
            return dvconfig.operator_value("DV_DEBUG_LOGS", "0")
        finally:
            if old is None:
                dvconfig.CONF.pop("DV_OPERATOR_CONF_FILE", None)
            else:
                dvconfig.CONF["DV_OPERATOR_CONF_FILE"] = old


assert check("1") == "1"
assert check("0") == "0"

# Les deux consommateurs doivent passer par la lecture commune,
# pour que l'état coché et le bouton public ne divergent plus.
for path in ("roles/app/files/admin.py",
             "roles/app/files/portal.py"):
    source = open(path).read()
    assert 'dvconfig.operator_value(\n        "DV_DEBUG_LOGS"' in source, path
    assert 'raw.split("=", 1)[1].strip().strip' not in source, path

print("debug persistant, bouton public : OK")
