#!/usr/bin/env python3
"""HTTPS provisionne d'avance quel que soit le choix coche.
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

# Defaut none : HTTPS ecoute quand meme, provisionne d'avance,
# seul le lien propose depend du choix.
assert certmode.mode() == "none"
ctx, state = certmode.https_context()
assert ctx is not None and "provisionné" in state, state
assert os.path.isfile(tmp + "/selfsigned-cert.pem")
assert oct(os.stat(tmp + "/selfsigned-key.pem").st_mode)[-3:] == "600"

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

# Standard : choix grise coming soon, refuse a l'enregistrement,
# l'ecoute HTTPS reste sur l'auto-signe provisionne.
certmode.save_mode("standard")
assert certmode.mode() == "standard"
ctx, state = certmode.https_context()
assert ctx is not None and "provisionné" in state, state

# Retour none, persistance relue depuis le fichier operateur.
certmode.save_mode("none")
assert certmode.mode() == "none"
assert "DV_CERT_MODE" in open(tmp + "/droneviewer.conf").read()

# Rendu du bloc admin dans les deux modes reels : le controle
# sans mot de passe (401) ne suffit pas, la page authentifiee
# doit se construire (regression du 2026-12-23).
import admin
for mode in ("none", "selfsigned"):
    certmode.save_mode(mode)
    bloc = admin.cert_info_html()
    assert "Certificat" in bloc and "Enregistrer" in bloc, bloc
    assert ("volontairement" in bloc) == (mode == "selfsigned"), bloc
# Liens HTTPS volontaires : même nom que l'URL appelée, pas
# retour au nom local déduit du réseau.
import request_origin
called = request_origin.links(request_origin.called_base(
    "http", "droneviewer.example.net", 80,
    "droneviewer.local", via_portal=True))
certmode.save_mode("selfsigned")
bloc = admin.cert_info_html(called)
assert "https://droneviewer.example.net:8443/admin" in bloc, bloc
assert "https://droneviewer.example.net:8443/" in bloc, bloc
assert "droneviewer.local" not in bloc, bloc
certmode.save_mode("none")

print("certificat : HTTPS provisionne quel que soit le choix, cle 600, bloc admin rendu")
