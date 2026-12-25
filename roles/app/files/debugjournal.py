#!/usr/bin/env python3
"""Enregistrement debug synchronise, borne et volatile.

L'operateur demarre et arrete l'enregistrement depuis
l'administration, avec un niveau de verbosite. Pendant la session,
toutes les sources utiles sont reunies sur un meme horloge :

- navigateurs spectateurs, par lots Ajax en meme origine ;
- services applicatifs droneviewer, via le journal systemd ;
- systeme, avertissements et erreurs du journal systemd ;
- reseau, instantanes Wi-Fi, Bluetooth, compteurs d'interface
  et resume des sockets (equivalent moderne de netstat : ``ss``) ;
- systeme, instantanes charge, memoire, temperature, services.

Aucune capture de paquets n'est faite : ni netcat, ni tcpdump, ni
contenu reseau, ni adresse IP ou MAC, ni SSID, ni nom Bluetooth,
ni mot de passe, ni
jeton, ni SDP, ni candidat ICE. Les messages sont nettoyes cote
serveur avant stockage.

Stockage : petite base SQLite ephemere dans /run (memoire
volatile), jamais sur la carte SD. Plafonds durs en taille, nombre
d'evenements, debit, duree et retention ; rotation des plus anciens
evenements, arret automatique, effacement explicite. Le collecteur
tourne dans l'administration, deja en priorite basse, et lance ses
lectures externes en priorite CPU et disque minimale, avec delais
maximaux courts. Il mesure son propre cout dans le journal.
"""
import contextlib
import fcntl
import json
import os
import pwd
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time

import dvconfig

CONF = dvconfig.CONF

VERBOSITY_LABELS = {
    1: "Essentiel",
    2: "Détaillé",
    3: "Très détaillé",
}
SOURCES = ("browser", "service", "system", "network", "debug")
LEVELS = ("debug", "info", "warning", "error")
_KINDS = {"info", "warn", "warning", "error", "event", "state",
          "video", "webrtc", "rtc", "demo", "system"}
_CLIENT_RE = re.compile(r"^[A-Za-z0-9_-]{6,32}$")
_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.I)
_MAC_RE = re.compile(
    r"\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", re.I)
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b")
_IPV6_RE = re.compile(
    r"\b(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}\b", re.I)
_EMAIL_RE = re.compile(r"\b[^\s@]+@[^\s@]+\.[^\s@]+\b")
_LONG_TOKEN_RE = re.compile(r"\b[A-Za-z0-9_+/=-]{32,}\b")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_SECRET_KV_RE = re.compile(
    r"\b(password|passwd|mot de passe|token|jeton|secret|"
    r"api[_-]?key|authorization|cookie)\b\s*[:=]\s*[^\s,;]+",
    re.I)
_SSID_RE = re.compile(
    r"\b(ssid|bssid)\s*[:=]\s*(?:'[^']*'|\"[^\"]*\"|[^\s,;]+)",
    re.I)
_SSID_PHRASE_RE = re.compile(
    r"\b(joined|association to|known SSID|joining|gateway set to|"
    r"network saved|network deleted)\s+"
    r"(?:'[^']*'|\"[^\"]*\")", re.I)
_FILE_RE = re.compile(
    r"(?:/[^\s\"']+)?/[^\s\"'/]+\."
    r"(?:mp4|mov|mkv|jpg|jpeg|png|html|json|log)\b", re.I)
_HOST_RE = re.compile(r"\b(host|hostname|fqdn)\s*[:=]\s*[^\s,;]+",
                      re.I)

SERVICE_UNITS = (
    "droneviewer-net.service",
    "droneviewer-portal.service",
    "droneviewer-admin.service",
    "droneviewer-video.service",
    "droneviewer-recorder.service",
    "droneviewer-demo.service",
    "droneviewer-relay.service",
    "droneviewer-dlna.service",
    "droneviewer-analytics.service",
    "droneviewer-bt-agent.service",
    "droneviewer-button.service",
    "droneviewer-certsync.service",
)
_JOURNAL_POLL_SEC = {1: 15, 2: 10, 3: 5}
_SNAPSHOT_SEC = {1: 30, 2: 15, 3: 5}
_JOURNAL_PRIORITY = {1: 4, 2: 6, 3: 7}
_collector_thread = None
_collector_lock = threading.Lock()


