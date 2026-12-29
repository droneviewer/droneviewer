#!/usr/bin/env python3
"""droneviewer lightweight DLNA/UPnP media server (calm mode only).

Why not Debian minidlna: measured 2026-12-17, its dependency closure on
this rootfs is 133 packages / 61.7 MiB download (full ffmpeg stack,
fonts, X11 libs...) for a gallery that only has to serve already-encoded
files. This stdlib-only server does SSDP discovery + ContentDirectory
Browse + HTTP file serving with Range, no transcoding, no database,
no writes to the SD card. The manager stops it while a stream is
active, exactly like the admin interface.

Media directory: /var/lib/droneviewer/media (future recording gallery).
Listing is rebuilt on each Browse (calm mode, tiny directory), which
replaces inotify and any on-disk cache.
"""
import hashlib
import json
import mimetypes
import os
import re
import signal
import shutil
import socket
import subprocess
import struct
import sys
import threading
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

import dvconfig

CONF = dvconfig.CONF  # URL/parametres : config/droneviewer.conf

CONFIG = CONF["DV_ETC_DIR"] + "/dlna.json"
MEDIA_EXT = {".mp4", ".m4v", ".mov", ".mkv", ".avi", ".webm", ".mp3",
             ".m4a", ".aac", ".ogg", ".flac", ".jpg", ".jpeg", ".png"}
SSDP_ADDR = "239.255.255.250"
SSDP_PORT = 1900

cfg = {"friendly_name": "droneviewer",
       "media_dir": "/var/lib/droneviewer/media",
       "port": dvconfig.get_int("DV_DLNA_PORT", 8200),
       "iface": CONF["DV_WIFI_IFACE"]}
try:
    with open(CONFIG) as f:
        cfg.update(json.load(f))
except Exception:
    pass

MEDIA_DIR = cfg["media_dir"]
PORT = int(cfg["port"])
FRIENDLY = cfg["friendly_name"]


def log(*a):
    print("droneviewer-dlna:", *a, flush=True)


def device_uuid():
    seed = "droneviewer"
    try:
        with open("/sys/class/net/%s/address" % cfg["iface"]) as f:
            seed += f.read().strip()
    except OSError:
        pass
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, seed))


UUID = device_uuid()
USN_ROOT = "uuid:" + UUID
SERVICES = [
    ("urn:schemas-upnp-org:device:MediaServer:1", USN_ROOT),
    ("upnp:rootdevice", USN_ROOT + "::upnp:rootdevice"),
    ("urn:schemas-upnp-org:service:ContentDirectory:1",
     USN_ROOT + "::urn:schemas-upnp-org:service:ContentDirectory:1"),
    ("urn:schemas-upnp-org:service:ConnectionManager:1",
     USN_ROOT + "::urn:schemas-upnp-org:service:ConnectionManager:1"),
]


def local_ip():
    try:
        with open("/run/droneviewer/state.json") as f:
            ip = json.load(f).get("ip")
            if ip:
                return ip
    except Exception:
        pass
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.4.1", 80))
        return s.getsockname()[0]
    except OSError:
        return "192.168.4.1"
    finally:
        s.close()


def location():
    return "http://%s:%d/description.xml" % (local_ip(), PORT)


# ---------------------------------------------------------------- media
_scan_cache = {"ts": 0.0, "media": []}


def scan_media_cached():
    now = time.time()
    if now - _scan_cache["ts"] < 5:
        return list(_scan_cache["media"])
    media = scan_media()
    _scan_cache.update(ts=now, media=media)
    return list(media)


def system_update_id():
    """UpdateID qui change quand la galerie change : les TV
    relisent la liste apres un nouvel enregistrement."""
    media = scan_media_cached()
    seed = "|".join("%s:%d:%d" % item for item in media)
    return int(hashlib.sha256(seed.encode()).hexdigest()[:8], 16) \
        % 2147483647 or 1


