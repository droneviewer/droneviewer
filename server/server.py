"""droneviewer-server : rendez-vous de vol publics, au format .ics.

Un opérateur droneviewer publie volontairement une session de vol
(pseudo, position, horaires) comme un rendez-vous : à l'avance ou
au dernier moment. Les spectateurs l'ajoutent à leur agenda via un
fichier iCalendar (.ics, RFC 5545) avec rappel, ou s'abonnent au
calendrier complet. Après la session, organisateur et invités se
notent mutuellement.

Principes :
- aucun compte : pseudos et jetons aléatoires, hachés en base ;
- chaque session a un identifiant unique UUIDv7 (RFC 9562),
  triable par date de création, qui sert aussi d'UID iCalendar ;
- l'historique est conservé et la liste publique paginée, mais
  une purge supprime emails et coordonnées précises 30 jours
  après la fin d'une session (voir /confidentialite) ;
- modération et sauvegarde de la base dans /admin, journalisées
  dans admin_actions ;
- bibliothèque standard uniquement, stockage SQLite.

Lancement local pour tester :

    python3 server.py            # port local : DV_SERVER_PORT

En hébergement WSGI (type alwaysdata), exposer `application`.
Variables d'environnement :
    DRONEVIEWER_SERVER_DB    chemin du fichier SQLite
    DRONEVIEWER_SERVER_PORT  port du lancement local (défaut 8899)
    DRONEVIEWER_SERVER_URL   URL publique de base, pour les liens
                             dans les .ics (sinon déduite de la requête)
"""
import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import smtplib
import tempfile
import urllib.parse
import urllib.request
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr

import dvconfig

CONF = dvconfig.CONF  # URL/parametres : config/droneviewer.conf

# ---------------------------------------------------------------- constantes

MAX_BODY_BYTES = dvconfig.get_int("DV_SERVER_MAX_BODY_BYTES", 4096)
MIN_DURATION_MIN = dvconfig.get_int("DV_SERVER_MIN_DURATION_MIN", 15)
MAX_DURATION_MIN = dvconfig.get_int("DV_SERVER_MAX_DURATION_MIN", 480)
DEFAULT_DURATION_MIN = dvconfig.get_int("DV_SERVER_DEFAULT_DURATION_MIN", 120)
MAX_FUTURE_DAYS = dvconfig.get_int("DV_SERVER_MAX_FUTURE_DAYS", 90)
RATE_LIMIT_PER_HOUR = dvconfig.get_int("DV_SERVER_RATE_LIMIT_PER_HOUR", 10)
APPROX_STEP_DEG = float(CONF.get("DV_SERVER_APPROX_STEP_DEG", "0.005"))
DEFAULT_REMINDER_MIN = dvconfig.get_int("DV_SERVER_DEFAULT_REMINDER_MIN", 30)
LIST_DEFAULT_LIMIT = dvconfig.get_int("DV_SERVER_LIST_DEFAULT_LIMIT", 100)
LIST_MAX_LIMIT = dvconfig.get_int("DV_SERVER_LIST_MAX_LIMIT", 500)

WARNING = (
    "Pseudo et position publics. Lieu dégagé et autorisé, jamais "
    "en zone urbanisée ni au-dessus du public, spectateurs à vos "
    "côtés. Sous votre responsabilité."
)

IMAGE_NOTICE = (
    "Droit à l'image : la scène peut être filmée ou enregistrée "
    "pendant la session. Si vous ne souhaitez pas apparaître, "
    "prévenez l'organisateur avant le vol, il s'arrangera avec "
    "vous — le but est de partager un bon moment, pas de gêner "
    "qui que ce soit."
)

SECURITY_HEADERS = [
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("Content-Security-Policy",
     "default-src 'none'; script-src 'self' 'unsafe-inline'; "
     "style-src 'unsafe-inline'; img-src 'self'; " 
     "connect-src 'self'; "
     "base-uri 'none'"),
]

UUID_RE = (r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-"
           r"[0-9a-f]{12}")


# ---------------------------------------------------------------- identifiants

def new_uuid7(now_ms=None):
    """UUIDv7 (RFC 9562) : horodatage ms + aléatoire.

    Unique sans coordination entre serveurs, triable par date de
    création, et directement utilisable comme UID iCalendar stable :
    si l'horaire change, l'agenda du participant met à jour le même
    rendez-vous au lieu d'en créer un second.
    """
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    raw = bytearray(secrets.token_bytes(16))
    raw[0:6] = now_ms.to_bytes(6, "big")
    raw[6] = (raw[6] & 0x0F) | 0x70   # version 7
    raw[8] = (raw[8] & 0x3F) | 0x80   # variante RFC 9562
    return str(uuid.UUID(bytes=bytes(raw)))


# ---------------------------------------------------------------- stockage

def connect(db_path):
    """Ouvre la base et crée les tables si besoin."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS sessions (
            id           TEXT PRIMARY KEY,
            pseudo       TEXT NOT NULL,
            lat          REAL NOT NULL,
            lon          REAL NOT NULL,
            precision    TEXT NOT NULL,
            duration_min INTEGER NOT NULL,
            created_at   INTEGER NOT NULL,
            starts_at    INTEGER NOT NULL,
            ends_at      INTEGER NOT NULL,
            ended_at     INTEGER,
            cancelled_at INTEGER,
            sequence     INTEGER NOT NULL DEFAULT 0,
            token_hash   TEXT NOT NULL,
            organizer_email TEXT,
            place_name   TEXT,
            message      TEXT
        );
        CREATE TABLE IF NOT EXISTS guests (
            id         TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(id),
            pseudo     TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            token_hash TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS invitation_downloads (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id),
            email      TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS push_subscriptions (
            endpoint   TEXT PRIMARY KEY,
            keys_json  TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS broadcasts (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            subject    TEXT NOT NULL,
            body       TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            push_sent  INTEGER NOT NULL DEFAULT 0,
            emails_sent INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS admin_actions (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            action     TEXT NOT NULL,   -- cancel_session | backup_download
            session_id TEXT,            -- NULL hors session
            created_at INTEGER NOT NULL,
            detail     TEXT
        );
        CREATE TABLE IF NOT EXISTS session_feedback (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id  TEXT NOT NULL REFERENCES sessions(id),
            role        TEXT NOT NULL,   -- organizer | spectator
            choice      TEXT NOT NULL,
            comment     TEXT,
            created_at  INTEGER NOT NULL,
            UNIQUE (session_id, role, choice, comment)
        );""")
    # Migrations douces des bases existantes.
    columns = {row[1] for row in conn.execute(
        "PRAGMA table_info(sessions)")}
    if "feedback_email_sent_at" not in columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN "
                     "feedback_email_sent_at INTEGER")
    if "calendar_event_id" not in columns:
        conn.execute("ALTER TABLE sessions ADD COLUMN "
                     "calendar_event_id TEXT")
    conn.commit()
    return conn


def session_state(row, now):
    if row["cancelled_at"] is not None:
        return "cancelled"
    if row["ended_at"] is not None or row["ends_at"] <= now:
        return "past"
    if row["starts_at"] > now:
        return "upcoming"
    return "ongoing"


# Retour d'experience sur la session, pas notation des personnes.
FEEDBACK_CHOICES = {
    "organizer": {
        "no_spectator": "Aucun spectateur ne s'est inscrit",
        "no_show": "Des inscriptions mais lapin (pas venu)",
        "everyone_came": "Tout le monde etait la et en a profite",
    },
    "spectator": {
        "no_organizer": "Venu mais pas d'organisateur",
        "great": "Super, j'ai decouvert une chouette activite",
    },
}


def feedback_summary(conn, session_id):
    summary = {}
    for row in conn.execute(
            "SELECT role, choice, COUNT(*) AS n FROM "
            "session_feedback WHERE session_id = ? "
            "GROUP BY role, choice", (session_id,)):
        summary.setdefault(row["role"], {})[row["choice"]] = row["n"]
    return summary


def session_public(conn, row, now):
    """Vue publique : jamais de jeton ni de coordonnees."""
    guests = []
    for guest in conn.execute(
            "SELECT * FROM guests WHERE session_id = ? "
            "ORDER BY created_at", (row["id"],)):
        guests.append({
            "id": guest["id"],
            "pseudo": guest["pseudo"],
        })
    # Vie privee : les coordonnees exactes ne sont jamais affichees
    # cote serveur, seulement le lieu nomme. Elles ne voyagent que
    # dans le .ics envoye par email au spectateur qui l'a demande.
    return {
        "id": row["id"],
        "pseudo": row["pseudo"],
        "precision": row["precision"],
        "duration_min": row["duration_min"],
        "created_at": row["created_at"],
        "starts_at": row["starts_at"],
        "ends_at": row["ends_at"],
        "sequence": row["sequence"],
        "place_name": row["place_name"],
        "message": row["message"],
        "state": session_state(row, now),
        "feedback": feedback_summary(conn, row["id"]),
        "guests": guests,
    }


def session_private(conn, row, now):
    session = session_public(conn, row, now)
    session["lat"] = row["lat"]
    session["lon"] = row["lon"]
    session["organizer_email"] = row["organizer_email"]
    session["calendar_event_id"] = row["calendar_event_id"] \
        if "calendar_event_id" in row.keys() else None
    return session


def list_sessions(conn, now, limit, offset):
    """Historique complet, paginé : à venir et en cours d'abord."""
    rows = conn.execute(
        "SELECT * FROM sessions ORDER BY "
        "CASE WHEN cancelled_at IS NULL AND ends_at > ? THEN 0 "
        "ELSE 1 END, starts_at DESC LIMIT ? OFFSET ?",
        (now, limit, offset)).fetchall()
    total = conn.execute("SELECT COUNT(*) AS n FROM sessions"
                         ).fetchone()["n"]
    return [session_public(conn, row, now) for row in rows], total


# ---------------------------------------------------------------- validation

class BadRequest(Exception):
    """Erreur de validation, message renvoyé tel quel au client."""


def validate_pseudo(value):
    if not isinstance(value, str):
        raise BadRequest("pseudo manquant")
    pseudo = value.strip()
    if not 1 <= len(pseudo) <= 32:
        raise BadRequest("pseudo : 1 à 32 caractères")
    if re.search(r"https?://|www\.|<|>", pseudo, re.IGNORECASE):
        raise BadRequest("pseudo : pas de lien ni de HTML")
    return pseudo


