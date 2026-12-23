#!/usr/bin/env python3
"""Choix du certificat HTTPS, trois modes sobres.

- none : pas de certificat, situation actuelle, HTTP local seul.
  Certaines fonctions navigateur exigent un contexte securise
  (capteurs SBS, geolocalisation) et restent donc limitees.
- selfsigned : certificat auto-signe genere sur la carte, valable
  localement seulement, aucune synchronisation serveur. Le
  navigateur affiche un avertissement, puis le contexte devient
  securise pour les capteurs et la geolocalisation.
- standard : certificat standard, toutes fonctions sans alerte.
  La synchronisation depuis le serveur reste a prevoir quand le
  nom de domaine sera regle ; pour l'instant le choix est present
  dans l'admin, la synchro est inactive, et HTTPS ne demarre que
  si un certificat et sa cle ont ete deposes sur la carte par
  l'operateur. Aucun certificat ni domaine personnel dans le
  projet public : mecanisme generique seulement.

Le portail captif reste en HTTP : c'est lui que les telephones
ouvrent tout seuls. HTTPS s'ajoute sur son propre port, meme
page, meme admin par /admin, meme recuperation par /recovery.
Le flux video n'est pas touche.
"""
import os
import pwd
import ssl
import subprocess

import dvconfig

CONF = dvconfig.CONF
MODES = ("none", "selfsigned", "standard")


def _conf(key, default):
    return CONF.get(key) or default


def operator_conf_path():
    return _conf("DV_OPERATOR_CONF_FILE",
                 "/etc/droneviewer/droneviewer.conf")


def mode():
    """Mode choisi, relu a chaque appel dans la surcharge
    operateur : l'admin reflete le choix sans redemarrage."""
    value = ""
    try:
        with open(operator_conf_path()) as f:
            for line in f:
                line = line.strip()
                if line.startswith("DV_CERT_MODE="):
                    value = line.split("=", 1)[1]
                    value = value.split(" #", 1)[0].strip().strip('"')
    except OSError:
        pass
    if not value:
        value = _conf("DV_CERT_MODE", "none")
    return value if value in MODES else "none"


def https_port():
    try:
        return int(_conf("DV_HTTPS_PORT", "8443"))
    except ValueError:
        return 8443


def paths(kind):
    """(certificat, cle) selon le mode, emplacements de la config."""
    if kind == "selfsigned":
        return (_conf("DV_CERT_SELF_FILE",
                      "/etc/droneviewer/selfsigned-cert.pem"),
                _conf("DV_CERT_SELF_KEY_FILE",
                      "/etc/droneviewer/selfsigned-key.pem"))
    return (_conf("DV_CERT_FILE", "/etc/droneviewer/cert.pem"),
            _conf("DV_CERT_KEY_FILE",
                  "/etc/droneviewer/cert-key.pem"))


def _fsync_dir(path):
    try:
        dfd = os.open(os.path.dirname(path) or ".", os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def save_mode(value):
    """Persiste le choix dans la surcharge operateur, durable
    apres coupure brutale, autres lignes preservees."""
    if value not in MODES:
        raise ValueError(value)
    path = operator_conf_path()
    line = ('DV_CERT_MODE="%s" # certificat : none, selfsigned '
            "ou standard\n" % value)
    try:
        with open(path) as f:
            lines = f.readlines()
    except OSError:
        lines = []
    lines = [l for l in lines
             if not l.strip().startswith("DV_CERT_MODE=")]
    lines.append(line)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp.%d" % os.getpid()
    with open(tmp, "w") as f:
        f.writelines(lines)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
    _fsync_dir(path)


def _cert_valid(cert):
    """Certificat lisible et pas encore perime."""
    if not os.path.isfile(cert):
        return False
    r = subprocess.run(
        ["openssl", "x509", "-noout", "-checkend", "0",
         "-in", cert],
        capture_output=True, timeout=10)
    return r.returncode == 0


def expiry(cert):
    """Date d'expiration AAAA-MM-JJ, ou chaine vide."""
    try:
        r = subprocess.run(
            ["openssl", "x509", "-noout", "-enddate", "-in", cert],
            capture_output=True, text=True, timeout=10)
        # notAfter=Dec 23 08:00:00 2028 GMT
        raw = r.stdout.strip().split("=", 1)[1]
        import datetime
        dt = datetime.datetime.strptime(
            raw.replace(" GMT", ""), "%b %d %H:%M:%S %Y")
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return ""


def ensure_selfsigned():
    """Genere le certificat auto-signe sur la carte s'il manque
    ou est perime. Cle EC locale, jamais exportee, 600, lisible
    par le compte du portail. Retourne (ok, message sobre)."""
    cert, key = paths("selfsigned")
    if os.path.isfile(key) and _cert_valid(cert):
        return True, "Certificat auto-signé déjà présent."
    host = _conf("DV_LOCAL_HOSTNAME", "droneviewer.local")
    ap_ip = _conf("DV_AP_IP", "192.168.4.1")
    san = ("subjectAltName=DNS:%s,DNS:localhost,"
           "IP:%s,IP:127.0.0.1" % (host, ap_ip))
    os.makedirs(os.path.dirname(cert), exist_ok=True)
    tmp_cert = cert + ".tmp.%d" % os.getpid()
    tmp_key = key + ".tmp.%d" % os.getpid()
    try:
        r = subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec",
             "-pkeyopt", "ec_paramgen_curve:prime256v1",
             "-nodes", "-days", "825",
             "-keyout", tmp_key, "-out", tmp_cert,
             "-subj", "/CN=" + host, "-addext", san],
            capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return False, "Génération du certificat impossible."
        os.chmod(tmp_key, 0o600)
        os.chmod(tmp_cert, 0o644)
        # Le portail tourne sous le compte droneviewer : il doit
        # pouvoir lire la cle, personne d'autre.
        try:
            uid = pwd.getpwnam("droneviewer").pw_uid
            os.chown(tmp_key, uid, -1)
            os.chown(tmp_cert, uid, -1)
        except Exception:
            pass
        os.replace(tmp_key, key)
        os.replace(tmp_cert, cert)
        _fsync_dir(cert)
        _fsync_dir(key)
        return True, "Certificat auto-signé généré sur la carte."
    finally:
        for tmp in (tmp_cert, tmp_key):
            try:
                os.remove(tmp)
            except OSError:
                pass


def standard_present():
    cert, key = paths("standard")
    return os.path.isfile(cert) and os.path.isfile(key)


def https_context():
    """(contexte TLS, etat sobre) ou (None, raison sobre).
    Ne leve jamais : sans HTTPS, le HTTP continue, garde-fou."""
    kind = mode()
    if kind == "none":
        return None, "Pas de certificat : HTTP local seulement."
    if kind == "standard" and not standard_present():
        return None, ("Certificat standard : synchronisation "
                      "serveur à prévoir, HTTPS en attente.")
    cert, key = paths(kind)
    if not (os.path.isfile(cert) and os.path.isfile(key)):
        return None, "Certificat absent : HTTPS en attente."
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cert, key)
    except Exception:
        return None, "Certificat illisible : HTTPS en attente."
    label = ("auto-signé, local seulement"
             if kind == "selfsigned" else "standard")
    until = expiry(cert)
    state = "HTTPS actif, certificat %s" % label
    if until:
        state += ", jusqu'au " + until
    return ctx, state + "."