def scan_media():
    """[(relpath, size, mtime)] sorted by name, recursive, capped."""
    # Niveau supérieur seulement : les répertoires de captures
    # de post-production portent des JPEG qui ne sont pas des
    # vidéos de galerie et polluaient la liste DLNA.
    out = []
    try:
        names = sorted(os.listdir(MEDIA_DIR))
    except OSError:
        return out
    for name in names:
        if os.path.splitext(name)[1].lower() not in MEDIA_EXT \
                or name.endswith(".part.mp4"):
            continue
        full = os.path.join(MEDIA_DIR, name)
        try:
            st = os.stat(full)
        except OSError:
            continue
        if not os.path.isfile(full):
            continue
        out.append((name, st.st_size, int(st.st_mtime)))
        if len(out) >= 2000:
            break
    return out


def upnp_class(rel):
    ext = os.path.splitext(rel)[1].lower()
    if ext in (".mp3", ".m4a", ".aac", ".ogg", ".flac"):
        return "object.item.audioItem.musicTrack"
    if ext in (".jpg", ".jpeg", ".png"):
        return "object.item.imageItem.photo"
    return "object.item.videoItem"


def didl_item(rel, size, host):
    title = os.path.splitext(os.path.basename(rel))[0]
    mime = mimetypes.guess_type(rel)[0] or "video/mp4"
    url = "http://%s:%d/media/%s" % (
        host, PORT, urllib.parse.quote(rel))
    return (
        '<item id="%s" parentID="0" restricted="1">'
        "<dc:title>%s</dc:title>"
        "<upnp:class>%s</upnp:class>"
        '<res protocolInfo="http-get:*:%s:DLNA.ORG_OP=01;'
        'DLNA.ORG_CI=0;DLNA.ORG_FLAGS='
        '01700000000000000000000000000000" size="%d">%s</res>'
        "</item>" % (escape(rel, {'"': "&quot;"}), escape(title),
                     upnp_class(rel), mime, size, escape(url)))


def didl_container(host):
    return (
        '<container id="0" parentID="-1" restricted="1" '
        'childCount="%d"><dc:title>%s</dc:title>'
        "<upnp:class>object.container.storageFolder</upnp:class>"
        "</container>" % (len(scan_media_cached()), escape(FRIENDLY)))


def browse(object_id, flag, start, count, host):
    media = scan_media_cached()
    if flag == "BrowseMetadata":
        if object_id in ("0", ""):
            result = didl_container(host)
            return result, 1, 1
        for rel, size, _ in media:
            if rel == object_id:
                return didl_item(rel, size, host), 1, 1
        return "", 0, 0
    # BrowseDirectChildren on root: flat gallery, newest first would
    # surprise nobody but name order is deterministic for tests.
    total = len(media)
    if count <= 0:
        count = total
    page = media[start:start + count]
    result = "".join(didl_item(rel, size, host)
                     for rel, size, _ in page)
    return result, len(page), total


