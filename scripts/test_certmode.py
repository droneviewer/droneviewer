#!/usr/bin/env python3
"""Choix certificat : none, auto-signe local, standard en attente.
Aucun domaine ni certificat personnel, tout en repertoire jetable."""
import os
import sys
import tempfile

sys.path.insert(0, "roles/app/files")
import certmode

tmp = tempfile.mkdtemp(prefix="dv-cert-test-")
certmode.CONF.update({
    "DV_OPERATOR_CONF_FILE": tmp + "/droneviewer.conf",
    "DV_CERT_MODE": "none",
    "DV_CERT_SELF_FILE": tmp + "/selfsigned-cert.pem",
    "DV_CERT_SELF_KEY_FILE": tmp + "/selfsigned-key.pem",
    "DV_CERT_FILE": tmp + "/cert.pem",
    "DV_CERT_KEY_FILE": tmp + "/cert-key.pem",
    "DV_LOCAL_HOSTNAME": "droneviewer.local",
    "DV_AP_IP": "192.168.4.1",
    "DV_HTTPS_PORT": "8443",
})

# Defaut : pas de certificat, situation actuelle.
assert certmode.mode() == "none"
ctx, state = certmode.https_context()
assert ctx is None and "HTTP local" in state, state

# Auto-signe : genere localement, cle 600, contexte TLS charge.
ok, message = certmode.ensure_selfsigned()
assert ok, message
assert os.path.isfile(tmp + "/selfsigned-cert.pem")
assert oct(os.stat(tmp + "/selfsigned-key.pem").st_mode)[-3:] == "600"
certmode.save_mode("selfsigned")
assert certmode.mode() == "selfsigned"
ctx, state = certmode.https_context()
assert ctx is not None and "auto-signé" in state, state
# Deuxieme generation : deja present, pas de remplacement.
ok, message = certmode.ensure_selfsigned()
assert ok and "déjà" in message, message

# Standard : choix present, synchro inactive, HTTPS en attente
# tant qu'aucun certificat n'est depose par l'operateur.
certmode.save_mode("standard")
assert certmode.mode() == "standard"
ctx, state = certmode.https_context()
assert ctx is None and "à prévoir" in state, state

# Retour none, persistance relue depuis le fichier operateur.
certmode.save_mode("none")
assert certmode.mode() == "none"
assert "DV_CERT_MODE" in open(tmp + "/droneviewer.conf").read()

print("certificat : 3 modes OK, auto-signe local, standard en attente")
