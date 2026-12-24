#!/usr/bin/env python3
"""Certificat HTTPS provisionne d'avance, trois choix sobres.

HTTP et HTTPS ecoutent toujours, en mode point d'acces comme en
mode client, quel que soit le choix coche dans l'admin. Le choix
regle le comportement propose, pas l'existence de l'ecoute :

- none : spectateurs en HTTP sans alerte, aucun lien HTTPS
  propose. L'adresse HTTPS repond quand meme si on la saisit.
- selfsigned : liens HTTPS proposes a l'operateur et au masque,
  avec l'alerte du navigateur, puis contexte securise pour les
  capteurs SBS et la geolocalisation. Spectateurs toujours HTTP.
- standard : certificat standard, toutes fonctions sans alerte.
  Choix grise dans l'admin, coming soon, refuse cote serveur.

Les certificats auto-signes sont generes sur la carte au
demarrage du portail, avant la premiere requete HTTPS, pour les
noms et adresses connus : nom local, nom du reseau maison, point
d'acces 192.168.4.1, adresse cliente et nom/adresse Tailscale si detectables.
Chaque nom demande en SNI recoit ensuite son propre certificat,
coherent avec l'URL appelee ; une adresse IP sans SNI est servie
selon l'adresse locale visee. Generation bornee en nombre et en
frequence, valable localement seulement, aucune synchronisation
serveur, cles locales jamais exportees. Solution ephemere en
attente du certificat standard du domaine : duree tres longue
(100 ans par defaut), aucune gestion dediee, regeneration
seulement si expiration proche, certificat illisible ou cle
illisible/incoherente.
Aucun certificat ni domaine personnel dans le projet public :
mecanisme generique seulement.

Le portail captif reste en HTTP : c'est lui que les telephones
ouvrent tout seuls, jamais redirige vers HTTPS. HTTPS ecoute sur
son propre port, meme page, meme admin par /admin, meme
recuperation par /recovery. Le flux video n'est pas touche.
"""
import hashlib
import ipaddress
import json
import os
import pwd
import re
import socket
import ssl
import subprocess
import threading
import time

import dvconfig
import request_origin

CONF = dvconfig.CONF
MODES = ("none", "selfsigned", "standard")
# Ancien emplacement auto-signe (avant provisionnement permanent) :
# reutilise tel quel s'il est encore valide, pour ne pas changer
# l'empreinte deja acceptee par les navigateurs de l'operateur.
LEGACY_SELF = ("/etc/droneviewer/selfsigned-cert.pem",
               "/etc/droneviewer/selfsigned-key.pem")
_context_cache = {}
_sans_cache = {}
_valid_cache = {}
_generation_lock = threading.Lock()
_dynamic_generations = []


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
        return int(_conf("DV_HTTPS_PORT", "443"))
    except ValueError:
        return 443


def paths(kind):
    """(certificat, cle) selon le mode, emplacements de la config."""
    if kind == "selfsigned":
        return (_conf("DV_CERT_SELF_FILE",
                      "/var/lib/droneviewer/tls/selfsigned-cert.pem"),
                _conf("DV_CERT_SELF_KEY_FILE",
                      "/var/lib/droneviewer/tls/selfsigned-key.pem"))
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


def _cert_days():
    """Duree des auto-signes ephemeres, tres longue par defaut."""
    try:
        return max(365, min(36500, int(_conf(
            "DV_CERT_SELF_DAYS", "36500"))))
    except ValueError:
        return 36500


def _renew_before_seconds():
    try:
        days = max(1, min(365, int(_conf(
            "DV_CERT_RENEW_BEFORE_DAYS", "30"))))
    except ValueError:
        days = 30
    return days * 86400


def _cert_valid(cert, key=None, renew_before=False):
    """Paire lisible, coherente et loin de l'expiration.

    Pour l'auto-signe ephemere, renew_before fait regenerer
    seulement dans le dernier mois (par defaut) ou si le
    certificat, la cle ou leur correspondance est corrompu.
    Le certificat standard reste servi jusqu'a son expiration.
    """
    try:
        stamp = (os.stat(cert).st_mtime_ns,
                 os.stat(key).st_mtime_ns if key else 0,
                 renew_before)
    except OSError:
        return False
    cached = _valid_cache.get(cert)
    if cached and cached[0] == stamp:
        return cached[1]
    horizon = _renew_before_seconds() if renew_before else 0
    r = subprocess.run(
        ["openssl", "x509", "-noout", "-checkend", str(horizon),
         "-in", cert],
        capture_output=True, timeout=10)
    valid = r.returncode == 0
    if valid and key:
        cert_pub = subprocess.run(
            ["openssl", "x509", "-pubkey", "-noout", "-in", cert],
            capture_output=True, timeout=10)
        key_pub = subprocess.run(
            ["openssl", "pkey", "-pubout", "-in", key],
            capture_output=True, timeout=10)
        valid = (cert_pub.returncode == 0
                 and key_pub.returncode == 0
                 and cert_pub.stdout == key_pub.stdout
                 and bool(cert_pub.stdout))
    _valid_cache[cert] = (stamp, valid)
    return valid