def _conf_int(key, default, minimum, maximum):
    try:
        value = int(CONF.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def max_bytes():
    """Plafond dur total : base SQLite, WAL et etat de session."""
    return _conf_int("DV_DEBUG_MAX_BYTES", 4194304,
                     262144, 8388608)


def max_events():
    return _conf_int("DV_DEBUG_MAX_EVENTS", 20000, 100, 50000)


def max_events_per_min():
    return _conf_int("DV_DEBUG_MAX_EVENTS_PER_MIN", 1200,
                     60, 6000)


def context_sec():
    return _conf_int("DV_DEBUG_CONTEXT_SEC", 60, 0, 300)


def max_duration_sec():
    return _conf_int("DV_DEBUG_MAX_DURATION_SEC", 1800, 60, 7200)


def retention_sec():
    return _conf_int("DV_DEBUG_RETENTION_SEC", 14400,
                     300, 86400)


def stop_grace_sec():
    return _conf_int("DV_DEBUG_STOP_GRACE_SEC", 5, 0, 30)


def batch_max_bytes():
    return _conf_int("DV_DEBUG_BATCH_MAX_BYTES", 16384,
                     1024, 65536)


def batch_max_events():
    return _conf_int("DV_DEBUG_BATCH_MAX_EVENTS", 50, 1, 200)


def default_verbosity():
    return normalize_verbosity(
        CONF.get("DV_DEBUG_DEFAULT_VERBOSITY", "2"), 2)


def normalize_verbosity(value, default=2):
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = default
    return value if value in VERBOSITY_LABELS else default


def _run_dir():
    return CONF.get("DV_RUN_DIR", "/run/droneviewer")


def _debug_dir():
    return CONF.get("DV_DEBUG_DIR", _run_dir() + "/debug")


def _state_path():
    return CONF.get("DV_DEBUG_STATE_FILE",
                    _debug_dir() + "/session.json")


def _db_path():
    return CONF.get("DV_DEBUG_DB_FILE",
                    _debug_dir() + "/debug.sqlite3")


def _lock_path():
    return _debug_dir() + "/lock"


def _storage_paths():
    db = _db_path()
    return (db, db + "-wal", db + "-shm", db + "-journal",
            _state_path())


def _storage_bytes():
    total = 0
    for path in _storage_paths():
        try:
            total += os.path.getsize(path)
        except OSError:
            pass
    return total


def _ensure_storage():
    """Cree le dossier volatile partage admin/portail.

    L'administration tourne en root, le portail sous l'utilisateur
    droneviewer : le dossier et les fichiers sont donc au groupe
    droneviewer, en 2770/660, jamais lisibles par les autres.
    """
    path = _debug_dir()
    os.makedirs(path, exist_ok=True)
    try:
        account = pwd.getpwnam("droneviewer")
        if os.geteuid() == 0:
            os.chown(path, account.pw_uid, account.pw_gid)
        os.chmod(path, 0o2770)
    except Exception:
        try:
            os.chmod(path, 0o770)
        except OSError:
            pass
    return path


def _fix_file_mode(path):
    try:
        if os.geteuid() == 0:
            account = pwd.getpwnam("droneviewer")
            os.chown(path, account.pw_uid, account.pw_gid)
    except Exception:
        pass
    try:
        os.chmod(path, 0o660)
    except OSError:
        pass


@contextlib.contextmanager
def _locked(create=False):
    """Verrou inter-processus portail/admin/collecteur.

    Sans creation demandee, un dossier absent signifie simplement
    « aucun enregistrement » : le portail, non privilegie, ne doit
    ni echouer ni creer d'etat avant le premier depart operateur.
    """
    if not os.path.isdir(_debug_dir()):
        if not create:
            yield False
            return
        _ensure_storage()
    fd = os.open(_lock_path(), os.O_CREAT | os.O_RDWR, 0o660)
    try:
        _fix_file_mode(_lock_path())
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield True
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _default_state():
    return {
        "active": False,
        "session_id": None,
        "verbosity": default_verbosity(),
        "started_at": None,
        "stopped_at": None,
        "expires_at": None,
        "accepting_until": None,
        "truncated": False,
        "dropped_events": 0,
        "clients": {},
        "marker_epoch_ms": None,
        "rate_window_start": 0,
        "rate_count": 0,
        "collector": {
            "service_cursor": None,
            "system_cursor": None,
            "last_journal_at": 0,
            "last_snapshot_at": 0,
            "finalized": True,
            "polls": 0,
            "snapshots": 0,
            "subprocess_ms": 0,
            "cpu_ms": 0,
            "last_duration_ms": 0,
            "errors_seen": [],
            "prev_cpu": None,
            "prev_net": {},
            "prev_sd_write_sectors": None,
        },
    }


def _load_state_unlocked():
    state = _default_state()
    try:
        with open(_state_path()) as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            collector = loaded.pop("collector", None)
            state.update(loaded)
            if isinstance(collector, dict):
                state["collector"].update(collector)
    except Exception:
        pass
    state["active"] = bool(state.get("active"))
    state["verbosity"] = normalize_verbosity(
        state.get("verbosity"), default_verbosity())
    if not isinstance(state.get("clients"), dict):
        state["clients"] = {}
    return state


def _save_state_unlocked(state):
    _ensure_storage()
    path = _state_path()
    tmp = "%s.tmp.%d.%d" % (path, os.getpid(),
                            threading.get_ident())
    with open(tmp, "w") as f:
        json.dump(state, f, ensure_ascii=False, sort_keys=True)
    _fix_file_mode(tmp)
    os.replace(tmp, path)
    _fix_file_mode(path)


def _connect(create=False):
    """SQLite ephemere, plafonds materiels dans la base meme."""
    if not create and not os.path.exists(_db_path()):
        return None
    _ensure_storage()
    conn = sqlite3.connect(_db_path(), timeout=0.5,
                           isolation_level=None)
    conn.row_factory = sqlite3.Row
    # Reserve pour WAL, SHM et etat : le total reste sous le
    # plafond annonce, pas seulement le fichier principal.
    page_cap = max(32, (max_bytes() - 524288) // 4096)
    pragmas = (
        "PRAGMA page_size=4096",
        "PRAGMA max_page_count=%d" % page_cap,
        "PRAGMA auto_vacuum=INCREMENTAL",
        "PRAGMA journal_mode=WAL",
        "PRAGMA synchronous=NORMAL",
        "PRAGMA temp_store=MEMORY",
        "PRAGMA cache_size=-256",
        "PRAGMA mmap_size=0",
        "PRAGMA wal_autocheckpoint=64",
        "PRAGMA journal_size_limit=262144",
        "PRAGMA busy_timeout=500",
    )
    for pragma in pragmas:
        conn.execute(pragma)
    if create:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "epoch_ms INTEGER NOT NULL, "
            "elapsed_ms INTEGER NOT NULL, "
            "source TEXT NOT NULL, unit TEXT NOT NULL, "
            "level TEXT NOT NULL, verbosity INTEGER NOT NULL, "
            "category TEXT NOT NULL, client TEXT NOT NULL, "
            "message TEXT NOT NULL, fields TEXT NOT NULL)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS events_epoch "
            "ON events(epoch_ms, id)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS events_source "
            "ON events(source, epoch_ms, id)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS events_level "
            "ON events(level, epoch_ms, id)")
    _fix_file_mode(_db_path())
    return conn


def _delete_db_unlocked():
    for path in _storage_paths()[:4]:
        try:
            os.unlink(path)
        except OSError:
            pass


def _iso(epoch_ms):
    sec, ms = divmod(int(epoch_ms), 1000)
    offset = time.strftime("%z", time.localtime(sec))
    offset = offset[:3] + ":" + offset[3:]
    return time.strftime("%Y-%m-%dT%H:%M:%S",
                         time.localtime(sec)) + \
        ".%03d%s" % (ms, offset)


def sanitize_message(message):
    """Nettoyage serveur : une ligne courte, sans identifiant."""
    text = _CONTROL_RE.sub(" ", str(message or ""))
    text = _URL_RE.sub(lambda m: _sanitize_url(m.group(0)), text)
    text = _SECRET_KV_RE.sub(r"\1=[masqué]", text)
    text = _SSID_RE.sub(r"\1=[masqué]", text)
    text = _SSID_PHRASE_RE.sub(r"\1 [masqué]", text)
    text = _HOST_RE.sub(r"\1=[masqué]", text)
    text = _EMAIL_RE.sub("[email]", text)
    text = _MAC_RE.sub("[mac]", text)
    text = _IPV4_RE.sub("[ip]", text)
    text = _IPV6_RE.sub("[ip]", text)
    text = _FILE_RE.sub("[fichier]", text)
    text = _LONG_TOKEN_RE.sub("[jeton]", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:500]


def _sanitize_url(url):
    match = re.match(r"(https?)://[^/\s\"'<>]+(/[^\s\"'<>]*)?",
                     url, re.I)
    if not match:
        return "[url]"
    path = (match.group(2) or "/").split("?", 1)[0].split("#", 1)[0]
    return match.group(1).lower() + "://[hôte]" + path[:160]


def _clean_word(value, default, maximum=64):
    text = re.sub(r"[^A-Za-z0-9_.@+-]+", "-",
                  str(value or "")).strip("-")
    return (text or default)[:maximum]


def _clean_fields(fields):
    if not isinstance(fields, dict):
        return {}
    clean = {}
    for key, value in list(fields.items())[:24]:
        key = _clean_word(key, "", 48)
        if not key:
            continue
        if isinstance(value, bool) or value is None:
            clean[key] = value
        elif isinstance(value, (int, float)):
            clean[key] = value
        else:
            clean[key] = sanitize_message(value)[:160]
    encoded = json.dumps(clean, ensure_ascii=False,
                         sort_keys=True)
    while len(encoded) > 1200 and clean:
        clean.popitem()
        encoded = json.dumps(clean, ensure_ascii=False,
                             sort_keys=True)
    return clean


def _event(epoch_ms, source, level, verbosity, category, message,
           unit="", client="", fields=None):
    return {
        "epoch_ms": int(epoch_ms),
        "source": source if source in SOURCES else "debug",
        "unit": _clean_word(unit, "", 80),
        "level": level if level in LEVELS else "info",
        "verbosity": normalize_verbosity(verbosity),
        "category": _clean_word(category, "event", 48),
        "client": _clean_word(client, "", 16),
        "message": sanitize_message(message),
        "fields": _clean_fields(fields),
    }


def _prune_unlocked(conn, state):
    """Rotation bornee : anciens evenements d'abord.

    Les marques de session et de l'instant T sont conservees tant
    que possible, car elles servent de reperes a l'observation
    synchronisee. La base ne depasse ni le nombre d'evenements ni
    le plafond d'octets ; au besoin, on supprime par lots de 5 %
    puis on rend les pages a la memoire volatile.
    """
    count = conn.execute(
        "SELECT COUNT(*) FROM events").fetchone()[0]
    excess = count - max_events()
    if excess > 0:
        delete = excess + max(10, max_events() // 20)
        conn.execute(
            "DELETE FROM events WHERE id IN ("
            "SELECT id FROM events "
            "WHERE category NOT IN ('session', 'marker') "
            "ORDER BY epoch_ms, id LIMIT ?)", (delete,))
        state["truncated"] = True
    # Le WAL est borne par journal_size_limit et checkpoint ; si
    # le total approche le plafond, rotation plus franche.
    for _ in range(4):
        if _storage_bytes() <= int(max_bytes() * 0.92):
            break
        count = conn.execute(
            "SELECT COUNT(*) FROM events").fetchone()[0]
        if count <= 10:
            break
        delete = max(10, count // 10)
        conn.execute(
            "DELETE FROM events WHERE id IN ("
            "SELECT id FROM events "
            "WHERE category NOT IN ('session', 'marker') "
            "ORDER BY epoch_ms, id LIMIT ?)", (delete,))
        state["truncated"] = True
        conn.execute("PRAGMA incremental_vacuum(64)")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def _insert_events_unlocked(state, events):
    """Insere sous plafond de debit global, retourne (ok, ecartes)."""
    events = [e for e in events if e.get("message")]
    if not events:
        return 0, 0
    now = int(time.time())
    if now - int(state.get("rate_window_start") or 0) >= 60:
        state["rate_window_start"] = now
        state["rate_count"] = 0
    cap = max_events_per_min()
    normal_cap = int(cap * 0.95)
    accepted = []
    dropped = 0
    for event in sorted(events, key=lambda e: e["epoch_ms"]):
        urgent = event["level"] in ("warning", "error") or \
            event["category"] in ("session", "marker")
        limit = cap if urgent else normal_cap
        if int(state.get("rate_count") or 0) >= limit:
            dropped += 1
            continue
        state["rate_count"] = int(state.get("rate_count") or 0) + 1
        accepted.append(event)
    if dropped:
        state["dropped_events"] = int(
            state.get("dropped_events") or 0) + dropped
        state["truncated"] = True
    if not accepted:
        return 0, dropped
    conn = _connect(create=True)
    try:
        started_ms = int(state.get("started_at") or now) * 1000
        conn.execute("BEGIN IMMEDIATE")
        conn.executemany(
            "INSERT INTO events (epoch_ms, elapsed_ms, source, "
            "unit, level, verbosity, category, client, message, "
            "fields) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(e["epoch_ms"], e["epoch_ms"] - started_ms,
              e["source"], e["unit"], e["level"], e["verbosity"],
              e["category"], e["client"], e["message"],
              json.dumps(e["fields"], ensure_ascii=False,
                         sort_keys=True))
             for e in accepted])
        _prune_unlocked(conn, state)
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()
        for path in _storage_paths()[:4]:
            if os.path.exists(path):
                _fix_file_mode(path)
    return len(accepted), dropped


def _system_event(state, message, epoch=None, category="session",
                  level="info", fields=None):
    epoch_ms = int((time.time() if epoch is None else epoch) * 1000)
    return _event(epoch_ms, "debug", level, 1, category, message,
                  fields=fields)


def _expire_unlocked(state, now=None):
    """Arret automatique et expiration du journal conserve."""
    now = time.time() if now is None else now
    changed = False
    if state.get("active") and state.get("expires_at") \
            and now >= state["expires_at"]:
        state["active"] = False
        state["stopped_at"] = int(state["expires_at"])
        state["accepting_until"] = int(
            state["expires_at"] + stop_grace_sec())
        state["collector"]["finalized"] = False
        _insert_events_unlocked(state, [_system_event(
            state,
            "arrêt automatique après %d s" % max_duration_sec(),
            state["expires_at"])])
        changed = True
    if not state.get("active") and state.get("stopped_at") \
            and now >= state["stopped_at"] + retention_sec():
        _delete_db_unlocked()
        verbosity = state.get("verbosity", default_verbosity())
        state.clear()
        state.update(_default_state())
        state["verbosity"] = verbosity
        changed = True
    if changed:
        _save_state_unlocked(state)
    return state


def _public_from_state(state):
    return {
        "active": bool(state.get("active")),
        "session_id": state.get("session_id")
        if state.get("active") else None,
        "verbosity": state.get("verbosity", default_verbosity()),
        "verbosity_label": VERBOSITY_LABELS[
            state.get("verbosity", default_verbosity())],
        "started_at": state.get("started_at"),
        "expires_at": state.get("expires_at")
        if state.get("active") else None,
        "max_duration_sec": max_duration_sec(),
    }


def public_state():
    with _locked() as present:
        if not present:
            return _public_from_state(_default_state())
        state = _expire_unlocked(_load_state_unlocked())
        return _public_from_state(state)


def _counts_unlocked():
    counts = {source: 0 for source in SOURCES}
    conn = _connect(create=False)
    if conn is None:
        return counts, 0
    try:
        total = 0
        for row in conn.execute(
                "SELECT source, COUNT(*) AS n FROM events "
                "GROUP BY source"):
            counts[row["source"]] = row["n"]
            total += row["n"]
        return counts, total
    except sqlite3.Error:
        return counts, 0
    finally:
        conn.close()


def admin_state():
    with _locked() as present:
        if not present:
            state = _default_state()
            counts, total = {s: 0 for s in SOURCES}, 0
        else:
            state = _expire_unlocked(_load_state_unlocked())
            counts, total = _counts_unlocked()
        result = _public_from_state(state)
        collector = state.get("collector") or {}
        result.update({
            "stopped_at": state.get("stopped_at"),
            "journal_bytes": _storage_bytes() if present else 0,
            "journal_lines": total,
            "journal_max_bytes": max_bytes(),
            "journal_max_events": max_events(),
            "max_events_per_min": max_events_per_min(),
            "context_sec": context_sec(),
            "retention_sec": retention_sec(),
            "truncated": bool(state.get("truncated")),
            "dropped_events": int(state.get("dropped_events") or 0),
            "clients": len(state.get("clients") or {}),
            "counts_by_source": counts,
            "marker_epoch_ms": state.get("marker_epoch_ms"),
            "collector": {
                "polls": int(collector.get("polls") or 0),
                "snapshots": int(collector.get("snapshots") or 0),
                "subprocess_ms": int(
                    collector.get("subprocess_ms") or 0),
                "cpu_ms": int(collector.get("cpu_ms") or 0),
                "last_duration_ms": int(
                    collector.get("last_duration_ms") or 0),
                "finalized": bool(collector.get("finalized", True)),
            },
        })
        return result


def start(verbosity):
    """Nouveau depart : ancienne base effacee, session bornee."""
    verbosity = normalize_verbosity(verbosity, default_verbosity())
    now = int(time.time())
    with _locked(create=True):
        _delete_db_unlocked()
        state = _default_state()
        state.update({
            "active": True,
            "session_id": secrets.token_hex(6),
            "verbosity": verbosity,
            "started_at": now,
            "expires_at": now + max_duration_sec(),
            "accepting_until": None,
            "rate_window_start": now,
        })
        state["collector"]["finalized"] = False
        conn = _connect(create=True)
        conn.close()
        _insert_events_unlocked(state, [
            _system_event(
                state,
                "enregistrement démarré, verbosité %s (%d), "
                "toutes sources synchronisées"
                % (VERBOSITY_LABELS[verbosity], verbosity), now,
                fields={
                    "max_bytes": max_bytes(),
                    "max_events": max_events(),
                    "max_events_per_min": max_events_per_min(),
                    "max_duration_sec": max_duration_sec(),
                    "context_sec": context_sec(),
                    "storage": "sqlite tmpfs /run",
                }),
            _system_event(
                state,
                "vie privée : aucune capture de paquets, ni IP, "
                "ni MAC, ni SSID, ni mot de passe, ni jeton, "
                "ni SDP, ni candidat ICE, ni nom de fichier "
                "démo, ni nom d'écran Cast", now),
            _system_event(
                state,
                "plafonds durs : %.1f Mio en mémoire volatile, "
                "%d événements, %d événements/min, arrêt "
                "automatique après %s, rien sur la carte SD"
                % (max_bytes() / 1048576.0, max_events(),
                   max_events_per_min(),
                   _duration(max_duration_sec())), now),
        ])
        _save_state_unlocked(state)
        return _public_from_state(state)


def _duration(seconds):
    seconds = max(0, int(seconds or 0))
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return "%d h %02d min" % (hours, minutes)
    if minutes:
        return "%d min %02d s" % (minutes, sec)
    return "%d s" % sec


def stop():
    now = int(time.time())
    with _locked() as present:
        if not present:
            return _public_from_state(_default_state())
        state = _expire_unlocked(_load_state_unlocked(), now)
        if state.get("active"):
            state["active"] = False
            state["stopped_at"] = now
            state["accepting_until"] = now + stop_grace_sec()
            state["collector"]["finalized"] = False
            _insert_events_unlocked(state, [_system_event(
                state,
                "enregistrement arrêté par l'opérateur ; "
                "derniers lots et journaux acceptés %d s"
                % stop_grace_sec(), now)])
            _save_state_unlocked(state)
        return _public_from_state(state)


def set_verbosity(verbosity):
    verbosity = normalize_verbosity(verbosity, default_verbosity())
    now = int(time.time())
    with _locked(create=True):
        state = _expire_unlocked(_load_state_unlocked(), now)
        old = state.get("verbosity")
        state["verbosity"] = verbosity
        if state.get("active") and old != verbosity:
            _insert_events_unlocked(state, [_system_event(
                state, "verbosité %s (%d)"
                % (VERBOSITY_LABELS[verbosity], verbosity), now,
                category="verbosity")])
        _save_state_unlocked(state)
        return _public_from_state(state)


def mark():
    """Instant T operateur, repere commun a toutes les sources."""
    now_ms = int(time.time() * 1000)
    with _locked() as present:
        if not present:
            return None
        state = _expire_unlocked(_load_state_unlocked())
        if not state.get("active"):
            return None
        state["marker_epoch_ms"] = now_ms
        _insert_events_unlocked(state, [_event(
            now_ms, "debug", "warning", 1, "marker",
            "instant T marqué par l'opérateur")])
        _save_state_unlocked(state)
        return now_ms


def clear():
    now = int(time.time())
    with _locked() as present:
        if not present:
            return _public_from_state(_default_state())
        state = _expire_unlocked(_load_state_unlocked(), now)
        verbosity = state.get("verbosity", default_verbosity())
        if state.get("active"):
            _delete_db_unlocked()
            conn = _connect(create=True)
            conn.close()
            state["truncated"] = False
            state["dropped_events"] = 0
            state["clients"] = {}
            state["marker_epoch_ms"] = None
            state["rate_window_start"] = now
            state["rate_count"] = 0
            collector = state["collector"]
            collector.update({
                "service_cursor": None,
                "system_cursor": None,
                "last_journal_at": 0,
                "last_snapshot_at": 0,
                "finalized": False,
                "errors_seen": [],
            })
            _insert_events_unlocked(state, [_system_event(
                state, "journal effacé pendant l'enregistrement",
                now)])
        else:
            _delete_db_unlocked()
            state = _default_state()
            state["verbosity"] = verbosity
        _save_state_unlocked(state)
        return _public_from_state(state)


def append_batch(session_id, client_id, events):
    """Valide et ajoute un lot navigateur.

    Retourne (code_http, resultat). Les doublons de sequence sont
    ignores. L'horodatage serveur du lot sert d'horloge commune ;
    l'ecart relatif entre evenements du lot est conserve.
    """
    now = time.time()
    if not isinstance(client_id, str) \
            or not _CLIENT_RE.fullmatch(client_id):
        return 400, {"error": "client invalide"}
    if not isinstance(events, list) \
            or len(events) > batch_max_events():
        return 400, {"error": "lot invalide"}
    with _locked() as present:
        if not present:
            result = _public_from_state(_default_state())
            result.update({"accepted": 0, "error": "session fermée"})
            return 409, result
        state = _expire_unlocked(_load_state_unlocked(), now)
        accepting = bool(state.get("active")) or (
            state.get("accepting_until")
            and now <= state["accepting_until"])
        if not accepting or session_id != state.get("session_id"):
            result = _public_from_state(state)
            result.update({"accepted": 0, "error": "session fermée"})
            return 409, result
        clients = state.setdefault("clients", {})
        client = clients.get(client_id)
        if client is None:
            if len(clients) >= 32:
                state["dropped_events"] = int(
                    state.get("dropped_events") or 0) + len(events)
                _save_state_unlocked(state)
                result = _public_from_state(state)
                result.update({"accepted": 0,
                               "error": "trop de navigateurs"})
                return 429, result
            client = {"last_seq": 0, "last_batch_at": 0}
            clients[client_id] = client
        if now - float(client.get("last_batch_at") or 0) < 0.4:
            result = _public_from_state(state)
            result.update({"accepted": 0, "error": "lot trop rapide"})
            return 429, result
        client["last_batch_at"] = now
        verbosity = state.get("verbosity", default_verbosity())
        parsed = []
        dropped = 0
        last_seq = int(client.get("last_seq") or 0)
        for event in events:
            if not isinstance(event, dict):
                dropped += 1
                continue
            try:
                seq = int(event.get("seq"))
                level = int(event.get("level"))
                t_ms = int(event.get("t_ms"))
            except (TypeError, ValueError):
                dropped += 1
                continue
            if seq <= last_seq:
                continue
            last_seq = max(last_seq, seq)
            if level < 1 or level > verbosity:
                dropped += 1
                continue
            kind = str(event.get("kind") or "info").lower()
            if kind not in _KINDS:
                kind = "info"
            message = sanitize_message(event.get("message"))
            if not message:
                dropped += 1
                continue
            t_ms = max(0, min(t_ms, 7 * 24 * 3600 * 1000))
            parsed.append((seq, level, kind, message, t_ms))
        client["last_seq"] = last_seq
        receipt_ms = int(now * 1000)
        newest_t = max([item[4] for item in parsed], default=0)
        earliest_ms = int(state.get("started_at") or now) * 1000 \
            - context_sec() * 1000
        records = []
        for seq, level, kind, message, t_ms in parsed:
            epoch_ms = receipt_ms - max(0, newest_t - t_ms)
            epoch_ms = max(earliest_ms,
                           min(epoch_ms, receipt_ms + 1000))
            level_name = "error" if kind == "error" else \
                "warning" if kind in ("warn", "warning") else \
                "debug" if level >= 3 else "info"
            records.append(_event(
                epoch_ms, "browser", level_name, level, kind,
                message, unit="spectateur",
                client=client_id[:8],
                fields={"seq": seq, "page_t_ms": t_ms}))
        accepted, rate_dropped = _insert_events_unlocked(
            state, records)
        dropped += rate_dropped
        if dropped and not rate_dropped:
            state["dropped_events"] = int(
                state.get("dropped_events") or 0) + dropped
        _save_state_unlocked(state)
        result = _public_from_state(state)
        result.update({"accepted": accepted, "dropped": dropped})
        return 200, result


def _row_event(row, session_id):
    try:
        fields = json.loads(row["fields"] or "{}")
    except Exception:
        fields = {}
    return {
        "schema": 1,
        "ts": _iso(row["epoch_ms"]),
        "epoch_ms": row["epoch_ms"],
        "elapsed_ms": row["elapsed_ms"],
        "session": session_id,
        "source": row["source"],
        "unit": row["unit"],
        "level": row["level"],
        "verbosity": row["verbosity"],
        "category": row["category"],
        "client": row["client"],
        "message": row["message"],
        "fields": fields,
    }


def query_events(source="", level="", search="",
                 around_marker=False, window_sec=30, limit=300):
    """Vue synchronisee filtree, chronologique, bornee."""
    limit = max(1, min(int(limit or 300), 500))
    window_sec = max(5, min(int(window_sec or 30), 300))
    with _locked() as present:
        if not present:
            return {"total": 0, "events": [],
                    "marker_epoch_ms": None}
        state = _expire_unlocked(_load_state_unlocked())
        conn = _connect(create=False)
        if conn is None:
            return {"total": 0, "events": [],
                    "marker_epoch_ms": state.get("marker_epoch_ms")}
        clauses = []
        params = []
        if source in SOURCES:
            clauses.append("source = ?")
            params.append(source)
        if level in LEVELS:
            clauses.append("level = ?")
            params.append(level)
        if search:
            clauses.append(
                "(message LIKE ? ESCAPE '\\' OR unit LIKE ? "
                "ESCAPE '\\' OR category LIKE ? ESCAPE '\\')")
            pattern = "%" + str(search)[:80].replace(
                "\\", "\\\\").replace("%", "\\%").replace(
                    "_", "\\_") + "%"
            params.extend([pattern, pattern, pattern])
        marker = state.get("marker_epoch_ms")
        if around_marker and marker:
            clauses.append("epoch_ms BETWEEN ? AND ?")
            params.extend([marker - window_sec * 1000,
                           marker + window_sec * 1000])
        where = (" WHERE " + " AND ".join(clauses)) if clauses \
            else ""
        try:
            total = conn.execute(
                "SELECT COUNT(*) FROM events" + where,
                params).fetchone()[0]
            if around_marker and marker:
                rows = conn.execute(
                    "SELECT * FROM events" + where +
                    " ORDER BY epoch_ms, id LIMIT ?",
                    params + [limit]).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM events" + where +
                    " ORDER BY epoch_ms DESC, id DESC LIMIT ?",
                    params + [limit]).fetchall()
                rows.reverse()
        finally:
            conn.close()
        return {
            "total": total,
            "events": [_row_event(row, state.get("session_id"))
                       for row in rows],
            "marker_epoch_ms": marker,
        }