# ---------------------------------------------------------------- SSDP
class SSDP(threading.Thread):
    daemon = True

    def __init__(self):
        super().__init__(name="ssdp")
        self.stop_flag = threading.Event()
        self.sock = None

    def _send(self, msg, addr):
        try:
            self.sock.sendto(msg.encode(), addr)
        except OSError:
            pass

    def notify(self, alive=True):
        nts = "ssdp:alive" if alive else "ssdp:byebye"
        for nt, usn in SERVICES:
            lines = ["NOTIFY * HTTP/1.1",
                     "HOST: %s:%d" % (SSDP_ADDR, SSDP_PORT),
                     "NT: " + nt, "NTS: " + nts, "USN: " + usn]
            if alive:
                lines += ["LOCATION: " + location(),
                          "CACHE-CONTROL: max-age=1800",
                          "SERVER: Linux/6 UPnP/1.0 droneviewer-dlna/1.0"]
            self._send("\r\n".join(lines) + "\r\n\r\n",
                       (SSDP_ADDR, SSDP_PORT))

    def respond(self, addr, st):
        for nt, usn in SERVICES:
            if st not in ("ssdp:all", nt, USN_ROOT):
                continue
            msg = "\r\n".join([
                "HTTP/1.1 200 OK",
                "CACHE-CONTROL: max-age=1800",
                "DATE: " + time.strftime("%a, %d %b %Y %H:%M:%S GMT",
                                         time.gmtime()),
                "EXT:", "LOCATION: " + location(),
                "SERVER: Linux/6 UPnP/1.0 droneviewer-dlna/1.0",
                "ST: " + nt, "USN: " + usn]) + "\r\n\r\n"
            self._send(msg, addr)

    def run(self):
        while not self.stop_flag.is_set():
            try:
                self.sock = socket.socket(socket.AF_INET,
                                          socket.SOCK_DGRAM,
                                          socket.IPPROTO_UDP)
                self.sock.setsockopt(socket.SOL_SOCKET,
                                     socket.SO_REUSEADDR, 1)
                self.sock.bind(("", SSDP_PORT))
                mreq = struct.pack("4s4s",
                                   socket.inet_aton(SSDP_ADDR),
                                   socket.inet_aton(local_ip()))
                self.sock.setsockopt(socket.IPPROTO_IP,
                                     socket.IP_ADD_MEMBERSHIP, mreq)
                self.sock.settimeout(2)
                break
            except OSError as e:
                log("ssdp bind retry:", e)
                time.sleep(5)
        log("ssdp up, location", location())
        for _ in range(2):
            self.notify(True)
            time.sleep(0.2)
        last_notify = time.time()
        while not self.stop_flag.is_set():
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                if time.time() - last_notify > 600:
                    self.notify(True)
                    last_notify = time.time()
                continue
            except OSError:
                break
            text = data.decode("utf-8", "replace")
            if text.startswith("M-SEARCH"):
                m = re.search(r"(?im)^ST:\s*(.+?)\s*$", text)
                self.respond(addr, m.group(1) if m else "ssdp:all")

    def stop(self):
        self.stop_flag.set()
        if self.sock:
            try:
                self.notify(False)
            except Exception:
                pass


# ---------------------------------------------------------------- HTTP
DESCRIPTION = """<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
<specVersion><major>1</major><minor>0</minor></specVersion>
<device>
<deviceType>urn:schemas-upnp-org:device:MediaServer:1</deviceType>
<friendlyName>{name}</friendlyName>
<manufacturer>droneviewer</manufacturer>
<modelName>droneviewer gallery (calm mode)</modelName>
<modelNumber>1</modelNumber>
<serialNumber>{uuid}</serialNumber>
<UDN>uuid:{uuid}</UDN>
<serviceList>
<service>
<serviceType>urn:schemas-upnp-org:service:ContentDirectory:1</serviceType>
<serviceId>urn:upnp-org:serviceId:ContentDirectory</serviceId>
<SCPDURL>/cds.xml</SCPDURL>
<controlURL>/control/cds</controlURL>
<eventSubURL>/event/cds</eventSubURL>
</service>
<service>
<serviceType>urn:schemas-upnp-org:service:ConnectionManager:1</serviceType>
<serviceId>urn:upnp-org:serviceId:ConnectionManager</serviceId>
<SCPDURL>/cm.xml</SCPDURL>
<controlURL>/control/cm</controlURL>
<eventSubURL>/event/cm</eventSubURL>
</service>
</serviceList>
</device>
</root>
"""