def _ap_identity():
    """Adresse fixe et maitrisee du point d'acces."""
    return _identity(_conf("DV_AP_IP", "192.168.4.1"))


def _cert_long_enough(cert):
    """Vrai si la duree restante reste tres longue.

    Sert a remplacer une fois, pour l'adresse AP maitrisee,
    un ancien certificat court par le certificat ephemere de
    100 ans par defaut, sans gestion dediee ensuite.
    """
    horizon = int(_cert_days() * 86400 * 0.9)
    try:
        r = subprocess.run(
            ["openssl", "x509", "-noout", "-checkend",
             str(horizon), "-in", cert],
            capture_output=True, timeout=10)
        return r.returncode == 0
    except Exception:
        return False


def selfsigned_paths():
    """Emplacement auto-signe effectif : l'ancien s'il est encore
    valide et que le nouveau n'existe pas, sinon le configure,
    dans les donnees persistantes que le portail peut ecrire."""
    cert, key = paths("selfsigned")
    if os.path.isfile(key) and _cert_valid(cert, key, True):
        return cert, key
    old_cert, old_key = LEGACY_SELF
    if (old_cert, old_key) != (cert, key) \
            and os.path.isfile(old_key) and _cert_valid(old_cert, old_key, True):
        return old_cert, old_key
    return cert, key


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


def _split_conf(key, default):
    return [v.strip() for v in _conf(key, default).split(",")
            if v.strip()]


def _identity(value):
    """Nom ou adresse valide pour un certificat, ou None.

    Reutilise la validation stricte des URL appelees : aucun
    joker, aucun caractere de controle, aucune traversee de
    chemin ne peut arriver jusqu'a la generation ou au disque.
    """
    if not isinstance(value, str):
        return None
    value = value.strip().rstrip(".")
    if not value or "*" in value:
        return None
    parsed = request_origin.parse_host(value)
    if parsed is None:
        return None
    return parsed[1]


def _is_ip(identity):
    try:
        ipaddress.ip_address(identity)
        return True
    except ValueError:
        return False


def _allowed_identity(identity):
    """Identite acceptable pour un certificat auto-signe local.

    Aucun nom public : seuls le nom seul, les suffixes locaux
    probables, le nom Tailscale et les noms explicitement
    configures par l'operateur sont acceptes. La generation
    dynamique reste bornee plus bas en nombre total et en
    frequence, contre les balayages de noms.
    """
    if not identity or len(identity) > 253:
        return False
    if _is_ip(identity):
        address = ipaddress.ip_address(identity)
        return not (address.is_unspecified or address.is_multicast)
    labels = identity.split(".")
    if not all(label and len(label) <= 63 for label in labels):
        return False
    if len(labels) == 1:
        return True
    if identity.endswith((".local", ".home", ".lan", ".box",
                          ".internal", ".ts.net")):
        return True
    configured = [_identity(value) for value in _split_conf(
        "DV_CERT_KNOWN_HOSTS", "")]
    return identity in configured


def _add_identity(result, value):
    identity = _identity(value)
    if identity and _allowed_identity(identity) \
            and identity not in result:
        result.append(identity)


def _interface_identities(result):
    """Adresses presentes sur la carte, client, AP et Tailscale."""
    try:
        r = subprocess.run(
            ["ip", "-j", "addr", "show", "up"],
            capture_output=True, text=True, timeout=3)
        for iface in json.loads(r.stdout or "[]"):
            for info in iface.get("addr_info", []):
                # IPv4 d'avance ; une IPv6 visee sans SNI recevra
                # son certificat par l'adresse locale de la
                # connexion, sans provisionner chaque lien local.
                if info.get("family") == "inet":
                    _add_identity(result, info.get("local", ""))
    except Exception:
        pass
    pass


