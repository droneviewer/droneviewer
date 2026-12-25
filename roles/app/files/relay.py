#!/usr/bin/env python3
"""droneviewer RTMP relay (passe-plat vers YouTube/Facebook/...).

2026-12-17: The flight app streams DrVr to droneviewer for local viewers;
if a destination URL is configured in the admin, the board also
relays the same stream, without transcoding, through the internet
uplink (IG hotspot in AP mode, or the box in client mode). Empty
field = no action at all.

The admin takes the server address and the platform stream key in
two separate fields, as DJI Fly and the platforms present them.
The key is a secret: config is 600, the assembled destination is
never logged and the key is never shown again in the admin, only
the host and the relay state are. A legacy full URL (address and
key joined by a slash) is still read, so an already configured
destination keeps working. Resolution and bitrate are not touched
here: they stay whatever DJI Fly sends.

Publishing uses go2rtc's native publish API (POST /api/streams?
src=DrVr, dst=<destination>), H.264 copy, no ffmpeg, no transcoding.
This supervisor only decides when: destination configured AND a DrVr
producer is present AND internet is reachable. Local viewers and
the SD recorder are never in this path; if the uplink dies, the
relay stops and the local live continues untouched.
"""
import hashlib
import http.client
import json
import os
import socket
import subprocess
import time
import urllib.parse

import dvconfig

CONF = dvconfig.CONF  # URL/parametres : config/droneviewer.conf

CONFIG = CONF["DV_RELAY_FILE"]
STATE = CONF["DV_RUN_DIR"] + "/relay-state.json"
GO2RTC = ("127.0.0.1", dvconfig.get_int("DV_GO2RTC_PORT", 1984))


def log(*a):
    print("droneviewer-relay:", *a, flush=True)


MAX_SERVER_LEN = 512
MAX_KEY_LEN = 512


def _clean(value):
    return str(value or "").strip()


def valid_server(server):
    """Adresse serveur RTMP/RTMPS seule, sans secret dedans.

    Pas d'espace ni de retour a la ligne, hote present, longueur
    bornee. Une requete (?...) est refusee ici : assemblee apres
    la cle, elle changerait le sens de la destination.
    """
    server = _clean(server)
    if not server or len(server) > MAX_SERVER_LEN:
        return False
    if any(c.isspace() for c in server) or "?" in server \
            or "#" in server:
        return False
    try:
        parts = urllib.parse.urlparse(server)
    except ValueError:
        return False
    return parts.scheme in ("rtmp", "rtmps") and bool(parts.hostname)


def valid_key(key):
    """Cle de diffusion : secret porteur, jamais journalisee.

    Les plateformes donnent des cles aux caracteres varies
    (tirets, soulignes, parfois parametres) : on refuse seulement
    les espaces, les retours a la ligne et les longueurs absurdes.
    """
    key = _clean(key)
    return bool(key) and len(key) <= MAX_KEY_LEN and \
        not any(c.isspace() for c in key)


def assemble_destination(server, key):
    """Adresse + cle, exactement un slash entre les deux."""
    server = _clean(server).rstrip("/")
    key = _clean(key).lstrip("/")
    if not valid_server(server) or not valid_key(key):
        return ""
    return server + "/" + key


def split_destination(url):
    """(serveur, cle) depuis une URL complete historique.

    Le dernier segment du chemin est la cle, comme YouTube et
    Facebook la presentent. Sans segment, la cle est vide et
    l'URL entiere vaut adresse serveur. La cle rendue ne doit
    jamais etre reaffichee : elle sert a la conserver quand le
    champ cle est laisse vide.
    """
    url = _clean(url)
    if not url.startswith(("rtmp://", "rtmps://")):
        return "", ""
    try:
        parts = urllib.parse.urlparse(url)
    except ValueError:
        return "", ""
    segments = [seg for seg in parts.path.split("/") if seg]
    if len(segments) < 2:
        return url.rstrip("/"), ""
    base = url.rsplit("/", 1)[0]
    return base, segments[-1]


def stored_parts(cfg):
    """(serveur, cle) depuis la config, nouveau ou ancien format."""
    if not isinstance(cfg, dict):
        return "", ""
    server = _clean(cfg.get("server"))
    key = _clean(cfg.get("stream_key"))
    if server or key:
        return server, key
    return split_destination(cfg.get("url") or "")


def load_config():
    try:
        with open(CONFIG) as f:
            cfg = json.load(f)
        silent = bool(cfg.get("silent_audio"))
    except Exception:
        return "", False
    server, key = stored_parts(cfg)
    if key:
        return assemble_destination(server, key), silent
    # Adresse seule sans cle : certaines destinations publient
    # sans cle, l'ancien comportement est conserve.
    return (server if valid_server(server) else ""), silent


def host_of(url):
    try:
        return urllib.parse.urlparse(url).hostname or "?"
    except Exception:
        return "?"


def write_state(state, url=""):
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        tmp = STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"state": state,
                       "host": host_of(url) if url else None,
                       "at": int(time.time())}, f)
        os.chmod(tmp, 0o644)
        os.replace(tmp, STATE)
    except OSError:
        pass


