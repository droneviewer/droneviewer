#!/usr/bin/env python3
"""CONCEPTION NON DEPLOYEE - ne pas activer, ne pas installer.

Aucune unite certsync n'est installee ni activee par Ansible ou
install.sh, et ce fichier n'est pas dans les listes de fichiers
de l'updater. Il decrit une piste pour le futur certificat
standard, reporte jusqu'au changement de nom du projet.

Synchronisation du certificat public du projet.

Le renouvellement Let's Encrypt est porte par l'hebergeur du
serveur du projet. Le certificat public renouvele est pousse
dans le depot GitHub du projet ; chaque droneviewer le
redescend lors des mises a jour et par cette synchronisation
planifiee reguliere.

Point essentiel : la recuperation se fait en HTTPS vers
GitHub, verifie par les autorites du systeme, jamais avec le
certificat local. Elle fonctionne donc aussi quand le
certificat local est perime, par exemple apres un long
rangement sans internet : des que la carte retrouve internet
(mode client ou passerelle), la synchro rattrape.

La cle privee ne transite jamais par le depot public : voir
wiki/Certificat-HTTPS.md pour l'architecture retenue.
"""
import datetime
import json
import os
import subprocess
import urllib.request

CONFIG = "/etc/droneviewer/cert.json"
CERT_FILE = "/var/lib/droneviewer/cert.pem"
STATE_FILE = "/run/droneviewer/cert-state.json"


def cert_expiry(pem_bytes):
    """Date d'expiration du certificat, ou None si illisible."""
    try:
        r = subprocess.run(
            ["openssl", "x509", "-noout", "-enddate"],
            input=pem_bytes, capture_output=True, timeout=10)
        line = r.stdout.decode().strip()
        if not line.startswith("notAfter="):
            return None
        return datetime.datetime.strptime(
            line[len("notAfter="):], "%b %d %H:%M:%S %Y %Z").replace(
            tzinfo=datetime.timezone.utc)
    except Exception:
        return None


def cert_names(pem_bytes):
    """Noms couverts par le certificat (SAN, sinon CN)."""
    try:
        r = subprocess.run(
            ["openssl", "x509", "-noout", "-ext",
             "subjectAltName"],
            input=pem_bytes, capture_output=True, timeout=10)
        names = [part.strip()[4:] for part in
                 r.stdout.decode().replace("\n", ",").split(",")
                 if part.strip().startswith("DNS:")]
        if names:
            return names
        r = subprocess.run(
            ["openssl", "x509", "-noout", "-subject"],
            input=pem_bytes, capture_output=True, timeout=10)
        for part in r.stdout.decode().split(","):
            if "CN" in part:
                return [part.split("=")[-1].strip()]
    except Exception:
        pass
    return []


def name_matches(hostname, names):
    """Correspondance hostname / certificat, joker *.domaine inclus."""
    for name in names:
        if name == hostname:
            return True
        if name.startswith("*.") and hostname.endswith(name[1:]) \
                and hostname.count(".") == name.count("."):
            return True
    return False


def write_state(state):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_FILE)


def sync():
    now = datetime.datetime.now(datetime.timezone.utc)
    state = {"checked_at": now.isoformat(), "residence": CERT_FILE,
             "source": None, "expires_at": None, "status": "inconnu"}
    # Domaine du projet en variable d'environnement, prioritaire
    # sur le fichier de configuration : DRONEVIEWER_DOMAIN, et
    # URL du certificat public DRONEVIEWER_CERT_URL.
    domain = os.environ.get("DRONEVIEWER_DOMAIN", "")
    url = os.environ.get("DRONEVIEWER_CERT_URL", "")
    if not url:
        try:
            with open(CONFIG) as f:
                cfg = json.load(f)
            url = cfg.get("url", "")
            domain = domain or cfg.get("domain", "")
        except Exception:
            pass
    state["domain"] = domain or None
    import socket
    state["hostname"] = socket.gethostname()
    # Coherence hostname / certificat : le nom sous lequel
    # l'admin est jointe en HTTPS doit etre couvert par le
    # certificat (domaine du projet ou sous-domaine de la carte).
    expected = domain or state["hostname"]
    state["source"] = url or None
    local_expiry = None
    try:
        with open(CERT_FILE, "rb") as f:
            local_expiry = cert_expiry(f.read())
    except OSError:
        pass
    if local_expiry:
        try:
            with open(CERT_FILE, "rb") as f:
                names = cert_names(f.read())
        except OSError:
            names = []
        state["cert_names"] = names
        state["hostname_coherent"] = name_matches(expected, names)
        state["expires_at"] = local_expiry.isoformat()
        state["status"] = ("perime" if local_expiry < now else
                           "valide")
    if not url:
        state["status"] = state["status"] + " (source non configuree)"
        write_state(state)
        return state
    try:
        # HTTPS verifie par les autorites du systeme : independant
        # de l'etat, meme perime, du certificat local.
        with urllib.request.urlopen(url, timeout=20) as response:
            pem = response.read()
    except Exception as error:
        state["status"] = state["status"] + " (synchro impossible)"
        state["error"] = str(error)[:200]
        write_state(state)
        return state
    remote_expiry = cert_expiry(pem)
    if remote_expiry is None:
        state["status"] = "certificat distant illisible"
        write_state(state)
        return state
    if local_expiry is None or remote_expiry > local_expiry:
        os.makedirs(os.path.dirname(CERT_FILE), exist_ok=True)
        tmp = CERT_FILE + ".tmp"
        with open(tmp, "wb") as f:
            f.write(pem)
        os.chmod(tmp, 0o644)
        os.replace(tmp, CERT_FILE)
        state["status"] = "synchronise"
    else:
        state["status"] = "a jour"
    state["cert_names"] = cert_names(pem)
    state["hostname_coherent"] = name_matches(
        expected, state["cert_names"])
    if not state["hostname_coherent"]:
        state["status"] = state["status"] + (
            " (incoherence hostname/certificat : %s non couvert)"
            % expected)
    state["expires_at"] = remote_expiry.isoformat()
    state["synced_at"] = now.isoformat()
    write_state(state)
    return state


if __name__ == "__main__":
    print(json.dumps(sync(), indent=2))