def _state_identities(result):
    """Nom et adresse publies par le gestionnaire reseau."""
    path = os.path.join(_conf("DV_RUN_DIR", "/run/droneviewer"),
                        "state.json")
    try:
        with open(path) as f:
            state = json.load(f)
    except Exception:
        return
    for key in ("fqdn", "ip", "ap_ip"):
        _add_identity(result, state.get(key, ""))
    ig = state.get("ig") or {}
    if isinstance(ig, dict):
        _add_identity(result, ig.get("ip", ""))


def _tailscale_identities(result):
    """Nom MagicDNS et adresses Tailscale, si detectables."""
    try:
        r = subprocess.run(
            ["tailscale", "status", "--json"],
            capture_output=True, text=True, timeout=3)
        own = (json.loads(r.stdout or "{}") or {}).get("Self") or {}
    except Exception:
        return
    _add_identity(result, own.get("DNSName", ""))
    for address in own.get("TailscaleIPs", []) or []:
        _add_identity(result, address)


def known_identities():
    """Noms/IP a provisionner d'avance, avant toute requete HTTPS."""
    result = []
    local = _conf("DV_LOCAL_HOSTNAME", "droneviewer.local")
    _add_identity(result, local)
    short = local.split(".", 1)[0]
    try:
        short = socket.gethostname().split(".", 1)[0] or short
    except Exception:
        pass
    _add_identity(result, short)
    for suffix in ("local", "home", "lan", "box", "internal"):
        _add_identity(result, "%s.%s" % (short, suffix))
    for value in _split_conf(
            "DV_CERT_KNOWN_HOSTS",
            "droneviewer,droneviewer.local,droneviewer.home,"
            "droneviewer.lan,droneviewer.box,"
            "droneviewer.internal,localhost"):
        _add_identity(result, value)
    # Adresse AP fixe et maitrisee : toujours provisionnee
    # d'avance, meme si la liste configurable des adresses
    # connues est remplacee par l'operateur.
    _add_identity(result, _ap_identity())
    for value in _split_conf(
            "DV_CERT_KNOWN_IPS", "127.0.0.1"):
        _add_identity(result, value)
    _state_identities(result)
    _interface_identities(result)
    _tailscale_identities(result)
    return result[:32]


def _names_dir():
    cert, _key = paths("selfsigned")
    return os.path.join(os.path.dirname(cert), "names")


def _identity_paths(identity):
    digest = hashlib.sha256(identity.encode()).hexdigest()[:12]
    slug = re.sub(r"[^a-z0-9]+", "-", identity.lower()).strip("-")
    slug = (slug[:48].strip("-") or "hote") + "-" + digest
    folder = _names_dir()
    return (os.path.join(folder, slug + "-cert.pem"),
            os.path.join(folder, slug + "-key.pem"))


def _cert_sans(cert):
    """Noms/adresses couverts par un certificat, avec cache."""
    try:
        stamp = os.stat(cert).st_mtime_ns
    except OSError:
        return set()
    cached = _sans_cache.get(cert)
    if cached and cached[0] == stamp:
        return cached[1]
    sans = set()
    try:
        r = subprocess.run(
            ["openssl", "x509", "-noout", "-ext",
             "subjectAltName", "-in", cert],
            capture_output=True, text=True, timeout=10)
        text = r.stdout or ""
        for name in re.findall(r"DNS:([^,\s]+)", text):
            identity = _identity(name)
            if identity:
                sans.add(identity)
        for address in re.findall(r"IP Address:([^,\s]+)", text):
            identity = _identity(address)
            if identity:
                sans.add(identity)
    except Exception:
        pass
    _sans_cache[cert] = (stamp, sans)
    return sans


def _covers(cert, identity):
    return identity in _cert_sans(cert)


def _max_certificates():
    try:
        return max(4, min(64, int(_conf(
            "DV_CERT_MAX_NAMES", "32"))))
    except ValueError:
        return 32


def _certificate_count():
    try:
        return len([name for name in os.listdir(_names_dir())
                    if name.endswith("-cert.pem")])
    except OSError:
        return 0