def format_event(event):
    elapsed = event["elapsed_ms"] / 1000.0
    who = event["source"]
    if event.get("unit"):
        who += "/" + event["unit"]
    if event.get("client"):
        who += "/" + event["client"]
    line = "%s %+0.3fs [%s] %s %s %s" % (
        event["ts"], elapsed, who, event["level"].upper(),
        event["category"], event["message"])
    if event.get("fields"):
        line += " " + json.dumps(
            event["fields"], ensure_ascii=False, sort_keys=True)
    return line[:1200]


def read_journal(tail_bytes=65536, **filters):
    """Texte synchronise, ou seulement sa fin pour l'admin."""
    result = query_events(limit=500, **filters)
    lines = [format_event(event) for event in result["events"]]
    text = "\n".join(lines)
    if text:
        text += "\n"
    tail_bytes = max(1024, min(int(tail_bytes), max_bytes()))
    encoded = text.encode("utf-8", "replace")
    if len(encoded) > tail_bytes:
        encoded = encoded[-tail_bytes:].split(b"\n", 1)[-1]
        return ("[début non affiché : filtres ou téléchargement "
                "pour la vue complète]\n"
                + encoded.decode("utf-8", "replace"))
    return text


def export_ndjson():
    """Format standard : un objet JSON par ligne, schema 1."""
    with _locked() as present:
        if not present:
            return ""
        state = _expire_unlocked(_load_state_unlocked())
        conn = _connect(create=False)
        if conn is None:
            return ""
        try:
            rows = conn.execute(
                "SELECT * FROM events ORDER BY epoch_ms, id "
                "LIMIT ?", (max_events(),)).fetchall()
        finally:
            conn.close()
        return "".join(
            json.dumps(_row_event(row, state.get("session_id")),
                       ensure_ascii=False, sort_keys=True) + "\n"
            for row in rows)