SCPD_CDS = """<?xml version="1.0"?>
<scpd xmlns="urn:schemas-upnp-org:service-1-0">
<specVersion><major>1</major><minor>0</minor></specVersion>
<actionList>
<action><name>Browse</name><argumentList>
<argument><name>ObjectID</name><direction>in</direction>
<relatedStateVariable>A_ARG_TYPE_ObjectID</relatedStateVariable></argument>
<argument><name>BrowseFlag</name><direction>in</direction>
<relatedStateVariable>A_ARG_TYPE_BrowseFlag</relatedStateVariable></argument>
<argument><name>Filter</name><direction>in</direction>
<relatedStateVariable>A_ARG_TYPE_Filter</relatedStateVariable></argument>
<argument><name>StartingIndex</name><direction>in</direction>
<relatedStateVariable>A_ARG_TYPE_Index</relatedStateVariable></argument>
<argument><name>RequestedCount</name><direction>in</direction>
<relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
<argument><name>SortCriteria</name><direction>in</direction>
<relatedStateVariable>A_ARG_TYPE_SortCriteria</relatedStateVariable></argument>
<argument><name>Result</name><direction>out</direction>
<relatedStateVariable>A_ARG_TYPE_Result</relatedStateVariable></argument>
<argument><name>NumberReturned</name><direction>out</direction>
<relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
<argument><name>TotalMatches</name><direction>out</direction>
<relatedStateVariable>A_ARG_TYPE_Count</relatedStateVariable></argument>
<argument><name>UpdateID</name><direction>out</direction>
<relatedStateVariable>A_ARG_TYPE_UpdateID</relatedStateVariable></argument>
</argumentList></action>
<action><name>GetSystemUpdateID</name><argumentList>
<argument><name>Id</name><direction>out</direction>
<relatedStateVariable>SystemUpdateID</relatedStateVariable></argument>
</argumentList></action>
<action><name>GetSearchCapabilities</name><argumentList>
<argument><name>SearchCaps</name><direction>out</direction>
<relatedStateVariable>SearchCapabilities</relatedStateVariable></argument>
</argumentList></action>
<action><name>GetSortCapabilities</name><argumentList>
<argument><name>SortCaps</name><direction>out</direction>
<relatedStateVariable>SortCapabilities</relatedStateVariable></argument>
</argumentList></action>
</actionList>
<serviceStateTable>
<stateVariable sendEvents="no"><name>A_ARG_TYPE_ObjectID</name>
<dataType>string</dataType></stateVariable>
<stateVariable sendEvents="no"><name>A_ARG_TYPE_BrowseFlag</name>
<dataType>string</dataType></stateVariable>
<stateVariable sendEvents="no"><name>A_ARG_TYPE_Filter</name>
<dataType>string</dataType></stateVariable>
<stateVariable sendEvents="no"><name>A_ARG_TYPE_Index</name>
<dataType>ui4</dataType></stateVariable>
<stateVariable sendEvents="no"><name>A_ARG_TYPE_Count</name>
<dataType>ui4</dataType></stateVariable>
<stateVariable sendEvents="no"><name>A_ARG_TYPE_SortCriteria</name>
<dataType>string</dataType></stateVariable>
<stateVariable sendEvents="no"><name>A_ARG_TYPE_Result</name>
<dataType>string</dataType></stateVariable>
<stateVariable sendEvents="no"><name>A_ARG_TYPE_UpdateID</name>
<dataType>ui4</dataType></stateVariable>
<stateVariable sendEvents="yes"><name>SystemUpdateID</name>
<dataType>ui4</dataType></stateVariable>
<stateVariable sendEvents="no"><name>SearchCapabilities</name>
<dataType>string</dataType></stateVariable>
<stateVariable sendEvents="no"><name>SortCapabilities</name>
<dataType>string</dataType></stateVariable>
</serviceStateTable>
</scpd>
"""

SCPD_CM = """<?xml version="1.0"?>
<scpd xmlns="urn:schemas-upnp-org:service-1-0">
<specVersion><major>1</major><minor>0</minor></specVersion>
<actionList>
<action><name>GetProtocolInfo</name><argumentList>
<argument><name>Source</name><direction>out</direction>
<relatedStateVariable>SourceProtocolInfo</relatedStateVariable></argument>
<argument><name>Sink</name><direction>out</direction>
<relatedStateVariable>SinkProtocolInfo</relatedStateVariable></argument>
</argumentList></action>
<action><name>GetCurrentConnectionIDs</name><argumentList>
<argument><name>ConnectionIDs</name><direction>out</direction>
<relatedStateVariable>CurrentConnectionIDs</relatedStateVariable></argument>
</argumentList></action>
</actionList>
<serviceStateTable>
<stateVariable sendEvents="no"><name>SourceProtocolInfo</name>
<dataType>string</dataType></stateVariable>
<stateVariable sendEvents="no"><name>SinkProtocolInfo</name>
<dataType>string</dataType></stateVariable>
<stateVariable sendEvents="no"><name>CurrentConnectionIDs</name>
<dataType>string</dataType></stateVariable>
</serviceStateTable>
</scpd>
"""


def soap_response(service, action, inner):
    return ('<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"'
            ' s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            '<u:%sResponse xmlns:u="urn:schemas-upnp-org:service:%s:1">'
            "%s</u:%sResponse></s:Body></s:Envelope>"
            % (action, service, inner, action))