def _generate(cert, key, identity, reuse_key=None):
    """Genere un certificat EC pour exactement cette identite."""
    san = ("subjectAltName=IP:" + identity if _is_ip(identity)
           else "subjectAltName=DNS:" + identity)
    folder = os.path.dirname(cert)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass
    parent = os.path.dirname(folder)
    if os.path.basename(parent) == "tls":
        try:
            os.chmod(parent, 0o700)
        except OSError:
            pass
    tmp_cert = cert + ".tmp.%d" % os.getpid()
    tmp_key = key + ".tmp.%d" % os.getpid()
    try:
        if reuse_key and os.path.isfile(reuse_key):
            # Meme cle locale de la carte, certificat distinct par
            # nom/adresse : provisionnement rapide, confiance et
            # stockage identiques, aucune cle supplementaire.
            command = ["openssl", "req", "-x509", "-key", reuse_key,
                       "-days", str(_cert_days()), "-out", tmp_cert,
                       "-subj", "/CN=" + identity[:64],
                       "-addext", san]
        else:
            command = ["openssl", "req", "-x509", "-newkey", "ec",
                       "-pkeyopt", "ec_paramgen_curve:prime256v1",
                       "-nodes", "-days", str(_cert_days()),
                       "-keyout", tmp_key, "-out", tmp_cert,
                       "-subj", "/CN=" + identity[:64],
                       "-addext", san]
        r = subprocess.run(command, capture_output=True, text=True,
                           timeout=30)
        if r.returncode == 0 and reuse_key:
            with open(reuse_key, "rb") as source, \
                    open(tmp_key, "wb") as target:
                target.write(source.read())
        if r.returncode != 0:
            return False
        os.chmod(tmp_key, 0o600)
        os.chmod(tmp_cert, 0o644)
        try:
            uid = pwd.getpwnam("droneviewer").pw_uid
            os.chown(tmp_key, uid, -1)
            os.chown(tmp_cert, uid, -1)
        except Exception:
            pass
        os.replace(tmp_key, key)
        os.replace(tmp_cert, cert)
        _sans_cache.pop(cert, None)
        _context_cache.pop(identity, None)
        _fsync_dir(cert)
        _fsync_dir(key)
        return True
    finally:
        for tmp in (tmp_cert, tmp_key):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _ensure_identity(identity, dynamic=False):
    """(certificat, cle) coherents avec l'identite, ou None.

    Le certificat historique est reutilise quand il couvre deja
    le nom ou l'adresse, pour ne pas changer l'empreinte deja
    acceptee. Sinon chaque identite a son fichier et sa cle.
    """
    identity = _identity(identity)
    if not identity or not _allowed_identity(identity):
        return None
    with _generation_lock:
        default_cert, default_key = selfsigned_paths()
        # L'adresse AP est fixe et maitrisee : son certificat
        # doit etre provisionne d'avance a tres long terme.
        # Un ancien certificat court qui la couvre ne suffit
        # donc pas, meme s'il reste valide quelques annees.
        long_required = identity == _ap_identity()
        if os.path.isfile(default_key) \
                and _cert_valid(default_cert, default_key, True) \
                and _covers(default_cert, identity) \
                and (not long_required
                     or _cert_long_enough(default_cert)):
            return default_cert, default_key
        cert, key = _identity_paths(identity)
        if os.path.isfile(key) and _cert_valid(cert, key, True) \
                and _covers(cert, identity) \
                and (not long_required
                     or _cert_long_enough(cert)):
            return cert, key
        if _certificate_count() >= _max_certificates() \
                and not long_required:
            return None
        if dynamic:
            now = time.monotonic()
            _dynamic_generations[:] = [
                stamp for stamp in _dynamic_generations
                if now - stamp < 3600]
            if len(_dynamic_generations) >= 6:
                return None
            _dynamic_generations.append(now)
        reuse = default_key if os.path.isfile(default_key) \
            and _cert_valid(default_cert, default_key, True) else None
        if not _generate(cert, key, identity, reuse_key=reuse):
            return None
        return cert, key


def provision_known_certificates():
    """Provisionne d'avance noms/IP connus. Retourne le nombre
    d'identites effectivement couvertes avant la premiere
    requete HTTPS."""
    covered = 0
    for identity in known_identities():
        if _ensure_identity(identity):
            covered += 1
    return covered