def export_text():
    with _locked() as present:
        if not present:
            return ""
        state = _expire_unlocked(_load_state_unlocked())
        conn = _connect(create=False)
        if conn is None:
            return ""
        try:
            rows = conn.execute(
                "SELECT * FROM events ORDER BY epoch_ms, id "
                "LIMIT ?", (max_events(),)).fetchall()
        finally:
            conn.close()
        return "".join(
            format_event(_row_event(row, state.get("session_id")))
            + "\n" for row in rows)


# ------------------------------------------------------------------
# Collecteur basse priorite : journal systemd et instantanes.
# ------------------------------------------------------------------

def _run_low(command, timeout=2.0):
    """Lecture externe courte, priorite CPU/disque minimale."""
    started = time.monotonic()
    prefix = []
    if shutil.which("nice"):
        prefix += ["nice", "-n", "10"]
    if shutil.which("ionice"):
        prefix += ["ionice", "-c", "3"]
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    try:
        result = subprocess.run(
            prefix + command, capture_output=True, text=True,
            timeout=timeout, env=env)
        output = (result.stdout or "")[:131072]
        return result.returncode, output, int(
            (time.monotonic() - started) * 1000), ""
    except Exception as exc:
        return 1, "", int((time.monotonic() - started) * 1000), \
            type(exc).__name__


