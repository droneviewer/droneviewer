#!/usr/bin/env python3
"""droneviewer administration (port 8080).

HTTP Basic auth, user "droneviewer". One password everywhere: web
admin and SSH password login share the system account hash. The
system hash (/etc/shadow) is authoritative and mirrored, hash only,
to /etc/droneviewer/admin.hash (mode 600), so `passwd` over SSH also
changes the admin password, and an admin/Bluetooth change also sets
the system password. SSH key login stays available without a
password. If no password is set the admin is locked (503) until it
is set over SSH by key:  sudo droneviewer-set-password
Admin stays up during a stream; DLNA/Bluetooth are partitioned
but can be force-started from the Services buttons.
"""
import base64
import ctypes
import hashlib
import html
import json
import os
import re
import secrets
import shutil
import socket
import threading
import urllib.request
import subprocess
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import certmode
import debugjournal
import media_hls
import gallery
import dvconfig
import relay as dvrelay
import request_origin
import statusbar

# URL et parametres partages : config/droneviewer.conf, lu par
# dvconfig. Aucune URL en dur dans ce fichier.
CONF = dvconfig.CONF

class DualStackHTTPServer(ThreadingHTTPServer):
    """Écoute IPv6 et IPv4 sur le même port quand l'administration
    est exposée au réseau, comme les adresses proposées dans le
    bloc Réseau. En écoute locale seulement, on reste en IPv4
    boucle locale, là où le portail relaie /admin."""

    address_family = socket.AF_INET6
    daemon_threads = True

    def server_bind(self):
        self.socket.setsockopt(
            socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


HASH_FILE = CONF["DV_ADMIN_HASH_FILE"]
KNOWN = CONF["DV_KNOWN_NETWORKS_FILE"]
CONFIG = CONF["DV_ETC_DIR"] + "/config.json"
TOGGLE = CONF["DV_RUN_DIR"] + "/toggle.json"
ANALYTICS = CONF["DV_DATA_DIR"] + "/analytics.jsonl"
DASHBOARD = CONF["DV_DASHBOARD_FILE"]
MEDIA = CONF["DV_MEDIA_DIR"]
RECORDING = CONF["DV_ETC_DIR"] + "/recording.json"
ADMIN_ACTIVITY = CONF["DV_RUN_DIR"] + "/admin-activity"
RELAY = CONF["DV_RELAY_FILE"]
VERSION_FILE = CONF["DV_VERSION_FILE"]
INSTALLED_COMMIT_FILE = CONF.get(
    "DV_INSTALLED_COMMIT_FILE",
    CONF["DV_ETC_DIR"] + "/installed-commit")
UPDATE_CONFIG = CONF["DV_UPDATE_FILE"]
SOCIAL = CONF["DV_SOCIAL_FILE"]
DEFAULT_SOCIAL_SERVER = CONF["DV_SOCIAL_SERVER_DEFAULT"]
WIKI_DIR = CONF["DV_WIKI_DIR"]
UPDATE_STATE = CONF["DV_RUN_DIR"] + "/update-state.json"
UPDATER = CONF["DV_LIB_DIR"] + "/updater.py"
RECOVERY_SEND = CONF["DV_RUN_DIR"] + "/recovery-send.json"
RECOVERY_WINDOW = CONF["DV_RUN_DIR"] + "/recovery-window.json"
RECOVERY_OPEN = CONF["DV_RUN_DIR"] + "/recovery-open.json"
RECOVERY_REQUESTER = CONF["DV_RUN_DIR"] + "/recovery-requester.json"
RECOVERY_BT_TEST = CONF["DV_RUN_DIR"] + "/recovery-bt-test.json"
RECOVERY_CONFIRM = CONF["DV_RUN_DIR"] + "/recovery-confirm.json"
MAC_HISTORY = CONF.get("DV_MAC_HISTORY_FILE",
                       CONF["DV_DATA_DIR"] + "/mac-history.json")
_mac_lock = threading.RLock()
MAX_POST_BYTES = 65536  # formulaires admin, jamais de gros corps
_admin_mac_last_record = {}
_recovery_cancel = {"test": threading.Event(),
                    "send": threading.Event()}


def touch_admin_activity():
    """Signale à la post-production que l'administration travaille.

    Le marqueur est touché avant la génération de la page : le
    service d'analyse suspend alors ffmpeg et le détecteur, sans
    attendre une montée de la charge moyenne. Droits ouverts car
    le portail, l'administration et l'analyse tournent sous des
    comptes différents ; le fichier ne contient aucune donnée.
    """
    try:
        os.makedirs(os.path.dirname(ADMIN_ACTIVITY), exist_ok=True)
        fd = os.open(ADMIN_ACTIVITY, os.O_CREAT | os.O_WRONLY, 0o666)
        os.close(fd)
        os.chmod(ADMIN_ACTIVITY, 0o666)
        os.utime(ADMIN_ACTIVITY, None)
    except OSError:
        pass


def csrf_origin_ok(origin, sec_fetch_site, expected_origin):
    """Origine d'un POST admin : meme origine que l'URL appelee.

    Les navigateurs envoient Origin sur les POST de formulaire ;
    un Origin different (site tiers qui poste vers la carte avec
    le mot de passe Basic Auth memorise) est refuse, comme
    Sec-Fetch-Site cross-site/same-site. Sans ces en-tetes
    (outil en ligne de commande), on laisse passer : ce n'est
    pas le vecteur CSRF, qui passe par un navigateur.
    """
    site = (sec_fetch_site or "").strip().lower()
    if site in ("cross-site", "same-site"):
        return False
    if not origin:
        return True
    return bool(expected_origin) and \
        origin.strip().rstrip("/") == expected_origin.rstrip("/")


def parse_range(header, size):
    """En-tete Range -> (debut, fin, code) ou None si invalide.

    Sans Range : tout le fichier (200). Range simple valide :
    206, borne haute ramenee a la taille. Suffixe "-N" accepte.
    Syntaxe fausse, multi-range, debut hors fichier, fin avant
    debut ou suffixe nul : None, l'appelant repond 416.
    """
    if not header:
        return (0, size - 1, 200) if size else (0, -1, 200)
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
    if not m or (not m.group(1) and not m.group(2)) or size <= 0:
        return None
    if not m.group(1):
        suffix = int(m.group(2))
        if suffix <= 0:
            return None
        return (max(0, size - suffix), size - 1, 206)
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else size - 1
    if start >= size or end < start:
        return None
    return (start, min(end, size - 1), 206)


_internet_cache = {"ts": 0, "ok": False}


def internet_status():
    """True if the board itself reaches the internet (any mode: box
    client, or AP with IG uplink). Cached 15 s, short timeout."""
    now = time.time()
    if now - _internet_cache["ts"] < 15:
        return _internet_cache["ok"]
    ok = False
    # Several probes: some mobile hotspots filter TCP/53 to public
    # resolvers while normal web traffic works fine.
    probes = [p.rsplit(":", 1) for p in
              CONF["DV_INTERNET_PROBES"].split(",") if ":" in p]
    for host, port in [(h, int(p)) for h, p in probes]:
        try:
            with socket.create_connection((host, port), timeout=2):
                ok = True
                break
        except OSError:
            continue
    _internet_cache.update(ts=now, ok=ok)
    return ok


_weather_cache = {"ts": 0, "temp": None}


def weather_status():
    """Outside temperature from the board's public IP location
    (phone hotspot geolocation when IG is attached), via free
    geolocation + meteo (URL dans droneviewer.conf). None when
    offline. Cached 30 min."""
    now = time.time()
    if now - _weather_cache["ts"] < 1800:
        return _weather_cache["temp"]
    temp = None
    try:
        with urllib.request.urlopen(
                CONF["DV_IP_LOCATION_URL"], timeout=4) as r:
            loc = json.load(r)
        url = dvconfig.fill("DV_OPEN_METEO_TEMP_URL",
                            lat=loc["lat"], lon=loc["lon"])
        with urllib.request.urlopen(url, timeout=4) as r:
            temp = json.load(r)["current"]["temperature_2m"]
    except Exception:
        temp = None
    _weather_cache.update(ts=now, temp=temp)
    return temp


_now_cache = {"ts": 0, "bytes": 0, "pid": None, "since": 0, "mbps": None}


_svc_cache = {}


def _svc_active(name):
    """Etat service cache 10 s : Now playing sonde toutes les
    3 s, systemctl a chaque fois ne sert a rien."""
    now = time.time()
    cached = _svc_cache.get(name)
    if cached and now - cached[0] < 10:
        return cached[1]
    try:
        active = subprocess.run(
            ["systemctl", "is-active", name], capture_output=True,
            text=True, timeout=5).stdout.strip() == "active"
    except Exception:
        active = False
    _svc_cache[name] = (now, active)
    return active


def combined_box_warning(state, now=None):
    """Mode combiné sans box connue depuis assez longtemps :
    recommander le point d'accès seul. Le gestionnaire fournit
    l'épisode et le drapeau ; repli sur l'ancienneté du mode si
    l'état vient d'un gestionnaire plus ancien."""
    if state.get("mode") != "ap_client":
        return False
    uplink = state.get("uplink") or {}
    if uplink.get("attached"):
        return False
    if uplink.get("box_warning") is not None:
        return bool(uplink.get("box_warning"))
    since = uplink.get("box_missing_since") or state.get("since")
    now = time.time() if now is None else now
    return bool(since and now - since >= 45)


def now_playing():
    """At-a-glance stream state for the admin header. No secrets."""
    state = load("/run/droneviewer/state.json", {})
    demo = load("/run/droneviewer/demo-state.json", {})
    relay = load("/run/droneviewer/relay-state.json", {})
    out = {"source": "aucun flux", "detail": "", "codec": "",
           "mbps": None, "viewers": 0, "duration_sec": None,
           "mode": wifi_mode_label(state.get("mode", "?")),
           "mode_code": state.get("mode", "?"),
           "ip": state.get("ip", "?"),
           "ap_ip": state.get("ap_ip"),
           "client_ip": state.get("client_ip"),
           "uplink": state.get("uplink") or {},
           "box_missing_since": (state.get("uplink") or {}).get(
               "box_missing_since"),
           "box_warning": combined_box_warning(state),
           "ig": bool((state.get("ig") or {}).get("attached")),
           "ig_ssid": (state.get("ig") or {}).get("ssid"),
           "ig_state": (state.get("ig") or {}).get("state"),
           "ig_ip": (state.get("ig") or {}).get("ip"),
           "ap_channel": state.get("ap_channel"),
           "bt_share": bt_share_active()[0],
           "recorder": _svc_active("droneviewer-recorder.service"),
           "relay": relay.get("state") or "désactivé",
           "relay_host": relay.get("host"),
           "recording": bool(load(RECORDING, {}).get("enabled")),
           "qr_text": CONF["DV_AP_SSID"]}
    try:
        with urllib.request.urlopen(
                CONF["DV_GO2RTC_API_STREAMS_URL"], timeout=2) as r:
            streams = json.load(r)
    except Exception:
        streams = {}
    stream = streams.get(CONF["DV_STREAM_NAME"]) or {}
    producers = stream.get("producers") or []
    consumers = stream.get("consumers") or []
    out["viewers"] = sum(1 for c in consumers
                         if "webrtc" in str(c.get("format_name", "")))
    if producers:
        prod = producers[0]
        recv = (prod.get("receivers") or [{}])[0]
        codec = recv.get("codec") or {}
        if codec:
            out["codec"] = "%s %sx%s profil %s niveau %s" % (
                str(codec.get("codec_name", "?")).upper(),
                codec.get("width", "?"), codec.get("height", "?"),
                codec.get("profile", "?"), codec.get("level", "?"))
        now = time.time()
        total = prod.get("bytes_recv") or recv.get("bytes") or 0
        if _now_cache["pid"] != prod.get("id"):
            _now_cache.update(pid=prod.get("id"), since=now,
                              ts=now, bytes=total, mbps=None)
        elif now - _now_cache["ts"] >= 2:
            dt = now - _now_cache["ts"]
            _now_cache["mbps"] = round(
                max(0, total - _now_cache["bytes"]) * 8 / dt / 1e6, 2)
            _now_cache.update(ts=now, bytes=total)
        out["mbps"] = _now_cache["mbps"]
        out["duration_sec"] = int(now - _now_cache["since"])
        if _svc_active("droneviewer-demo.service"):
            out["source"] = "démo galerie"
            out["detail"] = str(demo.get("file", ""))
        else:
            out["source"] = "RTMP externe"
            out["detail"] = str(prod.get("remote_addr", "")).split(" ")[0]
    else:
        _now_cache.update(pid=None, mbps=None)
    return out


def _crypt_hash(password):
    """Hash SHA-512-crypt, ou chaine vide si openssl echoue."""
    salt = "".join(c for c in base64.b64encode(os.urandom(12)).decode()
                   if c.isalnum() or c in "./")[:16]
    r = subprocess.run(["openssl", "passwd", "-6", "-salt", salt,
                        "-stdin"], input=password.encode(),
                       capture_output=True)
    hashed = r.stdout.decode().strip()
    return hashed if r.returncode == 0 and hashed.startswith("$6$") else ""


def _check_crypt(password, stored):
    """Verifie un mot de passe contre un hash crypt(3), quel que
    soit son algorithme ($6$ admin, $y$ yescrypt de `passwd`...).
    libcrypt du systeme, aucun clair conserve ni journalise."""
    if not stored or not stored.startswith("$"):
        return False
    try:
        lib = ctypes.CDLL("libcrypt.so.1")
        lib.crypt_r.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                ctypes.c_void_p]
        lib.crypt_r.restype = ctypes.c_char_p
        data = ctypes.create_string_buffer(131072)
        out = lib.crypt_r((password or "").encode(),
                          stored.encode(), data)
        if out:
            return secrets.compare_digest(out.decode(), stored)
    except (OSError, AttributeError, ValueError):
        pass
    parts = stored.split("$")
    if len(parts) < 4 or parts[1] != "6":
        return False
    r = subprocess.run(["openssl", "passwd", "-6", "-salt", parts[2],
                        "-stdin"], input=(password or "").encode(),
                       capture_output=True)
    return secrets.compare_digest(r.stdout.decode().strip(), stored)


def _valid_password_hash(value):
    """Hash utilisable, pas un compte verrouille (!, *, x, vide)."""
    return bool(value and value.startswith("$")
                and value.count("$") >= 3)


def _system_password_hash(user="droneviewer"):
    """Hash du compte systeme, ou chaine vide. Lecture root de
    /etc/shadow, valeur jamais journalisee ni affichee."""
    try:
        for line in open("/etc/shadow"):
            parts = line.rstrip("\n").split(":")
            if parts and parts[0] == user and len(parts) > 1:
                return parts[1] if _valid_password_hash(parts[1]) else ""
    except OSError:
        pass
    return ""


def _write_admin_hash(hashed):
    tmp = HASH_FILE + ".tmp"
    with open(tmp, "w") as f:
        f.write(hashed + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, HASH_FILE)


def sync_admin_hash_from_system():
    """Sens systeme -> admin : `passwd` en SSH change le hash
    systeme, l'admin le recopie en miroir, hash seul, sans jamais
    connaitre le clair. Retourne le hash systeme, ou ""."""
    hashed = _system_password_hash()
    if not hashed:
        return ""
    try:
        current = open(HASH_FILE).read().strip()
    except OSError:
        current = ""
    if current != hashed:
        try:
            _write_admin_hash(hashed)
        except OSError:
            pass
    return hashed


def check_password(user, password):
    """Meme mot de passe admin et SSH : le hash systeme fait foi
    des qu'il existe, l'ancien hash admin ne rouvre rien apres un
    `passwd`. Sans mot de passe systeme, repli sur le hash admin
    de premiere installation."""
    if user != "droneviewer":
        return False
    hashed = sync_admin_hash_from_system()
    if hashed:
        return _check_crypt(password, hashed)
    try:
        stored = open(HASH_FILE).read().strip()
    except OSError:
        return False
    return _check_crypt(password, stored)


# Alphabet sur : ni caracteres ambigus (0/O, 1/l/I), ni symboles
# penibles au clavier telephone, en URL ou dans un shell.
TEMP_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"


def _temp_normalize(value):
    """Mot de passe temporaire saisi avec ou sans tirets/espaces,
    casse indifferente : le hash est pose sur cette forme."""
    return re.sub(r"[^A-Za-z0-9]", "", value or "").upper()


def _looks_like_temp_password(value):
    """Format du temporaire, 20 caracteres de l'alphabet sur.
    Un ancien mot de passe permanent renvoye automatiquement
    par le navigateur (cache Basic Auth) ne doit pas bruler les
    cinq essais du temporaire avant meme la saisie."""
    raw = _temp_normalize(value)
    return len(raw) == 20 and set(raw) <= set(TEMP_ALPHABET.upper())


_recovery_lock = threading.Lock()


def temp_attempt_allowed(opened, now=None):
    """Temporaire encore utilisable : non expiré, essais restants.
    Fonction pure, testée sans matériel."""
    now = time.time() if now is None else now
    return (opened.get("until", 0) > now
            and opened.get("attempts_left", 5) > 0
            and bool(opened.get("temp_crypt")))


def check_temp_password(user, password):
    """Mot de passe temporaire de recuperation, seulement pendant
    sa courte fenetre d'activation. Il ne donne acces qu'au
    changement force, voir Handler._auth et les routes. Cinq
    échecs au plus : ensuite le temporaire est invalidé."""
    if user != "droneviewer" or not password:
        return False
    if not _looks_like_temp_password(password):
        return False
    with _recovery_lock:
        opened = load(RECOVERY_OPEN, {})
        if not temp_attempt_allowed(opened):
            _recovery_journal(
                "temporaire refuse : expire ou deja consomme")
            return False
        if _check_crypt(_temp_normalize(password),
                        opened.get("temp_crypt", "")):
            _recovery_journal("temporaire accepte")
            return True
        left = opened.get("attempts_left", 5) - 1
        _recovery_journal(
            "temporaire refuse : %d essai(s) restant(s)"
            % max(0, left))
        opened["attempts_left"] = max(0, left)
        if left <= 0:
            opened = {"until": 0, "attempts_left": 0}
            _recovery_journal("temporaire invalide : trop d'essais")
        save(RECOVERY_OPEN, opened, 0o600)
        return False


def change_password(current, new, confirm):
    """Change le mot de passe Basic Auth de l'admin.

    Meme secret que le mot de passe de secours SSH : hash
    SHA-512-crypt dans HASH_FILE et dans /etc/shadow, jamais en
    clair. Exige le mot de passe actuel, 8 caracteres minimum.
    Retourne (ok, message).
    """
    if not new or len(new) < 8:
        return False, "Nouveau mot de passe trop court (8+)."
    if new != confirm:
        return False, "Confirmation differente du nouveau mot de passe."
    if check_password("droneviewer", current or ""):
        return set_password(new)
    # Cas reel 2026-12-21 23 h 48 : navigateur deja authentifie
    # avec l'ancien mot de passe, aucun prompt Basic Auth, le
    # temporaire saisi comme mot de passe actuel etait refuse.
    # Il vaut ici aussi, puis il est consomme.
    if _temp_normalize(new) == _temp_normalize(current):
        return False, ("Choisissez un mot de passe different du "
                       "temporaire.")
    if check_temp_password("droneviewer", current or ""):
        ok, message = set_password(new)
        if ok:
            recovery_consume()
            _recovery_journal(
                "nouveau mot de passe pose apres recuperation, "
                "temporaire invalide")
        return ok, message
    return False, "Mot de passe actuel incorrect."


def change_password_with_temp(temp, new, confirm):
    """Changement force sans Basic Auth : le navigateur peut
    garder l'ancien mot de passe en cache et ne jamais proposer
    la saisie du temporaire. Page dediee, temporaire saisi
    dans le formulaire, cinq essais, usage unique."""
    if not new or len(new) < 8:
        return False, "Nouveau mot de passe trop court (8+)."
    if new != confirm:
        return False, "Confirmation differente du nouveau mot de passe."
    if _temp_normalize(new) == _temp_normalize(temp):
        return False, ("Choisissez un mot de passe different du "
                       "temporaire.")
    if not check_temp_password("droneviewer", temp or ""):
        return False, ("Mot de passe temporaire refuse, expire "
                       "ou deja utilise.")
    ok, message = set_password(new)
    if ok:
        recovery_consume()
        _recovery_journal(
            "nouveau mot de passe pose apres recuperation, "
            "temporaire invalide")
    return ok, message


def set_password(new):
    """Pose le meme mot de passe admin et SSH, hash seul.

    Sens admin/Bluetooth -> systeme : le hash est pose sur le
    compte systeme par usermod (verrouillage propre des fichiers
    de comptes, compte jamais verrouille, cle SSH intacte), puis
    recopie en miroir admin. Echec systeme = rien ne change."""
    if not new or len(new) < 8:
        return False, "Nouveau mot de passe trop court (8+)."
    hashed = _crypt_hash(new)
    if not hashed:
        return False, "Echec du hachage."
    old_system = _system_password_hash()
    r = subprocess.run(["usermod", "-p", hashed, "droneviewer"],
                       capture_output=True)
    if r.returncode != 0:
        return False, "Echec de la pose du mot de passe systeme."
    try:
        _write_admin_hash(hashed)
    except OSError:
        if old_system:
            subprocess.run(["usermod", "-p", old_system,
                            "droneviewer"], capture_output=True)
        return False, "Echec de la pose du mot de passe admin."
    # Verification apres pose : systeme et miroir admin doivent
    # accepter le nouveau mot de passe, sinon retour arriere.
    if (_system_password_hash() != hashed
            or not _check_crypt(new, _system_password_hash())):
        if old_system:
            subprocess.run(["usermod", "-p", old_system,
                            "droneviewer"], capture_output=True)
            _write_admin_hash(old_system)
        return False, ("Echec de verification du nouveau mot de "
                       "passe, ancien conserve.")
    return True, "Mot de passe admin et SSH change."


def current_mode():
    return load(CONF["DV_RUN_DIR"] + "/state.json", {}).get("mode", "?")


def wifi_mode_label(mode):
    return {"ap": "point d'accès", "client": "client",
            "ap_client": "point d'accès + client",
            "transition": "transition"}.get(mode, str(mode))


def _mac_norm(value):
    m = re.fullmatch(r"(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}",
                     (value or "").strip())
    return m.group(0).replace("-", ":").upper() if m else ""


def _mac_close(a, b):
    """Signal faible : meme prefixe, dernier octet proche. Les MAC
    Wi-Fi et Bluetooth d'un meme telephone sont souvent voisines,
    mais une MAC se falsifie et les telephones en randomisent :
    jamais une preuve a elle seule."""
    if not a or not b:
        return False
    pa = [int(x, 16) for x in a.split(":")]
    pb = [int(x, 16) for x in b.split(":")]
    return pa[:5] == pb[:5] and abs(pa[5] - pb[5]) <= 2


def _macs_in(text):
    return {_mac_norm(m) for m in re.findall(
        r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", text or "")} - {""}


_neighbor_cache = {"ts": 0.0, "macs": {}}


def _neighbor_macs():
    """Cache IP->MAC 10 s : ARP/baux/ip neigh ne changent pas
    a chaque requete admin."""
    now = time.time()
    if now - _neighbor_cache["ts"] < 10:
        return dict(_neighbor_cache["macs"])
    found = _neighbor_macs_uncached()
    _neighbor_cache.update(ts=now, macs=found)
    return dict(found)


def _neighbor_macs_uncached():
    """MAC du voisinage IP : table ARP et baux DHCP du point
    d'acces. En mode client, c'est la source qui relie l'adresse
    IP d'un acces admin a l'appareil de l'operateur."""
    found = {}
    try:
        lines = open("/proc/net/arp").read().splitlines()[1:]
    except OSError:
        lines = []
    for line in lines:
        parts = line.split()
        if len(parts) >= 4 and _mac_norm(parts[3]):
            found[parts[0]] = _mac_norm(parts[3])
    try:
        lines = []
        for lease_path in (CONF["DV_RUN_DIR"] + "/dnsmasq.leases",
                           "/var/lib/misc/dnsmasq.leases"):
            try:
                lines = open(lease_path).read().splitlines()
                break
            except OSError:
                continue
    except OSError:
        lines = []
    for line in lines:
        parts = line.split()
        if len(parts) >= 3 and _mac_norm(parts[1]):
            found[parts[2]] = _mac_norm(parts[1])
    try:
        out = subprocess.run(["ip", "neigh", "show"], capture_output=True,
                             text=True, timeout=5).stdout
    except Exception:
        out = ""
    for line in out.splitlines():
        parts = line.split()
        macs = _macs_in(line)
        if parts and macs:
            found[parts[0]] = sorted(macs)[0]
    return found


def _client_mac(ip):
    return _neighbor_macs().get(ip, "")


def effective_client_ip(client_ip, forwarded):
    """IP réelle du navigateur. Le portail relaie /admin et
    /recovery depuis 127.0.0.1 : sans cela, l'admin ne voit
    jamais l'appareil de l'opérateur et l'historique MAC reste
    vide. L'en-tête posé par le portail n'est cru que venant de
    loopback ; en accès direct port 8080, il est ignoré, donc
    non falsifiable depuis le réseau."""
    if request_origin.is_loopback(client_ip) and forwarded and \
            re.fullmatch(r"[0-9a-fA-F:.]{3,45}", forwarded.strip()):
        return request_origin.normalize_client_ip(forwarded)
    return request_origin.normalize_client_ip(client_ip)


def _seen_macs_by_source():
    """Tout ce que la carte voit a l'instant present, par source :
    Bluetooth connecte ou appaire, stations Wi-Fi associees au
    point d'acces, voisinage IP. Aucune saisie manuelle."""
    by_source = {}
    commands = (
        ("bt_connected", ["bluetoothctl", "devices", "Connected"]),
        ("bt_paired", ["bluetoothctl", "devices", "Paired"]),
        ("wifi_station", ["iw", "dev", CONF["DV_AP_IFACE"],
                          "station", "dump"]),
    )
    for source, cmd in commands:
        try:
            out = subprocess.run(cmd, capture_output=True, text=True,
                                 timeout=5).stdout
        except Exception:
            out = ""
        by_source[source] = _macs_in(out)
    by_source["neighbor"] = set(_neighbor_macs().values())
    return by_source


def _seen_macs():
    seen = set()
    for macs in _seen_macs_by_source().values():
        seen.update(macs)
    return seen


_mac_history_cache = {"history": None, "dirty": False,
                      "last_flush": 0.0, "saved": ""}


def _mac_history_load():
    """Historique en memoire, fusionne avec les observations
    pas encore ecrites : les lecteurs (scoring) voient tout,
    la SD ne voit qu'une ecriture regroupee."""
    with _mac_lock:
        if _mac_history_cache["history"] is None:
            history = load(MAC_HISTORY, {})
            _mac_history_cache["history"] = \
                history if isinstance(history, dict) else {}
            _mac_history_cache["saved"] = json.dumps(
                _mac_history_cache["history"], sort_keys=True)
        if _mac_history_cache["dirty"] and \
                time.time() - _mac_history_cache["last_flush"] >= 60:
            _mac_history_flush()
        return _mac_history_cache["history"]


def _mac_history_flush():
    history = _mac_history_cache["history"] or {}
    # Borne simple : 90 jours, 200 appareils les plus recents.
    cutoff = time.time() - 90 * 86400
    items = [(mac, rec) for mac, rec in history.items()
             if isinstance(rec, dict) and rec.get("last", 0) >= cutoff]
    items.sort(key=lambda item: item[1].get("last", 0), reverse=True)
    pruned = dict(items[:200])
    serialized = json.dumps(pruned, sort_keys=True)
    _mac_history_cache["history"] = pruned
    _mac_history_cache["dirty"] = False
    _mac_history_cache["last_flush"] = time.time()
    if serialized == _mac_history_cache["saved"]:
        return  # aucun changement utile : pas d'ecriture SD
    os.makedirs(os.path.dirname(MAC_HISTORY), exist_ok=True)
    save(MAC_HISTORY, pruned, 0o600)
    _mac_history_cache["saved"] = serialized


def _mac_history_save(history, force=False):
    """Note l'historique en memoire ; ecriture SD regroupee
    (60 s) sauf evenement utile immediat (admin, appairage)."""
    with _mac_lock:
        _mac_history_cache["history"] = history
        _mac_history_cache["dirty"] = True
        if force or time.time() \
                - _mac_history_cache["last_flush"] >= 60:
            _mac_history_flush()
def record_mac(mac, source, admin=False, now=None):
    """Note une observation. Historique local seulement, jamais
    publie. Les acces admin reussis sont la reference du scoring."""
    mac = _mac_norm(mac)
    if not mac:
        return
    now = int(now or time.time())
    with _mac_lock:
        history = _mac_history_load()
        rec = history.get(mac) or {"seen": 0, "admin": 0, "last": 0,
                                   "last_admin": 0, "sources": {}}
        rec["seen"] = rec.get("seen", 0) + 1
        rec["last"] = now
        sources = rec.get("sources") or {}
        sources[source] = sources.get(source, 0) + 1
        rec["sources"] = sources
        if admin:
            rec["admin"] = rec.get("admin", 0) + 1
            rec["last_admin"] = now
        history[mac] = rec
        _mac_history_save(history, force=admin)


def record_admin_mac(ip):
    """Acces admin reussi : relier l'IP a sa MAC, au plus une
    fois par appareil et par 10 minutes pour ne pas gonfler le
    compteur a chaque page."""
    mac = _client_mac(ip)
    if not mac:
        return
    now = time.time()
    if now - _admin_mac_last_record.get(mac, 0) < 600:
        return
    _admin_mac_last_record[mac] = now
    record_mac(mac, "admin", admin=True)


def _bt_paired_macs():
    """MAC actuellement appairées, ou None si BlueZ ne répond
    pas : une liste vide fiable signifie désappairé, une erreur
    ne doit pas effacer l'état connu."""
    try:
        result = subprocess.run(
            ["bluetoothctl", "devices", "Paired"],
            capture_output=True, text=True, timeout=10)
    except Exception:
        return None
    if result.returncode != 0:
        return None
    return _macs_in(result.stdout)


def _bt_pairing_rec(history, mac, now):
    rec = history.get(mac)
    if not isinstance(rec, dict):
        rec = {"seen": 0, "admin": 0, "last": now,
               "last_admin": 0, "sources": {}}
        history[mac] = rec
    return rec


def update_bt_pairing_history(history, paired_macs, now=None):
    """Met à jour l'historique d'association depuis la liste
    complète des appareils appairés maintenant. Fonction pure
    sur le dictionnaire, testée : première et dernière
    association, nombre, encore appairé ou désappairé depuis.
    Un appairage déjà présent à la première observation amorce
    l'historique à cette date, sans inventer un passé inconnu ;
    les observations suivantes ne gonflent pas le compteur."""
    now = int(now or time.time())
    paired = {_mac_norm(mac) for mac in paired_macs} - {""}
    for mac in paired:
        rec = _bt_pairing_rec(history, mac, now)
        if not rec.get("bt_pair_count"):
            rec["bt_pair_count"] = 1
            rec["bt_paired_first"] = now
            rec["bt_paired_last"] = now
        elif not rec.get("bt_currently_paired"):
            rec["bt_pair_count"] += 1
            rec["bt_paired_last"] = now
            rec.setdefault("bt_paired_first", now)
        rec["bt_currently_paired"] = True
        rec["bt_unpaired_at"] = 0
        rec["bt_paired_seen"] = now
        rec["last"] = max(rec.get("last", 0), now)
    for mac, rec in history.items():
        if mac not in paired and isinstance(rec, dict) \
                and rec.get("bt_currently_paired"):
            rec["bt_currently_paired"] = False
            rec["bt_unpaired_at"] = now
            rec["last"] = max(rec.get("last", 0), now)
    return history


def sync_bt_pairing_history(paired_macs=None, now=None):
    """Persiste l'état d'association constaté. paired_macs None
    = relire BlueZ ; échec de lecture = ne rien changer."""
    if paired_macs is None:
        paired_macs = _bt_paired_macs()
    if paired_macs is None:
        return
    with _mac_lock:
        history = update_bt_pairing_history(
            _mac_history_load(), paired_macs, now)
        _mac_history_save(history)


def record_bt_pairing(mac, now=None):
    """Association réussie initiée par la carte : événement
    daté, même si l'appareil se désappaire juste après."""
    mac = _mac_norm(mac)
    if not mac:
        return
    now = int(now or time.time())
    with _mac_lock:
        history = _mac_history_load()
        rec = _bt_pairing_rec(history, mac, now)
        if rec.get("bt_currently_paired") and \
                rec.get("bt_pair_count"):
            rec["bt_paired_seen"] = now
        else:
            rec["bt_pair_count"] = rec.get("bt_pair_count", 0) + 1
            rec.setdefault("bt_paired_first", now)
            rec["bt_paired_last"] = now
            rec["bt_currently_paired"] = True
            rec["bt_unpaired_at"] = 0
            rec["bt_paired_seen"] = now
        rec["last"] = max(rec.get("last", 0), now)
        _mac_history_save(history, force=True)


def _bt_name_norm(name):
    return " ".join(str(name or "").split()).casefold()[:40]


def record_bt_names(names, now=None):
    """Note le nom Bluetooth associé à chaque MAC vue. Le nom
    sert au scoring : un appareil déjà associé dont le nom
    annoncé est toujours le même est très probablement le
    téléphone de l'opérateur. Historique local seulement,
    jamais affiché à l'écran. Un nom seul ne prouve rien."""
    now = int(now or time.time())
    clean = {}
    for mac, name in (names or {}).items():
        mac = _mac_norm(mac)
        name = " ".join(str(name or "").split())[:40]
        if mac and name:
            clean[mac] = name
    if not clean:
        return
    with _mac_lock:
        history = _mac_history_load()
        for mac, name in clean.items():
            rec = _bt_pairing_rec(history, mac, now)
            rec["bt_name"] = name
            rec["bt_name_seen"] = now
            rec["last"] = max(rec.get("last", 0), now)
        _mac_history_save(history)


def _observe_macs():
    for source, macs in _seen_macs_by_source().items():
        for mac in macs:
            record_mac(mac, source)
    # Associations passées : amorçage et transitions, toutes
    # les 30 s par la surveillance récupération.
    sync_bt_pairing_history()


def _mac_proximity_points(candidate, admin_macs):
    """Proximite avec une MAC ayant deja obtenu l'admin. Les MAC
    Wi-Fi et Bluetooth d'un meme telephone sont souvent voisines,
    mais une MAC se falsifie : signal, jamais preuve seule."""
    best = 0
    reason = ""
    pa = [int(x, 16) for x in candidate.split(":")]
    for mac in admin_macs:
        pb = [int(x, 16) for x in mac.split(":")]
        if candidate == mac:
            points, label = 50, "mac-admin-exacte"
        elif pa[:5] == pb[:5] and abs(pa[5] - pb[5]) <= 2:
            points, label = 38, "mac-proche-admin"
        elif pa[:5] == pb[:5] and abs(pa[5] - pb[5]) <= 16:
            points, label = 28, "mac-voisine-admin"
        elif pa[:3] == pb[:3]:
            points, label = 14, "meme-constructeur"
        else:
            continue
        if points > best:
            best, reason = points, label
    return best, reason


def score_mac_candidate(candidate, history, present_sources,
                        requester_mac="", now=None):
    """Score auditable d'une MAC candidate, 0 a environ 120.

    Association Bluetooth passee (gros bonus), frequence
    d'apparition, acces admin passes, recence,
    proximite avec une MAC admin connue, presence actuelle
    (Bluetooth connecte, station Wi-Fi, voisinage, page publique
    de recuperation). Fonction pure : testee sur donnees simulees.
    """
    now = int(now or time.time())
    candidate = _mac_norm(candidate)
    if not candidate:
        return 0, []
    rec = history.get(candidate) or {}
    admin_macs = [mac for mac, item in history.items()
                  if isinstance(item, dict) and item.get("admin", 0) > 0]
    score, reason = _mac_proximity_points(candidate, admin_macs)
    reasons = [reason] if reason else []
    admin_count = rec.get("admin", 0)
    if admin_count:
        score += min(20, 5 * admin_count)
        reasons.append("acces-admin-x%d" % admin_count)
    # Déjà associé par le passé, même désappairé depuis : gros
    # bonus, devant les inconnues. L'ancien historique sans
    # champs dédiés compte aussi via la source bt_paired notée
    # à l'époque. Signal seulement, jamais affiché à l'écran.
    pair_count = rec.get("bt_pair_count", 0)
    if not pair_count and (rec.get("sources") or {}).get(
            "bt_paired"):
        pair_count = 1
    if pair_count:
        score += 60 + min(10, 2 * (pair_count - 1))
        reasons.append("bt-deja-associe")
        if rec.get("bt_currently_paired"):
            score += 10
            reasons.append("bt-encore-appaire")
    seen = rec.get("seen", 0)
    if seen:
        # Paliers simples, lisibles : la frequence compte, sans
        # ecraser le reste quand un appareil est toujours la.
        score += 20 if seen >= 100 else 16 if seen >= 30 else \
            12 if seen >= 10 else 8 if seen >= 3 else 4
        reasons.append("vue-x%d" % seen)
    age = now - rec.get("last", 0)
    if rec.get("last") and age < 3600:
        score += 10
        reasons.append("vue-recente")
    elif rec.get("last") and age < 86400:
        score += 6
        reasons.append("vue-aujourdhui")
    elif rec.get("last") and age < 30 * 86400:
        score += 3
        reasons.append("vue-ce-mois")
    present_points = {"bt_connected": 20, "wifi_station": 10,
                      "bt_discovered": 8, "neighbor": 5,
                      "bt_paired": 4, "bt_known": 2, "bt_nap": 25}
    for source in present_sources:
        if source in present_points:
            score += present_points[source]
            reasons.append(source)
    if requester_mac and candidate == _mac_norm(requester_mac):
        score += 10
        reasons.append("page-recuperation")
    return score, reasons



REASON_LABELS = {
    "mac-admin-exacte": "MAC déjà vue en admin",
    "mac-proche-admin": "MAC proche d'un appareil admin",
    "mac-voisine-admin": "MAC voisine d'un appareil admin",
    "meme-constructeur": "même constructeur qu'un appareil admin",
    "vue-recente": "vue récemment",
    "vue-aujourdhui": "vue aujourd'hui",
    "vue-ce-mois": "vue ce mois-ci",
    "bt_connected": "Bluetooth connecté",
    "bt_paired": "Bluetooth appairé",
    "bt-deja-associe": "déjà associé par le passé",
    "bt-encore-appaire": "encore appairé",
    "bt_discovered": "Bluetooth visible",
    "wifi_station": "connecté au Wi-Fi de la carte",
    "neighbor": "dans le voisinage IP",
    "page-recuperation": "page récupération ouverte depuis lui",
    "rssi-proche": "signal Bluetooth fort",
    "rssi-moyen": "signal Bluetooth moyen",
    "bt_known": "déjà connu de la carte",
    "nom-connu-coherent": "nom Bluetooth connu et cohérent",
    "nom-deja-associe": "nom d'un appareil déjà associé",
    "nom-annonce": "nom Bluetooth annoncé",
    "nom-mac": "nom réduit à une adresse",
    "ig-partage-nom": "partage Internet au nom du téléphone",
    "ig-partage-mac": "passerelle Internet proche du téléphone",
    "ig-partage-connu": "partage Internet actif, téléphone déjà associé",
    "ap-station-nom": "connecté au point d’accès au nom du téléphone",
    "bt-partage": "partage Internet Bluetooth actif",
    "bt_nap": "partage de connexion Bluetooth annoncé",
}


def reason_labels(reasons):
    """Raisons du scoring en français lisible, terrain."""
    labels = []
    for reason in reasons:
        if reason.startswith("acces-admin-x"):
            labels.append("admin déjà ouvert %s fois"
                          % reason.rsplit("x", 1)[1])
        elif reason.startswith("vue-x"):
            labels.append("vue %s fois" % reason.rsplit("x", 1)[1])
        else:
            labels.append(REASON_LABELS.get(reason, reason))
    return ", ".join(labels) or "aucun signal particulier"


def _bt_name_points(mac, name, history):
    """Points du nom Bluetooth associé à la MAC. Nom connu et
    toujours le même pour un appareil déjà associé : gros
    signal. Même nom qu'un appareil déjà associé sous une
    autre MAC : signal moyen, les adresses tournent. Nom
    humain annoncé : petit signal. Nom réduit à une adresse,
    typique d'un appareil LE anonyme : malus. Un nom seul ne
    prouve rien, il départage parmi les autres signaux."""
    rec = history.get(mac) or {}
    known = _bt_name_norm(rec.get("bt_name"))
    current = _bt_name_norm(name)
    pair_count = rec.get("bt_pair_count", 0)
    if known and pair_count and (not current or current == known):
        return 30, "nom-connu-coherent"
    if current and re.fullmatch(
            r"[0-9a-f]{2}(?:[-:][0-9a-f]{2}){5}", current):
        return -10, "nom-mac"
    if current:
        for other_mac, other in history.items():
            if other_mac != mac and isinstance(other, dict) \
                    and other.get("bt_pair_count") \
                    and _bt_name_norm(other.get("bt_name")) == current:
                return 25, "nom-deja-associe"
        if len(current) >= 3:
            return 5, "nom-annonce"
    return 0, ""


def _share_name_norm(name):
    return re.sub(r"[^a-z0-9]+", "", _bt_name_norm(name))


def _share_points(mac, name, history, share):
    """Opportunité mode AP : l'opérateur partage souvent sa
    connexion (Internet Gateway attachée au hotspot de son
    téléphone) ou est connecté au point d'accès de la carte.
    Nom du partage ou de la station égal au nom Bluetooth connu,
    ou MAC de passerelle voisine de la MAC Bluetooth : signal
    fort, loin devant les inconnus. Partage actif sans
    corrélation de nom : bonus aux seuls téléphones déjà
    associés, le partage vient très probablement de l'opérateur,
    mais peut venir d'un autre appareil, d'où pas de bonus aux
    inconnus. Journal seulement, rien à l'écran."""
    if not share:
        return 0, ""
    rec = history.get(mac) or {}
    known = _share_name_norm(rec.get("bt_name") or name)
    share_names = {_share_name_norm(n) for n in
                   (share.get("names") or []) if n}
    if known and known in share_names:
        return 80, ("ig-partage-nom" if share.get("attached")
                    else "ap-station-nom")
    if _mac_norm(share.get("bt_mac") or "") == mac:
        return 90, "bt-partage"
    gateway = _mac_norm(share.get("gateway_mac") or "")
    if gateway and (gateway == mac or _mac_close(gateway, mac)):
        return 80, "ig-partage-mac"
    if share.get("attached") and rec.get("bt_pair_count"):
        return 35, "ig-partage-connu"
    return 0, ""


def bt_share_active():
    """Partage de connexion Bluetooth actif : route par défaut
    via une interface PAN (bnep*). Voie réseau en mode point
    d'accès quand le Wi-Fi est occupé par les spectateurs :
    Internet pour la carte seule, débit faible, jamais pour le
    flux spectateurs qui reste local. Retourne (actif, MAC de
    passerelle ou ""). Détection seulement : l'association et
    l'activation du partage restent le geste de l'opérateur sur
    son téléphone, connexion PAN automatique non validée."""
    try:
        out = subprocess.run(["ip", "route", "show", "default"],
                             capture_output=True, text=True,
                             timeout=5).stdout
    except Exception:
        return False, ""
    for line in out.splitlines():
        m = re.search(r"default via ([0-9.]+) dev (bnep\d+)", line)
        if m:
            return True, _neighbor_macs().get(m.group(1), "")
    return False, ""


def bt_share_addresses():
    """Adresses du partage Internet Bluetooth actif, si présent :
    IP du téléphone passerelle, IP de la carte sur l'interface
    PAN bnep*, interface. Dict vide si partage inactif ou
    adresses inconnues : rien n'est inventé pour le fichier de
    récupération."""
    try:
        out = subprocess.run(["ip", "route", "show", "default"],
                             capture_output=True, text=True,
                             timeout=5).stdout
    except Exception:
        return {}
    for line in out.splitlines():
        m = re.search(r"default via ([0-9.]+) dev (bnep\d+)", line)
        if not m:
            continue
        gateway, iface = m.group(1), m.group(2)
        card = ""
        try:
            addr = subprocess.run(
                ["ip", "-4", "-o", "addr", "show", "dev", iface],
                capture_output=True, text=True, timeout=5).stdout
            found = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/", addr)
            card = found.group(1) if found else ""
        except Exception:
            card = ""
        return {"gateway_ip": gateway, "card_ip": card,
                "iface": iface}
    return {}


def operator_share_signals():
    """Signaux partage Internet / point d'accès, lus localement :
    état du manager (mode, Internet Gateway attachée, SSID du
    partage), baux DHCP du point d'accès (nom des stations),
    passerelle par défaut et sa MAC de voisinage. Aucun secret :
    ni mot de passe Wi-Fi, ni contenu. {} si rien d'exploitable."""
    state = load(CONF["DV_RUN_DIR"] + "/state.json", {})
    ig = state.get("ig") or {}
    attached = bool(ig.get("attached"))
    names = []
    if attached and ig.get("ssid"):
        names.append(ig["ssid"])
    if state.get("mode") in ("ap", "ap_client"):
        try:
            lines = []
            for lease_path in (CONF["DV_RUN_DIR"] + "/dnsmasq.leases",
                               "/var/lib/misc/dnsmasq.leases"):
                try:
                    lines = open(lease_path).read().splitlines()
                    break
                except OSError:
                    continue
        except OSError:
            lines = []
        for line in lines:
            parts = line.split()
            if len(parts) >= 4 and parts[3] != "*":
                names.append(parts[3])
    gateway_mac = ""
    if attached:
        try:
            out = subprocess.run(["ip", "route", "show", "default"],
                                 capture_output=True, input="", text=True,
                                 timeout=5).stdout
        except Exception:
            out = ""
        m = re.search(r"default via ([0-9.]+)", out)
        if m:
            gateway_mac = _neighbor_macs().get(m.group(1), "")
    bt_active, bt_gateway = bt_share_active()
    if bt_active:
        attached = True
        gateway_mac = gateway_mac or bt_gateway
    if not attached and not names:
        return {}
    return {"attached": attached, "names": names,
            "gateway_mac": gateway_mac,
            "bt_mac": bt_gateway if bt_active else ""}


# Reference interne du score, journal seulement, jamais a
# l'ecran terrain : telephone operateur etabli sur cette
# carte, visible, encore appaire, nom coherent, partage de
# connexion annonce, signal fort, sans partage actif ni MAC
# admin. Somme des poids : association passee 70, encore
# appaire 10, vue souvent 20, vue recente 10, appaire 4,
# visible 8, connu 2, partage annonce 25, nom coherent 30,
# signal fort 6, total 185. Cas reel 2026-12-21 23 h 58 :
# Pixel 179, soit 97 % de cette reference, loin devant les
# inconnus. Un partage actif ou une MAC admin peut depasser
# la reference, pourcentage alors plafonne a 100.
BT_SCORE_REFERENCE_MAX = 185


def bt_score_percent(score):
    """Score rapporte a la reference operateur etabli, en
    pourcentage interne borne 0 a 100. Classement inchangé,
    premier qui repond inchangé, affichage terrain inchangé."""
    return max(0, min(100, round(
        score * 100 / BT_SCORE_REFERENCE_MAX)))


def select_bt_test_candidate(candidates, history, requester_mac="",
                             rssi=None, now=None, names=None,
                             share=None):
    """Choisit l'appareil Bluetooth candidat du test, fonction
    pure testée sur données simulées. candidates : MAC -> sources
    Bluetooth (bt_connected, bt_paired, bt_discovered, bt_known).
    names : MAC -> nom Bluetooth annoncé. Retourne (meilleur ou
    None, liste triée [(score, MAC, raisons)], égalité en tête
    ou non). En cas d'égalité, le parcours sollicite les
    candidats à égalité et le premier qui répond obtient le
    fichier ; une MAC déjà associée par le passé, au nom connu
    et cohérent, gagne beaucoup de points et passe devant les
    inconnues."""
    rssi = rssi or {}
    names = names or {}
    scored = []
    for mac, sources in candidates.items():
        score, reasons = score_mac_candidate(
            mac, history, sources, requester_mac, now)
        points, reason = _bt_name_points(mac, names.get(mac),
                                         history)
        if points:
            score += points
            reasons = reasons + [reason]
        points, reason = _share_points(mac, names.get(mac),
                                       history, share)
        if points:
            score += points
            reasons = reasons + [reason]
        level = rssi.get(mac)
        if level is not None and level >= -60:
            score += 6
            reasons = reasons + ["rssi-proche"]
        elif level is not None and level >= -75:
            score += 3
            reasons = reasons + ["rssi-moyen"]
        scored.append((score, mac, reasons))
    scored.sort(reverse=True)
    tie = len(scored) > 1 and scored[0][0] == scored[1][0]
    best = scored[0] if scored and not tie else None
    return best, scored, tie


def race_candidates(scored, tie):
    """Candidats à solliciter : le meilleur seul s'il est clair,
    le groupe à égalité en tête sinon. Réévaluer ne doit pas
    élargir la course à tous les appareils vus : cas réel du
    2026-12-21, le Pixel classé loin devant, puis les réessais
    partaient vers des inconnus après réévaluation."""
    if not scored:
        return []
    top = scored[0][0]
    if tie:
        return [mac for score, mac, _r in scored if score == top]
    return [scored[0][1]]


def merge_bt_known_candidates(candidates, names, history):
    """Ajoute les appareils déjà associés par le passé, même
    désappairés et non découverts à l'instant : un téléphone
    Android désassocié n'est pas forcément visible au balayage,
    mais la carte connaît son adresse et peut lui demander
    l'association directement, Bluetooth allumé. C'est le cas
    réel du 2026-12-21 : sans cela, le téléphone de l'opérateur
    était absent des candidats et la carte sollicitait des
    inconnus. Fonction pure sur les dictionnaires."""
    candidates = {mac: set(sources)
                  for mac, sources in candidates.items()}
    names = dict(names or {})
    for mac, rec in history.items():
        if not isinstance(rec, dict) or not rec.get("bt_pair_count"):
            continue
        mac = _mac_norm(mac)
        if mac:
            candidates.setdefault(mac, set()).add("bt_known")
            if rec.get("bt_name"):
                names.setdefault(mac, rec["bt_name"])
    return candidates, names


def _bt_visible_candidates(scan=True):
    """Appareils Bluetooth vus maintenant : connectés, appairés,
    et découverts par un balayage court. Retourne (candidats,
    noms, RSSI). Le téléphone doit être visible : écran Bluetooth
    des réglages ouvert sur Android. scan=False : relecture
    rapide sans balayage, pour réévaluer la sélection pendant
    les réessais, un appareil qui vient de s'associer doit
    prendre la main immédiatement."""
    candidates = {}
    names = {}

    def run(cmd, timeout=10):
        try:
            return subprocess.run(cmd, capture_output=True, input="",
                                  text=True,
                                  timeout=timeout).stdout
        except Exception:
            return ""

    if scan:
        run(["bluetoothctl", "--timeout", "5", "scan", "on"], 10)
    for source, cmd in (
            ("bt_discovered", ["bluetoothctl", "devices"]),
            ("bt_connected", ["bluetoothctl", "devices", "Connected"]),
            ("bt_paired", ["bluetoothctl", "devices", "Paired"])):
        for line in run(cmd).splitlines():
            parts = line.split(None, 2)
            if len(parts) >= 2 and parts[0] == "Device":
                mac = _mac_norm(parts[1])
                if mac:
                    candidates.setdefault(mac, set()).add(source)
                    if len(parts) == 3:
                        names[mac] = parts[2][:40]
    rssi = {}
    for mac in list(candidates)[:16]:
        info = run(["bluetoothctl", "info", mac], 5)
        m = re.search(r"RSSI:.*?\((-?\d+)\)", info)
        if m:
            rssi[mac] = int(m.group(1))
        if "00001116" in info:
            # NAP annoncé : ce téléphone sait partager sa
            # connexion en Bluetooth, signal opérateur fort.
            candidates[mac].add("bt_nap")
    # Amorcer ou mettre à jour l'historique d'association avec
    # l'état constaté, avant le classement des candidats, et
    # noter le nom associé à chaque MAC pour le scoring.
    sync_bt_pairing_history()
    record_bt_names(names)
    return candidates, names, rssi


def _bt_device_macs(kind):
    """MAC des appareils appairés ou connectés, selon kind."""
    try:
        out = subprocess.run(
            ["bluetoothctl", "devices", kind],
            capture_output=True, input="", text=True, timeout=10).stdout
    except Exception:
        return set()
    return set(_macs_in(out))


def _bt_purge_paired(candidates, visible=None):
    """Purge des associations côté carte, en début de séquence.

    Cas réel 2026-12-21 : Pixel encore appairé côté carte,
    aucune demande d'appairage à attendre, et Android refuse
    l'Object Push en connexion refusée, tentative après
    tentative. Une ancienne association peut donc bloquer
    sans rien montrer à l'opérateur. On purge avant la
    demande d'association et l'envoi : tous les appareils
    appairés mais non connectés, candidat compris, pour
    repartir sur une association fraîche demandée par la
    carte. Un appareil connecté est conservé : partage
    Bluetooth Internet en cours ou appareil utile, on ne le
    casse pas. L'historique de scoring, nom et passé associé,
    est synchronisé avant et après et conservé : la purge ne
    touche que l'association actuelle. Retourne les MAC
    purgées.

    Exception candidat non visible : purger son association
    le rend introuvable, un téléphone Android n'est
    découvrable qu'écran Bluetooth ouvert, et la demande
    d'association échoue ensuite en « not available » en
    boucle, cas réel du 2026-12-21 à 23 h 21 et 23 h 29,
    aucun fichier reçu. visible = appareils vus au balayage
    (RSSI présent). Un candidat appairé mais non visible est
    conservé : l'envoi direct vers l'appareil appairé est la
    voie qui a marché. visible=None : ancien comportement,
    tout purger hors connectés."""
    sync_bt_pairing_history()
    connected = _bt_device_macs("Connected")
    keep = set()
    if visible is not None:
        keep = {mac for mac in candidates if mac not in visible}
    purged = []
    for mac in sorted(_bt_device_macs("Paired") - connected
                      - keep):
        try:
            subprocess.run(["bluetoothctl", "remove", mac],
                           capture_output=True, input="", text=True,
                           timeout=15)
        except Exception:
            pass
        if not _bt_is_paired(mac):
            purged.append(mac)
    sync_bt_pairing_history()
    return purged


def _bt_prepare(mac):
    """Avant l'envoi : confiance explicite seulement. Pas de
    connexion générique : bluetoothctl connect tente tous les
    profils, audio compris, échoue en Protocol not available
    et peut faire retomber le lien avant l'envoi, cas réel
    2026-12-21. La session OBEX établit elle-même la
    connexion fichier vers le téléphone."""
    try:
        subprocess.run(["bluetoothctl", "trust", mac],
                       capture_output=True, input="", text=True, timeout=10)
    except Exception:
        pass


def _obex_detail(result):
    """Détail journal d'un échec OBEX, sans MAC complète."""
    clean = re.sub(r"\x1b\[[0-9;]*m", "",
                   (result.stderr or "") + (result.stdout or ""))
    clean = re.sub(r"\b(?:[0-9A-Fa-f]{2}:){4}([0-9A-Fa-f]{2}:"
                   r"[0-9A-Fa-f]{2})\b", r"..:\1", clean)
    return " ".join(clean.split())[-160:]


def _opp_channel(mac):
    """Canal RFCOMM OBEX Object Push annonce par l'appareil,
    lu en SDP. Repli 7, canal vu sur Pixel, si SDP muet."""
    try:
        out = subprocess.run(
            ["sdptool", "search", "--bdaddr", mac, "OPUSH"],
            capture_output=True, input="", text=True, timeout=20).stdout
    except Exception:
        out = ""
    m = re.search(r"OBEX Object Push.*?Channel:\s*(\d+)",
                  out, re.S)
    return int(m.group(1)) if m else 7


TEST_FILE = "droneviewer-test-transfert.html"
TEMP_FILE = "droneviewer-recuperation.html"


def _obex_push(mac, text, filename=TEST_FILE):
    """Pousse un petit fichier texte en Bluetooth OBEX/OPP vers
    l'appareil candidat, en RFCOMM direct depuis ce processus.

    Pourquoi pas obexd : cas reel 2026-12-21, session D-Bus
    creee mais interface ObjectPush1 jamais exposee, envoi
    impossible, alors que le canal OPP du Pixel repond en
    RFCOMM direct et accepte le PUT. Ici, protocole OBEX
    minimal et auditable : CONNECT, PUT nom/type/longueur/
    corps, succes seulement sur reponse 0xA0 du telephone,
    donc transfert confirme complet. Aucun fichier local
    portant le temporaire n'est ecrit sur la carte."""
    import struct

    def hdr_text(code, value):
        raw = value.encode("utf-16-be") + b"\x00\x00"
        return bytes([code]) + struct.pack(">H", len(raw) + 3) + raw

    def hdr_bytes(code, raw):
        return bytes([code]) + struct.pack(">H", len(raw) + 3) + raw

    def packet(op, payload=b""):
        return bytes([op]) + struct.pack(
            ">H", len(payload) + 3) + payload

    def read_packet(sock):
        head = b""
        while len(head) < 3:
            chunk = sock.recv(3 - len(head))
            if not chunk:
                raise OSError("reponse OBEX interrompue")
            head += chunk
        length = struct.unpack(">H", head[1:3])[0]
        data = head
        while len(data) < length:
            chunk = sock.recv(length - len(data))
            if not chunk:
                raise OSError("reponse OBEX interrompue")
            data += chunk
        return data

    body = text.encode("utf-8")
    channel = _opp_channel(mac)
    sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM,
                         socket.BTPROTO_RFCOMM)
    # 30 s : le temps d'accepter le fichier sur le telephone,
    # puis reessai rapide plutot qu'une longue attente.
    sock.settimeout(30)
    try:
        try:
            sock.connect((mac, channel))
        except ConnectionRefusedError:
            # Refus avant tout transfert : signature du cas
            # residuel du 2026-12-21 a 23 h 58, telephone
            # desassocie cote Android mais encore appaire cote
            # carte. A distinguer d'un refus OBEX apres
            # connexion, qui ne doit pas faire oublier un
            # telephone deja associe.
            return False, ("Connexion Bluetooth refusee avant "
                           "transfert. [ConnectionRefusedError]")
        sock.sendall(packet(
            0x80, bytes([0x10, 0]) + struct.pack(">H", 4096)))
        resp = read_packet(sock)
        if not resp or resp[0] != 0xA0:
            return False, ("Le telephone refuse le fichier. "
                           "Ecran Bluetooth ouvert, acceptez "
                           "l'association puis le fichier.")
        max_packet = struct.unpack(">H", resp[5:7])[0] \
            if len(resp) >= 7 else 1024
        max_packet = max(256, min(max_packet, 4096))
        mime = (b"text/html\x00" if filename.endswith(".html")
                else b"text/plain\x00")
        headers = (hdr_text(0x01, filename)
                   + hdr_bytes(0x42, mime)
                   + bytes([0xC3]) + struct.pack(">I", len(body)))
        # PUT en morceaux bornes par le paquet negocie :
        # Body 0x48 puis EndOfBody 0x49 sur le dernier.
        offset = 0
        first = True
        while True:
            room = max_packet - 3 - (len(headers) if first else 0) - 3
            chunk = body[offset:offset + max(1, room)]
            offset += len(chunk)
            last = offset >= len(body)
            payload = (headers if first else b"") + hdr_bytes(
                0x49 if last else 0x48, chunk)
            sock.sendall(packet(0x82 if last else 0x02, payload))
            resp = read_packet(sock)
            if resp and resp[0] == 0xA0 and last:
                try:
                    sock.sendall(packet(0x81))
                    read_packet(sock)
                except Exception:
                    pass
                return True, ""
            if resp and resp[0] == 0x90 and not last:
                first = False
                continue
            return False, ("Envoi refuse par le telephone. "
                           "Acceptez le fichier sur le "
                           "telephone, puis reessayez.")
    except Exception as exc:
        return False, ("Le telephone refuse le fichier. "
                       "Ecran Bluetooth ouvert, acceptez "
                       "l'association puis le fichier. [%s]"
                       % type(exc).__name__)
    finally:
        try:
            sock.close()
        except Exception:
            pass


def _bt_is_paired(mac):
    try:
        out = subprocess.run(
            ["bluetoothctl", "info", mac], capture_output=True, input="",
            text=True, timeout=10).stdout
    except Exception:
        return False
    return "Paired: yes" in out


def _bt_has_file_service(mac):
    """Service fichier OBEX Object Push annoncé par l'appareil.
    Retourne True, False si les services sont résolus et le
    service absent, None si inconnu. Un candidat sans service
    fichier, appareil LE anonyme ou autre machine, est écarté
    au lieu de s'obstiner 5 minutes dessus : cas réel du
    2026-12-21, OBEX « Unable to find service record » en boucle
    vers de mauvais candidats pendant que le téléphone attendait."""
    try:
        out = subprocess.run(
            ["bluetoothctl", "info", mac], capture_output=True, input="",
            text=True, timeout=10).stdout
    except Exception:
        return None
    if "00001105" in out or "OBEX Object Push" in out:
        return True
    if "ServicesResolved: yes" in out and "UUID:" in out:
        return False
    return None


def _bt_forget(mac):
    """Oublie une association résiduelle côté carte. Cas réel :
    l'opérateur a désassocié la carte sur son téléphone, la
    carte croit encore le téléphone appairé, elle ne demande
    donc aucune association et l'envoi du fichier est refusé
    en silence. Oublier l'ancien lien permet de redemander
    l'association dans les deux sens. L'historique passé est
    conservé, seul l'état actuel passe à désappairé."""
    try:
        subprocess.run(["bluetoothctl", "remove", mac],
                       capture_output=True, input="", text=True, timeout=15)
    except Exception:
        pass
    sync_bt_pairing_history()
    return not _bt_is_paired(mac)


def _bt_pair(mac):
    """La carte initie l'association vers le téléphone retenu.
    Retourne (appairé, refus clair, détail journal). L'opérateur
    accepte sur son écran ; l'agent de la carte accepte de son
    côté sans code. Un refus explicite arrête les réessais, un
    simple délai laisse la boucle réessayer.

    Adresse déjà connue de BlueZ, cas du téléphone déjà associé
    par le passé : demande directe, sans balayage. Le téléphone
    n'a pas besoin d'être découvrable, Bluetooth allumé suffit,
    la carte le page à son adresse. Balayage seulement si
    l'appareil est inconnu de BlueZ, puis arrêt du balayage :
    une découverte en cours pendant l'association la perturbe
    et noie le journal."""
    if _bt_is_paired(mac):
        record_bt_pairing(mac)
        return True, False, "deja appaire"
    for cmd in (["bluetoothctl", "power", "on"],
                ["bluetoothctl", "pairable", "on"],
                ["bluetoothctl", "discoverable", "on"]):
        try:
            subprocess.run(cmd, capture_output=True, input="", text=True,
                           timeout=15)
        except Exception:
            pass
    def try_pair(seconds):
        try:
            result = subprocess.run(
                ["bluetoothctl", "--timeout", str(seconds),
                 "pair", mac],
                capture_output=True, input="", text=True,
                timeout=seconds + 10)
            return (result.stdout or "") + (result.stderr or "")
        except Exception as exc:
            return "association interrompue (%s)" % exc

    # Demande directe a l'adresse connue d'abord, sans exiger
    # la visibilite : un telephone Android n'est decouvrable
    # qu'ecran Bluetooth ouvert, mais il repond au paging a son
    # adresse Bluetooth allume. Cas reel 2026-12-22 : apres
    # oubli de l'association residuelle, trois balayages de
    # 12 s ont echoue "non visible" avant l'appairage, plus
    # d'une minute perdue. Balayage court seulement si la
    # demande directe echoue, pour les appareils vraiment
    # inconnus de BlueZ.
    output = try_pair(18)
    if not (_bt_is_paired(mac)
            or "Pairing successful" in output):
        for cmd in (["bluetoothctl", "--timeout", "6",
                     "scan", "on"],
                    ["bluetoothctl", "scan", "off"]):
            try:
                subprocess.run(cmd, capture_output=True,
                               input="", text=True, timeout=12)
            except Exception:
                pass
        try:
            info = subprocess.run(
                ["bluetoothctl", "info", mac],
                capture_output=True, input="", text=True,
                timeout=10)
            known = info.returncode == 0 and "not available" \
                not in (info.stdout + info.stderr).lower()
        except Exception:
            known = False
        if known:
            output = try_pair(18)
        elif "not available" in output.lower():
            return False, False, ("appareil non visible, ecran "
                                  "Bluetooth du telephone a ouvrir")
    if _bt_is_paired(mac) or "Pairing successful" in output:
        record_bt_pairing(mac)
        try:
            subprocess.run(["bluetoothctl", "trust", mac],
                           capture_output=True, input="",
                           timeout=10)
        except Exception:
            pass
        return True, False, "association reussie"
    low = output.lower()
    clear_refusal = any(word in low for word in (
        "authenticationcanceled", "authentication canceled",
        "authenticationcancelled", "authentication cancelled",
        "pairing canceled", "pairing cancelled"))
    # Détail journal propre : sans codes couleur, sans MAC
    # complète, dernière ligne utile seulement.
    clean = re.sub(r"\x1b\[[0-9;]*m", "", output)
    clean = re.sub(r"\b(?:[0-9A-Fa-f]{2}:){4}([0-9A-Fa-f]{2}:"
                   r"[0-9A-Fa-f]{2})\b", r"..:\1", clean)
    lines = [line.strip() for line in clean.splitlines()
             if line.strip() and "[CHG]" not in line
             and "[NEW]" not in line and "[DEL]" not in line]
    detail = " ".join(lines)[-160:] or "sans reponse"
    return False, clear_refusal, detail


def _push_with_pairing(candidates, text, filename, kind,
                       on_message, refresh_candidates=None, on_start=None,
                       visible=None):
    """Association si besoin, puis envoi réessayé pendant la
    durée configurée, 5 minutes par défaut. Candidats sollicités
    à tour de rôle, dans l'ordre du classement : un seul
    bluetoothctl à la fois, l'adaptateur est unique et des
    demandes parallèles se perturbent, cas réel du 2026-12-21
    où deux inconnus à égalité étaient sollicités en même temps
    pendant que le téléphone de l'opérateur attendait. Le
    premier qui répond et accepte obtient le fichier, les
    autres ne sont plus sollicités. L'opérateur, à l'initiative,
    est très probablement ce premier ; sinon il recommence.
    Annulation entre les tentatives. La sélection est réévaluée
    à chaque tour si refresh_candidates est fourni : un appareil
    qui vient de s'associer ou de répondre prend la main
    immédiatement, au lieu de s'obstiner 5 minutes sur les
    candidats du départ. Un candidat sans service fichier est
    écarté. Retourne (succès, message terrain, appareil gagnant
    ou ""). Détail au journal."""
    if isinstance(candidates, str):
        candidates = [candidates]
    candidates = list(dict.fromkeys(candidates))
    cancel = _recovery_cancel[kind]
    duration = max(1, dvconfig.get_int(
        "DV_RECOVERY_RETRY_SEC", 300))
    interval = max(1, dvconfig.get_int(
        "DV_RECOVERY_RETRY_INTERVAL_SEC", 3))
    deadline = time.time() + duration
    if on_start is not None:
        # Échéance vraie côté carte : le sablier camembert de
        # l'interface se synchronise dessus, pas décoratif.
        on_start(int(deadline), duration)
    # Purge des anciennes associations avant demande et
    # envoi, candidat compris s'il n'est pas connecté :
    # association fraîche demandée par la carte, historique
    # de scoring conservé, appareil connecté épargné.
    purged = _bt_purge_paired(candidates, visible=visible)
    if purged:
        _recovery_journal(
            "%s purge associations : %d appareil(s) %s"
            % (kind, len(purged),
               ",".join("..%s" % mac[-5:] for mac in purged)))
    attempts = 0
    refusals = set()
    stale_reset = set()
    stale_locked = ""
    last_detail = ""
    cycle = 0
    while time.time() < deadline and not cancel.is_set():
        cycle += 1
        if cycle > 1 and refresh_candidates is not None \
                and not stale_locked:
            try:
                refreshed = refresh_candidates() or []
            except Exception:
                refreshed = []
            refreshed = list(dict.fromkeys(refreshed))
            if refreshed:
                reordered = refreshed + [
                    mac for mac in candidates
                    if mac not in refreshed]
                if reordered != candidates:
                    _recovery_journal(
                        "%s selection reevaluee, tete ..%s"
                        % (kind, reordered[0][-5:]))
                    candidates = reordered
        active = [mac for mac in candidates
                  if mac not in refusals
                  and (not stale_locked or mac == stale_locked)]
        if not active:
            break
        skip_wait = False
        for mac in active:
            if cancel.is_set() or time.time() >= deadline:
                break
            attempts += 1
            if not _bt_is_paired(mac):
                on_message("En attente de réponse sur votre "
                           "téléphone : acceptez "
                           "l'association…")
                paired, clear_refusal, detail = _bt_pair(mac)
                _recovery_journal(
                    "%s association tentative %d, appareil "
                    "..%s : %s" % (kind, attempts, mac[-5:],
                                   detail))
                if cancel.is_set():
                    break
                if clear_refusal:
                    refusals.add(mac)
                    continue
                if not paired:
                    last_detail = detail
                    if "non visible" in detail:
                        on_message(
                            "Téléphone non visible : ouvrez "
                            "l'écran Bluetooth du téléphone, "
                            "à côté de la carte…")
            if _bt_is_paired(mac) and not cancel.is_set():
                if _bt_has_file_service(mac) is False:
                    refusals.add(mac)
                    _recovery_journal(
                        "%s candidat ..%s ecarte : pas de "
                        "service fichier" % (kind, mac[-5:]))
                    continue
                on_message("En attente de réponse sur votre "
                           "téléphone : acceptez le fichier…")
                _bt_prepare(mac)
                was_paired = _bt_is_paired(mac)
                sent, detail = _obex_push(mac, text, filename)
                _recovery_journal(
                    "%s envoi tentative %d, appareil ..%s : %s"
                    % (kind, attempts, mac[-5:],
                       "transfert confirme" if sent else detail))
                if sent:
                    return True, "", mac
                last_detail = detail
                if mac not in stale_reset and was_paired \
                        and detail.startswith(
                            "Connexion Bluetooth refusee avant "
                            "transfert"):
                    # Association residuelle : le telephone a
                    # oublie la carte, la carte le croit encore
                    # appaire, elle envoie sans rien demander et
                    # la connexion fichier est refusee avant
                    # tout transfert, cas reel du 2026-12-21 a
                    # 23 h 58, candidat connu score 179, six
                    # refus, aucune demande. On oublie l'ancien
                    # lien cote carte, une seule fois, meme pour
                    # un telephone deja associe par le passe :
                    # c'est precisement son cas. Le tour suivant,
                    # sans pause, redemande l'association puis
                    # reessaie le fichier dans le meme camembert.
                    # Candidat verrouille ensuite : les reessais
                    # ne s'elargissent pas aux inconnus.
                    # Historique passe et nom connu conserves.
                    # Un refus OBEX apres connexion ne declenche
                    # pas cet oubli : cas reel du 2026-12-21,
                    # l'oubli apres un tel refus avait casse
                    # l'association du Pixel.
                    stale_reset.add(mac)
                    stale_locked = mac
                    _bt_forget(mac)
                    _recovery_journal(
                        "%s ancienne association oubliee, "
                        "appareil ..%s, nouvelle demande"
                        % (kind, mac[-5:]))
                    on_message(
                        "Association à refaire : acceptez la "
                        "demande sur votre téléphone…")
                    skip_wait = True
                    break
        if skip_wait:
            continue
        # Pause bornée entre deux tours, réveil si annulation.
        wait_until = min(deadline, time.time() + interval)
        while time.time() < wait_until and not cancel.is_set():
            cancel.wait(0.2)
    if cancel.is_set():
        _recovery_journal("%s annule par l'operateur" % kind)
        return False, "Annulé. Rien activé.", ""
    if len(refusals) >= len(candidates):
        return False, ("Association refusée sur le téléphone. "
                       "Rien envoyé. Réessayez quand vous "
                       "êtes prêt."), ""
    _recovery_journal(
        "%s expiration apres %d tentatives : %s"
        % (kind, attempts, last_detail))
    return False, ("Pas de réponse du téléphone après "
                   "5 minutes. Rien activé. Écran Bluetooth "
                   "ouvert, à côté de la carte, réessayez."), ""


def _recovery_clear_confirmation():
    try:
        os.unlink(RECOVERY_CONFIRM)
    except OSError:
        pass


def _recovery_confirmation():
    """Confirmation explicite encore valable, ou {}.

    Le jeton est lié à la
    fenêtre et à l'appareil confirmé par le test, expire vite
    et ne sert qu'une fois. Il ne remplace pas le test : il
    empêche qu'un appui accidentel, un double appui ou une
    ancienne page envoie le temporaire sans décision claire.
    """
    confirm = load(RECOVERY_CONFIRM, {})
    test = load(RECOVERY_BT_TEST, {})
    window_until = load(RECOVERY_WINDOW, {}).get("until", 0)
    if (confirm.get("until", 0) <= time.time()
            or confirm.get("window_until") != window_until
            or window_until <= time.time()
            or test.get("state") != "ok"
            or _mac_norm(confirm.get("confirmed_mac", ""))
            != _mac_norm(test.get("confirmed_mac", ""))
            or not confirm.get("nonce_hash")):
        if confirm:
            _recovery_clear_confirmation()
        return {}
    return confirm


def cancel_recovery():
    """Annule le test ou l'envoi en cours, entre deux tentatives."""
    _recovery_clear_confirmation()
    running = []
    for kind, path in (("test", RECOVERY_BT_TEST),
                       ("send", RECOVERY_SEND)):
        if load(path, {}).get("state") == "running":
            _recovery_cancel[kind].set()
            running.append(kind)
    if not running:
        # Annuler apres un test reussi desarme l'envoi : le
        # bouton repasse grise jusqu'a un nouveau Test Bluetooth.
        test = load(RECOVERY_BT_TEST, {})
        if test.get("confirmed_mac") or _recovery_window_open():
            test.pop("confirmed_mac", None)
            test.update({"state": "idle",
                         "message": "Annulé. Test Bluetooth d'abord.",
                         "at": int(time.time())})
            save(RECOVERY_BT_TEST, test, 0o600)
            save(RECOVERY_WINDOW, {"until": 0}, 0o644)
            _recovery_journal("recuperation annulee, envoi desarme")
            return True, "Annulé. Test Bluetooth d'abord."
        return False, "Rien en cours."
    return True, "Annulation demandée…"


def _bt_test_state(state, message):
    os.makedirs(CONF["DV_RUN_DIR"], exist_ok=True)
    current = load(RECOVERY_BT_TEST, {})
    current.update({"state": state, "message": message,
                    "at": int(time.time())})
    save(RECOVERY_BT_TEST, current, 0o600)


def open_recovery_window(now=None):
    """Ouvre la courte fenêtre Bluetooth, sans appui physique :
    le bouton Test Bluetooth suffit. Une fenêtre déjà ouverte n'est
    ni prolongée ni remise à zéro, pour garder les limites
    d'essais. Retourne la fin de fenêtre."""
    now = int(time.time() if now is None else now)
    until = load(RECOVERY_WINDOW, {}).get("until", 0)
    if until > now:
        return until
    until = now + dvconfig.get_int("DV_RECOVERY_WINDOW_SEC", 300)
    os.makedirs(CONF["DV_RUN_DIR"], exist_ok=True)
    save(RECOVERY_WINDOW, {"until": until}, 0o644)
    _recovery_journal("fenetre Bluetooth ouverte par la page")
    return until


def recovery_bt_test(requester_mac=""):
    """Test Bluetooth : ouvre la fenêtre Bluetooth, désigne
    l'appareil candidat du scoring et lui pousse un fichier de
    test sans secret, pour que l'opérateur voie la demande
    arriver sur son téléphone avant le vrai envoi. Aucun appui
    sur la carte, aucun mot de passe créé ni consommé.
    Asynchrone : le balayage et l'envoi prennent plus que le
    délai du proxy du portail."""
    window_until = open_recovery_window()
    current = load(RECOVERY_BT_TEST, {})
    if current.get("state") == "running" and \
            time.time() - current.get("at", 0) < 420:
        return False, "Test déjà en cours, patientez."
    # Au plus 3 tests par fenêtre : borne l'usage depuis la page
    # publique sans compte, sans exiger d'appui sur la carte.
    count = current.get("count", 0) \
        if current.get("window_until") == window_until else 0
    if count >= 3:
        return False, ("3 tests déjà faits. Réessayez dans "
                       "quelques minutes.")
    _recovery_clear_confirmation()
    _recovery_journal("demande test Bluetooth recue")
    _recovery_cancel["test"].clear()
    _bt_test_state("running", "Recherche du téléphone…")
    save(RECOVERY_BT_TEST,
         {"state": "running", "message": "Test en cours…",
          "at": int(time.time()), "count": count + 1,
          "window_until": window_until}, 0o600)

    def work():
        try:
            candidates, names, rssi = _bt_visible_candidates()
            history = _mac_history_load()
            # Déjà associés par le passé, même désappairés et
            # invisibles au balayage : sollicités directement
            # à leur adresse connue, nom connu à l'appui.
            candidates, names = merge_bt_known_candidates(
                candidates, names, history)
            share = operator_share_signals()
            if share:
                _recovery_journal(
                    "test Bluetooth : partage Internet %s, %d nom(s)"
                    % ("attache" if share.get("attached")
                       else "point d'acces",
                       len(share.get("names") or [])))
            best, scored, tie = select_bt_test_candidate(
                candidates, history, requester_mac, rssi,
                names=names, share=share)
            if not scored:
                ok, message = False, (
                    "Aucun téléphone visible en Bluetooth. "
                    "Ouvrez l'écran Bluetooth du téléphone, "
                    "à côté de la carte, puis réessayez. "
                    "Un iPhone ne reçoit pas ce fichier.")
                _recovery_journal("test Bluetooth : aucun candidat")
            else:
                # Plusieurs candidats à égalité : pas de blocage.
                # La carte les sollicite, le premier qui répond
                # et accepte obtient le fichier. L'opérateur,
                # à l'initiative, est très probablement ce
                # premier ; sinon il recommence.
                top = scored[0][0]
                race = race_candidates(scored, tie)
                by_mac = {mac: (score, reasons)
                          for score, mac, reasons in scored}
                _recovery_journal(
                    "test Bluetooth : candidat ..%s, score %d "
                    "(%d %%), %s"
                    % (race[0][-5:], top,
                       bt_score_percent(top),
                       reason_labels(by_mac[race[0]][1])))
                if tie:
                    _recovery_journal(
                        "test Bluetooth : %d candidats a egalite, "
                        "premier qui repond" % len(race))
                text = recovery_test_file_html()
                def refresh():
                    # Réévaluation à chaque tour, sans balayage :
                    # un appareil qui vient de s'associer, par
                    # exemple l'opérateur qui touche la carte
                    # sur son téléphone, prend la main au tour
                    # suivant au lieu d'attendre la fin des
                    # 5 minutes sur les candidats du départ.
                    cands, nms, _r = _bt_visible_candidates(
                        scan=False)
                    hist = _mac_history_load()
                    cands, nms = merge_bt_known_candidates(
                        cands, nms, hist)
                    _best, scored_now, tie_now = \
                        select_bt_test_candidate(
                            cands, hist, requester_mac, {},
                            names=nms,
                            share=operator_share_signals())
                    for score_now, mac_now, reasons_now \
                            in scored_now:
                        by_mac[mac_now] = (score_now, reasons_now)
                    return race_candidates(scored_now, tie_now)

                sent, detail, mac = _push_with_pairing(
                    race, text, TEST_FILE, "test",
                    lambda msg: _bt_test_state("running", msg),
                    refresh_candidates=refresh,
                    on_start=_bt_test_deadline,
                    visible=set(rssi))
                if sent:
                    score, reasons = by_mac.get(mac, (0, []))
                    ok, message = True, (
                        "Fichier reçu, transfert confirmé : %s. "
                        "Test de transfert seulement, aucun mot "
                        "de passe dedans." % TEST_FILE)
                    _recovery_journal(
                        "test Bluetooth : ok, appareil ..%s, "
                        "score %d (%d %%), %s"
                        % (mac[-5:], score,
                           bt_score_percent(score),
                           reason_labels(reasons)))
                else:
                    ok, message = False, detail
        except Exception:
            ok, message = False, "Test interrompu, réessayez."
        state = load(RECOVERY_BT_TEST, {})
        state.update({"state": "ok" if ok else "err",
                      "message": message, "at": int(time.time())})
        if ok:
            # Appareil confirmé par l'arrivée du test : seul
            # destinataire possible du vrai fichier. Fenêtre
            # prolongée à partir de maintenant : le temps
            # d'accepter le test puis de toucher l'envoi.
            until = int(time.time()) + dvconfig.get_int(
                "DV_RECOVERY_WINDOW_SEC", 300)
            save(RECOVERY_WINDOW, {"until": until}, 0o644)
            state.update({"confirmed_mac": mac, "score": score,
                          "window_until": until})
            state.pop("label", None)
            state.pop("reasons", None)
        else:
            state.pop("confirmed_mac", None)
            state.pop("label", None)
            state.pop("reasons", None)
        save(RECOVERY_BT_TEST, state, 0o600)

    threading.Thread(target=work, daemon=True,
                     name="recovery-bt-test").start()
    return True, ("Test lancé : acceptez l'association puis "
                  "le fichier sur votre téléphone.")


def generate_temp_password():
    """Mot de passe temporaire robuste, groupes de 4 lisibles.
    20 caracteres sur 57 symboles : environ 117 bits."""
    raw = "".join(secrets.choice(TEMP_ALPHABET) for _ in range(20))
    return "-".join(raw[i:i + 4] for i in range(0, 20, 4))


def _local_ipv4():
    """Adresse IPv4 de la carte sur son interface Wi-Fi
    cliente, pour le fichier de récupération en mode client.
    Vide si inconnue."""
    try:
        out = subprocess.run(
            ["ip", "-4", "-o", "addr", "show", "dev",
             CONF["DV_WIFI_IFACE"]],
            capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return ""
    m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/", out)
    return m.group(1) if m else ""



def network_addresses_html(state=None, addr_output=None):
    """Toutes les adresses IP actuellement portées par la carte.

    Une seule liste, un seul lien HTTP par adresse, sans déclinaison
    HTTPS ni /admin. Les interfaces sont nommées par leur rôle :
    point d'accès, cliente Wi-Fi, Internet Gateway, Bluetooth,
    USB, Ethernet, VPN, puis toute autre interface présente.
    La boucle locale est exclue : elle ne sert pas depuis un autre
    appareil. Une même adresse portée par plusieurs rôles n'apparaît
    qu'une fois, avec ses rôles réunis.
    """
    state = load(CONF["DV_RUN_DIR"] + "/state.json", {}) \
        if state is None else state
    if addr_output is None:
        try:
            addr_output = subprocess.run(
                ["ip", "-o", "addr", "show", "scope", "global"],
                capture_output=True, text=True, timeout=5).stdout
        except Exception:
            addr_output = ""
    ig = state.get("ig") or {}
    found = {}
    order = {"Point d’accès": 0, "Cliente Wi-Fi": 1,
             "Internet Gateway": 2, "Bluetooth": 3, "USB": 4,
             "Ethernet": 5, "VPN": 6}
    for line in addr_output.splitlines():
        m = re.match(r"\d+:\s+(\S+)\s+(inet6?)\s+([0-9a-fA-F:.]+)/",
                     line.strip())
        if not m:
            continue
        iface, family, address = m.groups()
        iface = iface.split("@")[0]
        if iface == "lo" or address.startswith("127.") \
                or address == "::1":
            continue
        if iface == CONF.get("DV_AP_IFACE", "wlan0ap"):
            label = "Point d’accès"
        elif iface == CONF.get("DV_WIFI_IFACE", "wlan0"):
            label = ("Internet Gateway"
                     if ig.get("attached") and ig.get("ip") == address
                     else "Cliente Wi-Fi")
        elif re.match(r"bnep\d+$", iface):
            label = "Bluetooth"
        elif re.match(r"(usb|rndis)\d*$", iface):
            label = "USB"
        elif re.match(r"(eth|en)\w*$", iface):
            label = "Ethernet"
        elif iface.startswith(("wg", "tun", "tap")) or "mesh" in iface:
            label = "VPN"
        else:
            label = iface
        found.setdefault(address, [])
        if label not in found[address]:
            found[address].append(label)
    # L'Internet Gateway peut être connue de l'état avant que son
    # adresse ressorte de la lecture des interfaces ; l'ajouter si
    # elle est réellement attachée, sans inventer les autres rôles.
    if ig.get("attached") and ig.get("ip"):
        labels = found.setdefault(str(ig["ip"]), [])
        if "Internet Gateway" not in labels:
            labels.append("Internet Gateway")
    if not found:
        return "<p>Aucune adresse réseau disponible.</p>"
    rows = []
    for address, labels in sorted(
            found.items(),
            key=lambda item: (min(order.get(label, 7)
                                  for label in item[1]),
                              ":" in item[0], item[0])):
        host = "[%s]" % address if ":" in address else address
        url = "http://%s/" % host
        rows.append(
            '<li>%s : <a href="%s">%s</a></li>'
            % (html.escape(" / ".join(labels)),
               html.escape(url, quote=True), html.escape(address)))
    return "<ul>%s</ul>" % "".join(rows)


def recovery_addresses_html(mode=None, ip=None, bt_share=None,
                            expose_port=None):
    """Bloc Adresses partagé par le fichier de test et le fichier
    temporaire : liens cliquables portail, admin, changement de
    mot de passe, IP du mode en cours et du partage Bluetooth
    si actif, flux DrVr sélectionnable. Aucun secret."""
    mode = current_mode() if mode is None else mode
    bt_share = bt_share_addresses() if bt_share is None else bt_share
    if expose_port is None:
        expose_port = admin_expose_port()
    admin_port = dvconfig.get_int("DV_ADMIN_PORT", 8080)
    esc = html.escape
    links = []

    def add_admin_links(host, suffix=""):
        links.append(("Changer le mot de passe" + suffix,
                      "http://%s/recovery/change" % host))
        links.append(("Admin" + suffix,
                      "http://%s/admin" % host))
        if expose_port:
            links.append((
                "Changer le mot de passe, direct (port %d)%s"
                % (admin_port, suffix),
                "http://%s:%d/recovery/change" % (host, admin_port)))
            links.append(("Admin direct (port %d)%s"
                          % (admin_port, suffix),
                          "http://%s:%d/" % (host, admin_port)))

    if mode in ("ap", "ap_client"):
        mode_label = ("Point d’accès + client" if mode == "ap_client"
                      else "AP (point d'accès)")
        host = CONF["DV_AP_IP"]
        links.append(("Portail", CONF["DV_PORTAL_AP_URL"]))
        add_admin_links(host)
        card_ip = host
        flux = CONF["DV_RTMP_AP_URL"]
    else:
        mode_label = "Client"
        ip = _local_ipv4() if ip is None else ip
        host = CONF["DV_LOCAL_HOSTNAME"]
        links.append(("Portail", CONF["DV_PORTAL_LOCAL_URL"]))
        add_admin_links(host)
        card_ip = ip
        if ip:
            add_admin_links(ip, " par IP")
        flux = CONF["DV_RTMP_LOCAL_URL"]
    if mode == "ap_client" and ip:
        add_admin_links(CONF["DV_LOCAL_HOSTNAME"], " par le réseau connu")
        add_admin_links(ip, " par IP du réseau connu")
        card_ip = "%s / %s" % (host, ip)
    if bt_share and bt_share.get("card_ip"):
        add_admin_links(bt_share["card_ip"],
                        " via partage Bluetooth")
    rows = "".join(
        '<p><strong>%s :</strong> <a href="%s">%s</a></p>'
        % (esc(label), esc(url, quote=True), esc(url))
        for label, url in links)
    ip_rows = ""
    if card_ip:
        ip_rows += ("<p><strong>Adresse IP de la carte :</strong> "
                    "%s</p>" % esc(card_ip))
    if bt_share:
        if bt_share.get("gateway_ip"):
            ip_rows += ("<p><strong>IP du téléphone, partage "
                        "Internet Bluetooth :</strong> %s</p>"
                        % esc(bt_share["gateway_ip"]))
        if bt_share.get("card_ip"):
            ip_rows += ("<p><strong>IP de la carte sur ce "
                        "partage :</strong> %s</p>"
                        % esc(bt_share["card_ip"]))
    return ("<section><h2>Adresses</h2>"
            "<p><strong>Mode en cours :</strong> %s</p>%s%s"
            "<p><strong>Flux DrVr :</strong></p>"
            "<p class=\"selectable\">%s</p></section>"
            % (esc(mode_label), rows, ip_rows, esc(flux)))


_RECOVERY_FILE_STYLE = """
body{margin:0;background:#101418;color:#f2f5f7;
font-family:system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:560px;margin:0 auto;padding:24px 18px 40px}
h1{font-size:28px;margin:0 0 6px}
section{background:#1b222a;border:1px solid #2b3744;
border-radius:16px;padding:18px;margin-top:16px}
a{color:#6cb6ff;word-break:break-all}
#motdepasse,.selectable{font-size:24px;letter-spacing:1px;
text-align:center;background:#0b0f13;border:1px solid #2b3744;
border-radius:12px;padding:16px 10px;user-select:all;
-webkit-user-select:all;word-break:break-all}
.selectable{font-size:17px;letter-spacing:0}
li{margin:8px 0}
"""


def recovery_test_file_html(mode=None, ip=None, bt_share=None,
                            expose_port=None):
    """Fichier de test : aucun mot de passe, liens et IP comme
    le fichier temporaire, demande d'du 2026-12-21."""
    return """<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>droneviewer — test de transfert</title>
<style>%s</style></head><body><main>
<h1>droneviewer</h1>
<section><h2>Test de transfert de fichier</h2>
<p>Si ce fichier arrive sur votre téléphone, c'est bien lui
l'appareil visé par la récupération.</p>
<p><strong>Aucun mot de passe dans ce fichier.</strong>
C'est un test de transfert seulement.</p>
<p>Ensuite, le bouton d'envoi du mot de passe temporaire
devient actif.</p>
<p>%s</p></section>
%s
</main></body></html>
""" % (_RECOVERY_FILE_STYLE,
       time.strftime("%Y-%m-%d %H:%M:%S"),
       recovery_addresses_html(mode, ip, bt_share, expose_port))


def recovery_temp_file_html(temp, minutes, mode=None, ip=None,
                            bt_share=None, expose_port=None):
    """Fichier HTML poussé par la carte vers le téléphone
    confirmé. HTML pratique sur Android, style des autres
    pages, mot de passe seul en gros bloc sélectionnable,
    liens et IP partagés avec le fichier de test. Le lien
    Changer le mot de passe évite le cache Basic Auth."""
    esc = html.escape
    return """<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>droneviewer — mot de passe temporaire</title>
<style>%s</style></head><body><main>
<h1>droneviewer</h1>
<p>Mot de passe temporaire admin, généré par la carte,
à usage unique, valable %d minutes après réception confirmée.</p>
<section>
<p id="motdepasse">%s</p>
<p>Ouvrez le lien <strong>Changer le mot de passe</strong>
ci-dessous, collez ce temporaire, choisissez le nouveau.
Cinq essais maximum.</p>
</section>
<section><h2>À faire tout de suite</h2><ul>
<li>Changez le mot de passe immédiatement dans l'admin,
par le lien Changer le mot de passe ci-dessous.</li>
<li>Supprimez ce fichier après usage.</li>
<li>Il est préférable de désappairer l'appareil ensuite
dans les réglages Bluetooth du téléphone.</li>
</ul></section>
%s
</main></body></html>
""" % (_RECOVERY_FILE_STYLE, minutes, esc(temp),
       recovery_addresses_html(mode, ip, bt_share, expose_port))


# Ancien nom conservé pour les appels et tests existants.
recovery_temp_file_text = recovery_temp_file_html

def activate_temp_password(temp_crypt, now=None):
    """Active le temporaire. Appelé seulement après transfert
    Bluetooth confirmé complet : pas de doute de réception,
    un échec d'envoi n'active rien. Hash seul conservé."""
    now = int(time.time() if now is None else now)
    until = now + dvconfig.get_int("DV_RECOVERY_RESET_SEC", 600)
    attempts = dvconfig.get_int("DV_RECOVERY_LOGIN_ATTEMPTS", 5)
    save(RECOVERY_OPEN, {"until": until, "temp_crypt": temp_crypt,
                         "must_change": True,
                         "attempts_left": attempts}, 0o600)
    return until


def _bt_test_deadline(deadline, duration):
    current = load(RECOVERY_BT_TEST, {})
    current.update({"deadline": deadline, "duration": duration})
    save(RECOVERY_BT_TEST, current, 0o600)


def _recovery_send_deadline(deadline, duration):
    current = load(RECOVERY_SEND, {})
    current.update({"deadline": deadline, "duration": duration})
    save(RECOVERY_SEND, current, 0o600)


def _recovery_send_state(state, message):
    os.makedirs(CONF["DV_RUN_DIR"], exist_ok=True)
    current = load(RECOVERY_SEND, {})
    current.update({"state": state, "message": message,
                    "at": int(time.time())})
    save(RECOVERY_SEND, current, 0o600)


def _recovery_send_delay_left(test, now=None):
    now = time.time() if now is None else now
    delay = dvconfig.get_int("DV_RECOVERY_SEND_DELAY_SEC", 5)
    return max(0, int(test.get("at", 0) + delay - now + 0.999))


def recovery_request_send_temp():
    """Premier temps de l'envoi : demande seulement.

    Incident du 2026-12-25 : après un test confirmé, un envoi
    temporaire a suivi en quelques secondes alors que
    l'opérateur n'avait demandé que le test. Aucun appel
    interne ne lance l'envoi ; il a donc fallu un POST. Pour
    qu'un appui accidentel, un double appui ou une ancienne
    page ne suffise plus, ce premier POST ne génère aucun
    temporaire et n'envoie aucun fichier. Il crée seulement
    une confirmation explicite, courte et à usage unique.
    """
    test = load(RECOVERY_BT_TEST, {})
    window_until = load(RECOVERY_WINDOW, {}).get("until", 0)
    mac = _mac_norm(test.get("confirmed_mac", ""))
    if (test.get("state") != "ok" or not mac
            or test.get("window_until") != window_until
            or window_until <= time.time()):
        _recovery_journal(
            "demande envoi temporaire refusee : appareil non confirme")
        return False, ("Appareil non confirmé ou test trop "
                       "ancien : faites Test Bluetooth et vérifiez "
                       "l'arrivée sur votre téléphone.")
    left = _recovery_send_delay_left(test)
    if left:
        _recovery_journal(
            "demande envoi temporaire refusee : delai anti double appui")
        return False, ("Test confirmé. Patientez %d seconde(s), "
                       "puis demandez l'envoi si vous voulez "
                       "recevoir le mot de passe temporaire."
                       % left)
    if temp_attempt_allowed(load(RECOVERY_OPEN, {})):
        _recovery_journal(
            "demande envoi temporaire refusee : temporaire deja actif")
        return False, ("Un mot de passe temporaire est déjà actif. "
                       "Changez le mot de passe ou annulez.")
    send = load(RECOVERY_SEND, {})
    if send.get("state") == "running":
        return False, "Envoi déjà en cours, patientez."
    nonce = secrets.token_urlsafe(32)
    until = min(
        window_until,
        int(time.time()) + dvconfig.get_int(
            "DV_RECOVERY_CONFIRM_SEC", 120))
    os.makedirs(CONF["DV_RUN_DIR"], exist_ok=True)
    save(RECOVERY_CONFIRM,
         {"nonce": nonce,
          "nonce_hash": hashlib.sha256(
              nonce.encode("utf-8")).hexdigest(),
          "until": until,
          "window_until": window_until,
          "confirmed_mac": mac}, 0o600)
    # Le jeton en clair ne vit que dans l'état volatile 600,
    # le temps de rendre le formulaire de confirmation. Le
    # statut JSON ne l'expose jamais.
    message = ("Confirmation requise : aucun mot de passe "
               "temporaire n'a été envoyé. Cochez la case puis "
               "confirmez seulement si vous voulez le recevoir.")
    current = load(RECOVERY_SEND, {})
    current.update({"state": "idle", "message": message,
                    "at": int(time.time())})
    save(RECOVERY_SEND, current, 0o600)
    _recovery_journal(
        "demande envoi temporaire recue, confirmation requise, aucun envoi")
    return True, message


def recovery_confirm_send_temp(nonce, explicit):
    """Second temps : confirmation explicite puis vrai envoi."""
    if explicit != "1":
        _recovery_journal(
            "confirmation envoi temporaire refusee : case non cochee")
        return False, ("Cochez la case de confirmation seulement "
                       "si vous voulez recevoir le mot de passe "
                       "temporaire.")
    confirm = _recovery_confirmation()
    digest = hashlib.sha256(
        (nonce or "").encode("utf-8")).hexdigest()
    if not confirm or not secrets.compare_digest(
            digest, confirm.get("nonce_hash", "")):
        _recovery_clear_confirmation()
        _recovery_journal(
            "confirmation envoi temporaire refusee : expiree ou invalide")
        return False, ("Confirmation expirée ou invalide. "
                       "Rien envoyé. Demandez à nouveau l'envoi "
                       "si vous le voulez.")
    # Usage unique : consommée avant l'envoi, même si celui-ci
    # échoue ensuite. Un nouvel envoi demandera une nouvelle
    # confirmation.
    _recovery_clear_confirmation()
    _recovery_journal("confirmation envoi temporaire recue")
    return _recovery_send_temp_confirmed()


def recovery_send_temp():
    """Compatibilité : l'ancien POST ne peut plus envoyer seul."""
    return recovery_request_send_temp()


def _recovery_send_temp_confirmed():
    """Vrai envoi, après confirmation explicite : la carte
    génère le temporaire et pousse le fichier vers l'appareil
    confirmé par Test Bluetooth dans la fenêtre ouverte par le
    test. Aucun appui sur la carte. Activation seulement après
    transfert confirmé complet ; échec ou refus = temporaire
    jeté, non activé."""
    test = load(RECOVERY_BT_TEST, {})
    window_until = load(RECOVERY_WINDOW, {}).get("until", 0)
    mac = _mac_norm(test.get("confirmed_mac", ""))
    if (test.get("state") != "ok" or not mac
            or test.get("window_until") != window_until
            or window_until <= time.time()):
        return False, ("Appareil non confirmé ou test trop "
                       "ancien : faites Test Bluetooth et vérifiez "
                       "l'arrivée sur votre téléphone.")
    left = _recovery_send_delay_left(test)
    if left:
        _recovery_journal(
            "envoi temporaire refuse : delai anti double appui")
        return False, ("Test confirmé. Patientez %d seconde(s), "
                       "puis confirmez l'envoi si vous voulez "
                       "recevoir le mot de passe temporaire."
                       % left)
    if temp_attempt_allowed(load(RECOVERY_OPEN, {})):
        _recovery_journal(
            "envoi temporaire refuse : temporaire deja actif")
        return False, ("Un mot de passe temporaire est déjà actif. "
                       "Changez le mot de passe ou annulez.")
    # Historique admin assez riche : le score doit aussi passer.
    # Sinon le test reçu sur l'appareil porte la décision.
    history = _mac_history_load()
    admin_total = sum(item.get("admin", 0)
                      for item in history.values()
                      if isinstance(item, dict))
    threshold = dvconfig.get_int("DV_RECOVERY_SCORE_MIN", 50)
    if admin_total >= 3 and test.get("score", 0) < threshold:
        _recovery_journal(
            "envoi temporaire refuse : score %d sous seuil %d"
            % (test.get("score", 0), threshold))
        return False, ("Envoi refusé. Rapprochez votre "
                       "téléphone de la carte, associez "
                       "la carte si proposé, puis refaites "
                       "Test Bluetooth.")
    current = load(RECOVERY_SEND, {})
    if current.get("state") == "running" and \
            time.time() - current.get("at", 0) < 420:
        return False, "Envoi déjà en cours, patientez."
    count = current.get("count", 0) \
        if current.get("window_until") == window_until else 0
    max_sends = dvconfig.get_int("DV_RECOVERY_SEND_MAX", 2)
    if count >= max_sends:
        return False, ("%d envois déjà faits. Réessayez dans "
                       "quelques minutes, Test Bluetooth d'abord."
                       % max_sends)
    _recovery_cancel["send"].clear()
    save(RECOVERY_SEND,
         {"state": "running",
          "message": "Envoi en cours : acceptez l'association "
                     "puis le fichier sur votre téléphone…",
          "at": int(time.time()), "count": count + 1,
          "window_until": window_until}, 0o600)

    def work():
        try:
            temp = generate_temp_password()
            temp_crypt = _crypt_hash(_temp_normalize(temp))
            minutes = max(1, dvconfig.get_int(
                "DV_RECOVERY_RESET_SEC", 600) // 60)
            if not temp_crypt:
                ok, message = False, ("Génération impossible sur "
                                      "la carte, rien envoyé.")
            else:
                sent, detail, _winner = _push_with_pairing(
                    mac, recovery_temp_file_text(temp, minutes),
                    TEMP_FILE, "send",
                    lambda msg: _recovery_send_state(
                        "running", msg),
                    on_start=_recovery_send_deadline,
                    visible=set())
                if sent:
                    activate_temp_password(temp_crypt)
                    # Fenêtre refermée : plus d'envoi possible,
                    # le temporaire vit sa courte durée.
                    save(RECOVERY_WINDOW, {"until": 0}, 0o644)
                    ok, message = True, (
                        "Fichier reçu, transfert confirmé : "
                        + TEMP_FILE + ". "
                        "Mot de passe temporaire actif %d "
                        "minutes : Changer le mot de passe, "
                        "collez celui du fichier. "
                        "Changement demandé aussitôt."
                        % minutes)
                else:
                    ok, message = False, (
                        "%s Temporaire jeté." % detail
                        if "Rien activé" in detail else
                        "Envoi non confirmé. %s "
                        "Temporaire jeté, non activé."
                        % detail)
            _recovery_journal("envoi temporaire ..%s : %s" % (
                mac[-5:], "transfert confirme, active"
                if ok else "echec, non active"))
        except Exception:
            ok, message = False, ("Envoi interrompu. "
                                  "Temporaire non activé.")
        _recovery_send_state("ok" if ok else "err", message)

    threading.Thread(target=work, daemon=True,
                     name="recovery-send").start()
    return True, ("Envoi lancé : acceptez l'association puis "
                  "le fichier sur votre téléphone.")


def _recovery_journal(message):
    # Journal systemd du service admin, jamais de valeur secrete.
    print("droneviewer-recovery:", message, flush=True)


def _recovery_window_open():
    return load(RECOVERY_WINDOW, {}).get("until", 0) > time.time()


def _operator_recovery_message(message, kind="", state=""):
    """Message terrain seulement. Les anciens états stockés
    peuvent encore porter score ou MAC tronquée : ils ne sont
    jamais réaffichés après mise à jour, le détail reste au
    journal local."""
    message = message or ""
    if not re.search(r"score|Égalité|Plusieurs téléphones|"
                     r"\.\.[0-9A-Fa-f]{2}:[0-9A-Fa-f]{2}|"
                     r"OBEX|Candidat", message):
        return message
    if "Égalité" in message or "Plusieurs téléphones" in message:
        return ("Réessayez : acceptez l'association puis le "
                "fichier sur votre téléphone.")
    if kind == "test" and state == "ok":
        return ("Fichier reçu, transfert confirmé : %s. "
                "Test de transfert seulement, aucun mot de "
                "passe dedans." % TEST_FILE)
    if kind == "send" and state == "ok":
        return ("Fichier reçu, transfert confirmé : %s. "
                "Ouvrez l'admin et connectez-vous avec le "
                "temporaire du fichier." % TEMP_FILE)
    if state == "running":
        return "En cours : acceptez le fichier sur votre téléphone…"
    return ("Ça n'a pas abouti, rien d'activé. Rapprochez "
            "votre téléphone de la carte, puis réessayez.")


def recovery_status():
    opened = load(RECOVERY_OPEN, {})
    test = load(RECOVERY_BT_TEST, {})
    send = load(RECOVERY_SEND, {})
    window_until = load(RECOVERY_WINDOW, {}).get("until", 0)
    confirmed = bool(
        test.get("state") == "ok"
        and _mac_norm(test.get("confirmed_mac", ""))
        and test.get("window_until") == window_until
        and window_until > time.time())
    confirmation = _recovery_confirmation()
    send_enabled = bool(
        confirmed and not confirmation
        and not _recovery_send_delay_left(test)
        and not temp_attempt_allowed(opened)
        and test.get("state") != "running"
        and send.get("state") != "running")
    return {
        "running": bool(test.get("state") == "running"
                        or send.get("state") == "running"),
        "send_enabled": send_enabled,
        "confirmation": {
            "pending": bool(confirmation),
            "until": confirmation.get("until", 0)},
        "now": int(time.time()),
        "window_until": window_until,
        "window_open": _recovery_window_open(),
        "active": temp_attempt_allowed(opened),
        "confirmed": confirmed,
        "bt_test": {"state": test.get("state", "idle"),
                    "deadline": test.get("deadline", 0),
                    "duration": test.get("duration", 0),
                    "message": _operator_recovery_message(
                        test.get("message", ""), "test",
                        test.get("state", ""))},
        "send": {"state": send.get("state", "idle"),
                 "deadline": send.get("deadline", 0),
                 "duration": send.get("duration", 0),
                 "message": _operator_recovery_message(
                     send.get("message", ""), "send",
                     send.get("state", ""))},
    }


def recovery_consume():
    """Après changement forcé ou volontaire : tout est invalidé,
    y compris l'ancien enrôlement d'avant la refonte."""
    for path in (RECOVERY_OPEN, RECOVERY_REQUESTER, RECOVERY_SEND,
                 RECOVERY_CONFIRM,
                 CONF["DV_ETC_DIR"] + "/recovery.json"):
        try:
            os.unlink(path)
        except OSError:
            pass
    save(RECOVERY_OPEN, {"until": 0}, 0o644)


def _recovery_watcher():
    """Surveille la fenêtre ouverte par le bouton Test Bluetooth.
    L'association Bluetooth est acceptée en permanence par le
    service bt-agent ; la fenêtre borne tests et envois. La
    carte pousse les fichiers, elle n'en reçoit plus aucun."""
    was_open = False
    last_observe = 0
    while True:
        try:
            if time.time() - last_observe >= dvconfig.get_int(
                    "DV_RECOVERY_OBSERVE_SEC", 30):
                last_observe = time.time()
                _observe_macs()
            opened = load(RECOVERY_OPEN, {})
            if (opened.get("temp_crypt")
                    and opened.get("until", 0) <= time.time()):
                recovery_consume()
                _recovery_journal(
                    "temporaire expire, mot de passe actuel "
                    "inchange")
            window = load(RECOVERY_WINDOW, {})
            is_open = window.get("until", 0) > time.time()
            if is_open and not was_open:
                _recovery_journal("fenetre Bluetooth ouverte")
                for cmd in (["bluetoothctl", "power", "on"],
                            ["bluetoothctl", "discoverable", "on"],
                            ["bluetoothctl", "pairable", "on"]):
                    try:
                        subprocess.run(cmd, capture_output=True,
                                       timeout=5)
                    except Exception:
                        pass
            if was_open and not is_open:
                _recovery_journal("fenetre Bluetooth fermee")
            was_open = is_open
        except Exception as exc:
            _recovery_journal("erreur surveillance : %s" % exc)
        time.sleep(2)


_cert_state_cache = {"ts": 0.0, "state": ""}


def _cert_state_cached():
    """Etat certificat cache 60 s : https_context relit les
    certificats provisionnes, inutile a chaque affichage."""
    now = time.time()
    if _cert_state_cache["state"] and \
            now - _cert_state_cache["ts"] < 60:
        return _cert_state_cache["state"]
    _ctx, state = certmode.https_context()
    _cert_state_cache.update(ts=now, state=state)
    return state


def cert_info_html(called_links=None):
    """Gestion du certificat, trois choix sobres.

    HTTP et HTTPS ecoutent toujours, provisionnes d'avance quel
    que soit le choix coche et le mode Wi-Fi. Le choix regle les
    liens proposes : aucun en none, liens HTTPS operateur et
    masque en selfsigned, standard grise coming soon.
    """
    kind = certmode.mode()
    state = _cert_state_cached()
    rows = [
        ("none", "Pas de certificat",
         "spectateurs en HTTP", False),
        ("selfsigned", "Certificat auto-signé",
         "opérateur et masque, alerte navigateur", False),
        ("standard", "Certificat standard",
         "coming soon",
         True),
    ]
    radios = ""
    for value, label, note, disabled in rows:
        radios += (
            '<label%s><input type="radio" name="cert_mode" '
            'value="%s"%s%s> <b>%s</b> : %s</label><br>'
            % (' class="muted-choice"' if disabled else "",
               value, " checked" if kind == value else "",
               " disabled" if disabled else "", label, note))
    voluntary = ""
    if kind == "selfsigned":
        if called_links:
            https_admin = called_links["https_admin"]
            https_mask = called_links["https_mask"]
        else:
            host = certmode._conf("DV_LOCAL_HOSTNAME",
                                  "droneviewer.local")
            base = CONF["DV_HTTPS_URL_TEMPLATE"].format(
                host=host, port=certmode.https_port())
            https_admin = base + "/admin"
            https_mask = base + "/"
        voluntary = (
            '<p><a href="%s">Administration HTTPS</a> · '
            '<a href="%s">Vue masque HTTPS</a></p>'
            % (html.escape(https_admin, quote=True),
               html.escape(https_mask, quote=True)))
    # Parentheses autour de toute la concatenation : sans elles,
    # le % ne s'applique qu'au dernier morceau et le rendu de
    # l'admin authentifiee plante (vu le 2026-12-23).
    return ((
        '<details class="card" style="order:5">'
        '<summary id="certificat">Certificat <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Certificat-HTTPS&quot;);return false">Wiki</a></summary>'
        "<p>%s</p>" + voluntary +
        '<form method="post" action="/cert-mode">'
        '<input type="hidden" name="_anchor" '
        'value="certificat">'
        '<input type="hidden" name="_tab" '
        'value="systeme">%s'
        "<button>Enregistrer</button></form></details>")
        % (html.escape(state), radios))

def _debug_clock(epoch):
    if not epoch:
        return "—"
    return time.strftime("%H:%M:%S", time.localtime(epoch))


def _debug_duration(seconds):
    seconds = max(0, int(seconds or 0))
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return "%d h %02d min" % (hours, minutes)
    if minutes:
        return "%d min %02d s" % (minutes, sec)
    return "%d s" % sec


def _debug_clock(epoch):
    if not epoch:
        return "—"
    return time.strftime("%H:%M:%S", time.localtime(epoch))


def _debug_duration(seconds):
    seconds = max(0, int(seconds or 0))
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return "%d h %02d min" % (hours, minutes)
    if minutes:
        return "%d min %02d s" % (minutes, sec)
    return "%d s" % sec


def debug_info_html():
    """Sous-onglet Debug : toutes sources, une seule horloge.

    Navigateurs, services droneviewer, systeme et reseau sont
    reunis dans une petite base SQLite ephemere en memoire
    volatile. Aucune capture de paquets : le reseau est resume par
    compteurs, Wi-Fi et sockets. Plafonds durs en taille, nombre,
    debit et duree ; rien n'est ecrit sur la carte SD.
    """
    state = debugjournal.admin_state()
    result = debugjournal.query_events(limit=300)
    journal = "\n".join(
        debugjournal.format_event(event)
        for event in result["events"])
    if journal:
        journal += "\n"
    verbosity = state["verbosity"]
    options = "".join(
        '<option value="%d"%s>%s</option>'
        % (level, " selected" if level == verbosity else "",
           html.escape(label))
        for level, label in debugjournal.VERBOSITY_LABELS.items())
    if state["active"]:
        remaining = (state["expires_at"] or 0) - int(time.time())
        status = (
            '<p class="debug-status"><span class="debug-dot"></span>'
            "<b>Enregistrement en cours</b> depuis %s, verbosité "
            "%s, arrêt automatique dans %s.</p>"
            % (_debug_clock(state["started_at"]),
               html.escape(state["verbosity_label"]),
               _debug_duration(remaining)))
        toggle = (
            '<button name="action" value="stop">'
            "Arrêter l'enregistrement</button>"
            '<button class="secondary" name="action" '
            'value="verbosity">Appliquer la verbosité</button>'
            '<button class="secondary" name="action" '
            'value="marker">Marquer l’instant T</button>')
    else:
        if state["journal_bytes"]:
            status = (
                '<p class="debug-status"><b>Enregistrement arrêté.</b> '
                "Journal conservé en mémoire volatile jusqu'à "
                "effacement, nouveau départ, redémarrage ou %s.</p>"
                % _debug_duration(state["retention_sec"]))
        else:
            status = (
                '<p class="debug-status"><b>Aucun enregistrement '
                "en cours.</b></p>")
        toggle = (
            '<button name="action" value="start">'
            "Démarrer l'enregistrement</button>")
    counts = state["counts_by_source"]
    collector = state["collector"]
    meta = (
        '<p id="debug-meta">Base éphémère : %.1f Kio / %.0f Mio, '
        "%d événement(s) — navigateur %d, services %d, "
        "système %d, réseau %d ; collecteur %d instantané(s), "
        "CPU %d ms, lectures %d ms%s%s.</p>"
        % (state["journal_bytes"] / 1024.0,
           state["journal_max_bytes"] / 1048576.0,
           state["journal_lines"], counts.get("browser", 0),
           counts.get("service", 0), counts.get("system", 0),
           counts.get("network", 0), collector["snapshots"],
           collector["cpu_ms"], collector["subprocess_ms"],
           ", rotation aux événements récents"
           if state["truncated"] else "",
           ", %d événement(s) écarté(s) par les plafonds"
           % state["dropped_events"]
           if state["dropped_events"] else ""))
    journal_html = html.escape(journal) if journal else (
        "Journal vide. Démarrez l'enregistrement, puis ouvrez "
        "ou rechargez le portail spectateur.")
    source_options = (
        '<option value="">Toutes sources</option>'
        '<option value="browser">Navigateurs</option>'
        '<option value="service">Services</option>'
        '<option value="system">Système</option>'
        '<option value="network">Réseau</option>'
        '<option value="debug">Marqueurs</option>')
    level_options = (
        '<option value="">Tous niveaux</option>'
        '<option value="error">Erreurs</option>'
        '<option value="warning">Avertissements</option>'
        '<option value="info">Informations</option>'
        '<option value="debug">Détails</option>')
    return (
        '<section class="panel-card debug-card">'
        '<h2 id="debug">Debug <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Depannage-et-FAQ&quot;);return false">Wiki</a></h2>'
        "<p>Jamais démarré par défaut. Journal en mémoire "
        "volatile ; nouveau départ efface le précédent.</p>"
        + status
        + '<form method="post" action="/debug-recording" '
          'class="debug-controls">'
          '<input type="hidden" name="_anchor" value="debug">'
          '<input type="hidden" name="_tab" value="systeme">'
          '<input type="hidden" name="_sub" value="debug">'
          '<label>Verbosité <select name="verbosity">'
        + options
        + "</select></label>"
        + toggle
        + "</form>"
        + meta
        + '<div class="debug-filters">'
          '<label>Source <select id="debug-source">'
        + source_options
        + '</select></label>'
          '<label>Niveau <select id="debug-level">'
        + level_options
        + '</select></label>'
          '<label>Recherche <input id="debug-search" '
          'type="search" placeholder="mot, service…"></label>'
          '<label class="debug-around"><input type="checkbox" '
          'id="debug-around"> Autour de T</label>'
          '<label>Fenêtre <select id="debug-window">'
          '<option value="10">±10 s</option>'
          '<option value="30" selected>±30 s</option>'
          '<option value="60">±60 s</option>'
          '</select></label></div>'
        + '<div class="debug-actions">'
          '<button type="button" id="debug-refresh" '
          'class="secondary">Actualiser</button>'
          '<a href="/debug-journal.ndjson" download>'
          "Télécharger NDJSON</a>"
          '<a href="/debug-journal.txt" download>'
          "Télécharger texte</a>"
          '<form method="post" action="/debug-recording">'
          '<input type="hidden" name="_anchor" value="debug">'
          '<input type="hidden" name="_tab" value="systeme">'
          '<input type="hidden" name="_sub" value="debug">'
          '<button class="danger" name="action" value="clear" '
          'onclick="return confirm('
          "'Effacer le journal debug ?')\">Effacer</button>"
          "</form></div>"
          '<p id="debug-total"></p>'
          '<pre id="debug-journal" class="debug-journal">'
        + journal_html
        + "</pre>"
          "<script>(function(){"
          "var box=document.getElementById('debug-journal');"
          "var meta=document.getElementById('debug-meta');"
          "var total=document.getElementById('debug-total');"
          "var btn=document.getElementById('debug-refresh');"
          "var fields=['debug-source','debug-level',"
          "'debug-search','debug-around','debug-window'];"
          "function base(){return location.pathname"
          ".replace(/\\/$/,'');}"
          "function query(){var p=new URLSearchParams();"
          "p.set('source',document.getElementById("
          "'debug-source').value);"
          "p.set('level',document.getElementById("
          "'debug-level').value);"
          "p.set('q',document.getElementById("
          "'debug-search').value);"
          "p.set('around',document.getElementById("
          "'debug-around').checked?'1':'0');"
          "p.set('window',document.getElementById("
          "'debug-window').value);return p.toString();}"
          "function refresh(){"
          "var panel=box.closest('.subpanel');"
          "if(!panel||panel.hidden||document.hidden)return;"
          "fetch(base()+'/debug-journal.json?'+query(),"
          "{cache:'no-store'}).then(function(r){return r.json();})"
          ".then(function(d){"
          "box.textContent=d.journal||'Aucun événement.';"
          "if(!document.getElementById('debug-around').checked)"
          "box.scrollTop=box.scrollHeight;"
          "total.textContent=d.events.length+' événement(s) "
          "affiché(s) sur '+d.total+' après filtre.';"
          "var c=d.state.counts_by_source||{};"
          "var col=d.state.collector||{};"
          "meta.textContent='Base éphémère : '"
          "+(d.state.journal_bytes/1024).toFixed(1)+' Kio / '"
          "+(d.state.journal_max_bytes/1048576).toFixed(0)"
          "+' Mio, '+d.state.journal_lines+' événement(s) — '"
          "+'navigateur '+(c.browser||0)+', services '"
          "+(c.service||0)+', système '+(c.system||0)"
          "+', réseau '+(c.network||0)+'; collecteur '"
          "+(col.snapshots||0)+' instantané(s), CPU '"
          "+(col.cpu_ms||0)+' ms, lectures '"
          "+(col.subprocess_ms||0)+' ms'"
          "+(d.state.active?', enregistrement en cours':'')"
          "+(d.state.truncated"
          "?' , rotation aux événements récents':'')+'.';"
          "}).catch(function(){});}"
          "btn.addEventListener('click',refresh);"
          "fields.forEach(function(id){"
          "document.getElementById(id).addEventListener("
          "'change',refresh);});"
          "document.getElementById('debug-search')"
          ".addEventListener('input',refresh);"
          "setInterval(refresh,3000);"
          "})();</script>"
          "</section>")


def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def save(path, data, mode=0o600):
    # Temporaire unique par fil : plusieurs candidats Bluetooth
    # sollicités en parallèle écrivent le même état, un nom
    # partagé les faisait se marcher dessus et tuait un fil.
    tmp = "%s.tmp.%d.%d" % (path, os.getpid(),
                            threading.get_ident())
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    # Durable apres coupure brutale : synchroniser aussi le
    # repertoire, sinon le renommage peut se perdre au reboot.
    try:
        dfd = os.open(os.path.dirname(path) or ".",
                      os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def admin_expose_port():
    """True (défaut, openbar) : l'admin écoute aussi en direct sur
    son port depuis le réseau. False : écoute locale seulement,
    l'accès passe par /admin sur le portail. Case dans l'admin,
    réglage DV_ADMIN_EXPOSE_PORT de droneviewer.conf."""
    return CONF.get("DV_ADMIN_EXPOSE_PORT", "1") != "0"


def save_admin_expose_port(expose):
    """Écrit le réglage dans la surcharge opérateur, en préservant
    ses autres lignes. Jamais écrasé par une mise à jour."""
    path = CONF["DV_OPERATOR_CONF_FILE"]
    line = 'DV_ADMIN_EXPOSE_PORT="%s" # case admin : 1 = port admin '
    line = (line % ("1" if expose else "0")) + \
        "ouvert sur le réseau, 0 = local seulement via /admin\n"
    try:
        with open(path) as f:
            lines = f.readlines()
    except OSError:
        lines = []
    lines = [l for l in lines
             if not l.strip().startswith("DV_ADMIN_EXPOSE_PORT=")]
    lines.append(line)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.writelines(lines)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def restart_portal_soon():
    """Redémarre le portail après la réponse HTTP, seulement si
    l'écoute HTTPS provisionnée ne répond pas encore. Flux vidéo
    et admin non touchés."""
    cmd = "sleep 1; systemctl restart droneviewer-portal.service"
    r = subprocess.run(
        ["systemd-run", "--unit=droneviewer-portal-restart",
         "--collect", "/bin/sh", "-c", cmd],
        capture_output=True, timeout=20)
    if r.returncode != 0:
        subprocess.Popen(["/bin/sh", "-c", cmd],
                         start_new_session=True)


def restart_admin_soon():
    """Redémarre ce service après la réponse HTTP, via une unité
    transitoire qui survit à l'arrêt du service lui-même. Le
    portail et le flux vidéo ne sont pas touchés."""
    cmd = "sleep 1; systemctl restart droneviewer-admin.service"
    r = subprocess.run(
        ["systemd-run", "--unit=droneviewer-admin-restart",
         "--collect", "/bin/sh", "-c", cmd],
        capture_output=True, timeout=20)
    if r.returncode != 0:
        subprocess.Popen(["/bin/sh", "-c", cmd],
                         start_new_session=True)


_meteo_cache = {}


def ip_location():
    """Position approximative deduite de l'IP publique de la carte
    (box ou hotspot). Repli quand le GPS du telephone est refuse,
    ce qui arrive en HTTP local : les navigateurs n'autorisent la
    geolocalisation qu'en contexte securise."""
    try:
        with urllib.request.urlopen(
                CONF["DV_IP_LOCATION_URL"],
                timeout=4) as r:
            loc = json.load(r)
        return float(loc["lat"]), float(loc["lon"]), loc.get("city")
    except Exception:
        return None


_news_cache = {"ts": 0, "data": None}


def _atom_items(url, limit=10):
    """Lit un flux Atom (commits GitHub), retourne titre/lien/date.

    Format Atom uniquement : <entry>, lien en attribut href.
    """
    import xml.etree.ElementTree as ET
    req = urllib.request.Request(
        url, headers={"User-Agent": "droneviewer/0.9"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        root = ET.fromstring(resp.read())

    def clean(value):
        # Les titres peuvent contenir du HTML echappe :
        # on ne garde que le texte lisible.
        return html.unescape(re.sub(r"<[^>]+>", "", value)).strip()

    def text(node, tag):
        child = node.find(tag)
        return clean(child.text) if child is not None \
            and child.text else ""

    items = []
    atom = "{http://www.w3.org/2005/Atom}"
    for entry in root.iter(atom + "entry"):  # Atom
        link = ""
        for node in entry.findall(atom + "link"):
            if node.get("rel") in (None, "alternate"):
                link = node.get("href", "")
                break
        items.append({"title": text(entry, atom + "title"),
                      "link": link,
                      "date": text(entry, atom + "published")
                      or text(entry, atom + "updated")})
    return items[:limit]


def _github_commits(limit=10):
    """Derniers commits du projet : flux Atom GitHub du depot
    configure comme source de mise a jour (defaut droneviewer)."""
    repo = CONF["DV_GITHUB_REPO"]
    try:
        with open(UPDATE_CONFIG) as fh:
            source = json.load(fh).get("source", "")
        match = re.search(r"([\w.-]+/[\w.-]+?)(?:\.git)?$", source)
        if match and ("://" not in source or "github.com" in source):
            repo = match.group(1)
    except Exception:
        pass
    return _atom_items(
        dvconfig.fill("DV_GITHUB_COMMITS_ATOM", repo=repo), limit)


def news_payload():
    """News de l'onglet : derniers commits GitHub du projet."""
    now = time.time()
    if _news_cache["data"] and now - _news_cache["ts"] < 1800:
        return _news_cache["data"]
    data = {"commits": []}
    try:
        data["commits"] = _github_commits()
    except Exception:
        pass
    _news_cache.update(ts=now, data=data)
    return data


def meteo_payload(lat, lon):
    """Conditions de vol a la position de l'operateur : meteo
    Open-Meteo (vent, rafales, pluie, temperature, visibilite) et
    indice K planetaire NOAA (activite geomagnetique, influence la
    precision GPS). Cache 10 min par position arrondie."""
    key = (round(lat, 2), round(lon, 2))
    now = time.time()
    cached = _meteo_cache.get(key)
    if cached and now - cached["ts"] < 600:
        return cached["data"]
    out = {"lat": lat, "lon": lon, "weather": None, "kp": None}
    try:
        url = dvconfig.fill("DV_OPEN_METEO_URL", lat=lat, lon=lon)
        with urllib.request.urlopen(url, timeout=6) as r:
            out["weather"] = json.load(r)
    except Exception:
        pass
    try:
        url = CONF["DV_NOAA_KP_URL"]
        with urllib.request.urlopen(url, timeout=6) as r:
            rows = json.load(r)
        out["kp"] = [{"time": row["time_tag"], "kp": float(row["Kp"])}
                     for row in rows[-8:]]
    except Exception:
        pass
    _meteo_cache.clear()
    _meteo_cache[key] = {"ts": now, "data": out}
    return out


# Ordre d'interet operationnel : les modes d'emploi d'abord, le
# terrain et le depannage ensuite, la comprehension et le projet apres.
WIKI_ORDER = [
    "Mode-d-emploi-organisateur", "Mode-d-emploi-spectateur",
    "Sur-le-terrain-en-mode-point-d-acces", "Depannage-et-FAQ",
    "Presentation-du-portail-captif", "Home",
    "Avertissement-et-responsabilite",
    "Vous-sentez-vous-arme-pour-reproduire",
    "Architecture-technique", "Matrice-materielle",
    "Reproduction-Ansible", "Reproduction-scripting-systeme",
    "Reproduction-vibe-coding", "Retour-d-experience",
    "Social-et-serveur", "Certificat-HTTPS", "Securite",
    "Cle-SSH-operateur", "Gestion-deleguee", "Gestion-de-projet",
    "Fonctionnalites-a-venir",
    "Processus-de-release", "Runbook",
]


def wiki_pages():
    """Pages du wiki embarquees sur la carte, lisibles hors-ligne,
    classees par interet operationnel (modes d'emploi en premier)."""
    try:
        pages = [f[:-3] for f in os.listdir(WIKI_DIR)
                 if f.endswith(".md") and not f.startswith("_")]
    except OSError:
        return []
    rang = {nom: i for i, nom in enumerate(WIKI_ORDER)}
    return sorted(pages, key=lambda n: (rang.get(n, len(rang)), n))


def _md_inline(text):
    text = html.escape(text)
    codes = []

    def _code(m):
        codes.append(m.group(1))
        return "\x00%d\x00" % (len(codes) - 1)

    text = re.sub(r"`([^`]+)`", _code, text)
    # Images du wiki embarque : servies par l'admin, hors ligne.
    text = re.sub(r"!\[([^\]]*)\]\(images/([A-Za-z0-9_./-]+)\)",
                  r'<img src="/wiki-images/\2" alt="\1" loading="lazy">',
                  text)
    text = re.sub(r"!\[([^\]]*)\]\((https?://[^)]+)\)",
                  r'<img src="\2" alt="\1" loading="lazy">', text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)",
                  r'<a href="\2" target="_blank" rel="noopener">\1</a>',
                  text)
    text = re.sub(r"\[([^\]]+)\]\(([A-Za-z0-9_-]+)\)",
                  r'<a href="#" onclick="loadWiki(&quot;\2&quot;);return false">'
                  r'\1</a>', text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w*])\*([^\n*]+)\*(?![\w*])",
                  r"<i>\1</i>", text)
    text = re.sub(r"~~([^~]+)~~", r"<s>\1</s>", text)
    for i, code in enumerate(codes):
        text = text.replace("\x00%d\x00" % i, "<code>%s</code>" % code)
    return text


def _md_cells(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def _md_table(rows):
    """Tableau markdown -> tableau HTML elegant, defilant si large."""
    head = _md_cells(rows[0])
    aligns = []
    for cell in _md_cells(rows[1]):
        if cell.startswith(":") and cell.endswith(":"):
            aligns.append("center")
        elif cell.endswith(":"):
            aligns.append("right")
        else:
            aligns.append("left")
    out = ['<div class="wiki-table"><table><thead><tr>']
    for i, cell in enumerate(head):
        style = (' style="text-align:%s"' % aligns[i]
                 if i < len(aligns) and aligns[i] != "left" else "")
        out.append("<th%s>%s</th>" % (style, _md_inline(cell)))
    out.append("</tr></thead><tbody>")
    for row in rows[2:]:
        out.append("<tr>")
        for i, cell in enumerate(_md_cells(row)):
            style = (' style="text-align:%s"' % aligns[i]
                     if i < len(aligns) and aligns[i] != "left" else "")
            out.append("<td%s>%s</td>" % (style, _md_inline(cell)))
        out.append("</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def wiki_html(name):
    """Rendu HTML d'une page markdown du wiki embarque : titres,
    paragraphes, listes, tableaux, images, code et citations."""
    if name not in wiki_pages():
        return None
    with open(os.path.join(WIKI_DIR, name + ".md")) as f:
        lines = f.read().splitlines()
    out, para, liste, items, citation = [], [], None, [], []

    def flush_para():
        if para:
            out.append("<p>%s</p>" % _md_inline(" ".join(para)))
            para.clear()

    def flush_liste():
        nonlocal liste
        if liste:
            out.append("<%s>" % liste)
            for item in items:
                out.append("<li>%s</li>" % _md_inline(item))
            out.append("</%s>" % liste)
            liste = None
            items.clear()

    def flush_citation():
        if citation:
            out.append("<blockquote>%s</blockquote>"
                       % _md_inline(" ".join(citation)))
            citation.clear()

    def flush_tout():
        flush_para(); flush_liste(); flush_citation()

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            flush_tout()
            bloc = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                bloc.append(lines[i]); i += 1
            out.append('<pre class="wiki-code">%s</pre>'
                       % html.escape("\n".join(bloc)))
            i += 1
            continue
        # Tableau : ligne d'en-tete suivie du separateur ---.
        if (line.strip().startswith("|") and i + 1 < len(lines)
                and re.match(r"^\|[\s:|-]+\|$", lines[i + 1].strip())):
            flush_tout()
            rows = [line, lines[i + 1]]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i]); i += 1
            out.append(_md_table(rows))
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", line)
        if m:
            flush_tout()
            niveau = min(len(m.group(1)) + 1, 4)
            out.append("<h%d>%s</h%d>"
                       % (niveau, _md_inline(m.group(2)), niveau))
            i += 1
            continue
        if line.strip() in ("---", "***", "___"):
            flush_tout(); out.append("<hr>"); i += 1; continue
        if line.startswith("> "):
            flush_para(); flush_liste()
            citation.append(line[2:]); i += 1; continue
        m = re.match(r"^\s*[-*]\s+(.*)$", line)
        if m:
            flush_para(); flush_citation()
            if liste != "ul":
                flush_liste(); liste = "ul"
            item = re.sub(r"^\[ \]\s*", "☐ ", m.group(1))
            item = re.sub(r"^\[[xX]\]\s*", "☑ ", item)
            items.append(item)
            i += 1
            continue
        m = re.match(r"^\s*\d+[.)]\s+(.*)$", line)
        if m:
            flush_para(); flush_citation()
            if liste != "ol":
                flush_liste(); liste = "ol"
            items.append(m.group(1))
            i += 1
            continue
        if not line.strip():
            flush_tout(); i += 1; continue
        # Suite indentee d'un element de liste : elle rejoint
        # l'element precedent (le gras replie reste interprete).
        if liste and items and line[:2] == "  ":
            items[-1] += " " + line.strip()
            i += 1
            continue
        flush_citation()
        para.append(line.strip())
        i += 1
    flush_tout()
    return "\n".join(out)

def social_state_text():
    cfg = load(SOCIAL, {})
    if cfg.get("id") and cfg.get("expires", 0) > time.time():
        return "session publiée (%s), fin prévue %s" % (
            cfg.get("pseudo", "?"),
            time.strftime("%H:%M", time.localtime(cfg["expires"])))
    return "aucune session publiée"


_pending_cache = {"ts": 0, "value": None, "base": ""}


def installed_commit():
    """Commit reellement installe, enregistre a chaque deploiement
    direct, mise a jour ou retour en arriere. "" si inconnu."""
    try:
        with open(INSTALLED_COMMIT_FILE) as f:
            value = f.read().strip().lower()
    except OSError:
        return ""
    return value if re.match(r"^[0-9a-f]{7,40}$", value) else ""


def _update_repo():
    """Depot GitHub configure comme source de mise a jour, ou ""."""
    source = load(UPDATE_CONFIG, {}).get("source", "") or ""
    match = re.search(r"([\w.-]+/[\w.-]+?)(?:\.git)?$", source.strip())
    if match and ("://" not in source or "github.com" in source):
        return match.group(1)
    return ""


def _update_repo_url():
    """URL complete https du depot source, pour affichage en lien.
    Depot configure comme source, sinon depot du projet (config)."""
    repo = _update_repo() or CONF["DV_GITHUB_REPO"]
    return dvconfig.fill("DV_GITHUB_REPO_URL_TEMPLATE", repo=repo)


def _update_source_display():
    """Source affichee dans le champ : URL complete si depot GitHub,
    jamais le seul chemin relatif proprietaire/depot."""
    source = (load(UPDATE_CONFIG, {}).get("source", "") or "").strip()
    if _update_repo():
        return _update_repo_url()
    return source


def pending_commits(current, force=False):
    """Commits GitHub en avance sur le code reellement installe.

    Base : le commit enregistre a l'installation quand il est connu,
    sinon le tag de la version affichee. Sans ce marqueur, un code
    deploye en direct affichait tous les commits depuis la derniere
    release alors qu'ils etaient deja sur la carte. None si inconnu.
    Cache 10 min par base, sauf relecture forcee apres une
    verification ou une mise a jour. Lecture seule."""
    commit = installed_commit()
    base = commit or current
    now = time.time()
    if not force and _pending_cache["base"] == base \
            and now - _pending_cache["ts"] < 600:
        return _pending_cache["value"]
    value = None
    repo = _update_repo()
    if repo and base and base != "inconnue" and internet_status():
        try:
            if commit:
                url = dvconfig.fill("DV_GITHUB_COMPARE_REF_API",
                                    repo=repo, ref=commit)
            elif current.startswith("commit-"):
                url = dvconfig.fill("DV_GITHUB_COMPARE_REF_API",
                                    repo=repo, ref=current[7:])
            else:
                url = dvconfig.fill("DV_GITHUB_COMPARE_API", repo=repo,
                                    version=current.lstrip("v"))
            req = urllib.request.Request(url, headers={
                "User-Agent": "droneviewer-admin",
                "Accept": "application/vnd.github+json"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                value = int(json.load(resp)["ahead_by"])
        except Exception:
            value = None
    _pending_cache.update(ts=now, value=value, base=base)
    return value

_commits_cache = {"ts": 0, "rows": ""}


def rollback_rows_html():
    """Lignes radio des derniers commits, pour le retour en arriere.
    Cache 10 min, seulement en ligne ; vide hors ligne."""
    now = time.time()
    if _commits_cache["rows"] and now - _commits_cache["ts"] < 600:
        return _commits_cache["rows"]
    rows = ""
    if internet_status() and _update_repo():
        try:
            out = subprocess.run(["python3", UPDATER, "commits"],
                                 capture_output=True, text=True,
                                 timeout=20)
            commits = json.loads(out.stdout or "[]")
            limit = int(CONF.get("DV_ROLLBACK_COMMITS_SHOWN", "8"))
            for c in commits[:limit]:
                rows += (
                    '<label><input type="radio" name="sha" value="%s"> '
                    "<code>%s</code> %s — %s</label><br>"
                    % (html.escape(c.get("sha", ""), quote=True),
                       html.escape(c.get("short", "")),
                       html.escape(c.get("date", "")),
                       html.escape(c.get("message", ""))))
        except Exception:
            rows = ""
    if rows:
        _commits_cache.update(ts=now, rows=rows)
    return rows


def current_version():
    """Version affichee, lecture locale seulement.

    Le rendu de l'admin ne doit attendre ni internet ni GitHub :
    le compteur de commits est actualise ensuite en sous-requete.
    """
    try:
        with open(VERSION_FILE) as f:
            return f.read().strip() or "inconnue"
    except OSError:
        return "inconnue"


def update_status(force_pending=False):
    st = load(UPDATE_STATE, {})
    st["current"] = current_version()
    cfg = load(UPDATE_CONFIG, {})
    st["source"] = cfg.get("source") or cfg.get("repo", "")
    st.setdefault("repo", st["source"])
    st.setdefault("status", "unknown")
    st.setdefault("message", "")
    st["internet"] = internet_status()
    st["installed_commit"] = installed_commit()
    st["pending_commits"] = pending_commits(
        st["current"], force=force_pending)
    return st


def operator_qr_payload(state=None):
    """Contenu du QR visiteur : partager le SSID Wi-Fi ouvert,
    jamais un lien URL. Le portail captif prend ensuite le relais."""
    ssid = CONF["DV_AP_SSID"].replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace(":", "\\:")
    return "WIFI:T:nopass;S:%s;;" % ssid


def operator_qr_svg(state=None):
    payload = operator_qr_payload(state)
    try:
        r = subprocess.run(["qrencode", "-t", "SVG", "-m", "2", "-o", "-", payload],
                           capture_output=True, timeout=5)
        if r.returncode == 0 and b"<svg" in r.stdout:
            return r.stdout.decode("utf-8", "replace")
    except Exception:
        pass
    return ('<svg viewBox="0 0 100 100" role="img" aria-label="QR indisponible">'
            '<rect width="100" height="100" fill="#fff"/>'
            '<text x="50" y="55" text-anchor="middle" font-size="10">QR ?</text></svg>')


OPERATOR_HTML = """<style>
#operatorView{position:fixed;inset:0;z-index:46;background:#05080c;color:#fff;
display:grid;grid-template-columns:minmax(0,var(--op-split,66.7%)) 3rem minmax(0,1fr);gap:.5rem;
padding:calc(3.4rem + env(safe-area-inset-top)) 1rem calc(1rem + env(safe-area-inset-bottom))}
#operatorView[hidden]{display:none!important}
body.dv-operator-on #btnsAdminFlottants,body.dv-operator-on #btnHaut{display:none!important}
#operatorActions{display:grid;grid-template-columns:repeat(3,1fr);grid-template-rows:repeat(2,1fr);gap:1rem;min-height:0;min-width:0}
#operatorActions button{display:flex;flex-direction:column;align-items:center;
justify-content:center;gap:.7rem;min-height:0;height:100%;margin:0;border-radius:1.4rem;
background:#16222f;border:2px solid #2c4258;color:#fff}
#operatorActions button span{font-size:clamp(1rem,2.6vw,1.5rem);font-weight:800;line-height:1.1}
#operatorActions button[aria-pressed="true"]{background:#7f1d1d;border-color:#ef4444}
#operatorActions svg{width:min(18vw,7rem,20vh);height:min(18vw,7rem,20vh)}
#operatorSplit{display:flex;align-items:center;justify-content:center;min-width:3rem;min-height:3rem;cursor:col-resize;touch-action:none;user-select:none;-webkit-user-select:none}
#operatorSplit span{display:block;width:.5rem;height:5rem;border-radius:999px;background:#7dd3fc;box-shadow:0 0 0 2px rgba(125,211,252,.25)}
#operatorSplit:focus-visible{outline:3px solid #7dd3fc;outline-offset:-3px;border-radius:1rem}
#btnAdminDetail{position:fixed;z-index:48;top:calc(3.2rem + env(safe-area-inset-top));
right:max(.6rem,env(safe-area-inset-right));display:inline-flex;align-items:center;gap:.4rem;
min-height:2.75rem;padding:.5rem .8rem;border-radius:999px;background:rgba(10,14,18,.72);
color:#c7d2dd;border:1px solid rgba(255,255,255,.28);font-size:.88rem;font-weight:700;opacity:.9}
#operatorQr{display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:0;min-width:0;overflow:hidden;
background:#fff;color:#111;border-radius:1.4rem;padding:1rem;text-align:center}
#operatorQr img{width:min(100%,70vh);max-height:82%;object-fit:contain;height:auto}
#operatorQr p{color:#111;font-weight:800;font-size:clamp(1rem,2.4vw,1.6rem);margin:.6rem 0 0;overflow-wrap:anywhere}
@media (orientation:portrait){#operatorView{grid-template-columns:1fr;grid-template-rows:minmax(0,var(--op-split,58%)) 3rem minmax(0,1fr)}
#operatorActions{grid-template-columns:repeat(2,1fr);grid-template-rows:repeat(3,1fr);gap:.7rem}
#operatorActions button{gap:.35rem}#operatorActions svg{width:min(15vw,4.2rem);height:min(15vw,4.2rem)}
#operatorActions button span{font-size:clamp(.95rem,4vw,1.25rem)}
#operatorSplit{cursor:row-resize}#operatorSplit span{width:5rem;height:.5rem}
#operatorQr{padding:.7rem}#operatorQr img{width:min(62vw,100%);max-height:78%}}
</style>
<section id="operatorView" hidden aria-label="Vue opérateur">
<button type="button" id="btnAdminDetail" aria-label="Retour à l'administration détaillée" title="Administration détaillée"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="3.2"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M18.7 5.3l-2.1 2.1M7.4 16.6l-2.1 2.1"/></svg>Admin</button>
<div id="operatorActions">
<button type="button" id="opRecord" aria-label="Enregistrer le flux" title="Enregistrer le flux" aria-pressed="false"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="7" fill="#ef4444"/></svg><span id="opRecordLabel">Enregistrer</span></button>
<button type="button" id="opPortal" aria-label="Portail spectateurs" title="Portail spectateurs"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M10 9.5v5l4.5-2.5z" fill="currentColor" stroke="none"/></svg><span>Portail</span></button>
<button type="button" id="opGallery" aria-label="Galerie vidéos" title="Galerie vidéos"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 5v14M17 5v14M3 10h4M3 14h4M17 10h4M17 14h4"/></svg><span>Galerie</span></button>
<button type="button" id="opWifi" aria-label="Mode Wi-Fi" title="Mode Wi-Fi"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M2.5 9a15 15 0 0 1 19 0M5.5 12.5a10.5 10.5 0 0 1 13 0M8.6 16a6 6 0 0 1 6.8 0"/><circle cx="12" cy="19.5" r="1.4" fill="currentColor" stroke="none"/></svg><span>Wi-Fi</span></button>
<button type="button" id="opAdmin" aria-label="Administration complète" title="Administration complète"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="3.2"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M18.7 5.3l-2.1 2.1M7.4 16.6l-2.1 2.1"/></svg><span>Admin</span></button>
<button type="button" id="opExit" aria-label="Quitter la vue opérateur" title="Quitter la vue opérateur"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M5 5l14 14M19 5L5 19"/></svg><span>Quitter</span></button>
</div>
<div id="operatorSplit" role="separator" tabindex="0" aria-label="Régler la proportion entre les boutons et le QR code" aria-orientation="vertical" aria-valuemin="35" aria-valuemax="80" aria-valuenow="67" title="Glisser pour régler la proportion"><span aria-hidden="true"></span></div>
<div id="operatorQr"><img id="operatorQrImg" alt="QR code pour rejoindre le portail spectateurs"><p id="operatorQrText"></p></div>
</section>
<script>(function(){
var view=document.getElementById("operatorView"),wasLive=false,dismissed=false,recording=false;
var base=location.pathname.replace(/\\/$/,"");
function openView(){view.hidden=false;document.body.classList.add("dv-operator-on");
document.getElementById("operatorQrImg").src=base+"/operator-qr.svg?t="+Date.now();
if(document.documentElement.requestFullscreen)
document.documentElement.requestFullscreen().catch(function(){});}
function closeView(){view.hidden=true;dismissed=true;document.body.classList.remove("dv-operator-on");
if(document.fullscreenElement&&document.exitFullscreen)
document.exitFullscreen().catch(function(){});}
window.dvOperatorStream=function(live,rec,qrText){recording=!!rec;
document.getElementById("opRecord").setAttribute("aria-pressed",String(recording));
document.getElementById("opRecordLabel").textContent=recording?"Arrêter":"Enregistrer";
if(qrText)document.getElementById("operatorQrText").textContent=qrText;
if(live&&!wasLive&&!dismissed)openView();
if(!live)dismissed=false;
wasLive=!!live;};
window.dvOperatorOpen=function(){dismissed=false;openView();};
var splitHandle=document.getElementById("operatorSplit"),splitSaved=false,splitValue=portrait()?58:66.7;
function portrait(){return window.matchMedia("(orientation:portrait)").matches;}
function setSplit(value,save){splitValue=Math.max(35,Math.min(80,value));
view.style.setProperty("--op-split",splitValue+"%");
splitHandle.setAttribute("aria-valuenow",String(Math.round(splitValue)));
splitHandle.setAttribute("aria-orientation",portrait()?"horizontal":"vertical");
if(save){splitSaved=true;try{localStorage.setItem("dvOperatorSplit",String(splitValue));}catch(e){}}}
try{var savedSplit=parseFloat(localStorage.getItem("dvOperatorSplit"));
if(isFinite(savedSplit)){splitSaved=true;setSplit(savedSplit,false);}
else setSplit(splitValue,false);}catch(e){setSplit(splitValue,false);}
function splitFromPointer(event){var r=view.getBoundingClientRect();
setSplit(portrait()?(event.clientY-r.top)/r.height*100:
(event.clientX-r.left)/r.width*100,true);}
splitHandle.addEventListener("pointerdown",function(event){
splitHandle.setPointerCapture(event.pointerId);splitFromPointer(event);});
splitHandle.addEventListener("pointermove",function(event){
if(event.buttons)splitFromPointer(event);});
splitHandle.addEventListener("dblclick",function(){setSplit(portrait()?58:66.7,true);});
splitHandle.addEventListener("keydown",function(event){
var step=event.shiftKey?5:2;
if(event.key==="ArrowLeft"||event.key==="ArrowUp"){setSplit(splitValue-step,true);event.preventDefault();}
else if(event.key==="ArrowRight"||event.key==="ArrowDown"){setSplit(splitValue+step,true);event.preventDefault();}
else if(event.key==="Home"){setSplit(portrait()?58:66.7,true);event.preventDefault();}});
window.addEventListener("resize",function(){setSplit(splitSaved?splitValue:(portrait()?58:66.7),false);});
document.getElementById("opExit").addEventListener("click",closeView);
document.getElementById("opAdmin").addEventListener("click",closeView);
document.getElementById("btnAdminDetail").addEventListener("click",closeView);
document.getElementById("opWifi").addEventListener("click",function(){closeView();dvGo("direct","mode");});
document.getElementById("opGallery").addEventListener("click",function(){closeView();showTab("direct");showSub("direct","galerie");});
document.getElementById("opPortal").addEventListener("click",function(){location.href=document.getElementById("btnPortail").href;});
document.getElementById("opRecord").addEventListener("click",function(){
var data=new FormData();data.append("action","toggle");
fetch(base+"/recording",{method:"POST",body:data}).then(function(){recording=!recording;
document.getElementById("opRecord").setAttribute("aria-pressed",String(recording));
document.getElementById("opRecordLabel").textContent=recording?"Arrêter":"Enregistrer";});});
})();
</script>
"""


PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>droneviewer admin</title>
<link rel='icon' type='image/x-icon' href='/favicon.ico'>
<style>*{{box-sizing:border-box}}
:root{{--dv-bg:#0b0f14;--dv-panel:#0e1620;--dv-card:#121c26;
--dv-inset:#0b0f14;--dv-border:#22344a;--dv-border-soft:#2c4258;
--dv-text:#eef4f9;--dv-muted:#9fb6c9;--dv-body:#c9d6e2;
--dv-accent:#1f8fff;--dv-radius:.8rem}}
body{{display:flex;flex-direction:column;margin:0 auto;padding:1rem 1rem 5rem;max-width:44rem;
font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
background:var(--dv-bg);color:var(--dv-text);line-height:1.5}}
h1{{display:flex;align-items:center;gap:.5rem;font-size:1.3rem;margin:.2rem 0 .5rem;
/* place reservee au bouton Portail fixe en haut a droite */
padding-right:11.8rem}}
h1 .titre{{margin-right:auto}}p{{margin:.4rem 0}}
a{{color:#9fc9ff}}code{{color:#fff;background:#1c2a38;
padding:.12rem .4rem;border-radius:.35rem}}
h2{{font-size:1.15rem;line-height:1.3;margin:.1rem 0 .65rem;color:#fff}}
h3{{font-size:1rem;line-height:1.35;margin:.8rem 0 .4rem;color:#fff}}
small{{color:var(--dv-muted)}}
details.card,.panel-card,.debug-card{{background:var(--dv-card);
border:1px solid var(--dv-border);border-radius:var(--dv-radius);
padding:.75rem .9rem;margin:.55rem 0}}
details.card{{padding:.2rem .9rem .35rem}}
details.card[open]{{padding-bottom:.8rem}}
details.card>summary{{font-weight:700;font-size:1rem;line-height:1.35;
cursor:pointer;min-height:2.75rem;padding:.62rem 0 .55rem;
list-style-position:outside;
scroll-margin-top:calc(2.7rem + env(safe-area-inset-top))}}
details.card>summary::marker{{color:var(--dv-accent)}}
details.card[open]>summary{{margin-bottom:.65rem;
border-bottom:1px solid var(--dv-border)}}
details.card.danger[open]{{border-color:#ef4444;background:#1c1114}}
details.card.danger[open]>summary{{color:#fca5a5;
border-bottom-color:#7f2d2d}}
details.card.danger[open]>summary::marker{{color:#ef4444}}
details.card.danger button,button.danger{{background:#8c2f26}}
details.card.subcard{{background:var(--dv-inset);margin:.65rem 0 .15rem}}
details.card.subcard>summary{{font-size:.95rem}}
.panel-card>h2:first-child,.panel-card>h3:first-child,
.panel-card>p:first-child{{margin-top:0}}
.panel-card>p:last-child,.panel-card>form:last-child{{margin-bottom:0}}
.panel-state{{background:var(--dv-inset);
border:1px solid var(--dv-border);border-radius:var(--dv-radius);
padding:.65rem .8rem;margin:.55rem 0}}
.panel-state p{{margin:.2rem 0}}
.inline-form{{display:inline}}
.plain-fieldset{{border:0;padding:0;margin:0}}
.muted-choice{{opacity:.55}}
.summary-action{{min-height:2rem;padding:.15rem .55rem;
font-size:.85rem;vertical-align:middle}}
[hidden]{{display:none!important}}
.tabs{{display:flex;gap:0;margin:.6rem 0 0;border-bottom:2px solid #22344a}}
.tabs button{{flex:1 1 0;min-width:0;min-height:2.75rem;
background:transparent;border:1px solid transparent;border-bottom:0;
border-radius:.7rem .7rem 0 0;color:var(--dv-muted);position:relative;
padding:.65rem .1rem;margin:0 0 -2px;font-weight:700;
font-size:.88rem;letter-spacing:-.02em;white-space:nowrap}}
.tabs button[aria-selected="true"]{{background:var(--dv-panel);color:#fff;
border-color:var(--dv-border);
box-shadow:inset 0 3px 0 var(--dv-accent)}}
.tabpanel{{background:var(--dv-panel);
border:1px solid var(--dv-border);border-top:0;
border-radius:0 0 var(--dv-radius) var(--dv-radius);
padding:.8rem .9rem .9rem;margin:0 0 .6rem}}
.tabpanel>h2,.subpanel>h2{{margin-top:.1rem}}
#tab-direct,#tab-systeme{{display:flex;flex-direction:column}}
.tabs button .dot{{position:absolute;top:.3rem;right:.2rem;width:.5rem;
height:.5rem;border-radius:50%;background:#e0a800}}
.kpbar{{height:.7rem;border-radius:.35rem;background:linear-gradient(
90deg,#2ecc71 0 44%,#e0a800 44% 66%,#e74c3c 66% 100%);position:relative}}
.kpmark{{position:absolute;top:-.2rem;width:.25rem;height:1.1rem;
background:#fff;border-radius:.1rem}}
.mapgrid{{position:relative;width:100%;aspect-ratio:1;overflow:hidden;
border-radius:.8rem;background:#0b0f14}}
.mapgrid img{{position:absolute;width:33.34%;height:33.34%}}
.mapgrid .pin{{position:absolute;left:50%;top:50%;width:.9rem;height:.9rem;
margin:-.45rem;border-radius:50%;background:#1f8fff;
border:2px solid #fff;z-index:2}}
p,li{{color:var(--dv-body)}}b{{color:#fff}}
label{{color:var(--dv-body)}}
input[type="checkbox"],input[type="radio"]{{width:1.15rem;
height:1.15rem;accent-color:var(--dv-accent);vertical-align:-.18rem}}
input,select,textarea,button{{font:inherit;font-size:1rem}}
input,select,textarea{{box-sizing:border-box;max-width:100%}}
input[type="text"],input[type="password"],input[type="email"],
input[type="number"],input[type="datetime-local"],input:not([type]),
select,textarea{{background:#0b0f14;color:#eef4f9;
border:1px solid #2c4258;border-radius:.6rem;padding:.55rem .7rem;
margin:.2rem .15rem;min-height:2.75rem}}
input.wide,textarea.wide{{display:block;width:100%;margin-left:0;
margin-right:0}}
textarea{{resize:vertical;line-height:1.4}}
select{{width:100%;margin-left:0;margin-right:0}}
input[type="number"]{{width:6rem}}
button{{background:var(--dv-accent);color:#fff;border:0;
border-radius:999px;min-height:2.75rem;padding:.6rem 1.2rem;
font-weight:700;cursor:pointer;margin:.2rem .15rem}}
button:active{{background:#1c6dd9}}
button.secondary{{background:#1c2a38;color:#eef4f9;
border:1px solid var(--dv-border-soft)}}
button:disabled{{background:#33404e;color:#8fa3b5;cursor:default;
opacity:.65}}
button:focus-visible,input:focus-visible,select:focus-visible,
textarea:focus-visible,a:focus-visible,summary:focus-visible{{
outline:2px solid #7db8ff;outline-offset:2px}}
table{{border-collapse:collapse;width:100%;font-size:.95rem}}
th{{background:#1c2a38;color:#fff}}
tbody tr:nth-child(even){{background:#0e1620}}
td,th{{border-bottom:1px solid var(--dv-border);
padding:.5rem .55rem;text-align:left;vertical-align:top}}
button.dv-busy{{opacity:.55;pointer-events:none}}
#dvtoast{{position:fixed;left:50%;transform:translateX(-50%);
bottom:1rem;z-index:50;max-width:min(92vw,34rem);padding:.7rem 1rem;
border-radius:.8rem;font-weight:700;color:#fff;cursor:pointer;
box-shadow:0 4px 18px rgba(0,0,0,.55);text-align:center}}
#dvtoast.ok{{background:#15803d}}#dvtoast.err{{background:#b91c1c}}
#boxwarn{{position:fixed;left:50%;transform:translateX(-50%);
bottom:1rem;z-index:49;width:min(92vw,34rem);padding:.9rem 1rem;
border-radius:var(--dv-radius);background:#3a2b00;color:#fff7d6;
border:1px solid #ffb020;box-shadow:0 8px 28px rgba(0,0,0,.55)}}
#boxwarn h2{{font-size:1rem;margin:0 0 .35rem}}
#boxwarn p{{margin:.2rem 0 .6rem;color:#fff7d6}}
#boxwarn form{{display:inline}}
#boxwarn .stay{{background:transparent;border:1px solid #ffb020;
color:#fff7d6}}
/* Retours flottants en haut a droite, sous la barre de statut
   quand elle est affichee : Portail vers la partie publique et
   Operateur vers la vue simplifiee. Meme style pilule. */
#btnsAdminFlottants{{position:fixed;z-index:47;
max-width:calc(100vw - 1.2rem);
top:max(.6rem,env(safe-area-inset-top));
right:max(.6rem,env(safe-area-inset-right))}}
body.dv-statusbar-on #btnsAdminFlottants{{
top:calc(3.2rem + env(safe-area-inset-top))}}
#btnChoixVue,#btnPortail,#btnOperateur{{display:inline-flex;align-items:center;
flex:none;white-space:nowrap;
gap:.35rem;min-height:2.75rem;margin:0;padding:.5rem .65rem;
border-radius:999px;background:rgba(10,14,18,.88);color:#c7d2dd;
border:1px solid rgba(255,255,255,.28);font-size:.85rem;
font-weight:700;text-decoration:none;opacity:.92;transition:opacity .25s}}
#menuChoixVue{{position:absolute;top:calc(100% + .4rem);right:0;
display:flex;flex-direction:column;gap:.4rem;align-items:stretch}}
#menuChoixVue[hidden]{{display:none!important}}
#btnPortail,#btnOperateur{{justify-content:center}}
#btnChoixVue:hover,#btnChoixVue:focus-visible,
#btnPortail:hover,#btnPortail:focus-visible,
#btnOperateur:hover,#btnOperateur:focus-visible{{opacity:1;color:#fff;
outline:2px solid #7db8ff;outline-offset:2px}}
@media (max-width:34rem){{h1{{flex-wrap:wrap}}}}
/* Remonter en haut : bouton flottant en bas a droite, visible
   seulement apres un defilement. Le bouton menu wiki, quand il
   est present, s'empile au-dessus sans le recouvrir. */
#btnHaut{{position:fixed;z-index:47;
right:max(1rem,calc((100vw - 44rem)/2 + 1rem));
bottom:calc(1rem + env(safe-area-inset-bottom));
display:inline-flex;align-items:center;gap:.4rem;min-height:2.75rem;
padding:.5rem .8rem;border-radius:999px;background:rgba(10,14,18,.92);
color:#c7d2dd;border:1px solid rgba(255,255,255,.28);font-size:.88rem;
font-weight:700;opacity:.95;transition:opacity .25s;margin:0;
box-shadow:0 4px 18px rgba(0,0,0,.55)}}
#btnHaut:hover,#btnHaut:focus-visible{{opacity:1;color:#fff;
outline:2px solid #7db8ff;outline-offset:2px}}
.wiki-link{{float:right;margin-left:.6rem;padding:.12rem .45rem;border:1px solid #2c4258;border-radius:999px;color:#9fb6c9;font-size:.78rem;font-weight:600;text-decoration:none;opacity:.82}}
.wiki-link:hover,.wiki-link:focus-visible{{opacity:1;color:#fff;outline:2px solid #7db8ff;outline-offset:2px}}
#wiki-list{{display:flex;flex-wrap:wrap;gap:.35rem;margin:.4rem 0 .8rem}}
#wiki-list button{{background:#1c2a38;color:#c9d6e2;
border:1px solid var(--dv-border-soft);min-height:2.75rem;
padding:.5rem .85rem;font-size:.92rem;margin:0}}
#wiki-list button.actif{{background:#1f8fff;color:#fff;border-color:#1f8fff}}
#wiki-body{{scroll-margin-top:.5rem;line-height:1.55}}
#wiki-body h2{{font-size:1.25rem;margin:.9rem 0 .4rem}}
#wiki-body h3{{font-size:1.08rem;margin:.9rem 0 .35rem;color:#fff}}
#wiki-body h4{{font-size:1rem;margin:.8rem 0 .3rem;color:#fff}}
#wiki-body img{{max-width:100%;height:auto;border-radius:.8rem;
border:1px solid #22344a;margin:.4rem 0}}
#wiki-body blockquote{{border-left:3px solid #1f8fff;margin:.6rem 0;
padding:.3rem .8rem;color:#c9d6e2;background:#0b0f14;border-radius:0 .6rem .6rem 0}}
#wiki-body hr{{border:0;border-top:1px solid #22344a;margin:.9rem 0}}
#wiki-body ul,#wiki-body ol{{padding-left:1.4rem;margin:.4rem 0}}
#wiki-body li{{margin:.25rem 0}}
.wiki-code{{background:#0b0f14;border:1px solid #22344a;border-radius:.7rem;
padding:.7rem .8rem;overflow-x:auto;font-size:.85rem;line-height:1.45;
color:#d7e6f5;white-space:pre}}
.wiki-table{{overflow-x:auto;margin:.6rem 0;border:1px solid #22344a;
border-radius:.7rem}}
.wiki-table table{{border-collapse:collapse;width:100%;font-size:.92rem}}
.wiki-table th{{background:#1c2a38;color:#fff;text-align:left;
padding:.55rem .65rem;border-bottom:2px solid #2c4258;white-space:nowrap}}
.wiki-table td{{padding:.5rem .65rem;border-bottom:1px solid #1a2836;
color:#c9d6e2;vertical-align:top}}
.wiki-table tbody tr:nth-child(even){{background:#0e1620}}
.wiki-table tbody tr:last-child td{{border-bottom:0}}
.subtabs{{display:flex;gap:.4rem;margin:.1rem 0 .65rem;flex-wrap:wrap}}
.subtabs button{{flex:1 1 8rem;background:var(--dv-inset);
color:var(--dv-muted);border:1px solid var(--dv-border-soft);
margin:0;min-height:2.75rem}}
.subtabs button[aria-selected="true"]{{background:#1f8fff;color:#fff;
border-color:#1f8fff;box-shadow:0 4px 14px rgba(31,143,255,.28)}}
.subtabs-systeme{{flex-wrap:nowrap}}
.subtabs-systeme button{{flex:1 1 0;min-width:0;padding-left:.35rem;padding-right:.35rem;white-space:nowrap}}
.subtabs-systeme button:first-child{{flex:0 0 3.25rem}}
.chip-icon{{width:1.6rem;height:1.6rem;vertical-align:-.42rem}}
.subpanel{{display:flex;flex-direction:column;min-width:0}}
.subpanel[hidden]{{display:none!important}}
{gallery_css}
#sub-direct-galerie{{width:min(72rem,calc(100vw - 2rem));
margin-left:50%;transform:translateX(-50%)}}
#analytics-frame{{width:100%;height:min(78vh,52rem);
border:1px solid var(--dv-border);border-radius:var(--dv-radius);
background:#0f1419}}
.debug-card h2{{margin:.1rem 0 .65rem}}
.social-map{{position:relative;width:100%;height:260px;overflow:hidden;
border-radius:var(--dv-radius);border:1px solid var(--dv-border);
touch-action:none;cursor:grab;background:#1c2a38;margin:.45rem 0}}
.map-actions{{display:flex;justify-content:flex-end;align-items:center;
gap:.35rem;flex-wrap:wrap}}
.map-actions button{{min-width:2.75rem;padding:.45rem .8rem}}
#temp{{font-size:1.1rem}}
#inet{{color:#888;line-height:0}}
.debug-controls{{display:flex;gap:.5rem;flex-wrap:wrap;align-items:end;margin:.6rem 0}}
.debug-controls label{{flex:1 1 11rem}}
.debug-controls select{{width:100%}}
.debug-controls button{{min-height:2.75rem}}
.debug-status{{display:flex;gap:.45rem;align-items:center;flex-wrap:wrap}}
.debug-dot{{width:.65rem;height:.65rem;border-radius:50%;background:#ef4444;
box-shadow:0 0 0 .25rem rgba(239,68,68,.18);flex:none}}
.debug-filters{{display:flex;gap:.5rem;flex-wrap:wrap;align-items:end;margin:.6rem 0}}
.debug-filters label{{flex:1 1 9rem}}
.debug-filters select,.debug-filters input[type=search]{{width:100%}}
.debug-filters .debug-around{{flex:0 1 auto;display:flex;gap:.35rem;align-items:center;min-height:2.75rem}}
.debug-actions{{display:flex;gap:.5rem;flex-wrap:wrap;align-items:center;margin:.5rem 0}}
.debug-actions a,.debug-actions button{{display:inline-flex;align-items:center;
justify-content:center;min-height:2.75rem;padding:.55rem .95rem;border-radius:999px;
font-weight:700;text-decoration:none;margin:0}}
.debug-actions a{{background:#1c2a38;color:#eef4f9;border:1px solid #2c4258}}
.debug-actions form{{display:inline}}
.debug-journal{{background:#0b0f14;border:1px solid #22344a;border-radius:.7rem;
padding:.7rem .8rem;overflow:auto;max-height:28rem;font-size:.82rem;line-height:1.45;
color:#d7e6f5;white-space:pre-wrap;overflow-wrap:anywhere}}
{status_css}</style></head><body>
{status_html}
<h1><span class="titre">droneviewer</span><span id="temp">n/a</span><span id="inet" title="Accès internet de droneviewer"><svg width="30" height="30" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-label="internet"><circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18M4.5 6h15M4.5 18h15"/></svg></span><nav id="btnsAdminFlottants" aria-label="Choisir Portail ou Opérateur">
<button id="btnChoixVue" type="button" aria-haspopup="menu"
aria-expanded="false" aria-controls="menuChoixVue"
title="Choisir Portail ou Opérateur"><svg viewBox="0 0 24 24" width="18"
height="18" fill="none" stroke="currentColor" stroke-width="2"
stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect
x="3" y="5" width="18" height="14" rx="2"/><path d="M10 9.5v5l4.5-2.5z"
fill="currentColor" stroke="none"/></svg>Portail / Opérateur</button>
<div id="menuChoixVue" role="menu" hidden>
<a id="btnPortail" role="menuitem" href="/?portail"
aria-label="Retour au portail public" title="Retour au portail public">Portail</a>
<button id="btnOperateur" role="menuitem" type="button"
aria-label="Vue opérateur simplifiée"
title="Vue opérateur simplifiée">Opérateur</button>
</div></nav></h1>
<script>(function(){{var a=document.getElementById("btnPortail");
var choix=document.getElementById("btnChoixVue");
var menu=document.getElementById("menuChoixVue");
/* Via le proxy /admin, la racine est deja le portail. En direct sur le
   port admin, viser le port du portail sur le meme hote. */
if(location.port==="{admin_port}")a.href=location.protocol+"//"+
location.hostname+("{portal_port}"==="80"?"":":{portal_port}")+"/";
function fermer(){{menu.hidden=true;choix.setAttribute("aria-expanded","false");}}
choix.addEventListener("click",function(){{
menu.hidden=!menu.hidden;
choix.setAttribute("aria-expanded",String(!menu.hidden));}});
document.addEventListener("click",function(e){{
if(!menu.hidden&&!document.getElementById("btnsAdminFlottants").contains(e.target))
fermer();}});
document.addEventListener("keydown",function(e){{
if(e.key==="Escape"){{fermer();choix.focus();}}}});
document.getElementById("btnOperateur").addEventListener("click",function(){{
fermer();if(window.dvOperatorOpen)dvOperatorOpen();}});}})();
</script>
<button id="btnHaut" type="button" hidden
aria-label="Remonter en haut de la page"
title="Remonter en haut">↑ Haut</button>
<script>(function(){{var b=document.getElementById("btnHaut");
function maj(){{b.hidden=window.scrollY<400;}}
window.addEventListener("scroll",maj,{{passive:true}});maj();
b.addEventListener("click",function(){{
var doux=!window.matchMedia("(prefers-reduced-motion: reduce)").matches;
window.scrollTo({{top:0,behavior:doux?"smooth":"auto"}});}});}})();
</script>
<div id="boxwarn" role="alertdialog" aria-labelledby="boxwarn-title"
aria-describedby="boxwarn-text" hidden>
<h2 id="boxwarn-title">Mode combiné sans box connue</h2>
<p id="boxwarn-text">Aucune box connue n'est attachée. Les recherches
répétées peuvent perturber les spectateurs : il est recommandé de
basculer en point d'accès seul.</p>
<form method="post" action="/toggle">
<input type="hidden" name="wifi_mode" value="ap">
<button type="submit">Basculer en point d'accès seul</button></form>
<button type="button" class="stay" id="boxwarn-stay">Rester en mode combiné</button>
</div>
<nav class="tabs" role="tablist">
<button role="tab" id="btn-direct" aria-selected="true"
onclick="showTab('direct')">Direct</button>
<button role="tab" id="btn-meteo" aria-selected="false"
onclick="showTab('meteo')">Météo</button>
<button role="tab" id="btn-social" aria-selected="false"
onclick="showTab('social')">Social</button>
<button role="tab" id="btn-news" aria-selected="false"
onclick="showTab('news')">News</button>
<button role="tab" id="btn-wiki" aria-selected="false"
onclick="showTab('wiki')">Wiki</button>
<button role="tab" id="btn-systeme" aria-selected="false"
onclick="showTab('systeme')">Système<span class="dot" id="upd-dot"
hidden aria-hidden="true"></span></button>
</nav>
<div id="tab-meteo" class="tabpanel" hidden>
<h2>Météo et conditions de vol <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Mode-d-emploi-organisateur&quot;);return false">Wiki</a></h2>
<div class="panel-card">
<div id="meteo-body"><p>Position, météo, restrictions, indice K…</p></div>
<p><label>Latitude <input id="meteo-lat" size="10"></label>
<label>Longitude <input id="meteo-lon" size="10"></label>
<button onclick="meteoManual()">Utiliser cette position</button><br>
<small>Position mémorisée sur ce téléphone.</small></p>
</div>
</div>
<div id="tab-wiki" class="tabpanel" hidden>
<h2>Wiki</h2>
<div class="panel-card">
<div id="wiki-list"></div>
<div id="wiki-body"></div>
</div>
</div>
<div id="tab-news" class="tabpanel" hidden>
<h2>News drone <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Fonctionnalites-a-venir&quot;);return false">Wiki</a></h2>
<div class="panel-card">
<p>🌐 <a href="{social_server}" target="_blank"
rel="noopener">droneviewer server</a></p>
<h3>Projet droneviewer — derniers commits GitHub</h3>
<div id="news-commits"><p>Chargement…</p></div>
</div>
</div>
<div id="tab-social" class="tabpanel" hidden>
<h2 id="social">Social — inviter des spectateurs <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Social-et-serveur&quot;);return false">Wiki</a></h2>
<div class="panel-card">
<p>État : <b>{social_state}</b></p>
<form method="post" action="/social" id="socialform">
<label>Pseudo public<br><input type="text" name="pseudo" maxlength="32" required
placeholder="votre pseudo de pilote"></label><br>
<label>Votre email (obligatoire)<br>
<input class="wide" type="email" name="organizer_email" required
placeholder="vous@exemple.fr"></label>
<small>Jamais partagé.</small><br>
<label>URL du serveur d'invitations<br>
<input class="wide" type="text" name="server" value="{social_server}"
placeholder="https://… (serveur droneviewer-server)"></label>
<button type="submit" formaction="/social/server" formnovalidate>
Enregistrer le serveur</button><br>
<label><input type="radio" name="precision" value="exact" checked>
Position exacte</label>
<label><input type="radio" name="precision" value="approx">
Position approchée (~500 m)</label><br>
<label>Lieu nommé<br>
<input class="wide" type="text" name="place_name" maxlength="80"
placeholder="ex. plaine de jeux"></label><br>
<label>Message ([pseudo], [lieu], [heure], [lien carte] remplacés)<br>
<textarea class="wide" name="message" rows="4">Objet : session drone à [lieu]
Vous êtes invité à voler avec [pseudo] à [lieu] à [heure].
[lieu] : [lien carte]</textarea></label><br>
<label>Quand ? <input type="datetime-local" name="starts_at">
<small>(vide = maintenant)</small></label><br>
<label>Durée (minutes) <input name="duration_min" type="number"
min="15" max="480" value="120"></label><br>
<input type="hidden" name="starts_epoch" id="socialstarts">
<label>Lieu de la session — coordonnées GPS<br>
<input type="text" id="sociallat" name="lat" size="14"
placeholder="latitude" inputmode="decimal">
<input type="text" id="sociallon" name="lon" size="14"
placeholder="longitude" inputmode="decimal"></label>
<button type="button" id="socialgps">📍 Ma position actuelle</button>
<small>Déplacez la carte sous la cible H.</small>
<div id="socialmap" class="social-map"></div>
<div class="map-actions"><button type="button" id="socialzoomin">＋</button>
<button type="button" id="socialzoomout">－</button>
<small>© contributeurs OpenStreetMap</small></div>
<label><input type="checkbox" name="drone_spot" value="1">
Contribuer à <a href="{drone_spot_url}" target="_blank"
rel="noopener">drone-spot.tech</a> (ouvrir leur site sur la zone)</label><br>
<p>Pseudo et position publics. Lieu dégagé et autorisé, jamais
en zone urbanisée ni au-dessus du public.</p>
<button id="socialpublish" data-needs="internet">Publier mon invitation</button>
</form>
<form method="post" action="/social/stop" class="inline-form">
<button>Terminer ma session</button></form>
<p>Publication : internet requis.</p>
<script>

(function(){{
var map=document.getElementById("socialmap");if(!map)return;
var latEl=document.getElementById("sociallat"),
lonEl=document.getElementById("sociallon");
var center={{lat:{map_lat},lon:{map_lon}}},zoom=14,placed=false;
function project(lat,lon){{var s=256*Math.pow(2,zoom);
var x=(lon+180)/360*s;
var r=lat*Math.PI/180;
var y=(1-Math.log(Math.tan(r)+1/Math.cos(r))/Math.PI)/2*s;
return{{x:x,y:y}};}}
function unproject(x,y){{var s=256*Math.pow(2,zoom);
var lon=x/s*360-180;
var n=Math.PI*(1-2*y/s);
var lat=180/Math.PI*Math.atan(0.5*(Math.exp(n)-Math.exp(-n)));
return{{lat:lat,lon:lon}};}}
function draw(){{
var w=map.clientWidth,h=map.clientHeight,c=project(center.lat,center.lon);
var html="";
for(var tx=Math.floor((c.x-w/2)/256);tx<=Math.floor((c.x+w/2)/256);tx++)
for(var ty=Math.floor((c.y-h/2)/256);ty<=Math.floor((c.y+h/2)/256);ty++){{
var n=Math.pow(2,zoom),wx=((tx%n)+n)%n;
if(ty<0||ty>=n)continue;
html+='<img draggable="false" src="{osm_tile_base}'
+zoom+"/"+wx+"/"+ty+'.png" style="position:absolute;left:'
+(tx*256-(c.x-w/2))+'px;top:'+(ty*256-(c.y-h/2))
+'px;width:256px;height:256px">';}}
html+='<div style="position:absolute;left:50%;top:50%;'
+'transform:translate(-50%,-50%);width:44px;height:44px;'
+'border:3px solid #fff;border-radius:50%;background:rgba(31,143,255,.85);'
+'color:#fff;font-weight:900;font-size:26px;line-height:40px;'
+'text-align:center;pointer-events:none;'
+'box-shadow:0 2px 8px rgba(0,0,0,.5)">H</div>';
map.innerHTML=html;
if(placed){{latEl.value=center.lat.toFixed(6);lonEl.value=center.lon.toFixed(6);}}}}
var drag=null;
map.addEventListener("pointerdown",function(e){{
drag={{x:e.clientX,y:e.clientY}};map.setPointerCapture(e.pointerId);}});
map.addEventListener("pointermove",function(e){{
if(!drag)return;var c=project(center.lat,center.lon);
center=unproject(c.x-(e.clientX-drag.x),c.y-(e.clientY-drag.y));
drag={{x:e.clientX,y:e.clientY}};placed=true;draw();}});
map.addEventListener("pointerup",function(){{drag=null;}});
document.getElementById("socialzoomin").onclick=function(){{
if(zoom<18){{zoom++;draw();}}}};
document.getElementById("socialzoomout").onclick=function(){{
if(zoom>5){{zoom--;draw();}}}};
function fromFields(){{var la=parseFloat(latEl.value),
lo=parseFloat(lonEl.value);
if(isFinite(la)&&isFinite(lo)){{center={{lat:la,lon:lo}};placed=true;draw();}}}}
latEl.addEventListener("change",fromFields);
lonEl.addEventListener("change",fromFields);
document.getElementById("socialgps").onclick=function(){{
var b=this,old=b.textContent;
if(!navigator.geolocation){{if(window.dvToast)dvToast(false,
"GPS non disponible.");return;}}
b.textContent="Position en cours…";b.classList.add("dv-busy");
navigator.geolocation.getCurrentPosition(function(pos){{
center={{lat:pos.coords.latitude,lon:pos.coords.longitude}};
zoom=16;placed=true;draw();b.textContent=old;
b.classList.remove("dv-busy");
if(window.dvToast)dvToast(true,"Position GPS placée sur la carte.");
}},function(){{b.textContent=old;b.classList.remove("dv-busy");
if(window.dvToast)dvToast(false,
"Position GPS refusée ou indisponible.");}});}};
// Position de depart : champs, sinon GPS si autorise, sinon defaut.
window.socialMapDraw=draw;
if(latEl.value&&lonEl.value)fromFields();else draw();
}})();
document.getElementById("socialform").addEventListener("submit",function(e){{
var when=document.querySelector("[name=starts_at]").value;
document.getElementById("socialstarts").value=
when?Math.floor(new Date(when).getTime()/1000):"";
if(document.getElementById("sociallat").value)return;
e.preventDefault();
if(!navigator.geolocation){{alert("GPS non disponible sur ce navigateur.");return;}}
navigator.geolocation.getCurrentPosition(function(pos){{
document.getElementById("sociallat").value=pos.coords.latitude;
document.getElementById("sociallon").value=pos.coords.longitude;
if(window.dvMarkPending)dvMarkPending(e.target,
document.getElementById("socialpublish"));
e.target.submit();
}},function(){{alert("Position GPS refusée ou indisponible : invitation non publiée.");}});
}});
</script>
</div>
</div>
<div id="tab-direct" class="tabpanel">
<nav class="subtabs" role="tablist" aria-label="Sous-onglets Direct">
<button type="button" role="tab" id="subbtn-direct-main"
aria-selected="true" onclick="showSub('direct','main')">Direct</button>
<button type="button" role="tab" id="subbtn-direct-galerie"
aria-selected="false" onclick="showSub('direct','galerie')">🎞️ Galerie</button>
</nav>
<div id="sub-direct-main" class="subpanel">
<script>
function paintInet(ok){{var e=document.getElementById("inet");
e.style.color=ok?"#22c55e":"#ef4444";
e.title=ok?"droneviewer a accès à internet":"droneviewer n'a pas accès à internet";}}
function pollInet(){{fetch(location.pathname.replace(/\\/$/,"")+"/internet.json").then(function(r){{return r.json();}})
.then(function(d){{paintInet(d.internet);document.getElementById("temp").textContent=(d.temp===null||d.temp===undefined)?"n/a":Math.round(d.temp)+"°C";}}).catch(function(){{paintInet(false);}});}}
pollInet();setInterval(pollInet,5000);
</script>
<details class="card" open>
<summary id="now-playing">Now playing <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Mode-d-emploi-organisateur&quot;);return false">Wiki</a></summary>
<div id="now">chargement…</div>
</details>
<script>
function fmtDur(s){{if(s===null||s===undefined)return "?";
var m=Math.floor(s/60),h=Math.floor(m/60);
return (h?h+" h ":"")+(m%60)+" min "+(s%60)+" s";}}
var boxWarnEpisode=null;
function updateBoxWarning(d){{
var box=document.getElementById("boxwarn");if(!box)return;
if(!d.box_warning){{box.hidden=true;boxWarnEpisode=null;return;}}
var episode=String(d.box_missing_since||"sans-box");
var dismissed=null;
try{{dismissed=sessionStorage.getItem("dv-box-warning-dismissed");}}catch(e){{}}
boxWarnEpisode=episode;
box.hidden=(dismissed===episode);
}}
document.getElementById("boxwarn-stay").addEventListener("click",function(){{
try{{sessionStorage.setItem("dv-box-warning-dismissed",boxWarnEpisode||"sans-box");}}catch(e){{}}
document.getElementById("boxwarn").hidden=true;
}});
function pollNow(){{fetch(location.pathname.replace(/\\/$/,"")+"/now.json")
.then(function(r){{return r.json();}}).then(function(d){{
updateBoxWarning(d);if(window.dvOperatorStream)dvOperatorStream(d.source==="RTMP externe",d.recording,d.qr_text);
var box=document.getElementById("now");box.textContent="";
function line(parts){{var div=document.createElement("div");
parts.forEach(function(part){{if(part&&part.b!==undefined){{
var b=document.createElement("b");b.textContent=part.b;div.appendChild(b);
}}else div.appendChild(document.createTextNode(String(part)));}});
box.appendChild(div);}}
line([{{b:d.source}},d.detail?" — "+d.detail:""]);
if(d.codec)line([d.codec+(d.mbps!==null?" · "+d.mbps+" Mbit/s entrant":"")
+" · depuis "+fmtDur(d.duration_sec)]);
var up=d.uplink||{{}};
var igtxt=(d.mode_code==="ap_client"?(up.attached?" · cliente de "+up.ssid+" ("+up.ip+", canal "+d.ap_channel+")":" · cliente en recherche")
:d.ig_state==="attached"?" · IG attachée ("+d.ig_ssid+", "+d.ig_ip+", canal "+d.ap_channel+")"
:d.ig_state==="lost"?" · IG perdue, détache imminent ("+d.ig_ssid+")"
:d.ig_state==="searching"?" · IG en recherche ("+d.ig_ssid+")":" · pas d'IG");
line(["Spectateurs WebRTC : ",{{b:d.viewers}}," · Wi-Fi : ",{{b:d.mode}},
" ("+d.ip+")"+igtxt]);
var igel=document.getElementById("igstate");
if(igel)igel.textContent=d.ig_state==="attached"?("connectée à "+d.ig_ssid+", IP "+d.ig_ip+", canal AP "+d.ap_channel)
:d.ig_state==="lost"?(d.ig_ssid+" perdue, détache après hystérésis")
:d.ig_state==="searching"?(d.ig_ssid+" sélectionnée, en recherche (mode AP)")
:(d.ig_ssid?(d.ig_ssid+" sélectionnée, en attente (mode AP)"):"aucune");
line(["Enregistreur : ",{{b:d.recorder?"actif":"arrêté"}},
" · Relais : ",{{b:d.relay}},
(d.relay_host?" ("+d.relay_host+", clé masquée)":"")]);
}}).catch(function(){{}});}}
pollNow();setInterval(pollNow,3000);
</script>
<div class="panel-state">
<p>État : <b>{mode}</b> — IP : <b>{ip}</b>
— flux actif : {stream}{clients_note}</p>
<p>Adresse sur ce réseau : {url_line}</p>
</div>
<script>window.addEventListener("pageshow",function(e){{
if(e.persisted)location.reload();}});</script>
<details class="card" style="order:{ord_ssid}"><summary id="ssid">Wi-Fi connus (mode client) <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Sur-le-terrain-en-mode-point-d-acces&quot;);return false">Wiki</a></summary>
<form method="post" action="/networks/ig">
<table><tr><th>SSID</th><th>Internet gateway</th><th></th></tr>{rows}
<tr><td><i>Aucun</i></td><td><input type="radio" name="ig" value=""{ig_none}></td><td></td></tr>
</table>
<button>Enregistrer l'internet gateway</button></form>
<p>État internet gateway : <b id="igstate">{ig_state}</b></p>
<form method="post" action="/networks/add">
<input name="ssid" placeholder="SSID" required>
<input name="psk" type="password" placeholder="Mot de passe Wi-Fi">
<button>Ajouter</button></form>
<p><b>Hotspot IG en 2,4 GHz.</b></p></details>
<details class="card" style="order:{ord_mode}"><summary id="mode">Mode Wi-Fi <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Mode-d-emploi-organisateur&quot;);return false">Wiki</a></summary>
<form method="post" action="/toggle" onsubmit="return confirm('Appliquer ce mode Wi-Fi ? Un changement de canal peut couper brièvement les spectateurs.')">
<label><input type="radio" name="wifi_mode" value="client"{wifi_client_checked}> Client</label><br>
<label><input type="radio" name="wifi_mode" value="ap"{wifi_ap_checked}> Point d’accès</label><br>
<label><input type="radio" name="wifi_mode" value="ap_client"{wifi_ap_client_checked}> Point d’accès + client</label><br>
<button>Appliquer le mode Wi-Fi</button>
</form>
</details>
<details class="card"{open_rec} style="order:{ord_rec}"><summary id="enregistrement">Enregistrement SD <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Mode-d-emploi-organisateur&quot;);return false">Wiki</a></summary>
<form method="post" action="/recording">
<label><input type="checkbox" id="recording-enabled" name="enabled" value="1"{rec_checked} onchange="if(this.checked)document.getElementById(&quot;recording-subtitles&quot;).checked=true;document.querySelectorAll(&quot;.recording-option&quot;).forEach(function(e){{e.disabled=!this.checked}}.bind(this))"> Enregistrer le flux en tâche de fond</label><br>
<label><input class="recording-option" type="checkbox" id="recording-subtitles" name="subtitles" value="1"{rec_subtitles_checked}> Sous-titres de contexte avec chaque segment</label><br>
<label><input class="recording-option" type="checkbox" name="transcription_browser" value="1"{rec_transcription_checked}> Autoriser un spectateur volontaire à transcrire l'audio du flux depuis son navigateur</label><br>
<label><input class="recording-option" type="checkbox" name="image_ai_enrichment" value="1"{rec_ai_checked}> Enrichissement live des sous-titres par IA locale, modèle léger et rapide, priorité moindre que les spectateurs</label><br>
<label>Modèles live concernés <select class="recording-option" name="image_live_model">{rec_image_live_model_options}</select></label><br>
<label>Vidéos max (FIFO) <input class="recording-option" name="max_videos" type="number" min="1" value="{rec_max}"></label><br>
<label>Segment secondes <input class="recording-option" name="segment_sec" type="number" min="15" max="300" value="{rec_seg}"></label><br>
<button>Enregistrer les réglages</button></form><script>(function(){{var r=document.getElementById("recording-enabled");document.querySelectorAll(".recording-option").forEach(function(e){{e.disabled=!r.checked}});}})();</script>
<p>SD : {sd_gb} Go, plafond {cap_gb} Go, galerie {media_used} Go. Segment visible à sa fermeture.</p>
</details>
<details class="card" style="order:{ord_post}"><summary id="postproduction">Post-production <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Mode-d-emploi-organisateur&quot;);return false">Wiki</a></summary>
<p>État : <b>{post_image_status}</b></p>
<p>Le temps sans activité remplace la veille : bande-son transcrite sur la carte et modèles cochés, même les plus lents, enrichissent les sous-titres. Toute activité suspend l’analyse ; l’administration reste prioritaire. Priorités : bande-son d’origine, commentaires spectateurs, métadonnées, mentions image.</p>
<form method="post" action="/image-postproduction">
<label><input type="checkbox" name="image_postproduction" value="1"{post_image_checked}> Activer la post-production en silence complet</label><br>
<label><input type="checkbox" name="audio_transcription" value="1"{post_audio_checked}> Transcrire la bande-son d’origine de chaque vidéo, en français sur la carte</label><br>
<label><input type="checkbox" name="model3d_postproduction" value="1"{post_model3d_checked}> Après les sous-titres, générer un modèle 3D par vidéo, plus anciennes d’abord, disque borné</label><br>
<fieldset class="plain-fieldset"><legend>Modèles des cycles</legend>{post_image_model_checkboxes}</fieldset>
<label>Cycles sans changement avant « traitée » <input name="image_unchanged_cycles" type="number" min="1" max="12" value="{post_unchanged_cycles}"></label><br>
<label>Échantillonnage <select name="image_sample_scale"><option value="2"{post_sample_light}>Léger — une image deux fois moins souvent</option><option value="1"{post_sample_normal}>Normal</option><option value="0.5"{post_sample_fine}>Fin — une image deux fois plus souvent</option></select></label><br>
<label>Silence complet avant reprise (secondes) <input name="image_admin_quiet_sec" type="number" min="5" max="300" value="{post_admin_quiet_sec}"></label><br>
<label>Température maximale (°C) <input name="image_max_temp_c" type="number" min="50" max="80" value="{post_max_temp_c}"></label><br>
<label>Charge externe maximale <input name="image_max_load" type="number" min="0.1" max="0.75" step="0.05" value="{post_max_load}"></label><br>
<button>Enregistrer la post-production</button></form>
<form method="post" action="/image-postproduction" onsubmit="return confirm('Relancer les cycles de toutes les vidéos, y compris les vidéos traitées ?')">
<input type="hidden" name="action" value="reset">
<button>Relancer tous les cycles</button></form>
</details>
<details class="card"{open_relay} style="order:{ord_relais}"><summary id="relais">Relais RTMP sortant (YouTube, Facebook…) <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Fonctionnalites-a-venir&quot;);return false">Wiki</a></summary>
<p>État : <b>{relay_state}</b>{relay_host}</p>
<form method="post" action="/relay">
<label>Adresse du serveur<br>
<input class="wide" name="server" type="text" autocomplete="off"
value="{relay_server}" placeholder="{relay_placeholder}"></label><br>
<label>Clé de diffusion<br>
<input class="wide" name="stream_key" type="password" autocomplete="off"
placeholder="{relay_key_placeholder}"></label>
<br><label title="Ne sert que si une destination de relais est enregistrée ci-dessus"><input type="checkbox" name="silent_audio" value="1"{relay_silent_checked}>
Piste audio silencieuse (YouTube)</label><br>
<button>Enregistrer la destination</button>
<button name="action" value="clear" onclick="return confirm('Effacer la destination du relais ?')">Effacer</button></form>
<p>Clé jamais réaffichée. Adresse vide = relais désactivé. <b>Consomme la 5G</b> (~3 Mbit/s en 720P).</p></details>
<details class="card" style="order:{ord_dlna}"><summary id="dlna">DLNA — galerie sur TV (hors vol) <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Mode-d-emploi-spectateur&quot;);return false">Wiki</a></summary>
<p>Arrêté pendant un flux ; démarrage forcé ici si besoin.</p>
<table><tr><th>Service</th><th>État</th><th></th></tr>{svc_dlna_rows}</table>
</details>
<details class="card" style="order:{ord_demo}"><summary id="demo">Mode démo <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Mode-d-emploi-organisateur&quot;);return false">Wiki</a></summary>
<p>État : <b>{demo_state}</b></p>
<form method="post" action="/demo">
<select name="file">{demo_options}</select>
<button name="action" value="start">Lancer</button>
<button name="action" value="stop">Arrêter</button>
</form>
<p>Vidéo de la galerie en boucle. Un flux réel l'arrête.</p>
</details>
</div>
<div id="sub-direct-galerie" class="subpanel" hidden>
<h2 id="galerie">Galerie vidéos enregistrées <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Mode-d-emploi-spectateur&quot;);return false">Wiki</a></h2>
{gallery_html}
</div>
</div>
<div id="tab-systeme" class="tabpanel" hidden>
<nav class="subtabs subtabs-systeme" role="tablist" aria-label="Sous-onglets Système">
<button type="button" role="tab" id="subbtn-systeme-main"
aria-selected="true" aria-label="Système" title="Système" onclick="showSub('systeme','main')"><svg class="chip-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><g fill="#c7d0d8"><rect x="6.2" y="1" width="1.8" height="3.4" rx=".8"/><rect x="6.2" y="19.6" width="1.8" height="3.4" rx=".8"/><rect x="1" y="6.2" width="3.4" height="1.8" rx=".8"/><rect x="19.6" y="6.2" width="3.4" height="1.8" rx=".8"/><rect x="9.4" y="1" width="1.8" height="3.4" rx=".8"/><rect x="9.4" y="19.6" width="1.8" height="3.4" rx=".8"/><rect x="1" y="9.4" width="3.4" height="1.8" rx=".8"/><rect x="19.6" y="9.4" width="3.4" height="1.8" rx=".8"/><rect x="12.6" y="1" width="1.8" height="3.4" rx=".8"/><rect x="12.6" y="19.6" width="1.8" height="3.4" rx=".8"/><rect x="1" y="12.6" width="3.4" height="1.8" rx=".8"/><rect x="19.6" y="12.6" width="3.4" height="1.8" rx=".8"/><rect x="15.8" y="1" width="1.8" height="3.4" rx=".8"/><rect x="15.8" y="19.6" width="1.8" height="3.4" rx=".8"/><rect x="1" y="15.8" width="3.4" height="1.8" rx=".8"/><rect x="19.6" y="15.8" width="3.4" height="1.8" rx=".8"/></g><rect x="4" y="4" width="16" height="16" rx="2" fill="#4caf50"/><rect x="7" y="7" width="10" height="10" rx="1.6" fill="#263746"/><rect x="9" y="9" width="6" height="6" rx="1.2" fill="#3d556b"/></svg></button>
<button type="button" role="tab" id="subbtn-systeme-analytics"
aria-selected="false" onclick="showSub('systeme','analytics')">📊 Analytics</button>
<button type="button" role="tab" id="subbtn-systeme-debug"
aria-selected="false" onclick="showSub('systeme','debug')">🐞 Debug</button>
</nav>
<div id="sub-systeme-main" class="subpanel">
<div class="panel-state" style="order:-2">
<p>État carte : <b>{mode}</b> — IP : <b>{ip}</b> — moteur vidéo :
<b>{engine}</b> — flux actif : {stream}{clients_note}</p>
<p>Adresse sur ce réseau : {url_line}</p>
</div>
<details class="card" open style="order:-1"><summary id="reseau">Réseau <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Mode-d-emploi-organisateur&quot;);return false">Wiki</a></summary>
{network_addresses}
</details>
<details class="card" style="order:0"><summary id="barre-statut">Barre de statut <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Fonctionnalites-a-venir&quot;);return false">Wiki</a></summary>
<form method="post" action="/status-bar">
<label><input type="checkbox" name="enabled" value="1"{status_enabled_checked}> Afficher dans le portail et l'administration</label>
<label>Actualisation<select name="refresh">
<option value="30"{status_refresh_30}>30 secondes</option>
<option value="60"{status_refresh_60}>1 minute</option>
<option value="2"{status_refresh_2}>Temps réel (déconseillé)</option>
</select></label>
<label>Affichage<select name="display">
<option value="persistent"{status_display_persistent}>Persistant</option>
<option value="auto"{status_display_auto}>Masqué automatiquement</option>
</select></label>
<label>Délai de masquage (secondes)
<input type="number" name="hide_after" min="3" max="60" value="{status_hide_after}"></label>
<button>Enregistrer</button></form>
</details>
<details class="card" style="order:1"><summary id="maj">Mise à jour <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Processus-de-release&quot;);return false">Wiki</a>
· <span id="updpending">vérification…</span>
<button type="button" id="upd-news" class="summary-action" hidden
onclick="event.preventDefault();event.stopPropagation();showTab('news')">News</button></summary>
<p>Version installée : <b>{version}</b>{installed_commit_note}</p>
<p id="updnet">Internet : vérification…</p>
<p>Dépôt source : <a href="{update_repo_url}" target="_blank"
rel="noopener">{update_repo_url}</a></p>
<p id="updstate">état inconnu</p>
<form method="post" action="/update" class="inline-form">
<button name="action" value="check" id="upd-check" data-needs="internet">Vérifier les mises à jour</button>
</form>
<form method="post" action="/update" class="inline-form"
onsubmit="return confirm('Mettre à jour droneviewer ? Les services redémarreront, ne pas lancer pendant un vol.')">
<button name="action" value="apply" id="upd-apply" data-needs="internet">Mettre à jour</button>
</form>
<form method="post" action="/update">
<label>URL du dépôt source<br>
<input class="wide" type="text" name="source" value="{update_source}"
placeholder="{update_repo_url}"></label>
<button name="action" value="save-source">Enregistrer l'URL source</button>
</form>
<details class="card subcard"><summary id="retour-arriere">Retour en arrière <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Depannage-et-FAQ&quot;);return false">Wiki</a></summary>
<p>Refusé pendant un flux.</p>
<form method="post" action="/update"
onsubmit="return confirm('Repartir sur ce commit ? Les services redémarreront, ne pas lancer pendant un vol.')">
{rollback_rows}
<button name="action" value="rollback" data-needs="internet">Repartir sur ce commit</button>
</form></details>
<script>
var dvUpdateWasBusy=false;
function pollUpd(force){{fetch(location.pathname.replace(/\\/$/,"")
+"/update.json"+(force?"?refresh=1":""))
.then(function(r){{return r.json();}}).then(function(d){{
var busy=d.status==="downloading"||d.status==="installing";
document.getElementById("updstate").textContent=
(d.message||d.status||"")+(d.latest?" (dernière : "+d.latest+")":"");
var p=document.getElementById("updpending");
if(busy)p.textContent="mise à jour en cours…";
else if(d.pending_commits===null||d.pending_commits===undefined)
p.textContent="état inconnu";
else if(d.pending_commits===0)
p.textContent="0 commit en attente · code à jour";
else p.textContent=d.pending_commits
+(d.pending_commits>1?" commits en attente":" commit en attente");
var pending=d.pending_commits>0;
var dot=document.getElementById("upd-dot");
if(dot)dot.hidden=!pending;
var news=document.getElementById("upd-news");
if(news)news.hidden=!pending;
window.dvPendingCommits=d.pending_commits;
window.dvUpdateBusy=busy;
var apply=document.getElementById("upd-apply");
if(apply){{apply.disabled=busy||d.pending_commits===0;
apply.style.opacity=busy||d.pending_commits===0?"0.45":"";}}
var check=document.getElementById("upd-check");
if(check){{check.disabled=busy;
check.style.opacity=busy?"0.45":"";}}
var bs=document.getElementById("btn-systeme");
if(bs)bs.title=pending
?d.pending_commits+" commit(s) en attente, voir Mise à jour":"";
// A la fin d'une installation, relire le compteur sans le cache :
// l'operateur doit voir le zero, pas l'ancien nombre en attente.
if(dvUpdateWasBusy&&!busy&&!force)pollUpd(true);
dvUpdateWasBusy=busy;
}}).catch(function(){{}});}}
// Premiere lecture forcee en sous-requete : la page s'affiche sans
// attendre GitHub, puis le retard reel remplace l'etat de verification.
pollUpd(true);setInterval(function(){{pollUpd(false);}},3000);
</script></details>
<details class="card"{open_engine} style="order:2"><summary id="moteur">Moteur vidéo <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Architecture-technique&quot;);return false">Wiki</a></summary>
<form method="post" action="/engine" onsubmit="return confirm('Basculer le moteur vidéo ? Le serveur vidéo redémarre, les spectateurs perdront l\'image quelques secondes.')">
<select name="engine"><option value="go2rtc"{sel_go2rtc}>go2rtc (défaut, latence minimale)</option>
<option value="mediamtx"{sel_mediamtx}>MediaMTX (test comparatif)</option></select>
<button title="Redémarre le serveur vidéo : à éviter pendant un flux, les spectateurs perdront l'image quelques secondes">Basculer (redémarre le serveur vidéo)</button></form>
<p>RTMP : <code>{rtmp_ap_url}</code> (AP) ou
<code>{rtmp_local_url}</code> (client). Enregistrement, relais,
démo et Cast : go2rtc.</p></details>
<details class="card" style="order:3"><summary id="services">Services techniques <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Depannage-et-FAQ&quot;);return false">Wiki</a></summary>
<p>Bluetooth arrêté pendant un flux.</p>
<table><tr><th>Service</th><th>État</th><th></th></tr>{svc_sys_rows}</table>
</details>
<details class="card" style="order:4"><summary id="motdepasse">Accès à l'administration <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Securite&quot;);return false">Wiki</a></summary>
<form method="post" action="/admin-port">
<label><input type="checkbox" name="expose" value="1"{admin_port_checked}>
Exposer aussi l'admin sur le port {admin_port}</label>
<button>Enregistrer</button></form>
<p>Même mot de passe admin et SSH.</p>
<fieldset{password_disabled} class="plain-fieldset">
<form method="post" action="/password">
<input name="current" type="password" placeholder="Mot de passe actuel" required>
<input name="new" type="password" placeholder="Nouveau mot de passe (8+)" required>
<input name="confirm" type="password" placeholder="Confirmer" required>
<button>Changer le mot de passe</button></form>
</fieldset>
{recovery_block}
<details class="card subcard"><summary>Se déconnecter de l'admin</summary>
<form method="post" action="/logout">
<button>Déconnecter de l'admin</button></form></details>
</details>
{cert_info}
<details class="card" style="order:6"><summary id="alimentation">Alimentation <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Fonctionnalites-a-venir&quot;);return false">Wiki</a></summary>
<form method="post" action="/alimentation">
<label>Capacité de la batterie externe (mAh)
<input type="number" name="capacity_mah" min="100" max="100000" step="100" value="{battery_capacity_mah}"></label>
<label>Charge au branchement (%)
<input type="number" name="start_percent" min="0" max="100" step="1" value="{battery_start_percent}"></label>
<label><input type="checkbox" name="estimate" value="1"{battery_estimate_checked}>
Estimer la charge dans la barre de statut</label>
<button>Enregistrer</button></form>
<p>Enregistrer relance l'estimation depuis la charge déclarée. Sur secteur, décocher.</p>
<p>Alimentation USB depuis une tablette ou un ordinateur : ultérieurement.</p>
</details>
<details class="card danger" style="order:7"><summary id="systeme">Système — redémarrage / arrêt <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Runbook&quot;);return false">Wiki</a></summary>
<p>Interrompt tout, flux compris.</p>
<form method="post" action="/power">
<button name="action" value="reboot" onclick="return confirm('Redémarrer la carte ? Tout sera interrompu, flux compris.')">Redémarrer</button>
<button name="action" value="poweroff" onclick="return confirm('Éteindre la carte ? Il faudra la rallumer à la main.')">Éteindre</button>
</form>
<form method="post" action="/logout">
<button>Déconnecter de l'admin</button></form></details>
</div>
<div id="sub-systeme-analytics" class="subpanel" hidden>
<h2 id="analytics">Analytics <a class="wiki-link" href="#wiki" title="Ouvrir la page wiki concernée" onclick="event.preventDefault();event.stopPropagation();openWikiPage(&quot;Architecture-technique&quot;);return false">Wiki</a></h2>
<iframe id="analytics-frame" title="Analytics droneviewer"
data-src="/analytics" loading="lazy"></iframe>
</div>
<div id="sub-systeme-debug" class="subpanel" hidden>
{debug_info}
</div>
</div>
<script>
function showTab(name){{
if(name==="admin"||name==="vol")name="direct";
if(["direct","meteo","social","news","wiki","systeme"].indexOf(name)<0)
name="direct";
["direct","meteo","social","news","wiki","systeme"].forEach(function(n){{
document.getElementById("tab-"+n).hidden=name!==n;
document.getElementById("btn-"+n).setAttribute(
"aria-selected",name===n);
}});
if(name==="meteo")loadMeteo();
if(name==="wiki")loadWikiList();
if(name==="news")loadNews();
if(name==="social"&&window.socialMapDraw)window.socialMapDraw();
if(name==="direct"||name==="systeme")showSub(name,
window.dvSub&&window.dvSub[name]||"main",true);
}}
window.dvSub={{direct:"main",systeme:"main"}};
function showSub(parent,name,keepScroll){{
var allowed={{direct:["main","galerie"],
systeme:["main","analytics","debug"]}};
if(!allowed[parent]||allowed[parent].indexOf(name)<0)name="main";
window.dvSub[parent]=name;
allowed[parent].forEach(function(n){{
var panel=document.getElementById("sub-"+parent+"-"+n);
var btn=document.getElementById("subbtn-"+parent+"-"+n);
if(panel)panel.hidden=n!==name;
if(btn)btn.setAttribute("aria-selected",n===name);
}});
if(parent==="systeme"&&name==="analytics"){{
var frame=document.getElementById("analytics-frame");
if(frame&&!frame.getAttribute("src"))
frame.setAttribute("src",frame.getAttribute("data-src"));
}}
try{{sessionStorage.setItem("dv-subtabs",
JSON.stringify(window.dvSub));}}catch(e){{}}
if(!keepScroll){{
var nav=document.querySelector("#tab-"+parent+" .subtabs");
if(nav)nav.scrollIntoView({{behavior:"smooth",block:"start"}});
}}
}}
try{{var savedSub=JSON.parse(
sessionStorage.getItem("dv-subtabs")||"null");
if(savedSub){{window.dvSub.direct=savedSub.direct||"main";
window.dvSub.systeme=savedSub.systeme||"main";}}}}catch(e){{}}
var wikiListLoaded=false;
var wikiWanted=null;
var wikiLabels={{"Mode-d-emploi-organisateur":"Mode d'emploi organisateur",
"Mode-d-emploi-spectateur":"Mode d'emploi spectateur",
"Sur-le-terrain-en-mode-point-d-acces":"Sur le terrain en mode AP",
"Depannage-et-FAQ":"Dépannage et FAQ",
"Presentation-du-portail-captif":"Présentation du portail captif",
"Avertissement-et-responsabilite":"Avertissement",
"Vous-sentez-vous-arme-pour-reproduire":"Armé pour reproduire ?",
"Architecture-technique":"Architecture technique",
"Matrice-materielle":"Matrice matérielle",
"Reproduction-Ansible":"Reproduction Ansible",
"Reproduction-scripting-systeme":"Reproduction scripting",
"Reproduction-vibe-coding":"Reproduction vibe coding",
"Retour-d-experience":"Retour d'expérience",
"Social-et-serveur":"Social et serveur",
"Certificat-HTTPS":"Certificat HTTPS","Securite":"Sécurité",
"Cle-SSH-operateur":"Clé SSH de l'opérateur",
"Gestion-deleguee":"Gestion déléguée",
"Gestion-de-projet":"Gestion de projet",
"Fonctionnalites-a-venir":"Fonctionnalités à venir",
"Processus-de-release":"Processus de release"}};
function openWikiPage(page){{
wikiWanted=page;showTab("wiki");
if(wikiListLoaded&&document.querySelector("#wiki-list button"))loadWiki(page);
}}
function loadWikiList(wanted){{
if(wanted)wikiWanted=wanted;
if(wikiListLoaded)return;wikiListLoaded=true;
fetch(location.pathname.replace(/\\/$/,"")+"/wiki.json")
.then(function(r){{return r.json();}}).then(function(d){{
document.getElementById("wiki-list").innerHTML=d.pages.map(
function(p){{return '<button data-page="'+p+'" onclick="loadWiki(&quot;'
+p+'&quot;)">'+(wikiLabels[p]||p.replace(/-/g," "))+"</button>";}}
).join(" ");
if(d.pages.length)loadWiki(wikiWanted||d.pages[0],!wikiWanted);
}}).catch(function(){{wikiListLoaded=false;}});
}}
function loadWiki(page,scroll){{
var body=document.getElementById("wiki-body");
document.querySelectorAll("#wiki-list button").forEach(function(b){{
b.classList.toggle("actif",b.getAttribute("data-page")===page);}});
body.innerHTML="<p>Chargement…</p>";
fetch(location.pathname.replace(/\\/$/,"")+"/wiki/"+page)
.then(function(r){{return r.text();}}).then(function(html){{
body.innerHTML=html;
if(scroll!==false)body.scrollIntoView(
{{behavior:"smooth",block:"start"}});
}}).catch(function(){{body.innerHTML="<p>Page indisponible.</p>";}});
}}
var newsLoaded=false;
function newsItems(items){{
var box=document.getElementById("news-commits");box.textContent="";
if(!items||!items.length){{var p=document.createElement("p");
p.textContent="Rien à afficher.";box.appendChild(p);return;}}
var ul=document.createElement("ul");
items.forEach(function(a){{var li=document.createElement("li");
var link=null;try{{var u=new URL(a.link);
if(u.protocol==="https:"||u.protocol==="http:")link=u.href;}}catch(e){{}}
if(link){{var anchor=document.createElement("a");anchor.href=link;
anchor.target="_blank";anchor.rel="noopener";
anchor.textContent=a.title||link;li.appendChild(anchor);}}
else li.appendChild(document.createTextNode(a.title||""));
li.appendChild(document.createElement("br"));
var small=document.createElement("small");
small.textContent=a.date||"";li.appendChild(small);ul.appendChild(li);}});
box.appendChild(ul);}}
function loadNews(){{
if(newsLoaded)return;newsLoaded=true;
fetch(location.pathname.replace(/\\/$/,"")+"/news.json")
.then(function(r){{return r.json();}}).then(function(d){{
newsItems(d.commits);
}}).catch(function(){{newsLoaded=false;
document.getElementById("news-commits").innerHTML=
"<p>News indisponibles : pas d'internet, ou flux injoignable.</p>";}});
}}
var meteoLoaded=false;
function tileXY(lat,lon,z){{
var n=Math.pow(2,z),x=(lon+180)/360*n,
y=(1-Math.log(Math.tan(lat*Math.PI/180)+1/Math.cos(lat*Math.PI/180))
/Math.PI)/2*n;
return [Math.floor(x),Math.floor(y)];
}}
function mapHtml(lat,lon){{
var z=13,c=tileXY(lat,lon,z),html='<div class="mapgrid">';
for(var dy=-1;dy<=1;dy++)for(var dx=-1;dx<=1;dx++){{
var x=c[0]+dx,y=c[1]+dy,
left=(dx+1)*33.34,top=(dy+1)*33.34;
html+='<img alt="" style="left:'+left+'%;top:'+top+'%" src="'
+'{osm_tile_base}'+z+'/'+x+'/'+y+'.png">';
html+='<img alt="" style="left:'+left+'%;top:'+top+'%" src="'
+'{geopf_wmts_base}&TILEMATRIX='+z
+'&TILEROW='+y+'&TILECOL='+x+'">';
}}
return html+'<div class="pin"></div></div>'
+'<p>Restrictions UAS (DGAC / IGN). Rouge : interdit ; couleurs : '
+'hauteur limitée. Vérification officielle : '
+'<a href="{dgac_link}" '
+'target="_blank" rel="noopener">cartes.gouv.fr</a>.</p>';
}}
function kpHtml(kp){{
if(!kp||!kp.length)return "<p>Indice K indisponible.</p>";
var last=kp[kp.length-1],pct=Math.min(100,last.kp/9*100),
label=last.kp<4?"calme":last.kp<5?"agité":last.kp<6
?"orage géomagnétique mineur (G1)":"orage géomagnétique (G2+)";
return "<p><b>Indice K planétaire : "+last.kp.toFixed(1)
+" / 9 — "+label+"</b> ("+last.time+" UTC)</p>"
+'<div class="kpbar"><div class="kpmark" style="left:'+pct+'%"></div></div>'
+"<p>À partir de 5, précision GPS dégradée possible. "
+'Source : <a href="{spaceweather_link}" '
+'target="_blank" rel="noopener">NOAA Space Weather</a>.</p>';
}}
function loadMeteo(){{
if(meteoLoaded)return;meteoLoaded=true;
var body=document.getElementById("meteo-body");
body.innerHTML="<p>Chargement…</p>";
function fetchMeteo(query){{
fetch(location.pathname.replace(/\\/$/,"")+"/meteo.json"+query)
.then(function(r){{return r.json();}}).then(function(d){{
var w=d.weather&&d.weather.current,h=d.weather&&d.weather.hourly,
lat=d.lat,lon=d.lon,
html="<p>Position : "+lat.toFixed(5)+", "+lon.toFixed(5)
+(d.source==="ip"?" (approximative)":" (GPS)")+"</p>";
if(w)html+="<p><b>"+Math.round(w.temperature_2m)+" °C</b> · vent "
+Math.round(w.wind_speed_10m)+" km/h, rafales "
+Math.round(w.wind_gusts_10m)+" km/h · pluie "
+w.precipitation+" mm</p>";
else html+="<p>Météo indisponible : droneviewer a-t-il internet ? "
+'<a href="#ssid" onclick="return dvGo(&quot;direct&quot;,&quot;ssid&quot;)">Voir Internet Gateway</a></p>';
if(h&&h.time){{html+="<table><tr><th>Heure</th><th>Vent</th>"
+"<th>Rafales</th><th>Pluie %</th><th>Visibilité</th></tr>";
for(var i=0;i<h.time.length;i++)html+="<tr><td>"
+h.time[i].slice(11,16)+"</td><td>"+Math.round(h.wind_speed_10m[i])
+" km/h</td><td>"+Math.round(h.wind_gusts_10m[i])+" km/h</td><td>"
+(h.precipitation_probability[i]===null?"—"
:h.precipitation_probability[i])+"</td><td>"
+(h.visibility[i]?Math.round(h.visibility[i]/1000)+" km":"—")
+"</td></tr>";
html+="</table>";}}
html+=mapHtml(lat,lon)+kpHtml(d.kp);
body.innerHTML=html;
document.getElementById("meteo-lat").value=lat.toFixed(5);
document.getElementById("meteo-lon").value=lon.toFixed(5);
}}).catch(function(){{body.innerHTML=
"<p>Conditions de vol indisponibles : droneviewer a-t-il internet ?</p>";
meteoLoaded=false;}});
}}
var saved=null;
try{{saved=JSON.parse(localStorage.getItem("dv-position")||"null");}}
catch(e){{}}
if(saved&&saved.lat){{fetchMeteo("?lat="+saved.lat+"&lon="+saved.lon);}}
else if(navigator.geolocation&&window.isSecureContext){{
navigator.geolocation.getCurrentPosition(
function(pos){{fetchMeteo("?lat="+pos.coords.latitude
+"&lon="+pos.coords.longitude);}},
function(){{fetchMeteo("");}},{{timeout:6000}});
}}else fetchMeteo("");
}}
</script>
<script>
// Controle de saisie selon les dependances : un controle qui exige
// internet est desactive, avec infobulle et renvoi vers l'ancre du
// prerequis, tant qu'internet n'est pas joignable (IG en AP, box
// en client). Re-verifie toutes les 5 s, comme le globe.
function applyDeps(internet){{
document.querySelectorAll("[data-needs=internet]").forEach(function(el){{
var upToDate=el.id==="upd-apply"&&window.dvPendingCommits===0;
var updateBusy=window.dvUpdateBusy&&(el.id==="upd-apply"||el.id==="upd-check");
el.disabled=!internet||upToDate||updateBusy;
el.title=upToDate?"Code déjà à jour.":internet?"":"Nécessite internet : activez l'Internet Gateway (hotspot du téléphone) ou passez en mode client. Voir la section Wi-Fi connus.";
el.style.opacity=internet&&!upToDate&&!updateBusy?"":"0.45";
}});
var net=document.getElementById("updnet");
if(net)net.textContent=internet
?"Internet : connecté.":"Internet : non connecté.";
}}
function pollDeps(){{fetch(location.pathname.replace(/\\/$/,"")+"/internet.json")
.then(function(r){{return r.json();}})
.then(function(d){{applyDeps(!!d.internet);}})
.catch(function(){{applyDeps(false);}});}}
pollDeps();setInterval(pollDeps,5000);
// Retour d'action : chaque formulaire memorise onglet, rubriques
// ouvertes et position de scroll avant l'envoi ; au retour, la page
// se rouvre exactement la, avec un bandeau de resultat. Le serveur
// renvoie le message (flash=ok/err, msg=...) dans la redirection.
if("scrollRestoration" in history)history.scrollRestoration="manual";
function dvToast(ok,msg){{
var old=document.getElementById("dvtoast");if(old)old.remove();
var d=document.createElement("div");d.id="dvtoast";
d.className=ok?"ok":"err";d.setAttribute("role","status");
var now=new Date(),hh=("0"+now.getHours()).slice(-2),
mm=("0"+now.getMinutes()).slice(-2),ss=("0"+now.getSeconds()).slice(-2);
d.textContent=(ok?"✓ ":"⚠ ")+msg+" — "+hh+":"+mm+":"+ss;
d.onclick=function(){{d.remove();}};
document.body.appendChild(d);
setTimeout(function(){{if(d.parentNode)d.remove();}},8000);
}}
window.dvToast=dvToast;
function dvCurrentTab(){{
var t=["direct","meteo","social","news","wiki","systeme"];
for(var i=0;i<t.length;i++)
if(document.getElementById("btn-"+t[i])
.getAttribute("aria-selected")==="true")return t[i];
return "direct";
}}
function dvCurrentSub(){{
var tab=dvCurrentTab();
return window.dvSub&&window.dvSub[tab]||"main";
}}
function dvAnchorFor(form){{
var det=form.closest("details");
if(det){{var sum=det.querySelector("summary[id]");
if(sum)return sum.id;}}
var panel=form.closest(".tabpanel");
if(panel)return panel.id.replace("tab-","");
return dvCurrentTab();
}}
window.dvMarkPending=function(form,btn){{
var open=[];
document.querySelectorAll("details.card").forEach(function(det){{
var sum=det.querySelector("summary[id]");
if(sum&&det.open)open.push(sum.id);}});
try{{sessionStorage.setItem("dv-pending",JSON.stringify({{
t:Date.now(),tab:dvCurrentTab(),sub:dvCurrentSub(),
scroll:window.scrollY,
anchor:dvAnchorFor(form),open:open,
label:btn?btn.textContent.trim():""}}));}}catch(e){{}}
[["_anchor",dvAnchorFor(form)],["_tab",dvCurrentTab()],
["_sub",dvCurrentSub()]]
.forEach(function(pair){{
var h=form.querySelector('input[name="'+pair[0]+'"]');
if(!h){{h=document.createElement("input");h.type="hidden";
h.name=pair[0];form.appendChild(h);}}
h.value=pair[1];}});
if(btn&&!btn.dataset.dvOld){{
btn.dataset.dvOld=btn.textContent;
btn.textContent="En cours…";btn.classList.add("dv-busy");}}
}};
document.querySelectorAll('form[method="post"]').forEach(
function(form){{
form.addEventListener("submit",function(e){{
if(e.defaultPrevented)return;
if(form.dataset.dvSubmitted){{e.preventDefault();return;}}
form.dataset.dvSubmitted="1";
var btn=e.submitter||form.querySelector("button");
dvMarkPending(form,btn);
}});
}});
(function dvRestore(){{
var q=new URLSearchParams(location.search);
var flash=q.get("flash"),msg=q.get("msg"),tab=q.get("tab"),
sub=q.get("sub");
var pending=null;
try{{pending=JSON.parse(sessionStorage.getItem("dv-pending")||"null");
sessionStorage.removeItem("dv-pending");}}catch(e){{}}
if(pending&&Date.now()-pending.t>180000)pending=null;
if(pending||tab){{
var restoreTab=(pending&&pending.tab)||tab||"direct";
var restoreSub=(pending&&pending.sub)||sub;
if(restoreSub&&(restoreTab==="direct"||restoreTab==="systeme"))
window.dvSub[restoreTab]=restoreSub;
showTab(restoreTab);
if(pending&&pending.open)
document.querySelectorAll("details.card").forEach(function(det){{
var sum=det.querySelector("summary[id]");
if(sum)det.open=pending.open.indexOf(sum.id)>=0;}});
if(pending&&typeof pending.scroll==="number"){{
var y=pending.scroll;
requestAnimationFrame(function(){{window.scrollTo(0,y);}});
setTimeout(function(){{window.scrollTo(0,y);}},120);
setTimeout(function(){{window.scrollTo(0,y);}},400);}}
}}
if(flash){{
dvToast(flash==="ok",msg||(flash==="ok"
?"Action effectuée.":"Action refusée."));
try{{history.replaceState(null,"",
location.pathname+location.hash);}}catch(e){{}}
}}
}})();
// Un lien vers une ancre ouvre le bon onglet et la section visee,
// y compris entre Direct et Systeme (#maj, #ssid, #relais...).
function dvOpen(id){{var s=document.getElementById(id);if(!s)return false;
var panel=s.closest(".tabpanel");
if(panel)showTab(panel.id.replace("tab-",""));
var subpanel=s.closest(".subpanel");
if(subpanel&&panel){{
var parent=panel.id.replace("tab-","");
showSub(parent,subpanel.id.replace("sub-"+parent+"-",""),true);
}}
var n=s;
while(n){{if(n.tagName==="DETAILS")n.open=true;n=n.parentElement;}}
s.scrollIntoView();return true;}}
window.dvGo=function(tab,id){{showTab(tab);dvOpen(id);
try{{history.replaceState(null,"",location.pathname+"#"+id);}}
catch(e){{location.hash=id;}}
return false;}};
function openAnchor(){{var id=location.hash.slice(1);if(!id)return;
// #social et #systeme sont aussi des ancres de section : l'element
// vise d'abord, le nom d'onglet seulement a defaut.
if(dvOpen(id))return;
if(id==="vol"||id==="admin")id="direct";
if(["direct","meteo","social","news","wiki","systeme"].indexOf(id)>=0)
showTab(id);}}
window.addEventListener("hashchange",openAnchor);openAnchor();
</script>
{operator_html}
</body></html>"""


def _gallery_postproduction_progress():
    """Complétude post-production de chaque vidéo de la galerie.

    Chaque calcul est isolé : un modèle 3D absent ou une vidéo
    illisible ne doit pas effacer l'état des sous-titres des
    autres vidéos, comme lors du déploiement incomplet du
    2026-12-30 où toute la galerie lisait « état indisponible ».
    """
    progress = {}
    try:
        import image_analysis
        rec = load(RECORDING, {})
        state = image_analysis.load_state()
    except Exception:
        image_analysis, rec, state = None, {}, {}
    try:
        import model3d
        disabled = model3d.load_disabled()
    except Exception:
        model3d, disabled = None, {}
    for name, stat in gallery.entries(MEDIA):
        try:
            progress[name] = image_analysis.postproduction_progress(
                name, stat, rec, state)
        except Exception:
            progress[name] = {
                "percent": 0,
                "label": ("Post-production des sous-titres : "
                          "état indisponible"),
            }
        if model3d is not None:
            try:
                identity = image_analysis.video_identity(name, stat)
                entry = (state.get("videos") or {}).get(
                    identity) or {}
                progress[name]["model3d"] = model3d.progress(
                    name, entry,
                    disabled=model3d.is_disabled(
                        name, identity, disabled))
            except Exception:
                pass
    return progress


def gallery_cards_html():
    """Galerie admin : galerie publique, plus suppression et
    complétude de la post-production. Meme composant partage."""
    return gallery.cards_html(
        MEDIA, admin=True,
        progress=_gallery_postproduction_progress())


def gallery_page_html():
    """Page galerie autonome, meme style que le sous-onglet."""
    return ("<!doctype html><html lang='fr'><head>"
            "<meta charset='utf-8'><meta name='viewport' "
            "content='width=device-width,initial-scale=1'>"
            "<title>droneviewer — galerie</title>"
            "<link rel='icon' type='image/x-icon' "
            "href='/favicon.ico'><style>"
            "*{box-sizing:border-box}body{font-family:system-ui,"
            "-apple-system,'Segoe UI',Roboto,sans-serif;margin:0 auto;"
            "padding:1rem;max-width:72rem;background:#0b0f14;"
            "color:#eef4f9;line-height:1.5}"
            "header{display:flex;align-items:center;gap:1rem;"
            "flex-wrap:wrap}h1{margin:.2rem auto .2rem 0;font-size:1.5rem}"
            "a{color:#9fc9ff}.back{display:inline-flex;align-items:center;"
            "min-height:2.75rem;padding:.55rem .95rem;border-radius:999px;"
            "background:#1c2a38;border:1px solid #2c4258;color:#eef4f9;"
            "font-weight:700;text-decoration:none}"
            + gallery.CSS +
            "#dvtoast{position:fixed;left:50%;transform:translateX(-50%);"
            "bottom:1rem;z-index:50;padding:.7rem 1rem;border-radius:.8rem;"
            "font-weight:700;color:#fff;background:#15803d;"
            "box-shadow:0 4px 18px rgba(0,0,0,.4)}"
            "#dvtoast.err{background:#b91c1c}"
            "button.dv-busy{opacity:.55;pointer-events:none}"
            + statusbar.CSS +
            "</style></head><body>" + statusbar.html() +
            statusbar.script("status.json", admin_links=True) +
            "<header><h1>🎞️ Galerie vidéos</h1>"
            "<a class='back' href='/?tab=direct&sub=galerie'>"
            "← Admin · Direct · Galerie</a></header>"
            + gallery_cards_html() +
            "<script>"
            "if('scrollRestoration' in history)"
            "history.scrollRestoration='manual';"
            "document.querySelectorAll('form').forEach("
            "function(f){f.addEventListener('submit',"
            "function(e){if(f.dataset.done){"
            "e.preventDefault();return;}f.dataset.done=1;"
            "try{sessionStorage.setItem('dv-media-scroll',"
            "window.scrollY);}catch(err){}"
            "var b=e.submitter||f.querySelector('button');"
            "if(b){b.textContent='En cours…';"
            "b.classList.add('dv-busy');}});});"
            "(function(){var q=new URLSearchParams("
            "location.search);"
            "var y=null;try{y=sessionStorage.getItem("
            "'dv-media-scroll');sessionStorage.removeItem("
            "'dv-media-scroll');}catch(e){}"
            "if(y!==null)setTimeout(function(){"
            "window.scrollTo(0,parseInt(y,10)||0);},50);"
            "if(q.get('flash')){var d=document.createElement("
            "'div');d.id='dvtoast';"
            "d.className=q.get('flash')==='ok'?'':'err';"
            "var n=new Date();"
            "d.textContent=(q.get('flash')==='ok'?'✓ ':'⚠ ')"
            "+(q.get('msg')||'Action effectuée.')+' — '"
            "+n.toLocaleTimeString('fr-FR');"
            "d.onclick=function(){d.remove();};"
            "document.body.appendChild(d);"
            "setTimeout(function(){d.remove();},8000);"
            "history.replaceState(null,'',location.pathname);}"
            "})();"
            "</script></body></html>")


def _image_model_choice(value, usage):
    try:
        import image_analysis
        models = (image_analysis.LIVE_MODELS if usage == "live"
                  else image_analysis.POSTPRODUCTION_MODELS)
        if value in models:
            return value
        return (image_analysis.DEFAULT_LIVE_MODEL if usage == "live"
                else image_analysis.DEFAULT_POSTPRODUCTION_MODEL)
    except Exception:
        return "picodet-xs-320" if usage == "live" else "picodet-s-320"


def _image_model_options(selected, usage):
    try:
        import image_analysis
        models = (image_analysis.LIVE_MODELS if usage == "live"
                  else image_analysis.POSTPRODUCTION_MODELS)
    except Exception:
        models = {}
    options = []
    for model_id, model in models.items():
        mark = " selected" if model_id == selected else ""
        options.append('<option value="%s"%s>%s</option>' % (
            html.escape(model_id, quote=True), mark,
            html.escape(model["label"])))
    return "".join(options)


def _image_model_checkboxes(selected):
    try:
        import image_analysis
        models = image_analysis.POSTPRODUCTION_MODELS
    except Exception:
        models = {}
    boxes = []
    for model_id, model in models.items():
        mark = " checked" if model_id in selected else ""
        boxes.append(
            '<label><input type="checkbox" '
            'name="image_postproduction_models" value="%s"%s> %s</label><br>'
            % (html.escape(model_id, quote=True), mark,
               html.escape(model["label"])))
    return "".join(boxes)


def _selected_post_models(rec):
    try:
        import image_analysis
        return image_analysis.selected_postproduction_models(rec)
    except Exception:
        return ["picodet-xs-320", "picodet-s-320", "picodet-xs-416",
                "picodet-s-416", "places365-resnet18"]


def _image_settings(rec):
    """Réglages post-production normalisés pour l'affichage."""
    def bounded(name, default, low, high, cast=float):
        try:
            value = cast(rec.get(name, default))
        except (TypeError, ValueError):
            value = default
        return max(low, min(high, value))
    return {
        "enabled": bool(rec.get("image_postproduction",
                                rec.get("image_analysis"))),
        "live_enabled": bool(rec.get("image_live_enabled", True)),
        "live_model": _image_model_choice(
            rec.get("image_live_model"), "live"),
        "post_models": _selected_post_models(rec),
        "unchanged_cycles": bounded(
            "image_unchanged_cycles", 4, 1, 12, int),
        "admin_quiet_sec": bounded(
            "image_admin_quiet_sec", 20, 5, 300, int),
        "max_temp_c": bounded("image_max_temp_c", 70, 50, 80, int),
        "max_load": bounded("image_max_load", 0.35, 0.1, 0.75, float),
        "sample_scale": bounded(
            "image_sample_scale", 1.0, 0.5, 3.0, float),
        "pause_on_spectator": bool(
            rec.get("image_pause_on_spectator", True)),
        "audio_transcription": bool(
            rec.get("audio_transcription", True)),
        "model3d_postproduction": bool(
            rec.get("model3d_postproduction", True)),
    }


def _image_analysis_status():
    try:
        import image_analysis
        state = image_analysis.load_state()
        videos = state.get("videos") or {}
        treated = sum(1 for entry in videos.values()
                      if isinstance(entry, dict) and entry.get("treated"))
        return html.escape(
            "%s · %d tâche(s) en file · %d/%d vidéo(s) traitée(s)"
            % (state.get("status") or "en attente",
               int(state.get("queue") or 0), treated, len(videos)))
    except Exception:
        return "indisponible"


def analytics_records(hours):
    """Read JSONL analytics (rotated .1 first), filter by period.
    Bounded: files are capped at 4 MiB total by the collector."""
    cutoff = time.time() - hours * 3600 if hours else 0
    out = []
    for path in (ANALYTICS + ".1", ANALYTICS):
        try:
            with open(path) as f:
                for line in f:
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if rec.get("t", 0) >= cutoff:
                        out.append(rec)
        except OSError:
            pass
    return out


def analytics_payload(hours):
    recs = analytics_records(hours)
    sys_recs = [r for r in recs if r.get("kind") == "sys"]
    cli = [r for r in recs if r.get("kind") == "client"]
    sessions = {}
    for r in cli:
        sid = r.get("sid")
        if not sid:
            continue
        s = sessions.setdefault(sid, {"sid": sid, "start": r["t"],
                                      "end": r["t"], "kbps": []})
        s["end"] = max(s["end"], r["t"])
        for k in ("ip", "mac", "hostname", "os", "browser", "screen",
                  "sbs"):
            if r.get(k) is not None:
                s[k] = r[k]
        rtc = r.get("rtc") or {}
        if rtc.get("kbps") is not None:
            s["kbps"].append(rtc["kbps"])
        if rtc.get("lost") is not None:
            s["lost"] = rtc["lost"]
    sess = []
    for s in sorted(sessions.values(), key=lambda x: x["start"]):
        kbps = s.pop("kbps")
        s["dur"] = s["end"] - s["start"]
        s["kbps_avg"] = round(sum(kbps) / len(kbps)) if kbps else None
        sess.append(s)
    return {"sys": sys_recs[-5000:], "clients": cli[-5000:],
            "sessions": sess,
            "wifi": [r for r in recs if r.get("kind") in
                     ("wifi", "stations")][-1000:]}



def recovery_block_html(status=None):
    """Composant recuperation Bluetooth unique, partage par la
    page publique et l'admin : memes boutons, memes etats, meme
    camembert, meme phrase contacts, meme comportement. Ne pas
    dupliquer ce bloc dans une surface, le modifier ici."""
    status = status or recovery_status()
    disabled = "" if status.get("send_enabled") else " disabled"
    test_disabled = " disabled" if status.get("running") else ""
    confirmation = _recovery_confirmation() \
        if (status.get("confirmation") or {}).get("pending") else {}
    confirm_hidden = "" if confirmation else " hidden"
    confirm_nonce = html.escape(
        confirmation.get("nonce", ""), quote=True)
    return (
        "<style>#dvrecovery button{display:block;width:100%;"
        "min-height:2.75rem;padding:.8rem 1rem;border:0;"
        "border-radius:.8rem;background:#1f8fff;color:#fff;"
        "font:inherit;font-size:1rem;font-weight:700;text-align:center;cursor:pointer;margin:.5rem 0}"
        "#dvrecovery button:disabled{background:#33404e;color:#8fa3b5;"
        "opacity:1;cursor:default}"
        "#dvrecovery a.change{display:block;width:100%;"
        "min-height:2.75rem;padding:.8rem 1rem;border-radius:.8rem;"
        "background:#15803d;color:#fff;font:inherit;"
        "font-size:1rem;font-weight:700;text-align:center;"
        "text-decoration:none;margin:.5rem 0;box-sizing:border-box}"
        "#dvrecovery a.change[hidden]{display:none}"
        "#dvrecovery button.secondary{background:#1c2a38;color:#c7d2dd;"
        "border:1px solid #33404e;font-size:1rem;font-weight:700}"
        "#dvrecovery .msg{font-weight:700;min-height:1.5em}"
        "#dvrecovery .confirm{background:#3a2b00;border:1px solid "
        "#ffb020;border-radius:.8rem;padding:.8rem;margin:.8rem 0}"
        "#dvrecovery .confirm[hidden]{display:none}"
        "#dvrecovery .confirm label{display:flex;gap:.7rem;"
        "align-items:flex-start;font-weight:700;line-height:1.4}"
        "#dvrecovery .confirm input{width:1.4rem;height:1.4rem;"
        "flex:none;margin-top:.1rem}"
        "#dvrecovery button.confirmbtn{background:#b45309}"
        "#bttimer{display:flex;align-items:center;gap:.8rem;margin:.8rem 0}"
        "#bttimer[hidden]{display:none}"
        "#btdisc{width:54px;height:54px;border-radius:50%;flex:none;"
        "border:2px solid #33404e;background:#22344a}"
        "#btremain{font-size:1.15rem}</style>"
        "<div id=\"dvrecovery\">"
        "<p>Récupération : activez le partage de contacts etc. sur le "
        "téléphone pour le transfert du fichier de mot de passe.</p>"
        "<form method=\"post\" action=\"/recovery/bt-test\" "
        "onsubmit=\"var b=this.querySelector('button');"
        "if(b.disabled)return false;b.disabled=true;"
        "var o=document.getElementById("
        "b.id==='bttestbtn'?'btsendbtn':'bttestbtn');"
        "if(o)o.disabled=true;"
        "b.textContent='En cours…';return true;\">"
        "<input type=\"hidden\" name=\"_anchor\" value=\"motdepasse\">"
        "<input type=\"hidden\" name=\"_tab\" value=\"systeme\">"
        "<button id=\"bttestbtn\"" + test_disabled +
        ">Test Bluetooth</button></form>"
        "<p class=\"msg\" id=\"bttest\">" +
        html.escape(status["bt_test"]["message"]) + "</p>"
        "<form method=\"post\" action=\"/recovery/send-temp\" "
        "onsubmit=\"var b=this.querySelector('button');"
        "if(b.disabled)return false;b.disabled=true;"
        "var o=document.getElementById("
        "b.id==='bttestbtn'?'btsendbtn':'bttestbtn');"
        "if(o)o.disabled=true;"
        "b.textContent='En cours…';return true;\">"
        "<input type=\"hidden\" name=\"_anchor\" value=\"motdepasse\">"
        "<input type=\"hidden\" name=\"_tab\" value=\"systeme\">"
        "<button id=\"btsendbtn\"" + disabled +
        " title=\"Actif seulement après un Test Bluetooth réussi, "
        "fichier reçu sur le téléphone\">Envoyer le mot de passe "
        "temporaire à cet appareil</button></form>"
        "<p class=\"msg\" id=\"btsend\">" +
        html.escape(status["send"]["message"]) + "</p>"
        "<form class=\"confirm\" id=\"btconfirmform\" method=\"post\" "
        "action=\"/recovery/send-temp-confirm\" data-nonce=\"" +
        ("1" if confirmation else "") + "\"" + confirm_hidden + ">"
        "<p><strong>Confirmation requise.</strong> Aucun mot de "
        "passe temporaire n'a encore été envoyé.</p>"
        "<label><input type=\"checkbox\" name=\"confirm\" "
        "value=\"1\" required><span>Je veux recevoir un nouveau "
        "mot de passe temporaire sur cet appareil.</span></label>"
        "<input type=\"hidden\" name=\"nonce\" value=\"" +
        confirm_nonce + "\">"
        "<input type=\"hidden\" name=\"_anchor\" value=\"motdepasse\">"
        "<input type=\"hidden\" name=\"_tab\" value=\"systeme\">"
        "<button class=\"confirmbtn\" id=\"btconfirmbtn\">"
        "Confirmer l'envoi du mot de passe temporaire</button>"
        "</form>"
        "<a class=\"change\" id=\"btchange\" "
        "href=\"/recovery/change\"" +
        ("" if status.get("active") else " hidden") +
        ">Changer le mot de passe</a>"
        "<div id=\"bttimer\" hidden><div id=\"btdisc\"></div>"
        "<div><b id=\"btremain\"></b><br>"
        "<span id=\"btphase\"></span></div></div>"
        "<form method=\"post\" action=\"/recovery/cancel\">"
        "<input type=\"hidden\" name=\"_anchor\" value=\"motdepasse\">"
        "<input type=\"hidden\" name=\"_tab\" value=\"systeme\">"
        "<button class=\"secondary\">Annuler</button></form>"
        "</div>"
        "<script>(function(){"
        "var base=location.pathname.indexOf('/admin')===0?"
        "'/admin/recovery/status.json':'/recovery/status.json';"
        "var deadline=0,duration=300,serverNow=0,clientNow=0;"
        "function tick(){var box=document.getElementById('bttimer');"
        "if(!deadline){box.hidden=true;return;}"
        "var now=serverNow+(Date.now()-clientNow)/1000;"
        "var left=Math.max(0,deadline-now);"
        "var frac=duration?left/duration:0;"
        "document.getElementById('btdisc').style.background="
        "'conic-gradient('+(left>0?'#2ecc71':'#e74c3c')+' '+frac+"
        "'turn,#22344a 0)';"
        "document.getElementById('btremain').textContent=left>0?"
        "Math.floor(left/60)+':'+String(Math.floor(left%60))"
        ".padStart(2,'0')+' restantes':'Expiré';"
        "document.getElementById('btphase').textContent=left>0?"
        "'Acceptez l\\'association puis le fichier sur le téléphone':"
        "'Rien activé, réessayez Test Bluetooth';box.hidden=false;}"
        "function sync(d){var a=(d.send&&d.send.state==='running')?"
        "d.send:d.bt_test;"
        "if(a&&a.state==='ok')deadline=0;"
        "else if(a&&a.deadline){deadline=a.deadline;"
        "duration=a.duration||300;}"
        "serverNow=d.now||Math.floor(Date.now()/1000);"
        "clientNow=Date.now();tick();}"
        "function poll(){fetch(base).then(function(r){return r.json();})"
        ".then(function(d){"
        "if(d.bt_test)document.getElementById('bttest').textContent="
        "d.bt_test.message||'';"
        "if(d.send)document.getElementById('btsend').textContent="
        "d.send.message||'';"
        "var cf=document.getElementById('btconfirmform');"
        "var pending=!!(d.confirmation&&d.confirmation.pending);"
        "if(cf){cf.hidden=!pending;"
        "if(pending&&!cf.dataset.nonce){"
        "try{var last=+sessionStorage.getItem('dvconfirmreload')||0;"
        "if(Date.now()-last>10000){"
        "sessionStorage.setItem('dvconfirmreload',Date.now());"
        "location.reload();return;}}catch(e){}}}"
        "var sb=document.getElementById('btsendbtn');"
        "if(sb)sb.disabled=!d.send_enabled||!!d.running;"
        "var tb=document.getElementById('bttestbtn');"
        "if(tb)tb.disabled=!!d.running;"
        "var cb=document.getElementById('btchange');"
        "if(cb)cb.hidden=!d.active;"
        "var st=document.getElementById('state');"
        "if(st)st.textContent=d.active?"
        "'Mot de passe temporaire actif : Changer le mot de passe, "
        "collez celui du fichier.':d.confirmed?"
        "'Appareil confirmé : envoyez le temporaire à cet appareil.':"
        "'Prêt : écran Bluetooth ouvert, Test Bluetooth.';"
        "sync(d);}).catch(function(){});}"
        "poll();setInterval(poll,3000);setInterval(tick,250);"
        "})();</script>")


class Handler(BaseHTTPRequestHandler):
    timeout = 20  # un client lent ne garde pas un fil pour toujours

    def log_message(self, *a):
        pass

    def handle_one_request(self):
        touch_admin_activity()
        self._cors_sent = False
        super().handle_one_request()

    def end_headers(self):
        """CORS très permissif sur toutes les réponses.

        La carte est joignable sous plusieurs noms et adresses
        (point d'accès, cliente, .local, IPv4, IPv6, HTTP,
        HTTPS, portail et administration directe) : une page
        ouverte sous une adresse charge souvent média,
        sous-titres ou flux Cast sous une autre. Réfléchir
        l'origine demandée, avec identifiants, évite les refus
        « origine » du navigateur et du récepteur Cast, y
        compris l'accès au réseau privé depuis une origine
        publique. Les actions d'administration restent
        protégées par leur authentification et leur contrôle
        d'origine propre aux POST.
        """
        if not getattr(self, "_cors_sent", False):
            self._cors_sent = True
            origin = self.headers.get("Origin", "").strip()
            self.send_header(
                "Access-Control-Allow-Origin", origin or "*")
            if origin:
                self.send_header(
                    "Access-Control-Allow-Credentials", "true")
                self.send_header("Vary", "Origin")
            self.send_header(
                "Access-Control-Allow-Methods",
                "GET, HEAD, POST, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers",
                self.headers.get(
                    "Access-Control-Request-Headers", "*") or "*")
            self.send_header("Access-Control-Expose-Headers", "*")
            self.send_header(
                "Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "86400")
        super().end_headers()

    def do_OPTIONS(self):
        # Préflight sans authentification, comme les navigateurs
        # l'envoient avant une requête média ou sous-titres.
        self._send(204, "", "text/plain")

    def _auth(self):
        """Authentification admin. Deux sortes de mot de passe :
        permanent, acces complet ; temporaire de recuperation,
        acces au seul changement force, voir _temp_gate."""
        self._auth_kind = ""
        if not sync_admin_hash_from_system() \
                and not os.path.exists(HASH_FILE):
            self._send(503, "Admin verrouillée : mot de passe de secours "
                            "non défini. Connectez-vous en SSH par clé puis "
                            "lancez : sudo droneviewer-set-password")
            return False
        if "dv-logout=1" in self.headers.get("Cookie", ""):
            # Deconnexion demandee : malgre le mot de passe garde
            # par le navigateur, on le redemande au retour dans
            # l'admin. Le temoin est efface dans cette reponse,
            # donc la ressaisie reconnecte normalement.
            self.send_response(401)
            self.send_header("WWW-Authenticate",
                             'Basic realm="droneviewer"')
            self.send_header("Set-Cookie",
                             "dv-logout=; Path=/; Max-Age=0; "
                             "HttpOnly; SameSite=Lax")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False
        hdr = self.headers.get("Authorization", "")
        if hdr.startswith("Basic "):
            try:
                user, _, pw = base64.b64decode(hdr[6:]).decode().partition(":")
            except Exception:
                user, pw = "", ""
            if check_password(user, pw):
                self._auth_kind = "permanent"
                record_admin_mac(self._client_ip())
                return True
            if check_temp_password(user, pw):
                self._auth_kind = "temporary"
                return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="droneviewer"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def _logout_page(self):
        """Deconnexion Basic Auth : le navigateur garde le mot de
        passe en memoire, aucun etat cote serveur a fermer. Le
        bouton pose un cookie temoin puis redirige ici ; cette page
        repond alors 401 malgre le mot de passe memorise, ce qui
        force le navigateur a le redemander et a oublier l'ancien
        si la demande est annulee. Ressaisir le mot de passe
        reconnecte et ramene a l'admin."""
        cookie = self.headers.get("Cookie", "")
        if "dv-logout=1" in cookie:
            body = ("<!doctype html><html lang=\"fr\"><head>"
                    "<meta charset=\"utf-8\">"
                    "<meta name=\"viewport\" content=\"width=device-width,"
                    "initial-scale=1\">"
                    "<title>droneviewer — déconnecté</title>"
                    "<link rel='icon' type='image/x-icon' "
                    "href='/favicon.ico'>"
                    "<style>*{box-sizing:border-box}body{margin:0;"
                    "font-family:system-ui,-apple-system,sans-serif;"
                    "background:#0b0f14;color:#eef4f9}"
                    "main{max-width:30rem;margin:0 auto;"
                    "padding:1.1rem 1rem 2rem}"
                    "a{color:#9fc9ff;padding:.8rem .4rem;"
                    "display:inline-block}</style></head>"
                    "<body><main><h1>droneviewer</h1>"
                    "<p>Déconnecté de l'admin.</p>"
                    "<p><a href=\"/\">Ouvrir l'admin</a> · "
                    "<a href=\"/recovery\">Récupération mot de "
                    "passe</a></p></main></body></html>")
            data = body.encode()
            self.send_response(401)
            self.send_header("WWW-Authenticate",
                             'Basic realm="droneviewer"')
            self.send_header("Set-Cookie",
                             "dv-logout=; Path=/; Max-Age=0; "
                             "HttpOnly; SameSite=Lax")
            self.send_header("Content-Type",
                             "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if not self._auth():
            return
        # Mot de passe ressaisi a la demande : reconnecte.
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _forced_change_page(self, message=""):
        self._send(200, "<!doctype html><html lang=\"fr\"><head><meta "
                   "charset=\"utf-8\"><meta name=\"viewport\" "
                   "content=\"width=device-width,initial-scale=1\">"
                   "<title>droneviewer — nouveau mot de passe</title>"
                   "<link rel='icon' type='image/x-icon' href='/favicon.ico'>"
                   "<style>*{box-sizing:border-box}body{margin:0;"
                   "font-family:system-ui,-apple-system,sans-serif;"
                   "background:#0b0f14;color:#eef4f9}"
                   "main{max-width:30rem;margin:0 auto;"
                   "padding:1.1rem 1rem 2rem}"
                   ".hero{text-align:center}"
                   ".hero img{max-width:100%;height:auto;"
                   "border-radius:1rem}"
                   "h1{font-size:2rem;margin:.7rem 0 .25rem}"
                   ".sub{color:#b8c4d0;margin:0 0 1rem;line-height:1.45}"
                   "section{background:#121c26;border:1px solid #22344a;"
                   "border-radius:1rem;padding:1rem 1.1rem;margin-top:1rem}"
                   "p{color:#c9d6e2;line-height:1.5}"
                   ".msg{font-weight:700;color:#fca5a5}"
                   "input{display:block;width:100%;min-height:2.75rem;"
                   "padding:.8rem;border-radius:.6rem;"
                   "border:1px solid #33404e;background:#0b0f14;"
                   "color:#eef4f9;font:inherit;margin:.6rem 0}"
                   "button{display:block;width:100%;min-height:2.75rem;"
                   "padding:1.05rem;border:0;border-radius:.9rem;"
                   "background:#1f8fff;color:#fff;font:inherit;"
                   "font-size:1.1rem;font-weight:800;text-align:center;"
                   "cursor:pointer}"
                   "button:disabled{opacity:.55;cursor:default}"
                   "</style></head><body><main>"
                   "<div class=\"hero\">"
                   "<img src=\"/header.jpg\" alt=\"droneviewer : le "
                   "pilote, le drone et les spectateurs\" "
                   "onerror=\"this.remove()\">"
                   "<h1>droneviewer</h1>"
                   "<p class=\"sub\">Nouveau mot de passe</p></div>"
                   "<section><p>Mot de passe temporaire accepté. "
                   "Choisissez maintenant votre mot de passe admin "
                   "définitif.</p>"
                   + ("<p class=\"msg\">%s</p>" % html.escape(message)
                      if message else "")
                   + "<form method=\"post\" "
                   "action=\"/password/forced\" "
                   "onsubmit=\"var b=this.querySelector('button');"
                   "if(b.disabled)return false;b.disabled=true;"
                   "b.textContent='En cours…';return true;\">"
                   "<input name=\"new\" type=\"password\" "
                   "placeholder=\"Nouveau mot de passe (8+)\" required>"
                   "<input name=\"confirm\" type=\"password\" "
                   "placeholder=\"Confirmer\" required>"
                   "<button>Enregistrer</button></form>"
                   "</section></main></body></html>")

    def _recovery_change_page(self, message="", ok=False):
        """Changement force sans Basic Auth, voir
        change_password_with_temp. Accessible par le portail
        et en direct, meme si le navigateur garde l'ancien
        mot de passe en cache."""
        active = temp_attempt_allowed(load(RECOVERY_OPEN, {}))
        if ok:
            body = ("<section><p><strong>Mot de passe changé."
                    "</strong></p><p>Reconnectez-vous à l'admin "
                    "avec le nouveau, même mot de passe pour SSH. "
                    "Supprimez le fichier reçu sur le téléphone."
                    "</p><p><a href=\"/admin\">Admin</a></p>"
                    "</section>")
        elif not active:
            body = ("<section><p>Aucun mot de passe temporaire "
                    "actif : expiré, déjà utilisé, ou pas encore "
                    "envoyé. Le mot de passe actuel est inchangé."
                    "</p><p><a href=\"/recovery\">Récupération"
                    "</a></p></section>")
        else:
            body = (
                "<section><p>Collez le mot de passe temporaire "
                "du fichier reçu, choisissez le nouveau. "
                "Cinq essais maximum.</p>"
                + ("<p class=\"msg\">%s</p>"
                   % html.escape(message) if message else "")
                + "<form method=\"post\" "
                  "action=\"/recovery/change\" "
                  "onsubmit=\"var b=this.querySelector('button');"
                  "if(b.disabled)return false;b.disabled=true;"
                  "b.textContent='En cours…';return true;\">"
                  "<input name=\"temp\" type=\"password\" "
                  "placeholder=\"Mot de passe temporaire\" "
                  "autocomplete=\"one-time-code\" required>"
                  "<input name=\"new\" type=\"password\" "
                  "placeholder=\"Nouveau mot de passe (8+)\" "
                  "autocomplete=\"new-password\" required>"
                  "<input name=\"confirm\" type=\"password\" "
                  "placeholder=\"Confirmer\" "
                  "autocomplete=\"new-password\" required>"
                  "<button>Enregistrer</button></form></section>")
        self._send(200, "<!doctype html><html lang=\"fr\"><head>"
                   "<meta charset=\"utf-8\"><meta name=\"viewport\" "
                   "content=\"width=device-width,initial-scale=1\">"
                   "<title>droneviewer — nouveau mot de passe</title>"
                   "<link rel='icon' type='image/x-icon' "
                   "href='/favicon.ico'>"
                   "<style>*{box-sizing:border-box}body{margin:0;"
                   "font-family:system-ui,-apple-system,sans-serif;"
                   "background:#0b0f14;color:#eef4f9}"
                   "main{max-width:30rem;margin:0 auto;"
                   "padding:1.1rem 1rem 2rem}h1{font-size:2rem;"
                   "margin:.7rem 0 .25rem}.sub{color:#b8c4d0}"
                   "section{background:#121c26;border:1px solid "
                   "#22344a;border-radius:1rem;padding:1rem 1.1rem;"
                   "margin-top:1rem}p{color:#c9d6e2;line-height:1.5}"
                   ".msg{font-weight:700;color:#fca5a5}"
                   "input{display:block;width:100%;min-height:2.75rem;"
                   "padding:.8rem;border-radius:.6rem;border:1px solid "
                   "#33404e;background:#0b0f14;color:#eef4f9;"
                   "font:inherit;margin:.6rem 0}"
                   "button{display:block;width:100%;min-height:2.75rem;"
                   "padding:1.05rem;border:0;border-radius:.9rem;"
                   "background:#1f8fff;color:#fff;font:inherit;"
                   "font-size:1.1rem;font-weight:800;cursor:pointer}"
                   "button:disabled{opacity:.55;cursor:default}"
                   "a{color:#6cb6ff}</style></head><body><main>"
                   "<h1>droneviewer</h1>"
                   "<p class=\"sub\">Nouveau mot de passe</p>"
                   + body + "</main></body></html>")

    def _temp_gate(self, path):
        """True si la requete doit etre bloquee : un mot de passe
        temporaire ne sert qu'a poser le nouveau mot de passe,
        avant tout autre acces admin, meme en mode point d'acces."""
        if getattr(self, "_auth_kind", "") != "temporary":
            return False
        if path in ("/", "/password/forced"):
            return False
        self._send(403, "<p>Changement de mot de passe d'abord.</p>")
        return True

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, ok=None, message=None):
        # Retour apres action : meme onglet/rubrique (ancre), message
        # de resultat affiche en bandeau par la page. Le scroll est
        # restaure cote navigateur (sessionStorage).
        if ok is None:
            ok = getattr(self, "_flash_ok", True)
        if message is None:
            message = getattr(self, "_flash_msg", None) \
                or "Action effectuée."
        get = getattr(self, "_form_get", lambda k: "")
        anchor = get("_anchor")
        if not re.fullmatch(r"[\w-]{1,40}", anchor or ""):
            anchor = ""
        tab = get("_tab")
        if tab in ("admin", "vol"):  # anciens noms du premier onglet
            tab = "direct"
        if tab not in ("direct", "meteo", "social", "news", "wiki",
                       "systeme"):
            # Sans onglet transmis, l'ancre decide : retour exact
            # dans Systeme comme dans Direct.
            tab = {"maj": "systeme", "retour-arriere": "systeme",
                   "moteur": "systeme", "services": "systeme",
                   "motdepasse": "systeme", "certificat": "systeme", "debug": "systeme",
                   "systeme": "systeme",
                   "ssid": "direct", "mode": "direct",
                   "enregistrement": "direct", "relais": "direct",
                   "dlna": "direct", "demo": "direct"}.get(anchor, "")
        sub = get("_sub")
        if anchor == "debug" and tab == "systeme" and not sub:
            sub = "debug"
        if sub not in {"direct": ("main", "galerie"),
                       "systeme": ("main", "analytics",
                                   "debug")}.get(tab, ()):
            sub = ""
        loc = "/?flash=%s&msg=%s" % (
            "ok" if ok else "err", urllib.parse.quote(message))
        if tab:
            loc += "&tab=" + tab
        if sub:
            loc += "&sub=" + sub
        if anchor:
            loc += "#" + anchor
        self.send_response(303)
        self.send_header("Location", loc)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_file(self, fp, download=False, ctype="video/mp4",
                   head_only=False):
        size = os.path.getsize(fp)
        st = os.stat(fp)
        etag = '"%x-%x"' % (st.st_mtime_ns, size)
        if self.headers.get("If-None-Match", "").strip() == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        parsed = parse_range(self.headers.get("Range", ""), size)
        # Premiere image sur une demi-Mio en demande ouverte ;
        # plage explicite honoree telle quelle, c'est celle des
        # segments HLS de l'apercu. Telechargement libre.
        explicit = bool(re.fullmatch(
            r"bytes=\d+-\d+",
            self.headers.get("Range", "").strip()))
        if parsed is not None and ctype == "video/mp4" \
                and not download and not explicit:
            start, end, code = parsed
            if end - start + 1 > 512 * 1024:
                parsed = (start, start + 512 * 1024 - 1, 206)
            elif code == 200 and size > 512 * 1024:
                parsed = (0, 512 * 1024 - 1, 206)
        if parsed is None:
            self.send_response(416)
            self.send_header("Content-Range", "bytes */%d" % size)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        start, end, code = parsed
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "private, max-age=86400")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range",
                             "bytes %d-%d/%d" % (start, end, size))
        if download:
            self.send_header("Content-Disposition",
                             "attachment; filename=%s"
                             % os.path.basename(fp))
        self.end_headers()
        if head_only:
            return
        with open(fp, "rb") as f:
            f.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = f.read(min(262144, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def _send_download(self, filename, text):
        data = text.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Disposition",
                         'attachment; filename="%s"' % filename)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _client_ip(self):
        return effective_client_ip(
            self.client_address[0],
            self.headers.get("X-Droneviewer-Client-IP", ""))

    def _called_base(self):
        """URL réellement appelée par le navigateur, validée.

        Via le portail, celui-ci transmet le protocole, le nom
        et le port appelés ; ils ne sont crus que depuis la
        boucle locale, car le port d'administration direct peut
        aussi être exposé au réseau. En direct, l'en-tête Host
        de la requête fait foi, après validation stricte.
        """
        fallback = (CONF["DV_AP_IP"]
                    if current_mode() in ("ap", "ap_client")
                    else CONF["DV_LOCAL_HOSTNAME"])
        if request_origin.is_loopback(self.client_address[0]):
            scheme = self.headers.get(
                "X-Droneviewer-Called-Scheme", "")
            host = self.headers.get(
                "X-Droneviewer-Called-Host", "")
            port = self.headers.get(
                "X-Droneviewer-Called-Port", "")
            if scheme in ("http", "https") and host and port:
                return request_origin.called_base(
                    scheme, host, port, fallback,
                    via_portal=self.headers.get(
                        "X-Droneviewer-Via-Portal") == "1")
        return request_origin.called_base(
            "http", self.headers.get("Host", ""),
            self.server.server_address[1], fallback)

    def _called_links(self):
        return request_origin.links(
            self._called_base(),
            portal_port=dvconfig.get_int("DV_PORTAL_PORT", 80),
            admin_port=dvconfig.get_int("DV_ADMIN_PORT", 8080),
            https_port=certmode.https_port())

    def _record_requester(self):
        """Appareil qui demande la recuperation depuis la page
        publique : IP reliee a sa MAC par la carte, sans saisie.
        Signal du scoring, valable le temps de la fenetre."""
        mac = _client_mac(self._client_ip())
        os.makedirs(CONF["DV_RUN_DIR"], exist_ok=True)
        save(RECOVERY_REQUESTER, {
            "mac": mac, "ip": self._client_ip(),
            "until": int(time.time()) + dvconfig.get_int(
                "DV_RECOVERY_WINDOW_SEC", 300) + 600}, 0o644)
        if mac:
            record_mac(mac, "recovery_page")
        return mac

    def _recovery_redirect(self, ok, message):
        # Meme composant publique/admin : retour exact selon la
        # page d'origine, pas selon le cache Basic Auth.
        referer = urllib.parse.urlparse(
            self.headers.get("Referer", "")).path
        if referer == "/" or referer.startswith("/admin"):
            self._redirect(ok, message)
            return
        loc = "/recovery?flash=%s&msg=%s" % (
            "ok" if ok else "err", urllib.parse.quote(message))
        self.send_response(303)
        self.send_header("Location", loc)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _recovery_page(self):
        """Page publique de recuperation : meme composant
        Bluetooth partage que l'admin, recovery_block_html."""
        self._record_requester()
        status = recovery_status()
        if status["active"]:
            state = ("Mot de passe temporaire actif : Changer le "
                     "mot de passe, collez celui du fichier.")
        elif status["confirmed"]:
            state = ("Appareil confirmé : envoyez le mot de "
                     "passe temporaire à cet appareil.")
        else:
            state = ("Prêt : écran Bluetooth du téléphone ouvert, "
                     "puis Test Bluetooth.")
        query = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query)
        flash = query.get("flash", [""])[0]
        msg = query.get("msg", [""])[0][:200]
        banner = ""
        if msg:
            color = "#2e7d32" if flash == "ok" else "#b71c1c"
            banner = ("<p style=\"background:%s;border-radius:.8rem;"
                      "padding:.9rem;font-weight:700\">%s</p>"
                      % (color, html.escape(msg)))
        self._send(200, "<!doctype html><html lang=\"fr\"><head><meta "
                   "charset=\"utf-8\"><meta name=\"viewport\" "
                   "content=\"width=device-width,initial-scale=1\">"
                   "<title>droneviewer — récupération</title>"
                   "<link rel='icon' type='image/x-icon' "
                   "href='/favicon.ico'><style>"
                   "*{box-sizing:border-box}body{margin:0;"
                   "font-family:system-ui,-apple-system,sans-serif;"
                   "background:#0b0f14;color:#eef4f9}"
                   "main{max-width:30rem;margin:0 auto;"
                   "padding:1.1rem 1rem 2rem}"
                   ".sub{color:#b8c4d0}"
                   ".state{background:#12261a;border:1px solid #2e7d32;"
                   "border-radius:.8rem;padding:.9rem;font-weight:700}"
                   ".links{text-align:center;margin-top:1.2rem}"
                   ".links a{color:#9fc9ff;padding:.8rem .4rem;"
                   "display:inline-block}"
                   "</style></head><body><main>"
                   "<h1>droneviewer</h1>"
                   "<p class=\"sub\">Mot de passe perdu</p>"
                   + banner +
                   "<p class=\"state\" id=\"state\">" +
                   html.escape(state) + "</p>"
                   + recovery_block_html(status) +
                   "<p class=\"links\"><a id=\"adminlink\" "
                   "href=\"/admin\">Ouvrir l'admin</a> · "
                   "<a href=\"/\">Retour à la vidéo</a></p>" +
                   ("<script>if(location.port===\"%d\")"
                    "document.getElementById('adminlink')"
                    ".href='/';</script>"
                    % dvconfig.get_int("DV_ADMIN_PORT", 8080)) +
                   "</main></body></html>")

    def do_HEAD(self):
        path = urllib.parse.urlparse(self.path).path
        if not path.startswith("/media/file/"):
            self._send(404, "", "text/plain")
            return
        if not self._auth():
            return
        if self._temp_gate(path):
            return
        name = os.path.basename(urllib.parse.unquote(path))
        fp = os.path.join(MEDIA, name)
        if not name.endswith((".mp4", ".vtt", ".srt")) \
                or not os.path.isfile(fp):
            self._send(404, "", "text/plain")
            return
        self._send_file(
            fp, head_only=True,
            ctype=("text/vtt; charset=utf-8"
                   if name.endswith(".vtt") else
                   "text/plain; charset=utf-8"
                   if name.endswith(".srt") else "video/mp4"))

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/favicon.ico":
            # Public, sans authentification : l'onglet doit montrer
            # le symbole meme avant connexion admin.
            try:
                with open(CONF["DV_PORTAL_DIR"] + "/favicon.ico",
                          "rb") as f:
                    data = f.read()
            except OSError:
                self._send(404, "absent", "text/plain")
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/x-icon")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control",
                             "public, max-age=86400")
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/recovery":
            self._recovery_page()
            return
        if path == "/recovery/change":
            self._recovery_change_page()
            return
        if path == "/logout":
            self._logout_page()
            return
        if path == "/recovery/status.json":
            self._send(200, json.dumps(recovery_status()),
                       "application/json")
            return
        if not self._auth():
            return
        if self._temp_gate(path):
            return
        if self._auth_kind == "temporary":
            self._forced_change_page()
            return
        query = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query)
        try:
            hours = float(query.get("hours", ["0"])[0])
        except ValueError:
            hours = 0
        if path == "/debug-journal.json":
            try:
                window = int(query.get("window", ["30"])[0])
            except ValueError:
                window = 30
            result = debugjournal.query_events(
                source=query.get("source", [""])[0],
                level=query.get("level", [""])[0],
                search=query.get("q", [""])[0],
                around_marker=query.get("around", ["0"])[0] == "1",
                window_sec=window, limit=300)
            journal = "\n".join(
                debugjournal.format_event(event)
                for event in result["events"])
            self._send(200, json.dumps({
                "state": debugjournal.admin_state(),
                "total": result["total"],
                "events": result["events"],
                "marker_epoch_ms": result["marker_epoch_ms"],
                "journal": journal + ("\n" if journal else ""),
            }), "application/json")
            return
        if path == "/debug-journal.ndjson":
            self._send_download(
                "droneviewer-debug.ndjson",
                debugjournal.export_ndjson()
                or "{\"message\":\"Journal debug vide\"}\n")
            return
        if path == "/debug-journal.txt":
            self._send_download(
                "droneviewer-debug.txt",
                debugjournal.export_text()
                or "Journal debug vide.\n")
            return
        if path == "/media":
            self._send(200, gallery_page_html())
            return
        if path == "/media/three.min.js":
            asset = os.path.join(
                os.path.join(CONF.get("DV_SHARE_DIR",
                         "/usr/local/share/droneviewer"), "admin"),
                "three.min.js")
            if not os.path.isfile(asset):
                asset = os.path.join(
                    os.path.dirname(os.path.abspath(__file__)),
                    "admin", "three.min.js")
            if not os.path.isfile(asset):
                self._send(404, "absent")
                return
            self._send_file(asset,
                            ctype="application/javascript")
            return
        if path.startswith("/media/model3d-file/"):
            name = os.path.basename(urllib.parse.unquote(path))
            fp = os.path.join(MEDIA, name[:-4] + ".ply") \
                if name.endswith(".mp4") else ""
            if not fp or not os.path.isfile(fp):
                self._send(404, "absent")
                return
            self._send_file(fp, ctype="text/plain; charset=utf-8")
            return
        if path.startswith("/media/model3d/"):
            name = os.path.basename(urllib.parse.unquote(path))
            if not name.endswith(".mp4") or not os.path.isfile(
                    os.path.join(MEDIA, name)):
                self._send(404, "absent")
                return
            try:
                import image_analysis
                import model3d
                stat = os.stat(os.path.join(MEDIA, name))
                state = image_analysis.load_state()
                identity = image_analysis.video_identity(name, stat)
                entry = (state.get("videos") or {}).get(
                    identity) or {}
                self._send(200, model3d.viewer_html(
                    name, entry,
                    disabled=model3d.is_disabled(name, identity)))
            except Exception:
                self._send(500, "modèle 3D indisponible")
            return
        if path.startswith("/media/hls/"):
            name = os.path.basename(urllib.parse.unquote(path))
            if name.endswith(".mp4.m3u8"):
                name = name[:-5]
            fp = os.path.join(MEDIA, name)
            if not name.endswith(".mp4") or \
                    name.endswith(".part.mp4") or \
                    not os.path.isfile(fp):
                self._send(404, "absent")
                return
            text = media_hls.playlist(
                fp, "/media/file/" + urllib.parse.quote(name))
            if text is None:
                self._send(404, "pas de HLS pour ce fichier")
                return
            self._send(200, text,
                       "application/vnd.apple.mpegurl")
            return
        if path.startswith("/media/poster/"):
            name = os.path.basename(urllib.parse.unquote(path))
            if name.endswith(".mp4.jpg"):
                name = name[:-4]
            poster = gallery.poster_file(MEDIA, name)
            if not poster:
                self._send(404, "absent")
                return
            self._send_file(poster, ctype="image/jpeg")
            return
        if path.startswith("/media/capture/"):
            rest = urllib.parse.unquote(path[len("/media/capture/"):])
            parts = rest.split("/")
            if len(parts) != 2:
                self._send(404, "absent")
                return
            stem, filename = parts
            fp = os.path.join(MEDIA, stem, filename)
            if stem != os.path.basename(stem) or \
                    filename != os.path.basename(filename) or \
                    not gallery.is_capture_filename(filename) or \
                    not os.path.isfile(fp):
                self._send(404, "absent")
                return
            self._send_file(fp, ctype="image/jpeg")
            return
        if path.startswith("/media/view/") or \
                path.startswith("/media/download/") or \
                path.startswith("/media/file/"):
            name = os.path.basename(urllib.parse.unquote(path))
            fp = os.path.join(MEDIA, name)
            if not name.endswith((".mp4", ".vtt", ".srt")) \
                    or not os.path.isfile(fp):
                self._send(404, "absent")
                return
            if path.startswith("/media/view/"):
                captures = gallery.captures_for(MEDIA, name) \
                    if name.endswith(".mp4") else []
                captures_attr = (
                    " data-captures='%s'" % html.escape(
                        json.dumps(captures, ensure_ascii=False),
                        quote=True) if captures else "")
                self._send(200, "<!doctype html><html lang='fr'><head>"
                           "<meta charset='utf-8'><meta name='viewport' "
                           "content='width=device-width,initial-scale=1'>"
                           "<title>" + html.escape(name) + "</title>"
                           "<link rel='icon' type='image/x-icon' href='/favicon.ico'>"
                           "<style>" + gallery.CSS + "</style></head>"
                           "<body style='margin:0;background:#000'>"
                           "<div class='dv-gallery-player'>"
                           "<video controls autoplay playsinline "
                           "preload='metadata' "
                           "poster='/media/poster/" + name + ".jpg' "
                           "data-hls='/media/hls/" + name + ".m3u8'"
                           + captures_attr +
                           " style='width:100vw;height:100vh' "
                           "src='/media/file/" + name + "'>"
                           + ("<track kind='subtitles' srclang='fr' "
                              "label='Français' default "
                              "src='/media/file/"
                              + name[:-4] + ".vtt'>"
                              if name.endswith(".mp4") and
                              os.path.isfile(os.path.join(
                                  MEDIA, name[:-4] + ".vtt"))
                              else "")
                           + "</video>"
                           "<div class='dv-capture-popups' "
                           "aria-live='polite'></div></div>"
                           + gallery.SCRIPT +
                           "</body></html>")
                return
            self._send_file(
                fp, download=path.startswith("/media/download/"),
                ctype=("text/vtt; charset=utf-8"
                       if name.endswith(".vtt") else
                       "text/plain; charset=utf-8"
                       if name.endswith(".srt") else "video/mp4"))
            return
        if path == "/internet.json":
            temp = weather_status()
            # A fresh weather fetch is itself proof of internet;
            # never show a cached temperature with a red globe.
            online = internet_status() or temp is not None
            if online and temp is None:
                # never n/a next to a green globe: fall back to the
                # last known temperature while weather retries
                temp = _weather_cache.get("temp")
                _weather_cache["ts"] = 0
            self._send(200, json.dumps({"internet": online,
                        "temp": temp if online else None}),
                       "application/json")
            return
        if path == "/wiki.json":
            self._send(200, json.dumps({"pages": wiki_pages()}),
                       "application/json")
            return
        if path.startswith("/wiki/"):
            page = wiki_html(path[len("/wiki/"):])
            if page is None:
                self._send(404, "page inconnue")
            else:
                self._send(200, page)
            return
        if path.startswith("/wiki-images/"):
            rel = urllib.parse.unquote(path[len("/wiki-images/"):])
            fp = os.path.normpath(os.path.join(WIKI_DIR, "images", rel))
            base = os.path.normpath(os.path.join(WIKI_DIR, "images"))
            if (fp.startswith(base + os.sep) and os.path.isfile(fp)
                    and os.path.splitext(fp)[1].lower() in
                    (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")):
                types = {".png": "image/png", ".jpg": "image/jpeg",
                         ".jpeg": "image/jpeg", ".gif": "image/gif",
                         ".webp": "image/webp",
                         ".svg": "image/svg+xml"}
                self._send_file(
                    fp, ctype=types[os.path.splitext(fp)[1].lower()])
            else:
                self._send(404, "image inconnue")
            return
        if path == "/news.json":
            self._send(200, json.dumps(news_payload()),
                       "application/json")
            return
        if path == "/meteo.json":
            qs = urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query)
            source = "gps"
            try:
                lat = float(qs["lat"][0]); lon = float(qs["lon"][0])
                assert -90 <= lat <= 90 and -180 <= lon <= 180
            except Exception:
                loc = ip_location()
                if not loc:
                    self._send(400, '{"error":"lat/lon"}',
                               "application/json")
                    return
                lat, lon, _city = loc
                source = "ip"
            data = meteo_payload(lat, lon)
            data["source"] = source
            self._send(200, json.dumps(data), "application/json")
            return
        if path == "/update.json":
            qs = urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query)
            self._send(200, json.dumps(update_status(
                force_pending=qs.get("refresh") == ["1"])),
                "application/json")
            return
        if path == "/status.json":
            self._send(200, json.dumps(statusbar.payload()),
                       "application/json")
            return
        if path == "/now.json":
            self._send(200, json.dumps(now_playing()),
                       "application/json")
            return
        if path == "/operator-qr.svg":
            self._send(200, operator_qr_svg(), "image/svg+xml")
            return
        if path == "/analytics":
            try:
                with open(DASHBOARD) as f:
                    self._send(200, f.read())
            except OSError:
                self._send(404, "dashboard absent")
            return
        if path == "/analytics/data.json":
            self._send(200, json.dumps(analytics_payload(hours)),
                       "application/json")
            return
        if path == "/analytics/export.json":
            self._send(200, json.dumps(analytics_records(hours)),
                       "application/json")
            return
        if path == "/analytics/export.csv":
            rows = ["t,kind,mode,stream,clients,cpu,temp_c,rx_bps,"
                    "tx_bps,sid,ip,os,browser"]
            for r in analytics_records(hours):
                rows.append(",".join(str(r.get(k, "")) for k in
                            ("t", "kind", "mode", "stream", "clients",
                             "cpu", "temp_c", "rx_bps", "tx_bps", "sid",
                             "ip", "os", "browser")))
            self._send(200, "\n".join(rows) + "\n", "text/csv")
            return
        state = load("/run/droneviewer/state.json", {})
        cfg = load(CONFIG, {})
        rows = ""
        ig_ssid = None
        for n in load(KNOWN, []):
            if n.get("ig"):
                ig_ssid = n.get("ssid")
            rows += ("<tr><td>%s</td>"
                     "<td><input type='radio' name='ig' value='%s'%s></td>"
                     "<td><button formaction='/networks/delete' onclick=\"return confirm('Supprimer ce réseau Wi-Fi connu ?')\" "
                     "name='ssid' value='%s'>Supprimer</button></td></tr>"
                     % (html.escape(n.get("ssid", "")),
                        html.escape(n.get("ssid", ""), quote=True),
                        " checked" if n.get("ig") else "",
                        html.escape(n.get("ssid", ""), quote=True)))
        ig = state.get("ig") or {}
        if ig.get("attached"):
            ig_state = "connectée à %s, IP %s, canal AP %s" % (
                ig.get("ssid"), ig.get("ip"), state.get("ap_channel"))
        elif ig_ssid:
            ig_state = "%s sélectionnée, en attente (mode AP)" % ig_ssid
        else:
            ig_state = "aucune"
        svc_dlna_rows = ""
        svc_sys_rows = ""
        for key, label, unit in (
                ("dlna", "DLNA (galerie médias, hors vol)",
                 "droneviewer-dlna.service"),
                ("bluetooth", "Bluetooth (annonce IP)",
                 "bluetooth.service"),
                ("analytics", "Analytics (collecteur)",
                 "droneviewer-analytics.service"),
                ("recorder", "Enregistreur SD",
                 "droneviewer-recorder.service"),
                ("relay", "Relais RTMP sortant",
                 "droneviewer-relay.service")):
            r = subprocess.run(["systemctl", "is-active", unit],
                               capture_output=True, text=True)
            state_svc = r.stdout.strip() or "?"
            action = "stop" if state_svc == "active" else "start"
            btn = "Arrêter" if action == "stop" else "Démarrer"
            row = ("<tr><td>%s</td><td>%s</td><td>"
                         "<form method='post' action='/service'>"
                         "<input type='hidden' name='service' value='%s'>"
                         "<button name='action' value='%s'>%s</button>"
                         "</form></td></tr>"
                         % (label, html.escape(state_svc), key, action, btn))
            if key == "dlna":
                svc_dlna_rows += row
            else:
                svc_sys_rows += row
        demo_st = load("/run/droneviewer/demo-state.json", {})
        demo_active = subprocess.run(
            ["systemctl", "is-active", "droneviewer-demo.service"],
            capture_output=True, text=True).stdout.strip() == "active"
        demo_state = ("en cours : " + str(demo_st.get("file", ""))
                      if demo_active else "arrêtée")
        demo_options = ""
        try:
            demo_names = sorted(
                (n for n in os.listdir(MEDIA)
                 if n.endswith(".mp4") and not n.endswith(".part.mp4")),
                reverse=True)
        except OSError:
            demo_names = []
        for n in demo_names:
            demo_options += ("<option value='%s'>%s</option>"
                             % (html.escape(n, quote=True),
                                html.escape(n)))
        if not demo_options:
            demo_options = "<option value=''>aucune vidéo</option>"
        rec = load(RECORDING, {})
        post = _image_settings(rec)
        relay_cfg = load(RELAY, {})
        relay_server, relay_key = dvrelay.stored_parts(relay_cfg)
        relay_st = load("/run/droneviewer/relay-state.json", {})
        relay_state = relay_st.get("state") or (
            "destination configurée" if relay_server
            else "désactivé (aucune destination)")
        relay_host = (" — destination : <b>%s</b> (clé masquée)"
                      % html.escape(str(relay_st.get("host")))
                      if relay_st.get("host") else "")
        try:
            stv = os.statvfs(MEDIA)
            sd_total = stv.f_bsize * stv.f_blocks
        except OSError:
            sd_total = 0
        media_used = 0
        try:
            for n in os.listdir(MEDIA):
                if n.endswith(".mp4"):
                    media_used += os.path.getsize(os.path.join(MEDIA, n))
        except OSError:
            pass
        called_links = self._called_links()
        status_settings = statusbar.settings()
        self._send(200, PAGE.format(
            status_css=statusbar.CSS,
            status_html=statusbar.html() + statusbar.script(
                "status.json", admin_links=True),
            status_enabled_checked=(" checked" if status_settings["enabled"] else ""),
            status_refresh_30=(" selected" if status_settings["refresh_sec"] == 30 else ""),
            status_refresh_60=(" selected" if status_settings["refresh_sec"] == 60 else ""),
            status_refresh_2=(" selected" if status_settings["refresh_sec"] == 2 else ""),
            status_display_persistent=(" selected" if status_settings["display"] == "persistent" else ""),
            status_display_auto=(" selected" if status_settings["display"] == "auto" else ""),
            status_hide_after=status_settings["hide_after_sec"],
            battery_capacity_mah=statusbar.battery_capacity_mah(),
            battery_start_percent=statusbar.battery_estimate_settings()["start_percent"],
            battery_estimate_checked=(" checked" if statusbar.battery_estimate_settings()["enabled"] else ""),
            gallery_css=gallery.CSS,
            operator_html=OPERATOR_HTML,
            gallery_html=gallery_cards_html(),
            svc_dlna_rows=svc_dlna_rows,
            svc_sys_rows=svc_sys_rows,
            portal_port=html.escape(str(CONF["DV_PORTAL_PORT"]), quote=True),
            rec_checked=" checked" if rec.get("enabled", False) else "",
            rec_subtitles_checked=(" checked"
                                   if rec.get("subtitles", True)
                                   or rec.get("enabled") else ""),
            rec_ai_checked=(" checked" if rec.get("image_live_enabled", True) else ""),
            rec_image_live_model_options=_image_model_options(
                post["live_model"], "live"),
            rec_transcription_checked=(
                " checked" if rec.get("transcription_browser")
                else ""),
            post_image_checked=" checked" if post["enabled"] else "",
            post_audio_checked=(
                " checked" if post["audio_transcription"] else ""),
            post_model3d_checked=(
                " checked" if post["model3d_postproduction"]
                else ""),
            post_image_model_checkboxes=_image_model_checkboxes(
                post["post_models"]),
            post_image_status=_image_analysis_status(),
            post_unchanged_cycles=post["unchanged_cycles"],
            post_sample_light=(" selected"
                               if post["sample_scale"] >= 1.5 else ""),
            post_sample_normal=(" selected"
                                if 0.75 < post["sample_scale"] < 1.5
                                else ""),
            post_sample_fine=(" selected"
                              if post["sample_scale"] <= 0.75 else ""),
            post_admin_quiet_sec=post["admin_quiet_sec"],
            post_max_temp_c=post["max_temp_c"],
            post_max_load=post["max_load"],
            rec_quota=rec.get("quota_gb", 0),
            rec_max=rec.get("max_videos", 50),
            rec_seg=rec.get("segment_sec", 120),
            sd_gb="%.1f" % (sd_total / 1e9),
            cap_gb="%.1f" % (sd_total * 0.70 / 1e9),
            media_used="%.2f" % (media_used / 1e9),
            mode=html.escape(wifi_mode_label(state.get("mode", "?"))),
            url_line=('<a href="%s">%s</a> · admin '
                      '<a href="%s">%s</a>'
                      % (html.escape(called_links["portal"],
                                     quote=True),
                         html.escape(called_links["portal"]),
                         html.escape(called_links["admin"],
                                     quote=True),
                         html.escape(called_links["admin"]))),
            ip=html.escape(str(state.get("ip", "?"))),
            network_addresses=network_addresses_html(state),
            engine=html.escape(str(cfg.get("video_engine", "go2rtc"))),
            sel_go2rtc=(" selected" if cfg.get("video_engine", "go2rtc") != "mediamtx" else ""),
            sel_mediamtx=(" selected" if cfg.get("video_engine") == "mediamtx" else ""),
            stream=("oui" if state.get("stream_active") is True else
                    "non" if state.get("stream_active") is False else
                    "inconnu"),
            clients_note=(" — clients AP : %s" % html.escape(
                str(state.get("ap_clients", "?")))
                if state.get("mode") in ("ap", "ap_client") else ""), rows=rows,
            wifi_client_checked=(" checked" if state.get("mode") == "client" else ""),
            wifi_ap_checked=(" checked" if state.get("mode") == "ap" else ""),
            wifi_ap_client_checked=(" checked" if state.get("mode") == "ap_client" else ""),
            ig_none="" if ig_ssid else " checked",
            relay_state=html.escape(str(relay_state)),
            relay_host=relay_host,
            relay_silent_checked=(" checked" if relay_cfg.get("silent_audio") else ""),
            relay_server=html.escape(relay_server, quote=True),
            relay_key_placeholder=(
                "clé enregistrée, vide = conserver" if relay_key
                else "clé de diffusion de la plateforme"),
            ig_state=html.escape(ig_state),
            demo_state=html.escape(demo_state),
            demo_options=demo_options,
            version=html.escape(current_version()),
            installed_commit_note=(
                " · code <code>%s</code>" % html.escape(
                    installed_commit()[:7])
                if installed_commit() else ""),
            update_source=html.escape(_update_source_display(), quote=True),
            update_repo_url=html.escape(_update_repo_url(), quote=True),
            rollback_rows=rollback_rows_html() or "<p>Liste des commits indisponible.</p>",
            open_engine="",
            open_rec=" open" if state.get("mode") == "client" else "",
            open_relay=" open" if state.get("mode") in ("ap", "ap_client") else "",
            # Onglet Direct, coeur seulement (streaming,
            # multimedia, portail), ordre selon le mode. AP,
            # streaming live d'abord : relais, enregistrement,
            # bascule, IG, DLNA, demo. Client, multimedia
            # d'abord : enregistrement, demo, relais, DLNA,
            # bascule, reseaux. Le tres systeme (mise a jour,
            # moteur, services techniques, acces, redemarrage)
            # vit dans l'onglet Systeme, ordre fixe dans le
            # gabarit ; pastille sur son bouton si des commits
            # sont en attente, compteur detaille dans Mise a jour.
            **({"ord_relais": 1, "ord_rec": 2, "ord_post": 3,
                "ord_mode": 4, "ord_ssid": 5, "ord_dlna": 6,
                "ord_demo": 7,
                "cert_info": cert_info_html(called_links),
                "debug_info": debug_info_html()}
               if state.get("mode") in ("ap", "ap_client") else
               {"ord_rec": 1, "ord_post": 2, "ord_demo": 3,
                "ord_relais": 4, "ord_dlna": 5, "ord_mode": 6,
                "ord_ssid": 7,
                "cert_info": cert_info_html(called_links),
                "debug_info": debug_info_html()}),
            social_state=html.escape(social_state_text()),
            drone_spot_url=html.escape(CONF["DV_DRONE_SPOT_URL"], quote=True),
            osm_tile_base=CONF["DV_OSM_TILE_BASE"],
            geopf_wmts_base=CONF["DV_GEOPF_WMTS_BASE"],
            dgac_link=html.escape(CONF["DV_DGAC_RESTRICTIONS_LINK"], quote=True),
            spaceweather_link=html.escape(CONF["DV_SPACEWEATHER_LINK"], quote=True),
            map_lat=CONF.get("DV_SOCIAL_MAP_DEFAULT_LAT") or "46.6",
            map_lon=CONF.get("DV_SOCIAL_MAP_DEFAULT_LON") or "2.5",
            rtmp_ap_url=html.escape(CONF["DV_RTMP_AP_URL"]),
            rtmp_local_url=html.escape(CONF["DV_RTMP_LOCAL_URL"]),
            relay_placeholder=html.escape(
                CONF["DV_YOUTUBE_RTMP_PLACEHOLDER"], quote=True),
            recovery_block=recovery_block_html(),
            admin_port=dvconfig.get_int("DV_ADMIN_PORT", 8080),
            admin_port_checked=(" checked" if admin_expose_port() else ""),
            password_disabled=(" disabled"
                               if state.get("mode") == "ap" else ""),
            social_server=html.escape(
                load(SOCIAL, {}).get("server") or DEFAULT_SOCIAL_SERVER, quote=True)))

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_POST_BYTES:
            self._send(413 if length > MAX_POST_BYTES else 400,
                       "<p>Requête trop grande ou illisible.</p>")
            return
        base = self._called_base()
        if not csrf_origin_ok(
                self.headers.get("Origin", ""),
                self.headers.get("Sec-Fetch-Site", ""),
                base["origin"] if base else ""):
            self._send(403, "<p>Origine refusée.</p>")
            return
        form = urllib.parse.parse_qs(
            self.rfile.read(length).decode("utf-8", "replace"))
        get = lambda k: form.get(k, [""])[0]  # noqa: E731
        path = self.path.split("?")[0]
        self._form_get = get
        self._flash_ok = True
        self._flash_msg = "Action effectuée."
        if path == "/recovery/change":
            ok, message = change_password_with_temp(
                get("temp"), get("new"), get("confirm"))
            if ok:
                record_admin_mac(self._client_ip())
            self._recovery_change_page(message, ok=ok)
            return
        if path == "/recovery/presence":
            # Bouton public « je suis a cote de la carte » :
            # l'appareil est determine par la carte, sans saisie.
            self._record_requester()
            self._recovery_redirect(True, "Appareil repéré.")
            return
        if path == "/recovery/bt-test":
            # Test public : le bouton ouvre la fenetre Bluetooth,
            # fichier sans secret, 3 tests par fenetre au plus.
            mac = self._record_requester()
            ok, message = recovery_bt_test(mac)
            if not ok:
                _bt_test_state("err", message)
            self._recovery_redirect(ok, message)
            return
        if path == "/recovery/send-temp":
            # Demande publique seulement : aucun envoi sans la
            # confirmation explicite du second formulaire.
            self._record_requester()
            ok, message = recovery_request_send_temp()
            if not ok:
                _recovery_send_state("err", message)
            self._recovery_redirect(ok, message)
            return
        if path == "/recovery/send-temp-confirm":
            self._record_requester()
            ok, message = recovery_confirm_send_temp(
                get("nonce"), get("confirm"))
            if not ok:
                _recovery_send_state("err", message)
            self._recovery_redirect(ok, message)
            return
        if path == "/recovery/cancel":
            ok, message = cancel_recovery()
            self._recovery_redirect(ok, message)
            return
        if not self._auth():
            return
        if self._temp_gate(path):
            return
        if path == "/logout":
            # Retour immediat au portail public. Le temoin force
            # la redemande du mot de passe au prochain retour
            # dans l'admin, voir _auth. Adresse absolue pour ne
            # pas etre reecrite sous /admin par le relais.
            self.send_response(303)
            self.send_header("Location",
                             self._called_links().get("portal", "/"))
            self.send_header("Set-Cookie",
                             "dv-logout=1; Path=/; Max-Age=86400; "
                             "HttpOnly; SameSite=Lax")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/password/forced":
            if self._auth_kind != "temporary":
                self._send(403, "<p>Réservé à la récupération.</p>")
                return
            # Changement force, meme en mode point d'acces : c'est
            # la sortie de recuperation, pas un reglage au calme.
            if not get("new") or len(get("new")) < 8:
                self._forced_change_page(
                    "Mot de passe trop court (8+).")
                return
            if get("new") != get("confirm"):
                self._forced_change_page("Confirmation différente.")
                return
            hdr = self.headers.get("Authorization", "")
            try:
                _user, _, temp_pw = base64.b64decode(
                    hdr[6:]).decode().partition(":")
            except Exception:
                temp_pw = ""
            if _temp_normalize(get("new")) == _temp_normalize(temp_pw):
                self._forced_change_page(
                    "Choisissez un mot de passe différent du "
                    "temporaire.")
                return
            ok, message = set_password(get("new"))
            if ok:
                recovery_consume()
                record_admin_mac(self._client_ip())
                _recovery_journal("nouveau mot de passe pose apres "
                                  "recuperation, temporaire invalide")
                self._send(200, "<p>Mot de passe changé. "
                                "Reconnectez-vous à l'admin avec le "
                                "nouveau et supprimez le fichier "
                                "reçu sur le téléphone.</p>")
            else:
                self._forced_change_page(message)
            return
        if path == "/networks/add":
            if not get("ssid"):
                self._flash_ok = False
                self._flash_msg = "SSID manquant, rien ajouté."
                self._redirect()
                return
            old = load(KNOWN, [])
            was_ig = any(n.get("ssid") == get("ssid") and n.get("ig")
                         for n in old)
            nets = [n for n in old if n.get("ssid") != get("ssid")]
            # Normalised entry, same shape as the others: a bare
            # {ssid, psk} entry (2026-12-22) scans at priority 0 and
            # hides its policy. Keep an existing priority if any.
            prio = next((n.get("priority") for n in old
                         if n.get("ssid") == get("ssid")), None)
            entry = {"ssid": get("ssid"), "psk": get("psk"),
                     "policy": "auto",
                     "priority": prio if isinstance(prio, int) else 0}
            if was_ig:
                entry["ig"] = True
            nets.append(entry)
            save(KNOWN, nets)
            print("droneviewer-admin: known network saved ssid=%r "
                  "ig=%s priority=%s (password not logged)"
                  % (get("ssid"), was_ig, entry["priority"]),
                  flush=True)
            self._flash_msg = "Wi-Fi connu enregistré : " + get("ssid")
        elif path == "/networks/ig":
            nets = load(KNOWN, [])
            for n in nets:
                if get("ig") and n.get("ssid") == get("ig"):
                    n["ig"] = True
                else:
                    n.pop("ig", None)
            save(KNOWN, nets)
            print("droneviewer-admin: internet gateway set to %r"
                  % (get("ig") or None), flush=True)
            self._flash_msg = "Internet gateway enregistré."
        elif path == "/networks/delete":
            save(KNOWN, [n for n in load(KNOWN, [])
                         if n.get("ssid") != get("ssid")])
            print("droneviewer-admin: known network deleted ssid=%r"
                  % get("ssid"), flush=True)
            self._flash_msg = "Wi-Fi supprimé : " + get("ssid")
        elif path == "/toggle":
            os.makedirs("/run/droneviewer", exist_ok=True)
            mode = load("/run/droneviewer/state.json", {}).get("mode")
            target = get("wifi_mode")
            if target not in ("ap", "client", "ap_client"):
                # Old form / no explicit choice: keep the former
                # toggle, never invent AP+client by default.
                target = "client" if mode == "ap" else "ap"
            if target == mode:
                self._flash_msg = ("Mode Wi-Fi déjà en cours : "
                                   + wifi_mode_label(mode) + ".")
                self._redirect()
                return
            save(TOGGLE, {"cause": "admin", "target": target,
                          "at": int(time.time()),
                          "id": "%d-admin" % int(time.time() * 1000)},
                 0o644)
            print("droneviewer-admin: wifi mode requested target=%s "
                  "(mode was %s)" % (target, mode), flush=True)
            self._flash_msg = ("Mode Wi-Fi demandé : "
                               + wifi_mode_label(target) + ".")
        elif path == "/engine":
            if get("engine") not in ("mediamtx", "go2rtc"):
                self._flash_ok = False
                self._flash_msg = "Moteur inconnu, rien changé."
                self._redirect()
                return
            cfg = load(CONFIG, {})
            cfg["video_engine"] = get("engine")
            save(CONFIG, cfg, 0o644)
            subprocess.run(["systemctl", "restart",
                            "droneviewer-video.service"])
            self._flash_msg = ("Moteur vidéo basculé : "
                               + get("engine"))
        elif path == "/service":
            if get("service") not in (
                    "dlna", "bluetooth", "analytics", "recorder",
                    "relay") or get("action") not in ("start", "stop"):
                self._flash_ok = False
                self._flash_msg = "Service inconnu, rien changé."
                self._redirect()
                return
            units = {"dlna": "droneviewer-dlna.service",
                     "bluetooth": "bluetooth.service",
                     "analytics": "droneviewer-analytics.service",
                     "recorder": "droneviewer-recorder.service",
                     "relay": "droneviewer-relay.service"}
            os.makedirs("/run/droneviewer", exist_ok=True)
            manual = load("/run/droneviewer/manual-services.json", {})
            if get("action") == "start":
                manual[get("service")] = True
            else:
                manual.pop(get("service"), None)
            save("/run/droneviewer/manual-services.json", manual, 0o644)
            subprocess.run(["systemctl", get("action"),
                            units[get("service")]], timeout=20)
            self._flash_msg = "Service %s : %s." % (
                get("service"),
                "démarré" if get("action") == "start" else "arrêté")
        elif path == "/recording":
            cfg = load(RECORDING, {})
            if get("action") == "toggle":
                cfg["enabled"] = not cfg.get("enabled", False)
                if cfg["enabled"]:
                    cfg["subtitles"] = True
                save(RECORDING, cfg, 0o644)
                self._flash_msg = ("Enregistrement activé." if cfg["enabled"]
                                   else "Enregistrement arrêté.")
                self._redirect()
                return
            enabled = get("enabled") == "1"
            cfg["enabled"] = enabled
            if enabled:
                # Options grisées quand l'enregistrement est décoché :
                # elles ne sont alors pas envoyées et restent intactes.
                cfg.update({
                    # Enregistrement SD coché = sous-titres d'office.
                    "subtitles": True,
                    "transcription_browser":
                        get("transcription_browser") == "1",
                    # Cette case ne concerne que le live léger et
                    # rapide ; la post-production a son propre bloc.
                    "image_live_enabled":
                        get("image_ai_enrichment") == "1",
                    "image_live_model": _image_model_choice(
                        get("image_live_model"), "live"),
                    "max_videos": max(1, int(
                        get("max_videos") or cfg.get("max_videos") or 50)),
                    "segment_sec": max(15, min(300, int(
                        get("segment_sec") or cfg.get("segment_sec")
                        or 120))),
                })
            save(RECORDING, cfg, 0o644)
            self._flash_msg = "Réglages d'enregistrement enregistrés."
        elif path == "/image-postproduction":
            cfg = load(RECORDING, {})
            if get("action") == "reset":
                cfg["image_reset_request"] = int(time.time() * 1000)
                save(RECORDING, cfg, 0o644)
                self._flash_msg = "Cycles de post-production relancés."
            else:
                def bounded(name, default, low, high, cast=float):
                    try:
                        value = cast(get(name) or default)
                    except (TypeError, ValueError):
                        value = default
                    return max(low, min(high, value))
                enabled = get("image_postproduction") == "1"
                selected = _selected_post_models({
                    "image_postproduction_models":
                        form.get("image_postproduction_models", [])})
                if not form.get("image_postproduction_models"):
                    # Aucune case cochée : garder la sélection
                    # précédente plutôt que des cycles sans modèle.
                    selected = _selected_post_models(cfg)
                    self._flash_ok = False
                    self._flash_msg = ("Cochez au moins un modèle "
                                       "de cycle ; sélection "
                                       "précédente conservée.")
                cfg.update({
                    "image_analysis": enabled,
                    "image_postproduction": enabled,
                    "image_postproduction_models": selected,
                    "image_postproduction_model": selected[0],
                    "image_model": selected[0],
                    "image_unchanged_cycles": bounded(
                        "image_unchanged_cycles", 4, 1, 12, int),
                    "image_sample_scale": bounded(
                        "image_sample_scale", 1.0, 0.5, 3.0, float),
                    "image_admin_quiet_sec": bounded(
                        "image_admin_quiet_sec", 20, 5, 300, int),
                    "image_max_temp_c": bounded(
                        "image_max_temp_c", 70, 50, 80, int),
                    "image_max_load": bounded(
                        "image_max_load", 0.35, 0.1, 0.75, float),
                    "image_pause_on_spectator": True,
                    "audio_transcription":
                        get("audio_transcription") == "1",
                    "model3d_postproduction":
                        get("model3d_postproduction") == "1",
                })
                save(RECORDING, cfg, 0o644)
                if self._flash_ok:
                    self._flash_msg = \
                        "Réglages de post-production enregistrés."
        elif path == "/relay":
            silent = get("silent_audio") == "1"
            if get("action") == "clear":
                save(RELAY, {"server": "", "stream_key": "",
                             "silent_audio": silent}, 0o600)
                self._flash_msg = "Destination du relais effacée."
            else:
                # Adresse et cle separees, comme DJI Fly et les
                # plateformes les presentent. Cle vide = cle
                # enregistree conservee, jamais reaffichee. Une
                # URL complete collee dans l'adresse reste
                # acceptee : son dernier segment vaut cle si le
                # champ cle est vide.
                server = get("server").strip()
                key = get("stream_key").strip()
                _old_server, old_key = dvrelay.stored_parts(
                    load(RELAY, {}))
                if server and not key:
                    split_server, split_key = \
                        dvrelay.split_destination(server)
                    # Ne decouper que si le reste est une adresse
                    # de serveur plausible avec un chemin
                    # d'application (live2, live...) : sinon
                    # l'adresse seule est conservee telle quelle.
                    if split_key and "/" in split_server.split(
                            "://", 1)[1]:
                        server, key = split_server, split_key
                if not key:
                    key = old_key
                if not server and not get("stream_key").strip():
                    # Tout vide : relais desactive, cle oubliee
                    # seulement si l'adresse est effacee aussi.
                    save(RELAY, {"server": "", "stream_key": "",
                                 "silent_audio": silent}, 0o600)
                    self._flash_msg = ("Relais désactivé, "
                                       "destination effacée.")
                elif not dvrelay.valid_server(server):
                    self._flash_ok = False
                    self._flash_msg = (
                        "Adresse de serveur invalide (adresse "
                        "RTMP ou RTMPS attendue, sans espace), "
                        "destination inchangée.")
                elif key and not dvrelay.valid_key(key):
                    self._flash_ok = False
                    self._flash_msg = (
                        "Clé de diffusion invalide (espace ou "
                        "longueur), destination inchangée.")
                else:
                    save(RELAY, {"server": server.rstrip("/"),
                                 "stream_key": key,
                                 "silent_audio": silent}, 0o600)
                    self._flash_msg = (
                        "Destination du relais enregistrée."
                        if key else
                        "Adresse du relais enregistrée sans clé.")
        elif path == "/social":
            # Publication sociale : la position vient du navigateur
            # de l'operateur (GPS du telephone), l'admin relaie au
            # serveur d'invitations choisi et garde le jeton secret.
            server = (get("server").strip().rstrip("/")
                      or DEFAULT_SOCIAL_SERVER)
            try:
                starts_at = None
                if get("starts_at"):
                    # datetime-local du telephone, converti en epoch
                    # par le navigateur via le champ cache ci-dessous.
                    starts_at = int(float(get("starts_epoch") or 0)) or None
                if "@" not in get("organizer_email"):
                    raise ValueError("email organisateur requis")
                payload = json.dumps({
                    "pseudo": get("pseudo").strip(),
                    "lat": float(get("lat")), "lon": float(get("lon")),
                    "precision": get("precision")
                    if get("precision") in ("exact", "approx")
                    else "exact",
                    "duration_min": max(15, min(480, int(
                        get("duration_min") or 120))),
                    "starts_at": starts_at,
                    "organizer_email":
                        get("organizer_email").strip(),
                    "place_name": get("place_name").strip() or None,
                    "message": get("message").strip() or None,
                }).encode()
                req = urllib.request.Request(
                    server + "/api/sessions", data=payload,
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    created = json.load(r)
                save(SOCIAL, {
                    "server": server, "id": created.get("id"),
                    "token": created.get("token"),
                    "pseudo": get("pseudo").strip(),
                    # Lieu et coordonnees gardes localement (600)
                    # pour les sous-titres de contexte ; effaces
                    # avec la session, jamais publies ici.
                    "place_name": get("place_name").strip(),
                    "lat": float(get("lat")),
                    "lon": float(get("lon")),
                    "expires": int(time.time()) + 60 * max(15, min(
                        240, int(get("duration_min") or 120))),
                }, 0o600)
                self._flash_msg = "Invitation publiée."
            except Exception:
                self._flash_ok = False
                self._flash_msg = ("Publication échouée : vérifiez "
                                   "serveur, email et position.")
        elif path == "/social/server":
            cfg = load(SOCIAL, {})
            cfg["server"] = (get("server").strip().rstrip("/")
                             or DEFAULT_SOCIAL_SERVER)
            save(SOCIAL, cfg, 0o600)
        elif path == "/social/stop":
            cfg = load(SOCIAL, {})
            if cfg.get("server") and cfg.get("id"):
                try:
                    req = urllib.request.Request(
                        cfg["server"] + "/api/sessions/"
                        + str(cfg["id"]), method="DELETE",
                        headers={"Authorization":
                                 "Bearer " + str(cfg.get("token", ""))})
                    urllib.request.urlopen(req, timeout=15).read()
                    self._flash_msg = "Session terminée."
                except Exception:
                    self._flash_ok = False
                    self._flash_msg = ("Session fermée ici, serveur "
                                       "injoignable.")
            else:
                self._flash_msg = "Session terminée."
            save(SOCIAL, {"server": cfg.get("server", "")}, 0o600)
            self._flash_msg = "Serveur d'invitations enregistré."
        elif path == "/media/model3d-enabled":
            # Case par vidéo de la galerie : décocher désactive
            # le calcul 3D de cette seule vidéo, sans supprimer
            # modèle ni chantier ; recocher la remet en file à
            # son rang d'ancienneté.
            name = os.path.basename(get("name"))
            enabled = get("enabled") == "1"
            done = False
            try:
                import image_analysis
                import model3d
                stat = os.stat(os.path.join(MEDIA, name))
                identity = image_analysis.video_identity(name, stat)
                model3d.set_disabled(name, identity, not enabled)
                done = True
            except Exception:
                pass
            msg = urllib.parse.quote(
                ("Modèle 3D activé pour cette vidéo : " + name
                 if enabled else
                 "Modèle 3D désactivé pour cette vidéo : " + name)
                if done else
                "Réglage modèle 3D impossible : " + name)
            if get("_sub") == "galerie":
                loc = "/?flash=%s&msg=%s&tab=direct&sub=galerie" % (
                    "ok" if done else "err", msg)
            else:
                loc = "/media?flash=%s&msg=%s" % (
                    "ok" if done else "err", msg)
            self.send_response(303)
            self.send_header("Location", loc)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        elif path == "/media/model3d-action":
            name = os.path.basename(get("name"))
            action = get("action")
            done = False
            try:
                import image_analysis
                import model3d
                stat = os.stat(os.path.join(MEDIA, name))
                state = image_analysis.load_state()
                identity = image_analysis.video_identity(name, stat)
                entry = image_analysis._video_state(
                    state, identity, name, stat)
                model3d.apply_action(name, entry, action)
                image_analysis.save_state(state)
                done = True
            except Exception:
                pass
            labels = {
                "validate": "Modèle 3D validé : ",
                "delete": "Modèle 3D supprimé, recalcul en file : ",
                "invalidate": "Modèle 3D invalidé sans recalcul : ",
            }
            msg = urllib.parse.quote(
                labels.get(action, "Modèle 3D : ") + name
                if done else "Action modèle 3D impossible : " + name)
            if get("_sub") == "galerie":
                loc = "/?flash=%s&msg=%s&tab=direct&sub=galerie" % (
                    "ok" if done else "err", msg)
            else:
                loc = "/media/model3d/%s?flash=%s&msg=%s" % (
                    urllib.parse.quote(name),
                    "ok" if done else "err", msg)
            self.send_response(303)
            self.send_header("Location", loc)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        elif path == "/media/delete-ai":
            name = os.path.basename(get("name"))
            done = False
            removed = 0
            try:
                import image_analysis
                removed = image_analysis.purge_ai_subtitles(name)
                done = True
            except Exception:
                pass
            msg = urllib.parse.quote(
                "Sous-titres IA supprimés (%d mention(s)), "
                "post-production relancée : %s" % (removed, name)
                if done else
                "Suppression IA impossible : " + name)
            if get("_sub") == "galerie":
                loc = "/?flash=%s&msg=%s&tab=direct&sub=galerie" % (
                    "ok" if done else "err", msg)
            else:
                loc = "/media?flash=%s&msg=%s" % (
                    "ok" if done else "err", msg)
            self.send_response(303)
            self.send_header("Location", loc)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        elif path == "/media/delete":
            name = os.path.basename(get("name"))
            done = False
            if name.endswith(".mp4"):
                identity = None
                try:
                    import image_analysis
                    identity = image_analysis.video_identity(
                        name, os.stat(os.path.join(MEDIA, name)))
                except Exception:
                    pass
                try:
                    os.unlink(os.path.join(MEDIA, name))
                    done = True
                except OSError:
                    pass
                for ext in (".vtt", ".srt"):
                    try:
                        os.unlink(os.path.join(
                            MEDIA, name[:-4] + ext))
                    except OSError:
                        pass
                # Captures de post-production : repertoire du
                # meme nom que le fichier sous-titres, sans extension.
                shutil.rmtree(os.path.join(MEDIA, name[:-4]),
                              ignore_errors=True)
                try:
                    os.unlink(os.path.join(
                        MEDIA, name[:-4] + ".ply"))
                except OSError:
                    pass
                shutil.rmtree(os.path.join(
                    MEDIA, ".model3d", name[:-4]),
                    ignore_errors=True)
                if done and identity:
                    try:
                        import model3d
                        model3d.set_disabled(name, identity, False)
                    except Exception:
                        pass
            msg = urllib.parse.quote(
                "Vidéo supprimée : " + name if done
                else "Suppression impossible : " + name)
            if get("_sub") == "galerie":
                loc = "/?flash=%s&msg=%s&tab=direct&sub=galerie" % (
                    "ok" if done else "err", msg)
            else:
                loc = "/media?flash=%s&msg=%s" % (
                    "ok" if done else "err", msg)
            self.send_response(303)
            self.send_header("Location", loc)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        elif path == "/demo":
            if get("action") not in ("start", "stop"):
                self._flash_ok = False
                self._flash_msg = "Action démo inconnue."
                self._redirect()
                return
            if get("action") == "start":
                name = os.path.basename(get("file"))
                if name.endswith(".mp4") and os.path.isfile(
                        os.path.join(MEDIA, name)):
                    save("/etc/droneviewer/demo.json",
                         {"file": name}, 0o644)
                    subprocess.run(["systemctl", "restart",
                                    "droneviewer-demo.service"],
                                   timeout=20)
                    self._flash_msg = "Démo lancée : " + name
                else:
                    self._flash_ok = False
                    self._flash_msg = "Vidéo de démo introuvable."
            else:
                subprocess.run(["systemctl", "stop",
                                "droneviewer-demo.service"], timeout=20)
                # Etat publie remis a l'arret : pas d'ON AIR
                # perime si le service n'a pas pu l'ecrire.
                save("/run/droneviewer/demo-state.json",
                     {"state": "arrêtée", "file": "",
                      "active": False, "at": int(time.time())}, 0o644)
                self._flash_msg = "Démo arrêtée."
        elif path == "/update":
            if get("action") not in ("check", "apply", "save-source",
                                     "rollback"):
                self._flash_ok = False
                self._flash_msg = "Action de mise à jour inconnue."
                self._redirect()
                return
            if get("action") == "save-source":
                src = get("source").strip()
                if src and not (src.startswith("https://")
                                or ("/" in src
                                    and "://" not in src)):
                    src = ""
                save(UPDATE_CONFIG, {"source": src}, 0o644)
                _pending_cache.update(ts=0, value=None, base="")
                os.makedirs("/run/droneviewer", exist_ok=True)
                save(UPDATE_STATE, {
                    "status": "unknown",
                    "message": "Source enregistrée : " + (src or "(vide)")},
                    0o644)
                self._flash_msg = "URL source enregistrée."
            elif not internet_status():
                # Jamais automatique, et propose seulement en ligne :
                # garde-fou serveur, couvre aussi un POST direct.
                os.makedirs("/run/droneviewer", exist_ok=True)
                save(UPDATE_STATE, {
                    "status": "error",
                    "message": "Mise à jour refusée : droneviewer "
                               "n'est pas connecté à internet."},
                    0o644)
                self._flash_ok = False
                self._flash_msg = ("Refusé : pas de connexion "
                                   "internet.")
            elif get("action") == "check":
                subprocess.run(["python3", UPDATER, "check"],
                               capture_output=True, timeout=40)
                _pending_cache.update(ts=0, value=None, base="")
                self._flash_msg = ("Vérification faite : voir "
                                   "l'état ci-dessous.")
            elif get("action") == "rollback" and not re.match(
                    r"^[0-9a-f]{7,40}$", get("sha").strip().lower()):
                os.makedirs("/run/droneviewer", exist_ok=True)
                save(UPDATE_STATE, {
                    "status": "error",
                    "message": "Retour en arrière refusé : "
                               "choisissez un commit."},
                    0o644)
                self._flash_ok = False
                self._flash_msg = "Choisissez un commit d'abord."
            elif load("/run/droneviewer/state.json", {}).get(
                    "stream_active"):
                os.makedirs("/run/droneviewer", exist_ok=True)
                save(UPDATE_STATE, {
                    "status": "error",
                    "message": "Mise à jour refusée : flux en cours."},
                    0o644)
                self._flash_ok = False
                self._flash_msg = "Refusé : flux en cours."
            else:
                # Transient unit: the updater must survive the restart
                # of this very admin service during the update.
                cmd = [UPDATER, "apply"] if get("action") == "apply" \
                    else [UPDATER, "rollback",
                          get("sha").strip().lower()]
                r = subprocess.run(
                    ["systemd-run", "--unit=droneviewer-update",
                     "--collect", "python3"] + cmd,
                    capture_output=True, timeout=20)
                if r.returncode != 0:
                    subprocess.Popen(["python3"] + cmd,
                                     start_new_session=True)
                self._flash_msg = (
                    "Mise à jour lancée : voir l'état ci-dessous."
                    if get("action") == "apply" else
                    "Retour en arrière lancé : voir l'état "
                    "ci-dessous.")
        elif path == "/admin-port":
            # Case port admin : défaut coché (openbar). Le réglage
            # persiste dans la surcharge opérateur, puis le service
            # redémarre pour appliquer la nouvelle écoute.
            save_admin_expose_port(get("expose") == "1")
            restart_admin_soon()
            self._flash_msg = ("Accès admin enregistré, "
                               "redémarrage de l'admin…")
        elif path == "/debug-recording":
            action = get("action")
            verbosity = debugjournal.normalize_verbosity(
                get("verbosity"),
                debugjournal.default_verbosity())
            if action == "start":
                debugjournal.start(verbosity)
                self._flash_msg = (
                    "Enregistrement debug démarré, verbosité %s. "
                    "Le portail affiche « Debug en cours »."
                    % debugjournal.VERBOSITY_LABELS[verbosity])
            elif action == "stop":
                debugjournal.stop()
                self._flash_msg = (
                    "Enregistrement debug arrêté, journal "
                    "conservé ci-dessous.")
            elif action == "verbosity":
                debugjournal.set_verbosity(verbosity)
                self._flash_msg = (
                    "Verbosité debug : %s."
                    % debugjournal.VERBOSITY_LABELS[verbosity])
            elif action == "marker":
                if debugjournal.mark():
                    self._flash_msg = "Instant T marqué."
                else:
                    self._flash_ok = False
                    self._flash_msg = ("Démarrez l'enregistrement "
                                       "avant de marquer T.")
            elif action == "clear":
                debugjournal.clear()
                self._flash_msg = "Journal debug effacé."
            else:
                self._flash_ok = False
                self._flash_msg = "Action debug inconnue."
        elif path == "/status-bar":
            try:
                statusbar.save_settings(
                    get("enabled") == "1", get("refresh"),
                    get("display"), get("hide_after"))
                self._flash_msg = "Barre de statut enregistrée."
            except (TypeError, ValueError):
                self._flash_ok = False
                self._flash_msg = "Réglage de barre de statut invalide."
        elif path == "/alimentation":
            try:
                capacity = statusbar.save_battery_capacity(
                    get("capacity_mah"), get("start_percent") or 100,
                    get("estimate") == "1")
                self._flash_msg = (
                    "Alimentation enregistrée : %s mAh déclarés."
                    % f"{capacity:,}".replace(",", " "))
            except (TypeError, ValueError):
                self._flash_ok = False
                self._flash_msg = "Capacité batterie invalide."
        elif path == "/cert-mode":
            # Trois choix sobres, persistant durable. L'ecoute
            # HTTPS est deja provisionnee quel que soit le choix :
            # enregistrer ne bascule rien et ne redemarre pas le
            # portail, sauf si HTTPS ne repond pas encore.
            kind = get("cert_mode")
            if kind == "standard":
                self._redirect(False, "Certificat standard : "
                                      "coming soon.")
                return
            if kind not in certmode.MODES:
                self._redirect(False, "Choix de certificat "
                                      "inconnu, rien effectué.")
                return
            ok, message = certmode.ensure_selfsigned()
            if not ok:
                self._redirect(False, message)
                return
            certmode.save_mode(kind)
            try:
                with socket.create_connection(
                        ("127.0.0.1", certmode.https_port()),
                        timeout=1):
                    pass
            except OSError:
                restart_portal_soon()
            self._flash_msg = {
                "none": "Choix enregistré : spectateurs en HTTP, "
                        "HTTPS reste provisionné sans lien proposé.",
                "selfsigned": "Choix enregistré : liens HTTPS "
                              "proposés à l'opérateur et au masque, "
                              "spectateurs en HTTP.",
                "standard": "Certificat standard : "
                            "coming soon.",
            }[kind]
        elif path == "/recovery/bt-test":
            ok, message = recovery_bt_test(
                _client_mac(self._client_ip()))
            if not ok:
                _bt_test_state("err", message)
            self._redirect(ok, message)
            return
        elif path == "/recovery/send-temp":
            ok, message = recovery_request_send_temp()
            if not ok:
                _recovery_send_state("err", message)
            self._redirect(ok, message)
            return
        elif path == "/recovery/send-temp-confirm":
            ok, message = recovery_confirm_send_temp(
                get("nonce"), get("confirm"))
            if not ok:
                _recovery_send_state("err", message)
            self._redirect(ok, message)
            return
        elif path == "/recovery/cancel":
            ok, message = cancel_recovery()
            self._redirect(ok, message)
            return
        elif path == "/password":
            if current_mode() in ("ap", "ap_client"):
                self._redirect(False, "Indisponible en mode point "
                                      "d'accès.")
                return
            ok, message = change_password(
                get("current"), get("new"), get("confirm"))
            if ok:
                # Un temporaire actif ne doit pas survivre a un
                # changement volontaire.
                recovery_consume()
            self._redirect(ok, message)
            return
        elif path == "/power" and get("action") in ("reboot", "poweroff"):
            label = ("Redémarrage" if get("action") == "reboot"
                     else "Arrêt")
            self._send(200, "<!doctype html><html lang=\"fr\">"
                            "<meta charset=\"utf-8\"><meta "
                            "name=\"viewport\" content=\"width="
                            "device-width,initial-scale=1\">"
                            "<body style=\"font-family:system-ui,"
                            "sans-serif;margin:1rem\"><h1>✓ "
                            + label + " demandé</h1><p>"
                            + time.strftime("%H:%M:%S")
                            + " — la carte va "
                            + ("redémarrer, rouvrez l'admin dans "
                               "une minute.</p>" if label ==
                               "Redémarrage" else
                               "s'éteindre.</p>")
                            + "</body></html>")
            subprocess.Popen(["systemctl", get("action")])
            return
        else:
            self._flash_ok = False
            self._flash_msg = "Action inconnue, rien effectué."
        self._redirect()


if __name__ == "__main__":
    # Administration toujours prioritaire : cœurs réservés avec le
    # portail, priorité relevée même si l'unité installée est
    # ancienne. La post-production reste sur les autres cœurs.
    try:
        os.sched_setaffinity(0, {2, 3})
    except (AttributeError, OSError):
        pass
    try:
        os.setpriority(os.PRIO_PROCESS, 0, -5)
    except (AttributeError, OSError):
        pass
    sync_admin_hash_from_system()
    # Défaut openbar : écoute réseau. Case décochée dans l'admin :
    # écoute locale seulement, le portail relaie /admin vers ici.
    threading.Thread(target=_recovery_watcher, daemon=True,
                     name="recovery-watcher").start()
    # Collecteur debug basse priorite : inactif hors session,
    # lectures bornees et mesurees pendant l'enregistrement.
    debugjournal.start_collector()
    port = dvconfig.get_int("DV_ADMIN_PORT", 8080)
    if admin_expose_port():
        server = DualStackHTTPServer(("::", port), Handler)
    else:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.serve_forever()