def ensure_selfsigned():
    """Genere le certificat par defaut s'il manque, puis
    provisionne d'avance chaque nom/adresse connu. Cles EC
    locales, jamais exportees, 600. Retourne (ok, message)."""
    cert, key = selfsigned_paths()
    already = os.path.isfile(key) and _cert_valid(cert, key, True)
    if not already:
        host = _identity(_conf("DV_LOCAL_HOSTNAME",
                               "droneviewer.local")) \
            or "droneviewer.local"
        ap_ip = _identity(_conf("DV_AP_IP", "192.168.4.1"))
        san = "subjectAltName=DNS:%s,DNS:localhost,IP:127.0.0.1" % host
        if ap_ip and _is_ip(ap_ip):
            san += ",IP:" + ap_ip
        # _generate vise une identite ; le defaut garde son SAN
        # historique local/AP, les autres identites ont le leur.
        folder = os.path.dirname(cert)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        tmp_cert = cert + ".tmp.%d" % os.getpid()
        tmp_key = key + ".tmp.%d" % os.getpid()
        try:
            r = subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "ec",
                 "-pkeyopt", "ec_paramgen_curve:prime256v1",
                 "-nodes", "-days", str(_cert_days()),
                 "-keyout", tmp_key, "-out", tmp_cert,
                 "-subj", "/CN=" + host, "-addext", san],
                capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                return False, "Génération du certificat impossible."
            os.chmod(tmp_key, 0o600)
            os.chmod(tmp_cert, 0o644)
            try:
                uid = pwd.getpwnam("droneviewer").pw_uid
                os.chown(tmp_key, uid, -1)
                os.chown(tmp_cert, uid, -1)
            except Exception:
                pass
            os.replace(tmp_key, key)
            os.replace(tmp_cert, cert)
            _sans_cache.pop(cert, None)
            _fsync_dir(cert)
            _fsync_dir(key)
        finally:
            for tmp in (tmp_cert, tmp_key):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    covered = provision_known_certificates()
    if already:
        return True, ("Certificat auto-signé déjà présent, "
                      "%d noms/adresses provisionnés." % covered)
    return True, ("Certificat auto-signé généré sur la carte, "
                  "%d noms/adresses provisionnés." % covered)


def standard_present():
    cert, key = paths("standard")
    return os.path.isfile(cert) and os.path.isfile(key)


def _context_for(cert, key):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    return ctx


def _identity_context(identity):
    identity = _identity(identity)
    if not identity:
        return None
    cached = _context_cache.get(identity)
    if cached:
        return cached
    pair = _ensure_identity(identity, dynamic=True)
    if not pair:
        return None
    try:
        ctx = _context_for(pair[0], pair[1])
    except Exception:
        return None
    _context_cache[identity] = ctx
    return ctx


def _sni_callback(sslobj, server_name, initial_context):
    """Choisit le certificat du nom demande, ou de l'adresse
    locale visee quand le navigateur n'envoie pas de SNI, cas
    habituel d'une URL en adresse IP. En cas de refus ou de
    plafond atteint, le contexte initial reste servi."""
    identity = _identity(server_name) if server_name else None
    if not identity:
        try:
            identity = _identity(sslobj.getsockname()[0])
        except Exception:
            identity = None
    if not identity:
        return
    # Un certificat standard qui couvre deja le nom garde la main.
    if standard_present():
        cert, _key = paths("standard")
        if _cert_valid(cert) and _covers(cert, identity):
            return
    ctx = _identity_context(identity)
    if ctx is not None:
        sslobj.context = ctx


def https_context():
    """(contexte TLS, etat sobre) ou (None, raison sobre).
    HTTPS est provisionne d'avance : noms/IP connus generes ici,
    avant la premiere requete, quel que soit le choix coche et
    le mode Wi-Fi. Le SNI choisit ensuite le certificat coherent
    avec l'URL appelee. Ne leve jamais : si la generation
    echoue, le HTTP continue, garde-fou."""
    kind = mode()
    ok, message = ensure_selfsigned()
    if not ok:
        return None, message + " HTTPS en attente, HTTP actif."
    if kind == "standard" and standard_present():
        cert, key = paths("standard")
        label = "standard, noms locaux auto-signés provisionnés"
    else:
        cert, key = selfsigned_paths()
        label = ("auto-signé provisionné d'avance par nom/adresse, "
                 "local seulement")
    try:
        ctx = _context_for(cert, key)
        ctx.sni_callback = _sni_callback
    except Exception:
        return None, "Certificat illisible : HTTPS en attente, HTTP actif."
    until = expiry(cert)
    state = ("HTTP et HTTPS actifs, certificat %s, port %d"
             % (label, https_port()))
    if until:
        state += ", jusqu'au " + until
    return ctx, state + "."