def _priority_level(priority):
    try:
        priority = int(priority)
    except (TypeError, ValueError):
        priority = 6
    if priority <= 3:
        return "error", 1
    if priority == 4:
        return "warning", 1
    if priority <= 6:
        return "info", 2
    return "debug", 3


def _journal_events(kind, state, verbosity):
    """Lit le journal systemd par curseur, jamais en continu.

    Au premier passage, on reprend seulement le contexte borne
    avant le depart. Ensuite, chaque lecture est bornee en lignes,
    en temps et en priorite ; le curseur evite les doublons.
    """
    collector = state["collector"]
    cursor = collector.get(kind + "_cursor")
    priority = _JOURNAL_PRIORITY[verbosity]
    if kind == "system":
        # Systeme : avertissements et erreurs, sauf en tres
        # detaille ou les informations systeme sont utiles.
        priority = 6 if verbosity >= 3 else 4
    command = ["journalctl", "--no-pager", "-o", "json",
               "-n", "200", "-p", str(priority)]
    if kind == "service":
        for unit in SERVICE_UNITS:
            command += ["-u", unit]
    if cursor:
        command += ["--after-cursor=" + cursor]
    else:
        since = int(state.get("started_at") or time.time()) \
            - context_sec()
        command += ["--since=@" + str(since)]
    code, output, elapsed_ms, error = _run_low(command, timeout=3)
    events = []
    new_cursor = cursor
    if code != 0:
        return events, new_cursor, elapsed_ms, \
            error or "journalctl"
    for line in output.splitlines()[:200]:
        try:
            item = json.loads(line)
        except Exception:
            continue
        new_cursor = item.get("__CURSOR") or new_cursor
        unit = item.get("_SYSTEMD_UNIT") or \
            item.get("SYSLOG_IDENTIFIER") or item.get("_COMM") or ""
        if kind == "system" and str(unit).startswith("droneviewer"):
            continue
        message = item.get("MESSAGE") or ""
        if isinstance(message, list):
            try:
                message = bytes(message).decode("utf-8", "replace")
            except Exception:
                message = ""
        level, event_verbosity = _priority_level(
            item.get("PRIORITY"))
        if event_verbosity > verbosity:
            continue
        try:
            epoch_ms = int(item.get("__REALTIME_TIMESTAMP")) // 1000
        except Exception:
            epoch_ms = int(time.time() * 1000)
        source = "service" if kind == "service" else "system"
        clean_unit = str(unit).replace(".service", "")
        events.append(_event(
            epoch_ms, source, level, event_verbosity, "journal",
            message, unit=clean_unit,
            fields={"priority": item.get("PRIORITY")}))
    return events, new_cursor, elapsed_ms, ""