def validate_coordinate(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BadRequest("%s manquant ou non numérique" % name)
    if not low <= value <= high:
        raise BadRequest("%s hors bornes" % name)
    return float(value)


def validate_duration(value):
    if value is None:
        return DEFAULT_DURATION_MIN
    if isinstance(value, bool) or not isinstance(value, int):
        raise BadRequest("duration_min : entier attendu")
    if not MIN_DURATION_MIN <= value <= MAX_DURATION_MIN:
        raise BadRequest("duration_min : %d à %d minutes"
                         % (MIN_DURATION_MIN, MAX_DURATION_MIN))
    return value


def validate_starts_at(value, now):
    """Début de session : epoch ou ISO 8601, défaut maintenant.

    C'est le rendez-vous : l'opérateur peut publier à l'avance,
    les participants mettent un rappel dans leur agenda.
    """
    if value is None:
        return now
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(
                value.replace("Z", "+00:00"))
        except ValueError:
            raise BadRequest("starts_at : ISO 8601 ou epoch attendu")
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        value = int(parsed.timestamp())
    if isinstance(value, bool) or not isinstance(value, int):
        raise BadRequest("starts_at : ISO 8601 ou epoch attendu")
    if value < now - 3600:
        raise BadRequest("starts_at : pas dans le passé")
    if value > now + MAX_FUTURE_DAYS * 86400:
        raise BadRequest("starts_at : %d jours maximum à l'avance"
                         % MAX_FUTURE_DAYS)
    return value


def validate_new_session(data, now):
    if not isinstance(data, dict):
        raise BadRequest("objet JSON attendu")
    precision = data.get("precision", "exact")
    if precision not in ("exact", "approx"):
        raise BadRequest('precision : "exact" ou "approx"')
    lat = validate_coordinate(data.get("lat"), "lat", -90, 90)
    lon = validate_coordinate(data.get("lon"), "lon", -180, 180)
    if precision == "approx":
        # Arrondi avant stockage : la position exacte n'est jamais
        # écrite en base dans ce cas.
        lat = round(lat / APPROX_STEP_DEG) * APPROX_STEP_DEG
        lon = round(lon / APPROX_STEP_DEG) * APPROX_STEP_DEG
    duration = validate_duration(data.get("duration_min"))
    starts_at = validate_starts_at(data.get("starts_at"), now)
    return {
        "pseudo": validate_pseudo(data.get("pseudo")),
        "lat": round(lat, 6),
        "lon": round(lon, 6),
        "precision": precision,
        "duration_min": duration,
        "organizer_email": validate_email(
            data.get("organizer_email")),
        "place_name": validate_place_name(data.get("place_name")),
        "message": validate_message(data.get("message")),
        "starts_at": starts_at,
        "ends_at": starts_at + duration * 60,
    }


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_email(value, required=False):
    """Email optionnel, jamais affiche publiquement."""
    if value is None or value == "":
        if required:
            raise BadRequest("email manquant")
        return None
    if not isinstance(value, str) or len(value) > 254 \
            or not EMAIL_RE.match(value.strip()):
        raise BadRequest("email invalide")
    return value.strip()


DEFAULT_MESSAGE = (
    "Objet : session drone à [lieu]\n"
    "Vous êtes invité à voler avec [pseudo] à [lieu] à [heure].\n"
    "[lieu] : [lien carte]")


def validate_place_name(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 80 \
            or re.search(r"https?://|www\.|<|>", value, re.IGNORECASE):
        raise BadRequest("place_name : 80 caractères, sans lien")
    return value.strip() or None


def validate_message(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 1000 \
            or re.search(r"<|>", value):
        raise BadRequest("message : 1000 caractères maximum, sans HTML")
    return value.strip() or None


def validate_score(value):
    if isinstance(value, bool) or not isinstance(value, int) \
            or not 1 <= value <= 5:
        raise BadRequest("score : entier de 1 à 5")
    return value


def validate_comment(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 280:
        raise BadRequest("comment : 280 caractères maximum")
    if re.search(r"https?://|www\.|<|>", value, re.IGNORECASE):
        raise BadRequest("comment : pas de lien ni de HTML")
    return value.strip() or None


# ---------------------------------------------------------------- jetons

def hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_matches(token, stored_hash):
    if not isinstance(token, str) or not token:
        return False
    return hmac.compare_digest(hash_token(token), stored_hash)


# ---------------------------------------------------------------- iCalendar

def ics_escape(text):
    return (text.replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\n", "\\n"))


def ics_time(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime(
        "%Y%m%dT%H%M%SZ")


def ics_fold(line):
    """Plie les lignes à 75 octets, comme l'exige RFC 5545."""
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    parts, current = [], b""
    for char in line:
        encoded = char.encode("utf-8")
        limit = 75 if not parts else 74
        if len(current) + len(encoded) > limit:
            parts.append(current.decode("utf-8"))
            current = b" " + encoded
        else:
            current += encoded
    parts.append(current.decode("utf-8"))
    return "\r\n".join(parts)


def map_links(lat, lon):
    lat_s, lon_s = "%.6f" % lat, "%.6f" % lon
    return {
        "osm": dvconfig.fill("DV_OSM_LINK", lat=lat_s, lon=lon_s),
        "google": dvconfig.fill("DV_GOOGLE_MAPS_LINK",
                                lat=lat_s, lon=lon_s),
        "waze": dvconfig.fill("DV_WAZE_LINK", lat=lat_s, lon=lon_s),
    }


def render_message(session):
    """Message de presentation, gabarit libre de l'organisateur.

    Remplacements : [pseudo], [lieu], [heure], [lien carte].
    """
    place = session.get("place_name") or "lieu de vol"
    links = map_links(session["lat"], session["lon"]) \
        if "lat" in session else {"google": "(lien carte dans "
                                  "l'invitation par email)"}
    template = session.get("message") or DEFAULT_MESSAGE
    return (template
            .replace("[pseudo]", session["pseudo"])
            .replace("[lieu]", place)
            .replace("[heure]", format_time(session["starts_at"]))
            .replace("[lien carte]", links["google"]))


COURTESY = (
    "Vous avez été invité par %s : il est de bon ton d'adopter une "
    "attitude courtoise et reconnaissante... voire d'apporter une "
    "p'tite bière ;-)\n")


def session_vevent(session, base_url, reminder_min, exact=False,
                   method="PUBLISH", organizer_email=None,
                   attendee_email=None, attendee_name=None,
                   dtstamp=None):
    """Un VEVENT par session, UID stable, rappel intégré.

    En METHOD:REQUEST ou METHOD:CANCEL, le destinataire est un
    participant iTIP explicite : son agenda peut proposer
    d'accepter ou de refuser le rendez-vous, au lieu de seulement
    importer un fichier .ics publié.
    """
    cancelled = session["state"] == "cancelled"
    if exact and "lat" in session:
        links = map_links(session["lat"], session["lon"])
        carte = ("Carte : %s\nGoogle Maps : %s\nWaze : %s\n\n"
                 % (links["osm"], links["google"], links["waze"]))
    else:
        carte = ("Lieu exact et liens carte : dans l'invitation "
                 "recue par email.\n\n")
    description = (
        "%s\n\n"
        "Sur place, connectez-vous au point d'accès Wi-Fi "
        "droneviewer (sans mot de passe) pour regarder la caméra en "
        "direct. Lieu dégagé et autorisé, spectateurs aux côtés de "
        "l'opérateur.\n%s%s%s"
        % (render_message(session), carte,
           (COURTESY % session["pseudo"]) + IMAGE_NOTICE + "\n",
           ("Recevoir l'invitation par email : %s/invite/%s"
            % (base_url, session["id"])) if base_url else ""))
    lines = [
        "BEGIN:VEVENT",
        "UID:%s@droneviewer" % session["id"],
        "DTSTAMP:%s" % ics_time(
            session["created_at"] if dtstamp is None else dtstamp),
        "DTSTART:%s" % ics_time(session["starts_at"]),
        "DTEND:%s" % ics_time(session["ends_at"]),
        "SEQUENCE:%d" % session["sequence"],
        "STATUS:%s" % ("CANCELLED" if cancelled else "CONFIRMED"),
        "SUMMARY:%s" % ics_escape(
            "Session drone à %s avec %s"
            % (session.get("place_name") or "lieu de vol",
               session["pseudo"])),
        "DESCRIPTION:%s" % ics_escape(description),
        "LOCATION:%s" % ics_escape(
            session.get("place_name") or "Lieu de vol"),
        'ORGANIZER;CN="%s":mailto:%s' % (
            session["pseudo"].replace('"', "'"),
            organizer_email or "noreply@droneviewer.invalid"),
    ]
    if attendee_email:
        lines.append(
            'ATTENDEE;CUTYPE=INDIVIDUAL;ROLE=REQ-PARTICIPANT;'
            'PARTSTAT=NEEDS-ACTION;RSVP=TRUE;CN="%s":mailto:%s' % (
                (attendee_name or attendee_email).replace('"', "'"),
                attendee_email))
    if exact and "lat" in session:
        lines.append("GEO:%.6f;%.6f" % (session["lat"],
                                        session["lon"]))
    if base_url:
        lines.append("URL:%s/invite/%s" % (base_url, session["id"]))
    if reminder_min and not cancelled:
        lines += [
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "DESCRIPTION:%s" % ics_escape(
                "Vol droneviewer avec %s dans %d minutes"
                % (session["pseudo"], reminder_min)),
            "TRIGGER:-PT%dM" % reminder_min,
            "END:VALARM",
        ]
    lines.append("END:VEVENT")
    return lines


def calendar_ics(sessions, base_url, reminder_min, exact=False,
                 method="PUBLISH", organizer_email=None,
                 attendee_email=None, attendee_name=None,
                 dtstamp=None):
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//droneviewer//sessions//FR",
        "CALSCALE:GREGORIAN",
        "METHOD:%s" % method,
        "X-WR-CALNAME:Sessions droneviewer",
    ]
    for session in sessions:
        lines += session_vevent(
            session, base_url, reminder_min, exact=exact,
            method=method, organizer_email=organizer_email,
            attendee_email=attendee_email,
            attendee_name=attendee_name, dtstamp=dtstamp)
    lines.append("END:VCALENDAR")
    return "\r\n".join(ics_fold(line) for line in lines) + "\r\n"


def invitation_organizer_email():
    """Adresse qui reçoit les réponses Accepter/Refuser.

    La boîte du projet prime ; à défaut, l'expéditeur SMTP
    configuré. Sans adresse valide, l'invitation reste émise mais
    les réponses ne peuvent pas revenir : ce repli ne doit pas
    être présenté comme un RSVP fonctionnel.
    """
    for value in (setting("project_email"), setting("smtp_from")):
        address = parseaddr(value or "")[1].strip()
        if EMAIL_RE.match(address):
            return address
    return "noreply@droneviewer.invalid"


def invitation_ics(session, base_url, reminder_min, attendee_email,
                   role="spectator", method="REQUEST"):
    """Invitation iTIP personnalisée pour un destinataire.

    Organisateur et spectateur reçoivent chacun leur propre
    METHOD:REQUEST, avec eux-mêmes en ATTENDEE et RSVP=TRUE.
    Une annulation réutilise le même UID en METHOD:CANCEL.
    """
    return calendar_ics(
        [session], base_url, reminder_min, exact=True,
        method=method,
        organizer_email=invitation_organizer_email(),
        attendee_email=attendee_email,
        attendee_name=(session["pseudo"] if role == "organizer"
                       else "Spectateur droneviewer"),
        dtstamp=int(time.time()))

SETTING_KEYS = [
    "smtp_host", "smtp_port", "smtp_user", "smtp_password",
    "smtp_from", "smtp_tls", "mail_api_url", "mail_api_token",
    "vapid_public_key", "vapid_private_key", "vapid_subject",
    "project_email", "google_form_url",
    "infomaniak_calendar_token", "infomaniak_calendar_id",
    "infomaniak_calendar_timezone",
    "hcaptcha_sitekey", "hcaptcha_secret",
]
SECRET_SETTINGS = {"smtp_password", "mail_api_token",
                   "vapid_private_key", "hcaptcha_secret",
                   "infomaniak_calendar_token"}
_settings_cache = {}


def load_settings(conn):
    global _settings_cache
    _settings_cache = {row["key"]: row["value"] for row in conn.execute(
        "SELECT key, value FROM settings")}
    return _settings_cache


def setting(name, default=""):
    """Environnement/.env d'abord, sinon reglage admin en base.

    Cette priorite permet de garder les secrets hors de SQLite
    et de ses sauvegardes ; l'admin reste le repli pratique.
    """
    value = os.environ.get("DRONEVIEWER_" + name.upper())
    if value:
        return value
    return _settings_cache.get(name) or default


def verify_captcha(token):
    """Captcha anti-bot du formulaire d'invitation.

    hCaptcha retenu : il remunere le site pour les defis
    resolus, contrairement a reCAPTCHA et Turnstile. Sans cle
    configuree dans l'admin du serveur, pas de captcha et on le
    dit ; avec cle, reponse obligatoire et verifiee cote
    serveur avant tout envoi d'email.
    """
    secret = setting("hcaptcha_secret")
    if not secret:
        return True
    if not token:
        return False
    data = urllib.parse.urlencode(
        {"secret": secret, "response": token}).encode()
    try:
        with urllib.request.urlopen(
                CONF["DV_HCAPTCHA_VERIFY_URL"],
                data=data, timeout=10) as response:
            return bool(json.load(response).get("success"))
    except Exception:
        return False


# Rappels materiel et conditions de vol, un mail par role.
SPECTATOR_CHECKLIST = (
    "Avant de venir, pensez a presenter un materiel "
    "operationnel et charge :\n"
    "- votre telephone charge, c'est lui qui affichera la "
    "video ;\n"
    "- de quoi tenir la duree de la session : batterie "
    "externe bienvenue ;\n"
    "- tenue adaptee a la meteo du lieu de vol.\n"
    "Sur place, connectez-vous au point d'acces droneviewer "
    "de l'operateur : aucune application a installer, le "
    "navigateur suffit. Restez aux cotes de l'operateur, "
    "jamais sous le drone.\n"
    "Droit a l'image : la scene peut etre filmee ou "
    "enregistree pendant la session. Si vous ne souhaitez pas "
    "apparaitre, prevenez l'organisateur avant le vol.")
ORGANIZER_CHECKLIST = (
    "Avant la session, pensez a presenter un materiel "
    "operationnel et charge :\n"
    "- drone et batteries charges, helices verifiees ;\n"
    "- telecommande et telephone pilote charges ;\n"
    "- carte droneviewer (Raspberry Pi, Banana Pi ou "
    "equivalent) et son alimentation chargees, antenne "
    "branchee ;\n"
    "- carte memoire avec de la place pour les "
    "enregistrements.\n"
    "Controles de conditions de vol legales avant de "
    "decoller : zone autorisee et hauteur maximale "
    "(carte des restrictions DGAC), meteo et vent, indice K "
    "pour le GPS, enregistrement AlphaTango a jour, "
    "spectateurs a vos cotes, jamais en zone urbanisee ni "
    "au-dessus du public.")


def send_ics_email(to_email, session, ics_text, subject,
                   role="spectator", method="REQUEST"):
    """Envoie une invitation d'agenda iTIP, si SMTP est configure.

    Variables : DRONEVIEWER_SMTP_HOST, _PORT (587), _USER, _PASSWORD,
    _FROM, _TLS (1 par defaut). Sans SMTP, retourne False proprement :
    l'invitation reste telechargeable, aucun envoi simule.
    """
    if not to_email:
        return False
    message = EmailMessage()
    sender = parseaddr(setting(
        "smtp_from", "droneviewer@localhost"))[1]
    organizer = invitation_organizer_email()
    # Gmail rattache l'invitation à l'expéditeur : le nom affiché
    # et l'adresse doivent correspondre à ORGANIZER.
    message["From"] = formataddr((session["pseudo"], sender))
    message["To"] = to_email
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(
        domain=sender.rsplit("@", 1)[-1] or "droneviewer.invalid")
    if EMAIL_RE.match(organizer) and not organizer.endswith(".invalid"):
        message["Reply-To"] = organizer
    if method == "CANCEL":
        action = (
            "Cette invitation annule le rendez-vous : votre agenda "
            "doit vous proposer de le retirer.\n\n")
    else:
        action = (
            "Ceci est une invitation a un rendez-vous : acceptez-la "
            "ou refusez-la depuis votre agenda. Votre reponse sera "
            "envoyee a l'organisateur.\n\n")
    body = (
        "Bonjour,\n\n%s\n\n%s%s"
        % (render_message(session), action,
           (ORGANIZER_CHECKLIST if role == "organizer"
            else SPECTATOR_CHECKLIST + "\n\n"
            + COURTESY % session["pseudo"])))
    message.set_content(body)
    # Même forme que les invitations Gmail/Outlook : texte, HTML,
    # puis text/calendar en alternative. Les octets conservent les
    # fins de ligne CRLF exigées par iCalendar ; passer une chaîne
    # à add_alternative les convertissait en LF et Gmail ne
    # proposait alors que l'ajout au calendrier, sans RSVP.
    message.add_alternative(
        "<html><body><p>%s</p></body></html>"
        % html.escape(body).replace("\n", "<br>\n"),
        subtype="html")
    ics_bytes = ics_text.encode("utf-8")
    message.add_alternative(
        ics_bytes, maintype="text", subtype="calendar",
        params={"method": method, "charset": "utf-8"})
    # Copie fichier pour les clients qui ignorent iMIP, dans le
    # type application/ics employé par Gmail pour invite.ics.
    message.add_attachment(
        ics_bytes, maintype="application", subtype="ics",
        filename="invite.ics")
    return _send_message(message)


def send_plain_email(to_email, subject, body):
    if not to_email:
        return False
    message = EmailMessage()
    message["From"] = setting("smtp_from", "droneviewer@localhost")
    message["To"] = to_email
    message["Subject"] = subject
    message.set_content(body)
    return _send_message(message)


def _send_via_mail_api(message):
    """Passerelle API mail generique (type Resend, Brevo, Mailjet
    via un relais HTTP) : POST JSON vers DRONEVIEWER_MAIL_API_URL
    avec DRONEVIEWER_MAIL_API_TOKEN en Bearer. Corps :
    {from, to, subject, text, attachments:[{filename, content_b64,
    content_type}]}. Retourne True si l'API repond 2xx."""
    url = setting("mail_api_url")
    if not url:
        return False
    text_body = ""
    attachments = []
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() == "text/plain" \
                    and not part.get_filename():
                text_body = part.get_payload(decode=True).decode(
                    "utf-8", "replace")
            elif part.get_filename():
                content_type = part.get_content_type()
                if content_type == "text/calendar":
                    content_type += "; method=%s; charset=utf-8" % (
                        part.get_param("method") or "REQUEST")
                attachments.append({
                    "filename": part.get_filename(),
                    "content_type": content_type,
                    "content_b64": base64.b64encode(
                        part.get_payload(decode=True)).decode()})
    else:
        text_body = message.get_payload(decode=True).decode(
            "utf-8", "replace")
    payload = json.dumps({
        "from": message["From"], "to": message["To"],
        "subject": message["Subject"], "text": text_body,
        "attachments": attachments}).encode("utf-8")
    request = urllib.request.Request(
        url, data=payload,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer "
                 + setting("mail_api_token")})
    with urllib.request.urlopen(request, timeout=15) as response:
        return 200 <= response.status < 300


def _send_message(message):
    # Le serveur doit pouvoir envoyer des emails : passerelle API
    # mail si configuree, sinon SMTP. Sans l'une ni l'autre, les
    # invitations exactes ne partent pas, et on le dit.
    if setting("mail_api_url"):
        return _send_via_mail_api(message)
    host = setting("smtp_host")
    if not host:
        return False
    port = int(setting("smtp_port", "587"))
    with smtplib.SMTP(host, port, timeout=15) as smtp:
        if setting("smtp_tls", "1") == "1":
            smtp.starttls()
        user = setting("smtp_user")
        if user:
            smtp.login(user, setting("smtp_password"))
        smtp.send_message(message)
    return True



def _calendar_api(method, path, payload=None):
    """Appel API calendrier Infomaniak, jeton d'instance en réglage.

    Le jeton reste dans les réglages du serveur d'instance, jamais
    dans le code public. Sans jeton ou sans identifiant de
    calendrier, la synchronisation est simplement inactive et
    l'envoi iTIP par email reste le repli.
    """
    token = setting("infomaniak_calendar_token")
    if not token:
        return None
    request = urllib.request.Request(
        dvconfig.get("DV_INFOMANIAK_API_URL") + path,
        data=(json.dumps(payload).encode("utf-8")
              if payload is not None else None),
        method=method,
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json",
                 "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))
    if data.get("result") == "error":
        raise RuntimeError("calendar api error")
    return data.get("data")


def _calendar_attendees(conn, session):
    """Participants à inviter dans l'agenda du projet.

    L'organisateur de l'événement kSuite est la boîte du projet :
    le rendez-vous existe donc dans son agenda dès la publication,
    au lieu d'attendre qu'un email iTIP envoyé à elle-même soit
    éventuellement importé. Organisateur de session et
    spectateurs inscrits sont participants NEEDS-ACTION, donc
    leur agenda leur propose d'accepter ou de refuser.
    """
    project = invitation_organizer_email()
    desired = []
    candidates = []
    if session.get("organizer_email"):
        candidates.append((session["organizer_email"],
                           session["pseudo"]))
    for row in conn.execute(
            "SELECT DISTINCT email FROM invitation_downloads "
            "WHERE session_id = ? ORDER BY email", (session["id"],)):
        candidates.append((row[0], "Spectateur droneviewer"))
    seen = {project.lower()}
    for email, name in candidates:
        if email and email.lower() not in seen:
            seen.add(email.lower())
            desired.append({
                "address": email, "className": "Attendee",
                "name": name, "organizer": False,
                "state": "NEEDS-ACTION"})
    return project, desired


def _calendar_body(session, base_url, attendees, notify=True):
    timezone_name = setting(
        "infomaniak_calendar_timezone", "Europe/Paris")
    zone = ZoneInfo(timezone_name)
    links = map_links(session["lat"], session["lon"])
    description = (
        "%s\n\nCoordonnées exactes : %.6f, %.6f\n"
        "Carte : %s\nGoogle Maps : %s\nWaze : %s\n\n"
        "Sur place, connectez-vous au point d'accès Wi-Fi "
        "droneviewer (sans mot de passe) pour regarder la caméra "
        "en direct. Lieu dégagé et autorisé, spectateurs aux "
        "côtés de l'opérateur.\n%s"
        % (render_message(session), session["lat"], session["lon"],
           links["osm"], links["google"], links["waze"],
           ("%s/invite/%s" % (base_url, session["id"]))
           if base_url else ""))
    return {
        "title": "Session drone à %s avec %s" % (
            session.get("place_name") or "lieu de vol",
            session["pseudo"]),
        "start": datetime.fromtimestamp(
            session["starts_at"], zone).strftime("%Y-%m-%d %H:%M:%S"),
        "end": datetime.fromtimestamp(
            session["ends_at"], zone).strftime("%Y-%m-%d %H:%M:%S"),
        "description": description,
        "location": "%s (%.6f, %.6f)" % (
            session.get("place_name") or "Lieu de vol",
            session["lat"], session["lon"]),
        "freebusy": "busy", "type": "event", "fullday": False,
        "timezone_start": timezone_name,
        "timezone_end": timezone_name,
        "attendees": attendees,
        "notifyAttendees": bool(notify and len(attendees) > 1),
        "imip_request": True,
        "alarms": [{"uuid": "", "type": "DISPLAY",
                    "number": DEFAULT_REMINDER_MIN,
                    "unit": "minute"}],
    }


def sync_calendar_event(conn, session, base_url):
    """Crée ou met à jour le rendez-vous dans l'agenda kSuite.

    Retourne True seulement si l'événement est confirmé côté
    Infomaniak. Les participants déjà présents gardent leur état
    de réponse ; les nouveaux sont ajoutés NEEDS-ACTION et
    notifiés par Infomaniak, ce qui leur donne une vraie
    invitation à accepter ou refuser.
    """
    calendar_id = setting("infomaniak_calendar_id")
    if not calendar_id or not setting("infomaniak_calendar_token"):
        return False
    try:
        load_settings(conn)
        project, desired = _calendar_attendees(conn, session)
        event_id = session.get("calendar_event_id")
        if event_id:
            current = _calendar_api(
                "GET", "/1/calendar/pim/event/%s" % event_id)
            attendees = list(current.get("attendees") or [])
            known = {a.get("address", "").lower()
                     for a in attendees}
            if project.lower() not in known:
                attendees.insert(0, {
                    "address": project, "className": "Organizer",
                    "name": "droneviewer", "organizer": True,
                    "state": "ACCEPTED"})
            for attendee in desired:
                if attendee["address"].lower() not in known:
                    attendees.append(attendee)
            body = _calendar_body(
                session, base_url, attendees)
            body["calendar_id"] = int(calendar_id) \
                if calendar_id.isdigit() else calendar_id
            _calendar_api(
                "PUT", "/1/calendar/pim/event/%s" % event_id, body)
            return True
        attendees = [{
            "address": project, "className": "Organizer",
            "name": "droneviewer", "organizer": True,
            "state": "ACCEPTED"}] + desired
        body = _calendar_body(session, base_url, attendees)
        body["calendar_id"] = int(calendar_id) \
            if calendar_id.isdigit() else calendar_id
        created = _calendar_api(
            "POST", "/1/calendar/pim/event", body)
        new_id = str(created["id"])
        conn.execute(
            "UPDATE sessions SET calendar_event_id = ? WHERE id = ?",
            (new_id, session["id"]))
        conn.commit()
        session["calendar_event_id"] = new_id
        return True
    except Exception:
        return False


def delete_calendar_event(conn, session):
    """Supprime le rendez-vous kSuite en notifiant les invités."""
    calendar_id = setting("infomaniak_calendar_id")
    event_id = session.get("calendar_event_id")
    if not calendar_id or not event_id or not setting(
            "infomaniak_calendar_token"):
        return False
    try:
        load_settings(conn)
        _calendar_api(
            "DELETE",
            "/1/calendar/pim/event/%s?calendar_id=%s" % (
                event_id, urllib.parse.quote(str(calendar_id))),
            {"notifyAttendees": True, "imip_request": True})
        conn.execute(
            "UPDATE sessions SET calendar_event_id = NULL "
            "WHERE id = ?", (session["id"],))
        conn.commit()
        session["calendar_event_id"] = None
        return True
    except Exception:
        return False


def send_push_notifications(conn, title, body, url):
    """Notifications push navigateur (Web Push) aux abonnes.

    L'acceptation et le stockage des abonnements sont natifs au
    serveur ; l'envoi chiffre exige pywebpush sur l'hebergeur et
    les cles VAPID (DRONEVIEWER_VAPID_PRIVATE_KEY / _PUBLIC_KEY /
    _SUBJECT). Sans eux, aucun envoi simule : retourne 0.
    """
    private_key = setting("vapid_private_key")
    if not private_key:
        return 0
    try:
        from pywebpush import webpush
    except ImportError:
        return 0
    sent = 0
    payload = json.dumps({"title": title, "body": body, "url": url})
    for row in conn.execute(
            "SELECT endpoint, keys_json FROM push_subscriptions"):
        try:
            webpush(
                subscription_info={
                    "endpoint": row["endpoint"],
                    "keys": json.loads(row["keys_json"])},
                data=payload,
                vapid_private_key=private_key,
                vapid_claims={"sub": setting(
                    "vapid_subject",
                    "mailto:noreply@droneviewer.invalid")})
            sent += 1
        except Exception:
            pass
    return sent


def invitation_recipients(conn, session):
    """Organisateur, spectateurs inscrits et boîte du projet.

    Chaque adresse reçoit sa propre invitation personnalisée.
    Les doublons sont fusionnés ; le rôle organisateur prime
    pour le libellé et la checklist.
    """
    recipients = {}
    for row in conn.execute(
            "SELECT DISTINCT email FROM invitation_downloads "
            "WHERE session_id = ?", (session["id"],)):
        recipients[row[0]] = "spectator"
    if session.get("organizer_email"):
        recipients[session["organizer_email"]] = "organizer"
    project = setting("project_email")
    if project:
        recipients.setdefault(project, "organizer")
    return recipients


def notify_invitation(conn, session, base_url, method, subject):
    """Envoie REQUEST ou CANCEL à chaque participant connu."""
    load_settings(conn)
    if method == "REQUEST" and sync_calendar_event(
            conn, session, base_url):
        return 1
    if method == "CANCEL" and delete_calendar_event(conn, session):
        return 1
    sent = 0
    for email, role in sorted(
            invitation_recipients(conn, session).items()):
        try:
            ics_text = invitation_ics(
                session, base_url, DEFAULT_REMINDER_MIN, email,
                role=role, method=method)
            if send_ics_email(
                    email, session, ics_text, subject,
                    role=role, method=method):
                sent += 1
        except Exception:
            pass
    return sent


def notify_cancellation(conn, session, base_url):
    """Annulation iTIP à l'organisateur et aux spectateurs.

    METHOD:CANCEL, même UID et SEQUENCE incrémentée : les agendas
    retirent le rendez-vous au lieu de recevoir seulement un
    message texte leur demandant de le faire à la main.
    """
    sent = notify_invitation(
        conn, session, base_url, "CANCEL",
        "Annulation de la session droneviewer")
    send_push_notifications(
        conn, "Session droneviewer annulee",
        "L'operateur a annule la session de drone.",
        base_url + "/")
    return sent

def parse_itip_cancellation(raw_text):
    """Lit une reponse d'agenda iTIP : annulation ou refus.

    La boite du projet est invitee comme participant facultatif
    a chaque rendez-vous et accepte automatiquement. Quand
    l'operateur refuse ou annule l'invitation depuis son
    agenda, la reponse arrive dans cette boite ; ce parseur en
    extrait l'UID de session si METHOD:CANCEL ou
    PARTSTAT=DECLINED. La releve IMAP de la boite, cote
    exploitation, appelle ensuite l'annulation serveur.
    """
    if not raw_text:
        return None
    upper = raw_text.upper()
    if "METHOD:CANCEL" not in upper and "PARTSTAT=DECLINED" \
            not in upper:
        return None
    match = re.search(r"UID:([0-9a-f-]{36})@droneviewer",
                      raw_text, re.IGNORECASE)
    return match.group(1) if match else None


# ---------------------------------------------------------------- application

class Server:
    """Application WSGI. `clock` est injectable pour les tests."""

    def __init__(self, db_path, clock=time.time,
                 rate_limit=RATE_LIMIT_PER_HOUR):
        self.db_path = db_path
        self.clock = clock
        self.rate_limit = rate_limit
        self.creations_by_ip = {}

    # -- utilitaires

    def respond(self, start_response, status, body, content_type,
                extra_headers=()):
        headers = ([("Content-Type", content_type),
                    ("Content-Length", str(len(body)))]
                   + list(extra_headers) + SECURITY_HEADERS)
        start_response(status, headers)
        return [body]

    def respond_json(self, start_response, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        return self.respond(start_response, status, body,
                            "application/json; charset=utf-8")

    def respond_error(self, start_response, status, message):
        return self.respond_json(start_response, status,
                                 {"error": message})

    def respond_ics(self, start_response, text, filename):
        return self.respond(
            start_response, "200 OK", text.encode("utf-8"),
            "text/calendar; charset=utf-8",
            [("Content-Disposition",
              'attachment; filename="%s"' % filename)])

    def read_json_body(self, environ):
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            raise BadRequest("Content-Length invalide")
        if length < 0:
            raise BadRequest("Content-Length invalide")
        if length > MAX_BODY_BYTES:
            raise BadRequest("corps trop grand")
        raw = environ["wsgi.input"].read(length) if length else b""
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise BadRequest("JSON invalide")

    def read_token(self, environ, data):
        auth = environ.get("HTTP_AUTHORIZATION", "")
        if auth.startswith("Bearer "):
            return auth[len("Bearer "):].strip()
        if isinstance(data, dict):
            return data.get("token")
        return None

    def base_url(self, environ):
        configured = os.environ.get("DRONEVIEWER_SERVER_URL")
        if configured:
            return configured.rstrip("/")
        host = environ.get("HTTP_HOST")
        if not host:
            return ""
        scheme = environ.get("wsgi.url_scheme", "http")
        return "%s://%s" % (scheme, host)

    def reminder_min(self, environ):
        query = environ.get("QUERY_STRING", "")
        match = re.search(r"(?:^|&)reminder_min=(\d+)", query)
        if match:
            return max(0, min(10080, int(match.group(1))))
        return DEFAULT_REMINDER_MIN

    def rate_limited(self, ip, now):
        recent = [t for t in self.creations_by_ip.get(ip, [])
                  if now - t < 3600]
        self.creations_by_ip[ip] = recent
        return len(recent) >= self.rate_limit

    def load_session(self, conn, session_id):
        row = conn.execute("SELECT * FROM sessions WHERE id = ?",
                           (session_id,)).fetchone()
        if row is None:
            raise LookupError("session introuvable")
        return row

    # -- sessions

    def create_session(self, environ, start_response):
        now = int(self.clock())
        ip = environ.get("REMOTE_ADDR", "?")
        if self.rate_limited(ip, now):
            return self.respond_error(
                start_response, "429 Too Many Requests",
                "trop de créations, réessayez plus tard")
        fields = validate_new_session(self.read_json_body(environ), now)
        session_id = new_uuid7(now * 1000)
        token = secrets.token_urlsafe(24)
        conn = connect(self.db_path)
        try:
            conn.execute("""
                INSERT INTO sessions
                    (id, pseudo, lat, lon, precision, duration_min,
                     created_at, starts_at, ends_at, token_hash,
                     organizer_email, place_name, message)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (session_id, fields["pseudo"], fields["lat"],
                 fields["lon"], fields["precision"],
                 fields["duration_min"], now, fields["starts_at"],
                 fields["ends_at"], hash_token(token),
                 fields["organizer_email"], fields["place_name"],
                 fields["message"]))
            conn.commit()
            row = self.load_session(conn, session_id)
            session = session_private(conn, row, now)
            load_settings(conn)
            calendar_sent = sync_calendar_event(
                conn, session, self.base_url(environ))
            # Invitations iTIP distinctes : la boite du projet et
            # l'organisateur sont chacun participant de leur propre
            # METHOD:REQUEST, donc leur agenda propose Accepter /
            # Refuser au lieu d'un simple import .ics.
            if not calendar_sent and setting("project_email"):
                try:
                    send_ics_email(
                        setting("project_email"), session,
                        invitation_ics(
                            session, self.base_url(environ),
                            DEFAULT_REMINDER_MIN,
                            setting("project_email"),
                            role="organizer"),
                        "Invitation organisateur : session "
                        "droneviewer de %s" % fields["pseudo"],
                        role="organizer")
                except Exception:
                    pass
            email_sent = calendar_sent
            if not calendar_sent and fields["organizer_email"]:
                try:
                    email_sent = send_ics_email(
                        fields["organizer_email"], session,
                        invitation_ics(
                            session, self.base_url(environ),
                            DEFAULT_REMINDER_MIN,
                            fields["organizer_email"],
                            role="organizer"),
                        "Invitation a votre session droneviewer",
                        role="organizer")
                except Exception:
                    email_sent = False
            send_push_notifications(
                conn, "Nouvelle session droneviewer",
                "%s publie un rendez-vous de vol" % fields["pseudo"],
                "%s/invite/%s" % (self.base_url(environ), session_id))
        finally:
            conn.close()
        self.creations_by_ip.setdefault(ip, []).append(now)
        return self.respond_json(start_response, "201 Created", {
            "id": session_id,
            "token": token,
            "starts_at": fields["starts_at"],
            "ends_at": fields["ends_at"],
            "invite_url": "%s/invite/%s"
                       % (self.base_url(environ), session_id),
            "email_sent": email_sent,
        })

    def organizer_session(self, environ, session_id):
        """Session + jeton organisateur vérifié."""
        data = self.read_json_body(environ)
        token = self.read_token(environ, data)
        conn = connect(self.db_path)
        try:
            row = self.load_session(conn, session_id)
        except LookupError:
            conn.close()
            raise
        if not token_matches(token, row["token_hash"]):
            conn.close()
            raise PermissionError("jeton organisateur invalide")
        return conn, row, data

    def heartbeat_session(self, environ, start_response, session_id):
        """Prolonge une session en cours, ou déplace le rendez-vous."""
        conn, row, data = self.organizer_session(environ, session_id)
        try:
            now = int(self.clock())
            if "starts_at" in data:
                starts_at = validate_starts_at(data["starts_at"], now)
            else:
                starts_at = row["starts_at"]
            duration = validate_duration(
                data.get("duration_min", row["duration_min"]))
            schedule_changed = (
                starts_at != row["starts_at"]
                or duration != row["duration_min"])
            ends_at = max(starts_at, now) + duration * 60 \
                if starts_at <= now else starts_at + duration * 60
            conn.execute(
                "UPDATE sessions SET starts_at = ?, ends_at = ?, "
                "duration_min = ?, ended_at = NULL, "
                "cancelled_at = NULL, sequence = sequence + 1 "
                "WHERE id = ?",
                (starts_at, ends_at, duration, session_id))
            conn.commit()
            if schedule_changed:
                session = session_private(
                    conn, self.load_session(conn, session_id), now)
                notify_invitation(
                    conn, session, self.base_url(environ),
                    "REQUEST",
                    "Session droneviewer deplacee : nouvelle "
                    "invitation")
        finally:
            conn.close()
        return self.respond_json(start_response, "200 OK", {
            "id": session_id, "starts_at": starts_at,
            "ends_at": ends_at})

    def delete_session(self, environ, start_response, session_id):
        """Annule le rendez-vous : l'UID .ics passe en CANCELLED,
        l'historique et les notes restent."""
        conn, row, data = self.organizer_session(environ, session_id)
        try:
            now = int(self.clock())
            conn.execute(
                "UPDATE sessions SET cancelled_at = ?, ended_at = ?, "
                "sequence = sequence + 1 WHERE id = ?",
                (now, now, session_id))
            conn.commit()
            session = session_private(conn, self.load_session(
                conn, session_id), now)
            notified = notify_cancellation(
                conn, session, self.base_url(environ))
        finally:
            conn.close()
        return self.respond_json(start_response, "200 OK",
                                 {"id": session_id,
                                  "state": "cancelled",
                                  "spectators_notified": notified})

    # -- invités et notes

    def add_guest(self, environ, start_response, session_id):
        """Un spectateur s'annonce : pseudo + jeton de notation."""
        data = self.read_json_body(environ)
        pseudo = validate_pseudo(data.get("pseudo"))
        now = int(self.clock())
        guest_id = new_uuid7(now * 1000)
        token = secrets.token_urlsafe(24)
        conn = connect(self.db_path)
        try:
            row = self.load_session(conn, session_id)
            if session_state(row, now) in ("past", "cancelled"):
                raise BadRequest("session terminée ou annulée")
            conn.execute(
                "INSERT INTO guests (id, session_id, pseudo, "
                "created_at, token_hash) VALUES (?, ?, ?, ?, ?)",
                (guest_id, session_id, pseudo, now,
                 hash_token(token)))
            conn.commit()
        finally:
            conn.close()
        return self.respond_json(start_response, "201 Created", {
            "guest_id": guest_id, "token": token,
            "invite_url": "%s/invite/%s"
                       % (self.base_url(environ), session_id)})

    def add_feedback(self, environ, start_response, session_id):
        """Retour d'experience sur la session, pas sur les personnes.

        Organisateur (jeton de session) ou spectateur inscrit
        (jeton d'invite) choisit parmi les reponses prevues, une
        fois la session commencee.
        """
        data = self.read_json_body(environ)
        token = self.read_token(environ, data) or ""
        choice = data.get("choice") or ""
        comment = validate_comment(data.get("comment"))
        now = int(self.clock())
        conn = connect(self.db_path)
        try:
            row = self.load_session(conn, session_id)
            if row["starts_at"] > now:
                raise BadRequest(
                    "retour possible une fois la session commencee")
            if token_matches(token, row["token_hash"]):
                role = "organizer"
            else:
                role = None
                for candidate in conn.execute(
                        "SELECT * FROM guests WHERE session_id = ?",
                        (session_id,)):
                    if token_matches(token, candidate["token_hash"]):
                        role = "spectator"
                        break
                if role is None:
                    raise PermissionError("jeton invalide")
            if choice not in FEEDBACK_CHOICES[role]:
                raise BadRequest("choix de retour inconnu")
            conn.execute(
                "INSERT OR REPLACE INTO session_feedback "
                "(session_id, role, choice, comment, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (session_id, role, choice, comment, now))
            conn.commit()
            summary = feedback_summary(conn, session_id)
        finally:
            conn.close()
        return self.respond_json(start_response, "200 OK", {
            "session_id": session_id, "role": role,
            "feedback": summary})

    def send_due_feedback_emails(self, environ):
        """Apres la session : email de retour a l'organisateur et
        aux spectateurs inscrits, avec lien formulaire Google si
        configure, sinon formulaire du serveur. Une seule fois."""
        now = int(self.clock())
        conn = connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM sessions WHERE ends_at <= ? AND "
                "cancelled_at IS NULL AND "
                "feedback_email_sent_at IS NULL", (now,)).fetchall()
            for row in rows:
                form_url = setting("google_form_url") or (
                    "%s/feedback/%s" % (self.base_url(environ),
                                        row["id"]))
                choices = FEEDBACK_CHOICES["organizer"]
                if row["organizer_email"]:
                    try:
                        send_plain_email(
                            row["organizer_email"],
                            "Comment s'est passee votre session "
                            "droneviewer ?",
                            "Bonjour %s,\n\nVotre session est "
                            "terminee. Dites-nous comment ca s'est "
                            "passe :\n- %s\n- %s\n- %s\n\n"
                            "Formulaire : %s\n"
                            % (row["pseudo"],
                               choices["no_spectator"],
                               choices["no_show"],
                               choices["everyone_came"], form_url))
                    except Exception:
                        pass
                spectator_choices = FEEDBACK_CHOICES["spectator"]
                for download in conn.execute(
                        "SELECT DISTINCT email FROM "
                        "invitation_downloads WHERE session_id = ?",
                        (row["id"],)):
                    try:
                        send_plain_email(
                            download["email"],
                            "Comment s'est passee la session "
                            "droneviewer ?",
                            "Bonjour,\n\nVous etiez inscrit a la "
                            "session de %s. Dites-nous :\n- %s\n"
                            "- %s\n\nFormulaire : %s\n"
                            % (row["pseudo"],
                               spectator_choices["no_organizer"],
                               spectator_choices["great"], form_url))
                    except Exception:
                        pass
                conn.execute(
                    "UPDATE sessions SET feedback_email_sent_at = ? "
                    "WHERE id = ?", (now, row["id"]))
            conn.commit()
        finally:
            conn.close()

    # -- lecture

    def list_route(self, environ, start_response):
        query = environ.get("QUERY_STRING", "")
        limit_match = re.search(r"(?:^|&)limit=(\d+)", query)
        offset_match = re.search(r"(?:^|&)offset=(\d+)", query)
        limit = int(limit_match.group(1)) if limit_match \
            else LIST_DEFAULT_LIMIT
        limit = max(1, min(LIST_MAX_LIMIT, limit))
        offset = int(offset_match.group(1)) if offset_match else 0
        conn = connect(self.db_path)
        try:
            sessions, total = list_sessions(
                conn, int(self.clock()), limit, offset)
        finally:
            conn.close()
        return self.respond_json(start_response, "200 OK", {
            "sessions": sessions, "total": total,
            "limit": limit, "offset": offset})

    def invite_page(self, environ, start_response, session_id):
        """Page « recevoir l'invitation » : saisie email spectateur."""
        conn = connect(self.db_path)
        try:
            row = self.load_session(conn, session_id)
            session = session_public(conn, row, int(self.clock()))
        finally:
            conn.close()
        body = render_invite(session).encode("utf-8")
        return self.respond(start_response, "200 OK", body,
                            "text/html; charset=utf-8")

    def invite_send(self, environ, start_response, session_id):
        """Envoie l'invitation iTIP a l'email du spectateur.

        L'email est stocke pour cette invitation et le retour
        d'experience apres la session, puis supprime par la purge
        (30 jours apres la fin). Jamais de liste de diffusion :
        voir /confidentialite.
        """
        data = self.read_json_body(environ)
        if not verify_captcha(data.get("captcha_token")):
            return self.respond_error(
                start_response, "403 Forbidden",
                "captcha anti-bot non valide")
        email = validate_email(data.get("email"), required=True)
        conn = connect(self.db_path)
        try:
            row = self.load_session(conn, session_id)
            session = session_private(conn, row, int(self.clock()))
            conn.execute(
                "INSERT INTO invitation_downloads "
                "(session_id, email, created_at) VALUES (?, ?, ?)",
                (session_id, email, int(self.clock())))
            conn.commit()
            downloads = [r["email"] for r in conn.execute(
                "SELECT email FROM invitation_downloads "
                "WHERE session_id = ? ORDER BY created_at",
                (session_id,))]
            load_settings(conn)
            calendar_sent = sync_calendar_event(
                conn, session, self.base_url(environ))
        finally:
            conn.close()
        sent = calendar_sent
        try:
            if not calendar_sent:
                sent = send_ics_email(
                email, session,
                invitation_ics(
                    session, self.base_url(environ),
                    self.reminder_min(environ), email,
                    role="spectator"),
                "Invitation droneviewer avec %s"
                % session["pseudo"], role="spectator")
        except Exception:
            sent = False
        if not calendar_sent and setting("project_email"):
            try:
                send_ics_email(
                    setting("project_email"), session,
                    invitation_ics(
                        session, self.base_url(environ),
                        self.reminder_min(environ),
                        setting("project_email"), role="organizer"),
                    "Inscription spectateur : %s" % email,
                    role="organizer")
            except Exception:
                pass
        # Si l'organisateur a laisse son email, il est prevenu et
        # recoit l'email du spectateur qui a recupere l'invitation.
        organizer_notified = False
        if row["organizer_email"]:
            try:
                organizer_notified = send_plain_email(
                    row["organizer_email"],
                    "Un spectateur a recupere votre invitation "
                    "droneviewer",
                    "Bonjour %s,\n\nNotification : un spectateur vient "
                    "de telecharger l'invitation de votre session "
                    "droneviewer.\nSon email : %s\n"
                    % (session["pseudo"], email))
            except Exception:
                organizer_notified = False
        return self.respond_json(start_response, "200 OK", {
            "email_sent": sent,
            "organizer_notified": organizer_notified,
            "invite_url": "%s/invite/%s"
                       % (self.base_url(environ), session_id)})

    def push_subscribe(self, environ, start_response):
        """Acceptation native des notifications push du site.

        Le navigateur envoie son abonnement Web Push apres accord de
        l'utilisateur ; on le stocke pour notifier les nouvelles
        sessions. Desabonnement : meme endpoint, champ unsubscribe.
        """
        data = self.read_json_body(environ)
        endpoint = data.get("endpoint")
        if not isinstance(endpoint, str) \
                or not endpoint.startswith("https://") \
                or len(endpoint) > 1024:
            raise BadRequest("endpoint push invalide")
        conn = connect(self.db_path)
        try:
            if data.get("unsubscribe"):
                conn.execute(
                    "DELETE FROM push_subscriptions WHERE endpoint = ?",
                    (endpoint,))
            else:
                keys = data.get("keys")
                if not isinstance(keys, dict) \
                        or not keys.get("p256dh") or not keys.get("auth"):
                    raise BadRequest("cles push manquantes")
                conn.execute(
                    "INSERT OR REPLACE INTO push_subscriptions "
                    "(endpoint, keys_json, created_at) VALUES (?, ?, ?)",
                    (endpoint, json.dumps(keys), int(self.clock())))
            conn.commit()
        finally:
            conn.close()
        return self.respond_json(start_response, "200 OK",
                                 {"subscribed":
                                  not data.get("unsubscribe")})

    def push_key(self, start_response):
        return self.respond_json(start_response, "200 OK", {
            "public_key": setting("vapid_public_key")})

    def service_worker(self, start_response):
        return self.respond(
            start_response, "200 OK",
            SERVICE_WORKER.encode("utf-8"),
            "application/javascript; charset=utf-8")

    # -- administration du serveur (/admin)

    def admin_authorized(self, environ):
        """Jeton admin DRONEVIEWER_ADMIN_TOKEN, cookie signe HMAC."""
        token = os.environ.get("DRONEVIEWER_ADMIN_TOKEN", "")
        if not token:
            return False
        auth = environ.get("HTTP_AUTHORIZATION", "")
        if auth.startswith("Bearer ") and hmac.compare_digest(
                auth[len("Bearer "):], token):
            return True
        cookie = environ.get("HTTP_COOKIE", "")
        match = re.search(r"dv_admin=([0-9a-f]{64})", cookie)
        if not match:
            return False
        expected = hmac.new(token.encode(), b"droneviewer-admin",
                            hashlib.sha256).hexdigest()
        return hmac.compare_digest(match.group(1), expected)

    def read_form(self, environ):
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            raise BadRequest("Content-Length invalide")
        if length < 0 or length > MAX_BODY_BYTES:
            raise BadRequest("corps trop grand")
        raw = environ["wsgi.input"].read(length) if length else b""
        parsed = urllib.parse.parse_qs(raw.decode("utf-8"))
        return {key: values[0] for key, values in parsed.items()}

    def admin_page(self, environ, start_response, message=""):
        if not os.environ.get("DRONEVIEWER_ADMIN_TOKEN"):
            body = ("<h1>Admin non configuree</h1><p>Definissez "
                    "DRONEVIEWER_ADMIN_TOKEN chez l'hebergeur pour "
                    "activer /admin.</p>")
            return self.respond(start_response, "503 Service "
                                "Unavailable", body.encode(),
                                "text/html; charset=utf-8")
        if not self.admin_authorized(environ):
            body = render_admin_login(message).encode("utf-8")
            return self.respond(start_response, "200 OK", body,
                                "text/html; charset=utf-8")
        conn = connect(self.db_path)
        try:
            values = load_settings(conn)
            now = int(self.clock())
            stats = render_analytics(analytics_payload(conn, now))
            # Modération : le strict nécessaire, ni email ni
            # coordonnées exactes.
            recent = conn.execute(
                "SELECT id, pseudo, place_name, starts_at, ends_at, "
                "ended_at, cancelled_at FROM sessions "
                "ORDER BY starts_at DESC LIMIT 50").fetchall()
            moderation = render_moderation(recent, now)
        finally:
            conn.close()
        body = render_admin_settings(
            values, message, stats, moderation).encode("utf-8")
        return self.respond(start_response, "200 OK", body,
                            "text/html; charset=utf-8")

    def admin_login(self, environ, start_response):
        form = self.read_form(environ)
        token = os.environ.get("DRONEVIEWER_ADMIN_TOKEN", "")
        if not token or not hmac.compare_digest(
                form.get("token", ""), token):
            return self.admin_page(environ, start_response,
                                   "Jeton invalide.")
        cookie = hmac.new(token.encode(), b"droneviewer-admin",
                          hashlib.sha256).hexdigest()
        body = b"OK"
        return self.respond(
            start_response, "303 See Other", body,
            "text/plain; charset=utf-8",
            [("Location", "/admin"),
             ("Set-Cookie",
              "dv_admin=%s; Path=/admin; HttpOnly; SameSite=Lax"
              % cookie)])

    def admin_save(self, environ, start_response):
        if not self.admin_authorized(environ):
            return self.respond_error(start_response,
                                      "403 Forbidden", "non autorise")
        form = self.read_form(environ)
        conn = connect(self.db_path)
        try:
            current = load_settings(conn)
            for key in SETTING_KEYS:
                value = form.get(key, "").strip()
                if key in SECRET_SETTINGS and not value:
                    continue  # vide = secret inchange
                if key == "smtp_tls":
                    value = "1" if form.get(key) else "0"
                conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value) "
                    "VALUES (?, ?)", (key, value))
            conn.commit()
            load_settings(conn)
        finally:
            conn.close()
        return self.admin_page(environ, start_response,
                               "Reglages enregistres.")

    def admin_test_email(self, environ, start_response):
        if not self.admin_authorized(environ):
            return self.respond_error(start_response,
                                      "403 Forbidden", "non autorise")
        form = self.read_form(environ)
        email = validate_email(form.get("email"), required=True)
        try:
            sent = send_plain_email(
                email, "Test droneviewer-server",
                "La passerelle mail du serveur droneviewer "
                "fonctionne.\n")
        except Exception as error:
            sent = False
            message = "Echec d'envoi : %s" % error
        else:
            message = ("Email de test envoye." if sent else
                       "Aucune passerelle mail configuree.")
        return self.admin_page(environ, start_response, message)

    def admin_export(self, environ, start_response):
        """Export pour synchronisation initiee par Google Sheet.

        Un script Google Apps Script (UrlFetchApp, declencheur
        horaire) appelle cette URL avec le jeton admin, ecrit les
        lignes dans le tableur, puis appelle /admin/purge.
        Donnees personnelles minimisees : pas d'emails, coordonnees
        arrondies a environ 5 km, pseudos et retours seulement.
        """
        if not self.admin_authorized(environ):
            return self.respond_error(start_response,
                                      "403 Forbidden", "non autorise")
        now = int(self.clock())
        conn = connect(self.db_path)
        try:
            sessions = []
            for row in conn.execute(
                    "SELECT * FROM sessions ORDER BY starts_at"):
                downloads = conn.execute(
                    "SELECT COUNT(*) AS n FROM "
                    "invitation_downloads WHERE session_id = ?",
                    (row["id"],)).fetchone()["n"]
                sessions.append({
                    "id": row["id"], "pseudo": row["pseudo"],
                    "place_name": row["place_name"],
                    "lat_approx": round(row["lat"], 2),
                    "lon_approx": round(row["lon"], 2),
                    "starts_at": row["starts_at"],
                    "ends_at": row["ends_at"],
                    "state": session_state(row, now),
                    "spectators_registered": downloads,
                    "feedback": feedback_summary(conn, row["id"]),
                })
        finally:
            conn.close()
        return self.respond_json(start_response, "200 OK",
                                 {"sessions": sessions})

    def admin_analytics(self, environ, start_response):
        """Analytics JSON : memes agregats que la section admin."""
        if not self.admin_authorized(environ):
            return self.respond_error(start_response,
                                      "403 Forbidden", "non autorise")
        conn = connect(self.db_path)
        try:
            data = analytics_payload(conn, int(self.clock()))
        finally:
            conn.close()
        return self.respond_json(start_response, "200 OK", data)

    def admin_broadcast(self, environ, start_response):
        """Message exceptionnel de l'admin, en push uniquement.

        La notification push n'a pas besoin d'email : le
        navigateur fournit un abonnement anonyme. Le serveur ne
        constitue pas de liste d'adresses pour diffuser ; les
        emails laisses pour une invitation servent a cette
        invitation et au retour d'experience, rien d'autre.
        Confirmation explicite exigee, envoi journalise.
        """
        if not self.admin_authorized(environ):
            return self.respond_error(start_response,
                                      "403 Forbidden", "non autorise")
        form = self.read_form(environ)
        subject = (form.get("subject") or "").strip()[:120]
        body = (form.get("body") or "").strip()[:2000]
        if not subject or not body:
            return self.admin_page(
                environ, start_response,
                "Message exceptionnel : sujet et texte requis.")
        if not form.get("confirm"):
            return self.admin_page(
                environ, start_response,
                "Message exceptionnel non envoye : cochez la "
                "confirmation.")
        conn = connect(self.db_path)
        try:
            push_sent = send_push_notifications(
                conn, subject, body[:180],
                self.base_url(environ) + "/")
            conn.execute(
                "INSERT INTO broadcasts (subject, body, "
                "created_at, push_sent, emails_sent) "
                "VALUES (?, ?, ?, ?, 0)",
                (subject, body, int(self.clock()), push_sent))
            conn.commit()
        finally:
            conn.close()
        return self.admin_page(
            environ, start_response,
            "Message exceptionnel envoye en push : %s "
            "notifications." % push_sent)

    def admin_purge(self, environ, start_response):
        """Purge apres synchronisation Google Sheet confirmee.

        Sessions terminees depuis plus de 30 jours : emails
        organisateur et spectateurs supprimes, coordonnees
        arrondies, jetons invalides. L'historique agrege reste
        pour la progression de la communaute.
        """
        if not self.admin_authorized(environ):
            return self.respond_error(start_response,
                                      "403 Forbidden", "non autorise")
        cutoff = int(self.clock()) - 30 * 86400
        conn = connect(self.db_path)
        try:
            old = [row["id"] for row in conn.execute(
                "SELECT id FROM sessions WHERE ends_at < ?",
                (cutoff,))]
            for session_id in old:
                conn.execute(
                    "DELETE FROM invitation_downloads "
                    "WHERE session_id = ?", (session_id,))
                conn.execute(
                    "UPDATE sessions SET organizer_email = NULL, "
                    "lat = ROUND(lat, 2), lon = ROUND(lon, 2), "
                    "token_hash = '' WHERE id = ?", (session_id,))
            conn.commit()
        finally:
            conn.close()
        return self.respond_json(start_response, "200 OK",
                                 {"purged_sessions": len(old)})

    def admin_moderate_cancel(self, environ, start_response):
        """Modération : l'admin annule/retire une session.

        Même effet que l'annulation par l'organisateur : session
        marquée annulée, SEQUENCE incrémentée (les agendas des
        participants passent en CANCELLED), historique conservé.
        Confirmation explicite exigée, action journalisée dans
        admin_actions (sans donnée personnelle).
        """
        if not self.admin_authorized(environ):
            return self.respond_error(start_response,
                                      "403 Forbidden", "non autorise")
        form = self.read_form(environ)
        session_id = form.get("session_id", "")
        if not re.fullmatch(UUID_RE, session_id):
            return self.respond_error(start_response,
                                      "400 Bad Request",
                                      "session_id invalide")
        if not form.get("confirm"):
            return self.admin_page(
                environ, start_response,
                "Modération : session non annulée, cochez la "
                "confirmation.")
        now = int(self.clock())
        conn = connect(self.db_path)
        try:
            self.load_session(conn, session_id)  # 404 si inconnue
            cursor = conn.execute(
                "UPDATE sessions SET cancelled_at = ?, ended_at = ?, "
                "sequence = sequence + 1 "
                "WHERE id = ? AND cancelled_at IS NULL",
                (now, now, session_id))
            if cursor.rowcount:
                conn.execute(
                    "INSERT INTO admin_actions "
                    "(action, session_id, created_at, detail) "
                    "VALUES ('cancel_session', ?, ?, "
                    "'annulation par moderation admin')",
                    (session_id, now))
            conn.commit()
            if cursor.rowcount:
                session = session_private(
                    conn, self.load_session(conn, session_id), now)
                notify_cancellation(
                    conn, session, self.base_url(environ))
        finally:
            conn.close()
        message = ("Session annulée par modération."
                   if cursor.rowcount else
                   "Session déjà annulée, rien à faire.")
        return self.admin_page(environ, start_response, message)

    def admin_backup(self, environ, start_response):
        """Sauvegarde cohérente de la base, téléchargée par l'admin.

        API backup de sqlite3 : copie cohérente même si le serveur
        écrit pendant l'opération, jamais de copie de fichier à
        chaud. Attention, la sauvegarde contient les données
        personnelles ET les réglages (secrets compris) : à
        protéger et chiffrer, voir le wiki « Social et serveur ».
        """
        if not self.admin_authorized(environ):
            return self.respond_error(start_response,
                                      "403 Forbidden", "non autorise")
        now = int(self.clock())
        fd, tmp_path = tempfile.mkstemp(suffix=".sqlite3")
        os.close(fd)
        try:
            source = connect(self.db_path)
            try:
                destination = sqlite3.connect(tmp_path)
                try:
                    source.backup(destination)
                finally:
                    destination.close()
                source.execute(
                    "INSERT INTO admin_actions "
                    "(action, session_id, created_at, detail) "
                    "VALUES ('backup_download', NULL, ?, "
                    "'telechargement de sauvegarde')", (now,))
                source.commit()
            finally:
                source.close()
            with open(tmp_path, "rb") as backup_file:
                body = backup_file.read()
        finally:
            os.unlink(tmp_path)
        filename = "droneviewer-server-%s.sqlite3" % (
            datetime.fromtimestamp(now, timezone.utc)
            .strftime("%Y%m%d-%H%M%S"))
        return self.respond(
            start_response, "200 OK", body,
            "application/vnd.sqlite3",
            [("Content-Disposition",
              'attachment; filename="%s"' % filename)])

    def privacy_page(self, start_response):
        """Page publique /confidentialite (RGPD, droit à l'image)."""
        conn = connect(self.db_path)
        try:
            load_settings(conn)
        finally:
            conn.close()
        body = render_confidentialite(
            setting("project_email")).encode("utf-8")
        return self.respond(start_response, "200 OK", body,
                            "text/html; charset=utf-8")

    def static_image(self, start_response, name):
        """Images d'illustration de la page publique, a cote du script."""
        candidates = [
            os.path.join(os.path.dirname(os.path.abspath(__file__)), name),
            os.path.join(os.getcwd(), name),
            os.path.expanduser(os.path.join("~/droneviewer-server", name)),
            os.path.expanduser(os.path.join("~", name)),
        ]
        data = None
        for path in candidates:
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
                break
            except OSError:
                continue
        if data is None:
            return self.respond(start_response, "404 Not Found",
                           "Image absente.", "text/plain; charset=utf-8")
        ctype = ("image/x-icon" if name.endswith(".ico") else
                 "image/png" if name.endswith(".png") else "image/jpeg")
        start_response("200 OK", [("Content-Type", ctype),
                                  ("Content-Length", str(len(data))),
                                  ("Cache-Control",
                                   "public, max-age=86400")])
        return [data]

    def public_page(self, start_response):
        conn = connect(self.db_path)
        try:
            load_settings(conn)
            sessions, _total = list_sessions(
                conn, int(self.clock()), LIST_DEFAULT_LIMIT, 0)
        finally:
            conn.close()
        body = render_page(
            sessions, setting("project_email")).encode("utf-8")
        return self.respond(start_response, "200 OK", body,
                            "text/html; charset=utf-8")

    def __call__(self, environ, start_response):
        conn = connect(self.db_path)
        try:
            load_settings(conn)
        finally:
            conn.close()
        try:
            self.send_due_feedback_emails(environ)
        except Exception:
            pass
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "/")
        try:
            if path == "/admin" and method == "GET":
                return self.admin_page(environ, start_response)
            if path == "/admin/login" and method == "POST":
                return self.admin_login(environ, start_response)
            if path == "/admin/settings" and method == "POST":
                return self.admin_save(environ, start_response)
            if path == "/admin/export.json" and method == "GET":
                return self.admin_export(environ, start_response)
            if path == "/admin/analytics.json" and method == "GET":
                return self.admin_analytics(environ, start_response)
            if path == "/admin/broadcast" and method == "POST":
                return self.admin_broadcast(environ, start_response)
            if path == "/admin/purge" and method == "POST":
                return self.admin_purge(environ, start_response)
            if path == "/admin/test-email" and method == "POST":
                return self.admin_test_email(environ, start_response)
            if path == "/admin/moderation/cancel" and method == "POST":
                return self.admin_moderate_cancel(environ,
                                                  start_response)
            if path == "/admin/sauvegarde.sqlite3" and method == "GET":
                return self.admin_backup(environ, start_response)
            if path == "/confidentialite" and method == "GET":
                return self.privacy_page(start_response)
            if path == "/" and method == "GET":
                return self.public_page(start_response)
            if path in ("/header.jpg", "/salon.jpg", "/favicon.ico", "/avatar.png") and method == "GET":
                return self.static_image(start_response, path[1:])
            if path == "/sw.js" and method == "GET":
                return self.service_worker(start_response)
            if path == "/api/push/key" and method == "GET":
                return self.push_key(start_response)
            if path == "/api/push/subscribe" and method == "POST":
                return self.push_subscribe(environ, start_response)
            match = re.fullmatch(r"/invite/(%s)" % UUID_RE, path)
            if match and method == "GET":
                return self.invite_page(
                    environ, start_response, match.group(1))
            if match and method == "POST":
                return self.invite_send(
                    environ, start_response, match.group(1))
            if path == "/api/sessions" and method == "GET":
                return self.list_route(environ, start_response)
            if path == "/api/sessions" and method == "POST":
                return self.create_session(environ, start_response)
            match = re.fullmatch(
                r"/api/sessions/(%s)/heartbeat" % UUID_RE, path)
            if match and method == "POST":
                return self.heartbeat_session(
                    environ, start_response, match.group(1))
            match = re.fullmatch(
                r"/api/sessions/(%s)/guests" % UUID_RE, path)
            if match and method == "POST":
                return self.add_guest(
                    environ, start_response, match.group(1))
            match = re.fullmatch(
                r"/api/sessions/(%s)/feedback" % UUID_RE, path)
            if match and method == "POST":
                return self.add_feedback(
                    environ, start_response, match.group(1))
            match = re.fullmatch(r"/api/sessions/(%s)" % UUID_RE, path)
            if match and method == "DELETE":
                return self.delete_session(
                    environ, start_response, match.group(1))
            return self.respond_error(start_response, "404 Not Found",
                                      "route inconnue")
        except BadRequest as error:
            return self.respond_error(start_response, "400 Bad Request",
                                      str(error))
        except LookupError as error:
            return self.respond_error(start_response, "404 Not Found",
                                      str(error))
        except PermissionError as error:
            return self.respond_error(start_response, "403 Forbidden",
                                      str(error))


SERVICE_WORKER = """
self.addEventListener('push', function(event) {
  var data = {};
  try { data = event.data.json(); } catch (e) {}
  event.waitUntil(self.registration.showNotification(
    data.title || 'droneviewer',
    {body: data.body || '', data: {url: data.url || '/'}}));
});
self.addEventListener('notificationclick', function(event) {
  event.notification.close();
  event.waitUntil(clients.openWindow(
    event.notification.data.url || '/'));
});
"""


def render_invite(session):
    """Formulaire email du spectateur, protege par captcha."""
    sitekey = setting("hcaptcha_sitekey")
    captcha = ""
    if sitekey:
        captcha = (
            '<div class="h-captcha" data-sitekey="'
            + html.escape(sitekey, quote=True) + '"></div>'
            '<script src="' + html.escape(
                CONF["DV_HCAPTCHA_SCRIPT_URL"], quote=True)
            + '" async defer></script>')
    return ("""<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="/favicon.ico">
<title>Recevoir l'invitation droneviewer</title>
<style>
body { margin: 0 auto; padding: 1.1rem 1rem; max-width: 32rem;
  font-family: system-ui, sans-serif; background: #0b0f14;
  color: #eef4f9; line-height: 1.5; }
a { color: #9fc9ff; }
input, button { font: inherit; padding: .6rem .8rem;
  border-radius: .6rem; }
input { background: #121c26; color: #eef4f9;
  border: 1px solid #22344a; width: 100%%; box-sizing: border-box; }
button { background: #1f8fff; color: #fff; border: 0;
  font-weight: 700; cursor: pointer; margin-top: .6rem; }
</style></head><body>
<h1>Recevoir l'invitation</h1>
<p>Session de vol avec <b>%s</b>, %s → %s.</p>
<p>Votre email reçoit une invitation d'agenda à accepter ou refuser, rappel inclus. L'organisateur
est notifié. Usage : invitation et retour d'expérience, purge
30 jours après, jamais de liste de diffusion. Détail :
Traduire cette page : <a href="__DV_TRANSLATE_EN_URL__">English</a> · <a href="__DV_DEEPL_URL__">DeepL</a><br>
<a href="/confidentialite">confidentialité et droit à
l'image</a>.</p>
<p>%s</p>
<form id="invite">
<label>Votre email<br>
<input type="email" id="email" required
placeholder="vous@exemple.fr"></label><br>
%s
<button>Recevoir l'invitation par email</button>
</form>
<p id="result"></p>
<script>
document.getElementById('invite').addEventListener(
'submit', function(event) {
  event.preventDefault();
  fetch(location.pathname, {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(
      {email: document.getElementById('email').value,
       captcha_token: (document.querySelector(
         '[name="h-captcha-response"]') || {}).value})})
  .then(function(r) { return r.json(); })
  .then(function(d) {
    document.getElementById('result').textContent = d.email_sent
      ? 'Invitation envoyée, vérifiez votre boîte mail.'
      : "L'envoi email n'est pas configuré sur ce serveur, "
        + 'réessayez plus tard.';
  });
});
</script>
</body></html>""" % (
        html.escape(session["pseudo"]),
        format_time(session["starts_at"]),
        format_time(session["ends_at"]),
        html.escape(IMAGE_NOTICE),
        captcha)).replace(
        '__DV_TRANSLATE_EN_URL__', CONF['DV_TRANSLATE_EN_URL']).replace(
        '__DV_DEEPL_URL__', CONF['DV_DEEPL_URL'])


def render_admin_login(message=""):
    return """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<title>droneviewer-server — admin</title></head><body>
<h1>Administration droneviewer-server</h1>
<p>%s</p>
<form method="post" action="/admin/login">
<label>Jeton admin <input type="password" name="token" required>
</label> <button>Entrer</button></form>
</body></html>""" % html.escape(message)


def _setting_field(values, key, label, secret=False):
    value = "" if secret else html.escape(values.get(key, ""),
                                          quote=True)
    placeholder = " (inchange si vide)" if secret and values.get(key) \
        else ""
    return ('<label>%s%s<br><input name="%s" value="%s" size="52">'
            '</label><br>' % (label, placeholder, key, value))


def analytics_payload(conn, now):
    """Statistiques d'usage agregees, sans donnee personnelle.

    Sert la capitalisation : progression de la communaute en
    nombre et geographiquement, sans emails ni coordonnees
    exactes (zones arrondies a environ 10 km).
    """
    def count(sql, args=()):
        return conn.execute(sql, args).fetchone()[0]
    states = {"upcoming": 0, "ongoing": 0, "past": 0,
              "cancelled": 0}
    for row in conn.execute("SELECT * FROM sessions"):
        states[session_state(row, now)] += 1
    by_month = {}
    for row in conn.execute(
            "SELECT starts_at FROM sessions "
            "WHERE cancelled_at IS NULL"):
        month = datetime.fromtimestamp(
            row[0], timezone.utc).strftime("%Y-%m")
        by_month[month] = by_month.get(month, 0) + 1
    zones = {}
    for row in conn.execute(
            "SELECT lat, lon FROM sessions "
            "WHERE cancelled_at IS NULL"):
        zone = "%s,%s" % (round(row[0], 1), round(row[1], 1))
        zones[zone] = zones.get(zone, 0) + 1
    feedback = {}
    for row in conn.execute(
            "SELECT role, choice, COUNT(*) FROM session_feedback "
            "GROUP BY role, choice"):
        feedback.setdefault(row[0], {})[row[1]] = row[2]
    return {
        "sessions_total": count("SELECT COUNT(*) FROM sessions"),
        "sessions_by_state": states,
        "organizers": count(
            "SELECT COUNT(DISTINCT pseudo) FROM sessions"),
        "spectators_registered": count(
            "SELECT COUNT(*) FROM invitation_downloads"),
        "guests": count("SELECT COUNT(*) FROM guests"),
        "push_subscriptions": count(
            "SELECT COUNT(*) FROM push_subscriptions"),
        "sessions_by_month": dict(sorted(by_month.items())),
        "zones_approx_10km": dict(sorted(
            zones.items(), key=lambda item: -item[1])),
        "feedback": feedback,
    }


def render_analytics(data):
    """Section analytics de l'admin : chiffres et barres simples."""
    def bars(mapping):
        if not mapping:
            return "<p>Aucune donnee pour le moment.</p>"
        top = max(mapping.values())
        rows = "".join(
            '<div>%s : <b>%s</b> '
            '<span style="display:inline-block;height:.7em;'
            'background:#1f8fff;border-radius:.3em;width:%s%%">'
            '</span></div>' % (
                html.escape(str(key)), value,
                int(60 * value / top) if top else 0)
            for key, value in mapping.items())
        return rows
    states = data["sessions_by_state"]
    return (
        "<h2>Analytics</h2>"
        "<p>Sessions : <b>%s</b> (a venir %s, en cours %s, "
        "passees %s, annulees %s) · organisateurs distincts : "
        "<b>%s</b> · spectateurs inscrits : <b>%s</b> · "
        "invites : <b>%s</b> · abonnements push : <b>%s</b></p>"
        "<h3>Sessions par mois</h3>%s"
        "<h3>Zones approximatives (environ 10 km)</h3>%s"
        "<h3>Retours d'experience</h3>%s"
        % (data["sessions_total"], states["upcoming"],
           states["ongoing"], states["past"],
           states["cancelled"], data["organizers"],
           data["spectators_registered"], data["guests"],
           data["push_subscriptions"],
           bars(data["sessions_by_month"]),
           bars(data["zones_approx_10km"]),
           bars({role + " / " + choice: n
                 for role, choices in data["feedback"].items()
                 for choice, n in choices.items()})))


def render_moderation(rows, now):
    """Sessions récentes et annulation par l'admin (modération).

    Pseudo, lieu nommé, date et état seulement : ni email, ni
    coordonnées exactes, ce n'est pas nécessaire pour modérer.
    """
    if not rows:
        listing = "<p>Aucune session pour le moment.</p>"
    else:
        items = []
        for row in rows:
            state = STATE_LABELS[session_state(row, now)]
            action = ""
            if row["cancelled_at"] is None:
                action = (
                    '<form method="post" '
                    'action="/admin/moderation/cancel">'
                    '<input type="hidden" name="session_id" '
                    'value="%s">'
                    '<label><input type="checkbox" name="confirm" '
                    'required> je confirme le retrait</label> '
                    '<button>Annuler / retirer</button></form>'
                    % row["id"])
            items.append(
                "<li><b>%s</b> — %s, %s → %s (%s)%s</li>" % (
                    html.escape(row["pseudo"]),
                    html.escape(row["place_name"] or "Lieu de vol"),
                    format_time(row["starts_at"]),
                    format_time(row["ends_at"]), state, action))
        listing = "<ul>%s</ul>" % "".join(items)
    return (
        "<h2>Modération des sessions</h2>"
        "<p>Retirer une session inappropriée (spam, lieu ou propos "
        "inadaptés) : elle passe en annulée comme si "
        "l'organisateur l'avait annulée, les agendas des "
        "participants sont mis à jour, l'historique reste. "
        "Chaque retrait est journalisé. Pensez d'abord au "
        "dialogue quand c'est possible : le but est de se "
        "rencontrer, pas de se méfier.</p>"
        + listing
        + "<h2>Sauvegarde de la base</h2>"
        "<p><a href=\"/admin/sauvegarde.sqlite3\">Télécharger une "
        "sauvegarde cohérente de la base (SQLite)</a>. Elle "
        "contient des données personnelles et les réglages, "
        "secrets compris : protégez-la et chiffrez-la avant tout "
        "envoi ou stockage (procédure dans le wiki, page "
        "« Social et serveur »).</p>")


def render_admin_settings(values, message="", analytics_html="",
                          moderation_html=""):
    """Reglages SMTP / API mail / VAPID, secrets jamais reaffiches."""
    fields = "".join([
        "<h2>Passerelle SMTP</h2>"
        "<p>Solution gratuite sans nom de domaine : <b>Mailjet</b> "
        "(200 emails/jour, 6000/mois, sans carte bancaire). "
        "Validez une simple adresse d'expediteur chez Mailjet, "
        "puis : hote <code>in-v3.mailjet.com</code>, port 587, "
        "utilisateur = cle API, mot de passe = cle secrete, "
        "expediteur = adresse validee.</p>",
        _setting_field(values, "smtp_host", "Hote SMTP"),
        _setting_field(values, "smtp_port", "Port (587)"),
        _setting_field(values, "smtp_user", "Utilisateur"),
        _setting_field(values, "smtp_password", "Mot de passe",
                       secret=True),
        _setting_field(values, "smtp_from", "Expediteur (From)"),
        '<label><input type="checkbox" name="smtp_tls" %s> TLS'
        '</label><br>' % ("checked" if values.get("smtp_tls", "1")
                          == "1" else ""),
        "<h2>Passerelle API mail</h2>",
        _setting_field(values, "mail_api_url", "URL de l'API mail"),
        _setting_field(values, "mail_api_token", "Jeton API",
                       secret=True),
        "<h2>Boite du projet et retour d'experience</h2>",
        _setting_field(values, "project_email",
                       "Email du projet (copie de tous les .ics, "
                       "agenda Google)"),
        _setting_field(values, "google_form_url",
                       "URL du formulaire Google de retour"),
        "<h2>Agenda Infomaniak / kSuite du projet</h2>"
        "<p>Avec un jeton API limite au calendrier et "
        "l'identifiant du calendrier du projet, chaque session "
        "est creee directement dans cet agenda et les "
        "participants recoivent une invitation a accepter ou "
        "refuser. Sans ces reglages, repli sur les invitations "
        "iTIP par email.</p>",
        _setting_field(values, "infomaniak_calendar_token",
                       "Jeton API calendrier Infomaniak",
                       secret=True),
        _setting_field(values, "infomaniak_calendar_id",
                       "Identifiant du calendrier du projet"),
        _setting_field(values, "infomaniak_calendar_timezone",
                       "Fuseau du calendrier (Europe/Paris)"),
        "<h2>Captcha anti-bot (hCaptcha, remunerateur)</h2>"
        "<p>Protege le formulaire email d'invitation. hCaptcha "
        "remunere le site pour les defis resolus. Sans cle, pas "
        "de captcha.</p>",
        _setting_field(values, "hcaptcha_sitekey", "Cle de site"),
        _setting_field(values, "hcaptcha_secret", "Cle secrete",
                       secret=True),
        "<h2>Notifications push (VAPID)</h2>",
        _setting_field(values, "vapid_public_key", "Cle publique"),
        _setting_field(values, "vapid_private_key", "Cle privee",
                       secret=True),
        _setting_field(values, "vapid_subject",
                       "Contact (mailto:...)"),
    ])
    return """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>droneviewer-server — reglages</title>
<style>body{margin:0 auto;padding:1.1rem 1rem;max-width:36rem;
font-family:system-ui,sans-serif;background:#0b0f14;color:#eef4f9;
line-height:1.5}input{background:#121c26;color:#eef4f9;
border:1px solid #22344a;border-radius:.5rem;padding:.45rem .6rem;
margin:.15rem 0 .5rem}button{background:#1f8fff;color:#fff;border:0;
border-radius:999px;padding:.55rem 1.1rem;font-weight:700;
cursor:pointer}</style></head><body>
<h1>Reglages droneviewer-server</h1>
<p>%s</p>
<p>Le serveur doit pouvoir envoyer des emails : configurez la
passerelle SMTP <b>ou</b> l'API mail. Les secrets ne sont jamais
reaffiches ; laissez vide pour les conserver.</p>
<form method="post" action="/admin/settings">%s
<button>Enregistrer les reglages</button></form>
<h2>Tester l'envoi</h2>
<form method="post" action="/admin/test-email">
<label>Email de test <input type="email" name="email" required>
</label> <button>Envoyer un email de test</button></form>
<h2>Certificat HTTPS du projet</h2>
<p>Domaine du projet (variable d'environnement
<code>DRONEVIEWER_DOMAIN</code>) : <b>%s</b></p>
<p>Le renouvellement Let's Encrypt est porte par l'hebergeur
de ce serveur. A chaque renouvellement, le certificat public
est pousse dans le depot GitHub du projet ; les droneviewer le
redescendent lors des mises a jour et par synchro planifiee,
y compris quand leur certificat local est perime. La cle
privee ne transite jamais par le depot public.</p>
<h2>Message exceptionnel</h2>
<p>Message rare a toute la communaute, en notification push
aux abonnes uniquement : aucun email n'est utilise ni stocke
pour diffuser. A reserver aux annonces importantes (securite,
changement de service). Chaque envoi est journalise.</p>
<form method="post" action="/admin/broadcast">
<label>Sujet <input name="subject" maxlength="120" required>
</label><br>
<label>Message <textarea name="body" rows="4" cols="40"
maxlength="2000" required></textarea></label><br>
<label><input type="checkbox" name="confirm" required>
Je confirme l'envoi a toute la communaute</label><br>
<button>Envoyer le message exceptionnel</button></form>
%s
%s
</body></html>""" % (html.escape(message), fields,
                     html.escape(os.environ.get(
                         "DRONEVIEWER_DOMAIN") or "non defini"),
                     moderation_html, analytics_html)



def render_confidentialite(contact_email=""):
    """Mentions de confidentialité (RGPD) et droit à l'image.

    Décrit ce que le serveur fait réellement, rien de plus : pas
    de conformité juridique certifiée, une information claire,
    à relire et compléter (responsable, adresse de contact)
    avant la mise en service publique.
    """
    if contact_email:
        contact = ('<a href="mailto:%s">%s</a>'
                   % (html.escape(contact_email, quote=True),
                      html.escape(contact_email)))
    else:
        contact = ("l'adresse de contact du projet "
                   "(à compléter ici avant la mise en service "
                   "publique)")
    return """<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>droneviewer — confidentialité et droit à l'image</title>
<style>
body { margin: 0 auto; padding: 1.1rem 1rem 2rem; max-width: 36rem;
  font-family: system-ui, sans-serif; background: #0b0f14;
  color: #eef4f9; line-height: 1.55; }
a { color: #9fc9ff; }
h1 { font-size: 1.5rem; } h2 { font-size: 1.15rem; margin-top: 1.4rem; }
</style></head><body>
<h1>Confidentialité et droit à l'image</h1>
<p>Ce serveur sert à une seule chose : permettre à un opérateur
droneviewer qui le choisit d'inviter des spectateurs à une session
de vol, comme un rendez-vous. Pas de compte, pas de publicité,
pas de revente de données, pas de liste de diffusion. Cette page
explique, simplement, quelles données sont traitées et pourquoi.
Le responsable du traitement est l'auteur du projet, joignable à
l'adresse de contact en bas de cette page.</p>

<h2>Qui collecte quoi, et pourquoi</h2>
<ul>
<li><b>Organisateur qui publie une session</b> : un pseudo, le lieu
nommé (par exemple « plaine de jeux »), les horaires, un message
éventuel, et les coordonnées du lieu. En précision « approchée »,
les coordonnées sont arrondies à environ 500 m avant stockage ;
en précision « exacte », elles sont stockées telles quelles. Son
email est optionnel : il sert à lui envoyer son rendez-vous, à le
prévenir qu'un spectateur a récupéré l'invitation et à lui
demander un retour d'expérience.</li>
<li><b>Spectateur qui demande l'invitation</b> : son email, pour
recevoir le rendez-vous (.ics) contenant le lieu exact, puis un
retour d'expérience après la session. Si l'organisateur a laissé
son email, il est prévenu de ce téléchargement et reçoit l'email
du spectateur : c'est écrit sur le formulaire, avant l'envoi.</li>
<li><b>Invité qui s'annonce</b> : un pseudo, affiché publiquement
avec la session.</li>
<li><b>Abonné aux notifications push</b> : l'abonnement anonyme
fourni par son navigateur (une adresse technique et des clés),
sans email ni identité, pour être prévenu des nouvelles sessions
et des messages exceptionnels du projet. Désabonnement possible
dans le navigateur.</li>
<li><b>Retours d'expérience</b> : le choix parmi les réponses
proposées et un commentaire éventuel, rattachés à la session,
jamais à une notation des personnes.</li>
<li><b>Technique</b> : l'adresse IP sert en mémoire, le temps
d'une heure, à limiter les créations abusives ; elle n'est pas
écrite en base. Aucun cookie public ; seul l'administrateur du
serveur reçoit un cookie de connexion à /admin.</li>
</ul>

<h2>Ce qui est public, ce qui ne l'est pas</h2>
<p>Public : le pseudo de l'organisateur, le lieu <b>nommé</b>, les
horaires, les pseudos des invités annoncés et les retours
d'expérience agrégés. Les coordonnées exactes ne sont jamais
affichées sur le site : elles ne voyagent que dans le .ics envoyé
par email au spectateur qui l'a demandé, à l'organisateur, et en
copie à la boîte du projet si elle est configurée (pour son
agenda). Les emails ne sont jamais affichés, ni utilisés pour
diffuser : le message exceptionnel à la communauté part en
notification push uniquement, sans email.</p>

<h2>Combien de temps</h2>
<p>L'historique des sessions (pseudo, lieu nommé, horaires,
retours agrégés) est conservé : il montre la progression de la
communauté, et c'est le principe du rendez-vous public. En
revanche, une purge supprime, pour les sessions terminées depuis
plus de 30 jours, les emails de l'organisateur et des
spectateurs, arrondit les coordonnées à environ 5 km et invalide
les jetons. L'abonnement push est conservé jusqu'au
désabonnement.</p>

<h2>Qui d'autre voit ces données</h2>
<p>L'hébergeur du serveur, et la passerelle d'envoi d'emails
(SMTP ou API mail) pour les messages qu'elle transporte. Si le
captcha anti-bot hCaptcha est activé sur le formulaire
d'invitation, le défi est traité par hCaptcha. Si l'administrateur
a configuré une synchronisation vers un tableur ou un formulaire
de retour externe, seuls des agrégats minimisés y partent : pas
d'emails, coordonnées arrondies à environ 5 km. Personne d'autre,
et rien n'est vendu ni loué.</p>

<h2>Vos droits</h2>
<p>Vous pouvez demander l'accès à vos données, leur rectification
ou leur effacement, et vous opposer à leur traitement, en
écrivant à %s. Précisez le pseudo et la date de la session
concernée ; le jeton reçu à la création aide à prouver que c'est
bien la vôtre. Une session peut aussi être annulée à tout moment
par son organisateur, et retirée par l'administrateur du serveur
en cas d'abus.</p>

<h2>Droit à l'image</h2>
<p>%s</p>

<h2>Petites lignes, puisque vous êtes encore là</h2>
<p style="font-size:.72rem;color:#8fa3b8">Bravo, vous faites partie
des trois personnes au monde qui lisent les petites lignes, les
deux autres sont des juristes et ils s'ennuient. Donc, en résumé :
ce projet est bénévole, gratuit, sans garantie d'aucune sorte, ni
que le drone décolle, ni qu'il revienne, ni que la météo coopère,
ni que le spectateur apporte la petite bière évoquée ailleurs.
L'organisateur vole sous sa responsabilité, dans le respect de la
réglementation en vigueur, et le spectateur assiste sous la
sienne, de préférence avec des chaussures adaptées au terrain.
Les auteurs du projet ne sont responsables ni des rencontres, ni
des lapins posés, ni des batteries oubliées, ni des cœurs brisés
devant un flux vidéo en retard. Les données décrites ci-dessus
sont traitées comme décrit ci-dessus, ce qui, convenons-en, est
déjà plus honnête que la plupart des petites lignes. Si un
article de cette page devenait illégal, les autres restent, et
on réécrira celui-là en soupirant. Aucun drone n'a été maltraité
pour rédiger cette page. En utilisant ce service, vous acceptez
tout ceci, y compris le fait que vous ne l'aviez probablement pas
lu avant d'arriver ici.</p>

<p><a href="/">Retour aux sessions</a></p>
</body></html>""" % (contact, html.escape(IMAGE_NOTICE))


# ---------------------------------------------------------------- page publique

STATE_LABELS = {
    "upcoming": "À venir",
    "ongoing": "En cours",
    "past": "Passée",
    "cancelled": "Annulée",
}


def format_time(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime(
        "%d/%m %H:%M UTC")


def render_session(session):
    """Une carte HTML. Tout texte d'origine utilisateur est échappé."""
    state = session["state"]
    precision = "lieu exact dans l'invitation par email"
    guests = ""
    if session["guests"]:
        guests = "<br>Invités : %s" % ", ".join(
            html.escape(guest["pseudo"])
            for guest in session["guests"])
    ics_link = ""
    if state in ("upcoming", "ongoing"):
        ics_link = ('<br>📅 <a href="/invite/%s">'
                    "Recevoir l'invitation à accepter (rappel 30 min)</a>"
                    % session["id"])
    return """<article class="session %s">
<h2>%s <span class="state">%s</span></h2>
<p>📍 %s (%s)<br>
🕐 %s → %s%s%s</p>
</article>""" % (
        state,
        html.escape(session["pseudo"]),
        STATE_LABELS[state],
        html.escape(session.get("place_name") or "Lieu de vol"),
        precision,
        format_time(session["starts_at"]),
        format_time(session["ends_at"]),
        guests, ics_link)


def render_page(sessions, contact_email=""):
    # Page publique du projet : c'est elle qu'un relecteur externe
    # (par exemple eu.org) consultera. Elle présente le projet,
    # renvoie au dépôt de code et donne le contact, en plus des
    # sessions. L'URL du dépôt est surchargeable par
    # DRONEVIEWER_REPO_URL pour les déploiements tiers.
    repo_url = os.environ.get(
        "DRONEVIEWER_REPO_URL", CONF["DV_GITHUB_REPO_URL"])
    contact = ""
    if contact_email:
        contact = (' · Contact : <a href="mailto:%s">%s</a>'
                   % (html.escape(contact_email, quote=True),
                      html.escape(contact_email)))
    if sessions:
        cards = "\n".join(render_session(s) for s in sessions)
    else:
        cards = ("<p>Aucune session pour le moment. "
                 "La prochaine invitation apparaîtra ici.</p>")
    return """<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>droneviewer — sessions de vol</title>
<style>
* { box-sizing: border-box; }
body { margin: 0 auto; padding: 1.1rem 1rem 2rem; max-width: 36rem;
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  background: #0b0f14; color: #eef4f9; line-height: 1.5; }
h1 { font-size: 1.6rem; margin: .4rem 0 .2rem; }
.sub { color: #b8c4d0; margin: 0 0 1rem; }
a { color: #9fc9ff; }
.session { background: #121c26; border: 1px solid #22344a;
  border-radius: 1rem; padding: .8rem 1.1rem; margin: .6rem 0; }
.session h2 { font-size: 1.1rem; margin: .2rem 0 .4rem; }
.session p { color: #c9d6e2; margin: .2rem 0 .4rem; }
.session.ongoing { border-color: #1f8fff; }
.session.ongoing .state { color: #35d07f; }
.session.upcoming { border-color: #35d07f; }
.session.upcoming .state { color: #7db8ff; }
.session.past, .session.cancelled { opacity: .55; filter: grayscale(1); }
.session.past .state, .session.cancelled .state { color: #9aa7b4; }
.state { font-size: .85rem; font-weight: 700; }
.warn { background: #121c26; border: 1px solid #22344a;
  border-radius: 1rem; padding: .8rem 1.1rem; margin-top: 1rem;
  color: #c9d6e2; font-size: .92rem; }
</style></head><body>
<img src="/header.jpg" alt="Un opérateur, son drone, la carte
droneviewer et deux spectateurs regardant la vidéo sur leurs
téléphones" style="width:100%%;border-radius:1rem">
<h1>🛸 Sessions droneviewer</h1>
<p class="sub">Ce site annonce les sessions de vol partagées : le
pilote y donne rendez-vous à ses spectateurs, qui voient le retour
caméra du drone en direct sur leur téléphone, aux côtés de
l'opérateur, sans application à installer. Choisissez une session,
venez sur place à l'heure dite, rejoignez le point d'accès
droneviewer : la vidéo s'affiche dans votre navigateur.</p>
%s
<p><button id="push">🔔 Recevoir les notifications des
nouvelles sessions</button></p>
<details class="warn"><summary><b>Spectateurs : bienvenue, et quelques
recommandations</b></summary>
<ul>
<li>À l'heure, téléphone chargé.</li>
<li>Sur place : point d'accès droneviewer, vidéo dans le navigateur.</li>
<li>Aux côtés de l'opérateur, jamais sous le drone.</li>
<li>Tenue adaptée au terrain. Une p'tite bière, c'est bienvenu ;-)</li>
</ul></details>
<details class="warn"><summary><b>Opérateurs : publier une
session</b></summary><p>%s</p></details>
<img src="/salon.jpg" alt="Les mêmes personnages devant un
téléviseur montrant la vue aérienne du village, la carte
droneviewer sur la table" style="width:100%%;border-radius:1rem;
margin-top:1rem">
<p><a href="/confidentialite">Confidentialité, données
personnelles et droit à l'image</a><br>
Code source et documentation :
<a href="%s">%s</a>%s</p>
<script>
function urlBase64ToUint8Array(base64) {
  var padding = '='.repeat((4 - base64.length %% 4) %% 4);
  var raw = atob((base64 + padding).replace(/-/g, '+')
    .replace(/_/g, '/'));
  return Uint8Array.from(raw, function(c) {
    return c.charCodeAt(0); });
}
document.getElementById('push').addEventListener('click',
function() {
  if (!('serviceWorker' in navigator) || !('PushManager' in window)) {
    alert('Notifications push non prises en charge ici.');
    return;
  }
  navigator.serviceWorker.register('/sw.js').then(function(reg) {
    return fetch('/api/push/key').then(function(r) {
      return r.json();
    }).then(function(d) {
      if (!d.public_key) {
        alert("Push non configuré sur ce serveur.");
        return;
      }
      return reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(d.public_key)
      }).then(function(sub) {
        return fetch('/api/push/subscribe', {method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(sub.toJSON())});
      }).then(function() {
        alert('Notifications activées pour les nouvelles sessions.');
      });
    });
  }).catch(function() {
    alert('Activation des notifications refusée ou impossible.');
  });
});
</script>
</body></html>""" % (cards, html.escape(WARNING),
                      html.escape(repo_url, quote=True),
                      html.escape(repo_url), contact)


# ---------------------------------------------------------------- entrée WSGI

def default_db_path():
    return os.environ.get(
        "DRONEVIEWER_SERVER_DB",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "sessions.sqlite3"))


application = Server(default_db_path())


if __name__ == "__main__":
    from wsgiref.simple_server import make_server
    port = int(os.environ.get("DRONEVIEWER_SERVER_PORT",
                              CONF.get("DV_SERVER_PORT", "8899")))
    print("droneviewer-server sur le port %d "
          "(Ctrl-C pour arrêter)" % port)
    make_server("127.0.0.1", port, application).serve_forever()