def go2rtc(method, path):
    conn = http.client.HTTPConnection(*GO2RTC, timeout=10)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, body
    finally:
        conn.close()


def stream_info(name=None):
    name = name or CONF["DV_STREAM_NAME"]
    try:
        status, body = go2rtc("GET", "/api/streams")
        if status != 200:
            return {}
        return json.loads(body or b"{}").get(name) or {}
    except Exception:
        return {}


_demo_cache = {"ts": 0.0, "active": False}


def demo_active():
    """True while the admin demo loop is the producer on the DrVr stream.

    The demo must never be relayed to YouTube/Facebook. Cached 5 s;
    a real stream makes the demo yield within ~5 s.
    """
    now = time.time()
    if now - _demo_cache["ts"] < 5:
        return _demo_cache["active"]
    try:
        r = subprocess.run(
            ["systemctl", "is-active", "droneviewer-demo.service"],
            capture_output=True, text=True, timeout=5)
        active = r.stdout.strip() == "active"
    except Exception:
        active = True  # incertain = ferme, jamais relayer une demo
    _demo_cache.update(ts=now, active=active)
    return active


def producer_active(info):
    return bool(info.get("producers"))


def publish_consumer(info):
    """True if a consumer looks like our RTMP publish connection."""
    for c in info.get("consumers") or []:
        proto = str(c.get("protocol") or c.get("format_name") or "")
        if "rtmp" in proto.lower():
            return True
    return False


_internet = {"ts": 0, "ok": False}


def internet_ok():
    now = time.time()
    if now - _internet["ts"] < 15:
        return _internet["ok"]
    ok = False
    probes = []
    for item in CONF.get("DV_INTERNET_PROBES", "").split(","):
        host, sep, port = item.rpartition(":")
        if sep and host and port.isdigit():
            probes.append((host, int(port)))
    for host, port in probes:
        try:
            with socket.create_connection((host, port), timeout=2):
                ok = True
                break
        except OSError:
            continue
    _internet.update(ts=now, ok=ok)
    return ok


def src_name(silent):
    # DrVr_relay = H.264 copy + silent AAC (YouTube); DrVr = as-is.
    name = CONF["DV_STREAM_NAME"]
    return name + "_relay" if silent else name


def publish_start(url, silent):
    path = ("/api/streams?src=" + src_name(silent) + "&dst="
            + urllib.parse.quote(url, safe=""))
    status, _ = go2rtc("POST", path)
    return status


def publish_stop(url, silent):
    # go2rtc: stopping a publish is DELETE with the same src/dst;
    # fall back to POST with empty src (documented stop pattern).
    # Stopping a publish is POST with empty src. Never DELETE
    # /api/streams?src=name: that deletes the stream definition.
    q = urllib.parse.quote(url, safe="")
    try:
        go2rtc("POST", "/api/streams?src=&dst=" + q)
    except Exception:
        pass


def main():
    log("relay supervisor up (empty destination = no action)")
    active_url = ""
    active_silent = False
    active_since = 0
    active_hash = ""
    retry_after = 0
    last_state = ""
    while True:
        try:
            url, silent = load_config()
            info = stream_info()
            want = bool(url) and producer_active(info) \
                and not demo_active() and internet_ok()
            if want and not active_url and time.time() >= retry_after:
                status = publish_start(url, silent)
                if status in (200, 201, 204):
                    active_url = url
                    active_silent = silent
                    active_since = time.time()
                    active_hash = hashlib.sha256(url.encode()).hexdigest()
                    log("relay started ->", host_of(url),
                        "(silent AAC)" if silent else "(no audio)")
                    write_state("actif", url)
                    last_state = "actif"
                else:
                    log("relay start refused by go2rtc, HTTP", status,
                        "->", host_of(url))
                    write_state("erreur", url)
                    last_state = "erreur"
                    retry_after = time.time() + 30
            elif active_url and (not want or url != active_url
                                 or silent != active_silent):
                publish_stop(active_url, active_silent)
                log("relay stopped ->", host_of(active_url),
                    "(flux/internet/destination)")
                active_url = ""
                active_silent = False
                active_hash = ""
                retry_after = 0
            if not active_url:
                if not url:
                    state = "désactivé (aucune destination)"
                elif not producer_active(info):
                    state = "en attente de flux"
                elif not internet_ok():
                    state = "en attente d'internet"
                elif last_state == "erreur" and time.time() < retry_after:
                    state = "erreur (nouvelle tentative bientôt)"
                else:
                    state = "démarrage…"
                if state != last_state:
                    write_state(state, url)
                    last_state = state
            elif active_url and time.time() - active_since > 20 \
                    and not publish_consumer(stream_info(src_name(active_silent))):
                # Publish connection dropped (uplink/platform):
                # stop the publish explicitly before forgetting
                # it, then let the next loop restart it if
                # conditions still hold.
                log("relay connection lost ->", host_of(active_url))
                publish_stop(active_url, active_silent)
                active_url = ""
                active_silent = False
                active_hash = ""
                retry_after = time.time() + 10
                write_state("erreur (connexion perdue)", url)
                last_state = "erreur"
        except Exception as e:  # never crash the supervisor
            log("relay loop error", type(e).__name__)
        time.sleep(5)


if __name__ == "__main__":
    main()