def _read_text(path):
    try:
        with open(path) as f:
            return f.read(65536)
    except OSError:
        return ""


def _system_snapshot(state):
    fields = {}
    load = _read_text("/proc/loadavg").split()
    if len(load) >= 3:
        fields["load1"] = float(load[0])
        fields["load5"] = float(load[1])
        fields["load15"] = float(load[2])
    mem = {}
    for line in _read_text("/proc/meminfo").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] in (
                "MemTotal:", "MemAvailable:", "SwapFree:"):
            mem[parts[0][:-1]] = int(parts[1])
    if mem.get("MemTotal"):
        fields["mem_available_mib"] = round(
            mem.get("MemAvailable", 0) / 1024)
        fields["mem_used_pct"] = round(
            100 * (1 - mem.get("MemAvailable", 0)
                   / mem["MemTotal"]), 1)
    cpu = _read_text("/proc/stat").splitlines()
    if cpu and cpu[0].startswith("cpu "):
        values = [int(v) for v in cpu[0].split()[1:]]
        total = sum(values)
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        prev = state["collector"].get("prev_cpu")
        if prev and total > prev[0]:
            fields["cpu_busy_pct"] = round(
                100 * (1 - (idle - prev[1]) / (total - prev[0])),
                1)
        state["collector"]["prev_cpu"] = [total, idle]
    temps = []
    thermal = "/sys/class/thermal"
    try:
        for name in os.listdir(thermal):
            if name.startswith("thermal_zone"):
                raw = _read_text(os.path.join(
                    thermal, name, "temp")).strip()
                if raw.isdigit():
                    temps.append(int(raw) / 1000)
    except OSError:
        pass
    if temps:
        fields["temp_c"] = round(max(temps), 1)
    try:
        usage = os.statvfs("/")
        fields["root_free_mib"] = round(
            usage.f_bavail * usage.f_frsize / 1048576)
    except OSError:
        pass
    # Activite d'ecriture SD observee, sans y ecrire : compteur
    # noyau seulement, utile pour prouver l'absence d'emballement.
    for line in _read_text("/proc/diskstats").splitlines():
        parts = line.split()
        if len(parts) >= 10 and re.fullmatch(
                r"mmcblk\d+", parts[2]):
            written = int(parts[9])
            prev = state["collector"].get(
                "prev_sd_write_sectors")
            if prev is not None and written >= prev:
                fields["sd_write_kib_delta"] = round(
                    (written - prev) * 512 / 1024)
            state["collector"]["prev_sd_write_sectors"] = written
            break
    collector = state["collector"]
    fields["debug_db_kib"] = round(_storage_bytes() / 1024)
    fields["collector_cpu_ms"] = int(collector.get("cpu_ms") or 0)
    fields["collector_subprocess_ms"] = int(
        collector.get("subprocess_ms") or 0)
    message = "instantané système " + " ".join(
        "%s=%s" % item for item in sorted(fields.items()))
    return _event(int(time.time() * 1000), "system", "info",
                  1, "snapshot", message, unit="carte",
                  fields=fields), 0, ""