def soap_text(root, tag):
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1] == tag:
            return (el.text or "").strip()
    return ""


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


_remux_locks = {}
_remux_locks_guard = threading.Lock()


def _is_fragmented_mp4(path):
    """MP4 fragmenté des enregistrements go2rtc : moof avant mdat.

    VLC sur Android TV (Sony) affiche un écran noir sur ces
    fichiers servis tels quels, alors que les MP4 classiques
    (DJI, Bebop remuxé) passent. Le contenu est sain : c'est
    l'enveloppe par fragments d'une image qui le perd.
    """
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
    except OSError:
        return False
    return b"moof" in head and b"mdat" in head and \
        head.index(b"moof") < head.index(b"mdat")


def dlna_playable_path(full):
    """Chemin lisible en DLNA, remuxé en MP4 classique si besoin.

    Remuxage sans transcodage (copie des flux, moov en tête),
    mis en cache hors galerie, clé taille et date : la première
    lecture attend quelques secondes, les suivantes sont
    immédiates et cherchables par plages. En cas d'échec, le
    fichier d'origine est servi tel quel.
    """
    if os.path.splitext(full)[1].lower() != ".mp4" \
            or not _is_fragmented_mp4(full) \
            or not shutil.which("ffmpeg"):
        return full
    try:
        st = os.stat(full)
    except OSError:
        return full
    cache_dir = os.environ.get(
        "CACHE_DIRECTORY", "/var/cache/droneviewer-dlna").split(":")[0]
    key = hashlib.sha256(("%s|%d|%d" % (
        os.path.basename(full), st.st_size,
        int(st.st_mtime))).encode()).hexdigest()[:24]
    cached = os.path.join(cache_dir, key + ".mp4")
    if os.path.isfile(cached) and os.path.getsize(cached) > 0:
        return cached
    with _remux_locks_guard:
        lock = _remux_locks.setdefault(key, threading.Lock())
    with lock:
        if os.path.isfile(cached) and os.path.getsize(cached) > 0:
            return cached
        try:
            os.makedirs(cache_dir, exist_ok=True)
            tmp = cached + ".tmp.mp4"
            result = subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-y",
                 "-i", full, "-map", "0", "-c", "copy",
                 "-movflags", "+faststart", tmp],
                timeout=300, capture_output=True)
            if result.returncode == 0 and os.path.getsize(tmp) > 0:
                os.replace(tmp, cached)
                log("remux DLNA prêt :", os.path.basename(full))
                return cached
            try:
                os.unlink(tmp)
            except OSError:
                pass
        except Exception as exc:
            log("remux DLNA impossible :", type(exc).__name__)
    return full


def warm_remux_cache():
    """Prépare les remux en arrière-plan, mode calme seulement.

    La première lecture DLNA d'un enregistrement fragmenté
    attendait le remux, une quinzaine de secondes sur la carte :
    assez pour qu'un lecteur TV abandonne. Le service DLNA ne
    tourne qu'hors vol, il prépare donc le cache dès son départ.
    """
    for rel, _size, _mtime in scan_media():
        try:
            dlna_playable_path(os.path.join(MEDIA_DIR, rel))
        except Exception:
            pass


