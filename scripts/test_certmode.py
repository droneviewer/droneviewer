#!/usr/bin/env python3
"""HTTPS provisionne d'avance quel que soit le choix coche.
Aucun domaine ni certificat personnel, tout en repertoire jetable."""
import os
import sys
import subprocess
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
    "DV_CERT_KNOWN_HOSTS": "droneviewer,droneviewer.local,droneviewer.home,droneviewer.lan,droneviewer.box,droneviewer.internal,localhost",
    "DV_CERT_KNOWN_IPS": "192.168.1.23,100.123.209.85",
    "DV_CERT_MAX_NAMES": "32",
    "DV_CERT_SELF_DAYS": "36500",
    "DV_CERT_RENEW_BEFORE_DAYS": "30",
    "DV_RUN_DIR": tmp,
    "DV_HTTPS_PORT": "443",
})

# Detection simulee : adresse cliente et nom Tailscale connus
# avant la premiere requete, sans toucher la vraie machine.
certmode._interface_identities = lambda result: None
certmode._state_identities = lambda result: certmode._add_identity(
    result, "192.168.1.23")
certmode._tailscale_identities = lambda result: (
    certmode._add_identity(result, "droneviewer.example.ts.net"),
    certmode._add_identity(result, "100.123.209.85"))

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


# Un certificat coherent par nom/adresse connu, provisionne
# avant la premiere requete : home ne doit plus recevoir le
# certificat de local, client et Tailscale sont couverts.
known = certmode.known_identities()
for identity in ("droneviewer", "droneviewer.local",
                 "droneviewer.home", "droneviewer.lan",
                 "droneviewer.box", "droneviewer.internal",
                 "192.168.4.1", "192.168.1.23",
                 "droneviewer.example.ts.net", "100.123.209.85"):
    assert identity in known, (identity, known)
    pair = certmode._ensure_identity(identity)
    assert pair and certmode._covers(pair[0], identity), identity
    assert oct(os.stat(pair[1]).st_mode)[-3:] == "600", identity
home_cert, _home_key = certmode._identity_paths("droneviewer.home")
assert os.path.isfile(home_cert)
assert certmode._cert_sans(home_cert) == {"droneviewer.home"}
# Le nom historique garde le certificat deja accepte.
assert certmode._ensure_identity("droneviewer.local")[0] == \
    tmp + "/selfsigned-cert.pem"

# Adresse AP fixe et maitrisee : provisionnee meme absente de
# DV_CERT_KNOWN_IPS, avec SAN IP exact et duree tres longue.
# Un ancien certificat court couvrant 192.168.4.1 est remplace
# pour cette adresse par un certificat dedie de 100 ans.
assert "192.168.4.1" in certmode.known_identities()
ap_pair = certmode._ensure_identity("192.168.4.1")
assert ap_pair and certmode._covers(ap_pair[0], "192.168.4.1")
assert int(certmode.expiry(ap_pair[0])[:4]) >= 2120
subprocess.run(
    ["openssl", "req", "-x509", "-key",
     tmp + "/selfsigned-key.pem", "-days", "825",
     "-out", tmp + "/selfsigned-cert.pem",
     "-subj", "/CN=droneviewer.local",
     "-addext",
     "subjectAltName=DNS:droneviewer.local,IP:192.168.4.1"],
    check=True, capture_output=True)
certmode._valid_cache.clear()
certmode._sans_cache.clear()
certmode._context_cache.pop("192.168.4.1", None)
ap_pair = certmode._ensure_identity("192.168.4.1")
ap_cert, ap_key = certmode._identity_paths("192.168.4.1")
assert ap_pair == (ap_cert, ap_key), ap_pair
assert certmode._cert_sans(ap_cert) == {"192.168.4.1"}
assert int(certmode.expiry(ap_cert)[:4]) >= 2120
assert oct(os.stat(ap_key).st_mode)[-3:] == "600"