def _service_snapshot():
    command = ["systemctl", "show", "--no-pager",
               "--property=Id,ActiveState,SubState,Result,"
               "NRestarts,MemoryCurrent"] + list(SERVICE_UNITS)
    code, output, elapsed_ms, error = _run_low(command, timeout=2)
    if code != 0:
        return None, elapsed_ms, error or "systemctl"
    units = []
    current = {}
    for line in output.splitlines() + [""]:
        if not line.strip():
            if current.get("Id"):
                units.append(current)
            current = {}
        elif "=" in line:
            key, value = line.split("=", 1)
            current[key] = value
    active = [u for u in units if u.get("ActiveState") == "active"]
    inactive = [u.get("Id", "").replace(".service", "")
                for u in units if u.get("ActiveState") != "active"]
    restarts = sum(int(u.get("NRestarts") or 0) for u in units)
    memory = 0
    for unit in units:
        try:
            memory += int(unit.get("MemoryCurrent") or 0)
        except ValueError:
            pass
    fields = {
        "active": len(active),
        "total": len(units),
        "inactive": ",".join(inactive[:12]),
        "restarts": restarts,
        "memory_mib": round(memory / 1048576),
    }
    message = ("instantané services actifs=%d/%d inactifs=%s "
               "redémarrages=%d mémoire_mio=%d"
               % (len(active), len(units),
                  fields["inactive"] or "aucun", restarts,
                  fields["memory_mib"]))
    return _event(int(time.time() * 1000), "service", "info",
                  1, "snapshot", message, unit="droneviewer",
                  fields=fields), elapsed_ms, ""


def _network_snapshot(state, verbosity):
    fields = {}
    subprocess_ms = 0
    errors = []
    board = {}
    try:
        with open(_run_dir() + "/state.json") as f:
            board = json.load(f)
    except Exception:
        pass
    fields["mode"] = board.get("mode") or "inconnu"
    fields["stream_active"] = bool(board.get("stream_active"))
    fields["ap_clients"] = board.get("ap_clients")
    fields["ap_channel"] = board.get("ap_channel")
    uplink = board.get("uplink") or {}
    fields["uplink_attached"] = bool(uplink.get("attached"))
    fields["video_engine"] = board.get("video_engine")

    # Compteurs d'interface depuis /sys : aucune lecture de trafic.
    prev_net = state["collector"].setdefault("prev_net", {})
    now = time.time()
    interfaces = []
    try:
        names = sorted(os.listdir("/sys/class/net"))
    except OSError:
        names = []
    for name in names:
        if not name.startswith("wlan"):
            continue
        base = "/sys/class/net/%s/statistics/" % name
        counters = {}
        for key in ("rx_bytes", "tx_bytes", "rx_errors",
                    "tx_errors", "rx_dropped", "tx_dropped"):
            raw = _read_text(base + key).strip()
            counters[key] = int(raw) if raw.isdigit() else 0
        prev = prev_net.get(name)
        rates = {}
        if prev and now > prev.get("at", now):
            delta_t = now - prev["at"]
            rates["rx_kbit_s"] = round(
                max(0, counters["rx_bytes"] - prev["rx_bytes"])
                * 8 / delta_t / 1000)
            rates["tx_kbit_s"] = round(
                max(0, counters["tx_bytes"] - prev["tx_bytes"])
                * 8 / delta_t / 1000)
        prev_net[name] = dict(counters, at=now)
        interfaces.append(name)
        prefix = name.replace("-", "_")
        fields[prefix + "_rx_kib"] = round(
            counters["rx_bytes"] / 1024)
        fields[prefix + "_tx_kib"] = round(
            counters["tx_bytes"] / 1024)
        fields[prefix + "_errors"] = counters["rx_errors"] + \
            counters["tx_errors"]
        fields[prefix + "_dropped"] = counters["rx_dropped"] + \
            counters["tx_dropped"]
        fields.update({prefix + "_" + k: v
                       for k, v in rates.items()})
    fields["interfaces"] = ",".join(interfaces)

    # Wi-Fi : type, canal, nombre de stations, signal. Jamais
    # SSID ni adresse MAC de station.
    code, output, elapsed_ms, error = _run_low(
        ["iw", "dev"], timeout=2)
    subprocess_ms += elapsed_ms
    if code == 0:
        current = None
        wifi = {}
        for line in output.splitlines():
            stripped = line.strip()
            if stripped.startswith("Interface "):
                current = stripped.split(None, 1)[1]
                wifi[current] = {}
            elif current and stripped.startswith("type "):
                wifi[current]["type"] = stripped.split(None, 1)[1]
            elif current and stripped.startswith("channel "):
                match = re.search(r"channel\s+(\d+)", stripped)
                if match:
                    wifi[current]["channel"] = int(match.group(1))
        for name, info in list(wifi.items())[:4]:
            prefix = name.replace("-", "_")
            fields[prefix + "_type"] = info.get("type")
            fields[prefix + "_channel"] = info.get("channel")
            if info.get("type") == "AP":
                code2, out2, ms2, _ = _run_low(
                    ["iw", "dev", name, "station", "dump"],
                    timeout=2)
                subprocess_ms += ms2
                if code2 == 0:
                    fields[prefix + "_stations"] = out2.count(
                        "\nStation ") + (
                            1 if out2.startswith("Station ") else 0)
            elif info.get("type") == "managed":
                code2, out2, ms2, _ = _run_low(
                    ["iw", "dev", name, "link"], timeout=2)
                subprocess_ms += ms2
                if code2 == 0:
                    match = re.search(r"signal:\s*(-?\d+)\s*dBm",
                                      out2)
                    if match:
                        fields[prefix + "_signal_dbm"] = int(
                            match.group(1))
                    match = re.search(
                        r"rx bitrate:\s*([0-9.]+)\s*MBit/s", out2)
                    if match:
                        fields[prefix + "_rx_mbit_s"] = float(
                            match.group(1))
                    match = re.search(
                        r"tx bitrate:\s*([0-9.]+)\s*MBit/s", out2)
                    if match:
                        fields[prefix + "_tx_mbit_s"] = float(
                            match.group(1))
    elif error:
        errors.append(error)

    # Sockets : resume ss, equivalent netstat. Aucune adresse
    # distante, aucun contenu. En tres detaille, ports locaux en
    # ecoute et processus seulement.
    code, output, elapsed_ms, error = _run_low(
        ["ss", "-s"], timeout=2)
    subprocess_ms += elapsed_ms
    if code == 0:
        for line in output.splitlines():
            match = re.match(r"\s*(TCP|UDP|RAW):\s+(\d+)", line)
            if match:
                fields["sockets_" + match.group(1).lower()] = int(
                    match.group(2))
            match = re.search(r"estab\s+(\d+).*timewait\s+(\d+)",
                              line)
            if match:
                fields["tcp_established"] = int(match.group(1))
                fields["tcp_timewait"] = int(match.group(2))
    elif error:
        errors.append(error)
    if verbosity >= 3:
        code, output, elapsed_ms, error = _run_low(
            ["ss", "-H", "-tlnup"], timeout=2)
        subprocess_ms += elapsed_ms
        if code == 0:
            listening = []
            for line in output.splitlines()[:80]:
                parts = line.split()
                if len(parts) < 5:
                    continue
                local = parts[4]
                port = local.rsplit(":", 1)[-1]
                process = ""
                match = re.search(r'users:\(\("([^"]+)"', line)
                if match:
                    process = match.group(1)
                if port.isdigit():
                    listening.append("%s:%s" % (process or "?",
                                                port))
            fields["listening"] = ",".join(sorted(set(listening))[:40])
        elif error:
            errors.append(error)

    fields = {k: v for k, v in fields.items() if v is not None}
    message = "instantané réseau " + " ".join(
        "%s=%s" % item for item in sorted(fields.items())
        if item[0] in ("mode", "stream_active", "ap_clients",
                       "ap_channel", "uplink_attached",
                       "tcp_established", "tcp_timewait"))
    return _event(int(time.time() * 1000), "network", "info",
                  1, "snapshot", message, unit="wifi",
                  fields=fields), subprocess_ms, \
        ",".join(errors)