class Handler(BaseHTTPRequestHandler):
    timeout = 20
    server_version = "droneviewer-dlna/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="text/xml; charset=utf-8",
              extra=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/description.xml"):
            self._send(200, DESCRIPTION.format(
                name=escape(FRIENDLY), uuid=UUID))
        elif path == "/cds.xml":
            self._send(200, SCPD_CDS)
        elif path == "/cm.xml":
            self._send(200, SCPD_CM)
        elif path.startswith("/media/"):
            self.serve_media(urllib.parse.unquote(path[7:]))
        else:
            self._send(404, "not found", "text/plain")

    do_HEAD = do_GET

    def serve_media(self, rel):
        full = os.path.normpath(os.path.join(MEDIA_DIR, rel))
        if not full.startswith(os.path.abspath(MEDIA_DIR) + os.sep) \
                or os.path.splitext(full)[1].lower() not in MEDIA_EXT \
                or not os.path.isfile(full):
            self._send(404, "not found", "text/plain")
            return
        full = dlna_playable_path(full)
        size = os.path.getsize(full)
        mime = mimetypes.guess_type(full)[0] or "video/mp4"
        parsed = parse_range(self.headers.get("Range", ""), size)
        if parsed is None:
            self._send(416, "", "text/plain",
                       {"Content-Range": "bytes */%d" % size})
            return
        start, end, code = parsed
        length = end - start + 1
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("transferMode.dlna.org", "Streaming")
        self.send_header(
            "contentFeatures.dlna.org",
            "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS="
            "01700000000000000000000000000000")
        if code == 206:
            self.send_header("Content-Range",
                             "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(full, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(65536, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > 65536:
            self._send(413 if length > 65536 else 400,
                       "bad length", "text/plain")
            return
        body = self.rfile.read(length) if length else b""
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            self._send(400, "bad xml", "text/plain")
            return
        action = ""
        for el in root.iter():
            name = el.tag.rsplit("}", 1)[-1]
            if name in ("Browse", "GetSystemUpdateID",
                        "GetSearchCapabilities", "GetSortCapabilities",
                        "GetProtocolInfo", "GetCurrentConnectionIDs"):
                action = name
                break
        host = local_ip()
        if path == "/control/cds" and action == "Browse":
            result, returned, total = browse(
                soap_text(root, "ObjectID") or "0",
                soap_text(root, "BrowseFlag") or "BrowseDirectChildren",
                int(soap_text(root, "StartingIndex") or 0),
                int(soap_text(root, "RequestedCount") or 0), host)
            didl = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/'
                    'DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/"'
                    ' xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
                    + result + "</DIDL-Lite>")
            inner = ("<Result>%s</Result><NumberReturned>%d</NumberReturned>"
                     "<TotalMatches>%d</TotalMatches><UpdateID>%d</UpdateID>"
                     % (escape(didl), returned, total,
                        system_update_id()))
            self._send(200, soap_response("ContentDirectory",
                                          "Browse", inner))
        elif path == "/control/cds" and action == "GetSystemUpdateID":
            self._send(200, soap_response(
                "ContentDirectory", action,
                "<Id>%d</Id>" % system_update_id()))
        elif path == "/control/cds" and action == "GetSearchCapabilities":
            self._send(200, soap_response(
                "ContentDirectory", action, "<SearchCaps></SearchCaps>"))
        elif path == "/control/cds" and action == "GetSortCapabilities":
            self._send(200, soap_response(
                "ContentDirectory", action, "<SortCaps></SortCaps>"))
        elif path == "/control/cm" and action == "GetProtocolInfo":
            self._send(200, soap_response(
                "ConnectionManager", action,
                "<Source>http-get:*:video/mp4:*,http-get:*:video/*:*"
                "</Source><Sink></Sink>"))
        elif path == "/control/cm" and action == "GetCurrentConnectionIDs":
            self._send(200, soap_response(
                "ConnectionManager", action,
                "<ConnectionIDs>0</ConnectionIDs>"))
        else:
            self._send(404, "unknown action", "text/plain")

    def do_SUBSCRIBE(self):
        self._send(200, "", "text/plain",
                   {"SID": "uuid:" + str(uuid.uuid4()), "TIMEOUT": "Second-1800"})

    do_UNSUBSCRIBE = do_SUBSCRIBE


def main():
    delay = 0
    if "--startup-delay" in sys.argv:
        delay = int(sys.argv[sys.argv.index("--startup-delay") + 1])
    if delay:
        # Let the AP/session come up first; gallery scan is calm-only.
        time.sleep(delay)
    os.makedirs(MEDIA_DIR, exist_ok=True)
    ssdp = SSDP()
    ssdp.start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    log("serving", MEDIA_DIR, "on port", PORT, "as", FRIENDLY)
    threading.Thread(target=warm_remux_cache, daemon=True,
                     name="dlna-remux").start()

    def stop(signum, frame):
        ssdp.stop()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    server.serve_forever()
    log("stopped")


if __name__ == "__main__":
    main()