# SNI : le nom demande choisit son certificat ; sans SNI, cas
# d'une URL en adresse IP, l'adresse locale visee choisit.
class FakeTls:
    def __init__(self, local_ip):
        self.context = None
        self.local_ip = local_ip
    def getsockname(self):
        return (self.local_ip, 443)
fake = FakeTls("192.168.1.23")
certmode._sni_callback(fake, "droneviewer.home", ctx)
assert fake.context is certmode._context_cache["droneviewer.home"]
fake = FakeTls("192.168.4.1")
certmode._sni_callback(fake, None, ctx)
assert fake.context is certmode._context_cache["192.168.4.1"]
fake = FakeTls("100.123.209.85")
certmode._sni_callback(fake, None, ctx)
assert fake.context is certmode._context_cache["100.123.209.85"]
# Nom invalide : aucune generation ; repli sur l'adresse locale
# visee, deja provisionnee, jamais sur le nom invalide.
before = certmode._certificate_count()
fake = FakeTls("192.168.1.23")
certmode._sni_callback(fake, "../evil", ctx)
assert fake.context is certmode._context_cache["192.168.1.23"]
assert certmode._certificate_count() == before
# Plafond atteint : un nouveau nom ne genere plus rien.
certmode.CONF["DV_CERT_MAX_NAMES"] = str(before)
assert certmode._identity_context("nouveau.lan") is None
# Aucun nom public, meme sous le plafond.
certmode.CONF["DV_CERT_MAX_NAMES"] = "32"
assert certmode._identity_context("nouveau.example.net") is None
assert certmode._certificate_count() == before
assert certmode._certificate_count() == before
certmode.CONF["DV_CERT_MAX_NAMES"] = "32"

# Duree tres longue, sans gestion dediee : les certificats
# provisionnes depassent largement un siecle d'usage du projet.
assert int(certmode.expiry(home_cert)[:4]) >= 2120, certmode.expiry(home_cert)
# Corruption : certificat ou cle illisible/incoherent declenche
# une regeneration, sans attendre l'expiration.
with open(home_cert, "w") as f:
    f.write("corrompu\n")
certmode._valid_cache.clear()
pair = certmode._ensure_identity("droneviewer.home")
assert pair and certmode._covers(pair[0], "droneviewer.home")
with open(pair[1], "w") as f:
    f.write("corrompu\n")
certmode._valid_cache.clear()
pair = certmode._ensure_identity("droneviewer.home")
assert pair and certmode._cert_valid(pair[0], pair[1], True)
# Expiration proche : un certificat d'un jour est renouvele
# quand l'horizon de renouvellement est de trente jours.
import subprocess
subprocess.run(
    ["openssl", "req", "-x509", "-key", pair[1], "-days", "1",
     "-out", pair[0], "-subj", "/CN=droneviewer.home",
     "-addext", "subjectAltName=DNS:droneviewer.home"],
    check=True, capture_output=True)
certmode._valid_cache.clear()
certmode._sans_cache.clear()
pair = certmode._ensure_identity("droneviewer.home")
assert int(certmode.expiry(pair[0])[:4]) >= 2120, certmode.expiry(pair[0])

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
    assert ("Administration HTTPS" in bloc) == \
        (mode == "selfsigned"), bloc
# Liens HTTPS volontaires : même nom que l'URL appelée, pas
# retour au nom local déduit du réseau.
import request_origin
called = request_origin.links(request_origin.called_base(
    "http", "droneviewer.example.net", 80,
    "droneviewer.local", via_portal=True))
certmode.save_mode("selfsigned")
bloc = admin.cert_info_html(called)
assert "https://droneviewer.example.net/admin" in bloc, bloc
assert "https://droneviewer.example.net/" in bloc, bloc
assert "droneviewer.local" not in bloc, bloc
certmode.save_mode("none")

print("certificat : HTTPS provisionne par nom/adresse, IP AP 192.168.4.1 dediee 100 ans, SNI et sans SNI coherents, regeneration expiration proche/corruption, cles 600, bloc admin rendu")