def _bluetooth_snapshot(verbosity):
    """Etat Bluetooth resume, sans identite d'appareil.

    Seuls presence de l'adaptateur, alimentation, visibilite,
    appairage possible et nombres d'appareils connectes/appaires
    sont releves. Les sorties bluetoothctl contiennent adresses
    MAC et noms : elles sont comptees puis jetees, jamais stockees.
    """
    fields = {}
    subprocess_ms = 0
    errors = []
    code, output, elapsed_ms, error = _run_low(
        ["bluetoothctl", "show"], timeout=2)
    subprocess_ms += elapsed_ms
    if code == 0:
        fields["adapter_present"] = "Controller " in output
        for key, label in (("powered", "Powered"),
                           ("discoverable", "Discoverable"),
                           ("pairable", "Pairable")):
            match = re.search(r"^\s*%s:\s*(yes|no)\s*$" % label,
                              output, re.M)
            if match:
                fields[key] = match.group(1) == "yes"
    elif error:
        errors.append(error)
        fields["adapter_present"] = False
    for key, argument in (("connected", "Connected"),
                          ("paired", "Paired")):
        if key == "paired" and verbosity < 2:
            continue
        code, output, elapsed_ms, error = _run_low(
            ["bluetoothctl", "devices", argument], timeout=2)
        subprocess_ms += elapsed_ms
        if code == 0:
            fields[key + "_count"] = sum(
                1 for line in output.splitlines()
                if line.startswith("Device "))
        elif error:
            errors.append(error)
    message = "instantané Bluetooth " + " ".join(
        "%s=%s" % item for item in sorted(fields.items()))
    return _event(int(time.time() * 1000), "network", "info",
                  1, "bluetooth", message, unit="bluetooth",
                  fields=fields), subprocess_ms, ",".join(errors)


def collect_once(force=False):
    """Un passage collecteur, borne et mesuré.

    Les lectures externes se font hors verrou pour ne jamais
    bloquer les lots navigateurs ni l'administration. L'insertion
    revérifie la session : si l'operateur a arrete ou relance
    entre-temps, les donnees de l'ancienne session sont jetees.
    """
    started_wall = time.monotonic()
    started_cpu = time.thread_time()
    with _locked() as present:
        if not present:
            return False
        state = _expire_unlocked(_load_state_unlocked())
        collector = state["collector"]
        active = bool(state.get("active"))
        final = (not active and state.get("stopped_at")
                 and not collector.get("finalized", True))
        if not active and not final:
            return False
        verbosity = state["verbosity"]
        now = time.time()
        journal_due = force or final or now - float(
            collector.get("last_journal_at") or 0) >= \
            _JOURNAL_POLL_SEC[verbosity]
        snapshot_due = force or final or now - float(
            collector.get("last_snapshot_at") or 0) >= \
            _SNAPSHOT_SEC[verbosity]
        if not journal_due and not snapshot_due:
            return False
        if journal_due:
            collector["last_journal_at"] = now
        if snapshot_due:
            collector["last_snapshot_at"] = now
        collector["polls"] = int(collector.get("polls") or 0) + 1
        session_id = state.get("session_id")
        snapshot_state = json.loads(json.dumps(state))
        _save_state_unlocked(state)

    events = []
    subprocess_ms = 0
    errors = []
    cursors = {}
    if journal_due:
        for kind in ("service", "system"):
            found, cursor, elapsed_ms, error = _journal_events(
                kind, snapshot_state, verbosity)
            events.extend(found)
            cursors[kind] = cursor
            subprocess_ms += elapsed_ms
            if error:
                errors.append(kind + ":" + error)
    if snapshot_due:
        event, elapsed_ms, error = _system_snapshot(snapshot_state)
        events.append(event)
        subprocess_ms += elapsed_ms
        if error:
            errors.append("system:" + error)
        event, elapsed_ms, error = _service_snapshot()
        if event:
            events.append(event)
        subprocess_ms += elapsed_ms
        if error:
            errors.append("service:" + error)
        event, elapsed_ms, error = _network_snapshot(
            snapshot_state, verbosity)
        events.append(event)
        subprocess_ms += elapsed_ms
        if error:
            errors.append("network:" + error)
        event, elapsed_ms, error = _bluetooth_snapshot(verbosity)
        events.append(event)
        subprocess_ms += elapsed_ms
        if error:
            errors.append("bluetooth:" + error)

    duration_ms = int((time.monotonic() - started_wall) * 1000)
    cpu_ms = int((time.thread_time() - started_cpu) * 1000)
    with _locked() as present:
        if not present:
            return False
        state = _expire_unlocked(_load_state_unlocked())
        if state.get("session_id") != session_id:
            return False
        collector = state["collector"]
        for kind, cursor in cursors.items():
            if cursor:
                collector[kind + "_cursor"] = cursor
        # Reprendre les deltas calcules hors verrou.
        for key in ("prev_cpu", "prev_net",
                    "prev_sd_write_sectors"):
            collector[key] = snapshot_state["collector"].get(key)
        if snapshot_due:
            collector["snapshots"] = int(
                collector.get("snapshots") or 0) + 1
        collector["subprocess_ms"] = int(
            collector.get("subprocess_ms") or 0) + subprocess_ms
        collector["cpu_ms"] = int(
            collector.get("cpu_ms") or 0) + cpu_ms
        collector["last_duration_ms"] = duration_ms
        seen = collector.setdefault("errors_seen", [])
        for error in errors:
            if error not in seen:
                seen.append(error)
                events.append(_event(
                    int(time.time() * 1000), "debug", "warning",
                    1, "collector",
                    "collecte %s indisponible, enregistrement "
                    "poursuivi sans elle" % error.split(":", 1)[0],
                    fields={"error": error}))
        if final:
            collector["finalized"] = True
            events.append(_system_event(
                state,
                "collecte finale terminée, journal conservé "
                "en mémoire volatile"))
        _insert_events_unlocked(state, events)
        _save_state_unlocked(state)
        return True


def _collector_loop():
    while True:
        try:
            collect_once()
        except Exception:
            # Le debug ne doit jamais perturber le metier : un
            # echec de collecte est absorbe, la session continue
            # avec les autres sources et l'arret automatique.
            pass
        time.sleep(1)


def start_collector():
    """Demarre le collecteur une seule fois, dans l'admin."""
    global _collector_thread
    with _collector_lock:
        if _collector_thread and _collector_thread.is_alive():
            return _collector_thread
        _collector_thread = threading.Thread(
            target=_collector_loop, daemon=True,
            name="debug-collector")
        _collector_thread.start()
        return _collector_thread
