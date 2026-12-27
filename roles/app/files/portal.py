#!/usr/bin/env python3
"""droneviewer captive portal (port 80).

Serves the fullscreen video page and answers the usual captive-portal
detection probes with a redirect to the portal, so phones open it
automatically. The page itself lives in
/usr/local/share/droneviewer/portal/ (minimal built-in page; the
simulation workstream's richer portal can replace index.html there).
"""
import json
import os
import re
import socket
import http.client
import html as html_mod
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import threading
import hashlib
import ssl
import struct
import subprocess
import time

import certmode
import debugjournal
import media_hls
import dvconfig
import request_origin
import statusbar
import transcription

CONF = dvconfig.CONF  # URL/parametres : config/droneviewer.conf
ROOT = CONF["DV_PORTAL_DIR"]
ANALYTICS_SOCK = CONF["DV_RUN_DIR"] + "/analytics.sock"
# Whitelisted beacon fields only: analytics must never carry secrets.
MAX_PROXY_BYTES = 65536  # formulaires admin/recovery et SDP WHEP
BEACON_FIELDS = ("sid", "ev", "screen", "viewport", "dpr", "orient",
                 "lang", "sbs", "fs", "vw", "vh", "rtc", "dur")


def parse_ua(ua):
    """Tiny OS/browser guess from User-Agent (raw UA kept alongside)."""
    os_name = "?"
    for pat, name in ((r"Android", "Android"), (r"iPhone|iPad|iOS", "iOS"),
                      (r"Windows", "Windows"), (r"Mac OS X|Macintosh", "macOS"),
                      (r"Linux", "Linux")):
        if re.search(pat, ua):
            os_name = name
            break
    browser = "?"
    for pat, name in ((r"Edg/", "Edge"), (r"OPR/|Opera", "Opera"),
                      (r"Firefox/", "Firefox"), (r"CriOS|Chrome/", "Chrome"),
                      (r"Safari/", "Safari")):
        if re.search(pat, ua):
            browser = name
            break
    return os_name, browser
PROBES = ("/generate_204", "/gen_204", "/hotspot-detect.html",
          "/library/test/success.html", "/ncsi.txt", "/connecttest.txt",
          "/redirect", "/success.txt", "/canonical.html")
PROBE_HOSTS = {
    "connectivitycheck.gstatic.com", "clients3.google.com",
    "captive.apple.com", "www.apple.com", "www.msftconnecttest.com",
    "www.msftncsi.com", "detectportal.firefox.com",
}


CAPTIVE_PAGE = '<!doctype html><html lang="fr"><head><meta charset="utf-8">\n<meta name="viewport" content="width=device-width,initial-scale=1">\n<title>droneviewer — bienvenue</title><link rel="icon" type="image/x-icon" href="/favicon.ico"><style>\n*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,sans-serif;\nbackground:#0b0f14;color:#eef4f9}main{max-width:30rem;margin:0 auto;padding:1.1rem 1rem 2rem}\n.hero{text-align:center}h1{font-size:2rem;margin:.7rem 0 .25rem}\n.sub{color:#b8c4d0;margin:0 0 1rem;line-height:1.45}\na.btn{display:block;padding:1.05rem;border-radius:.9rem;background:#1f8fff;color:#fff;\ntext-decoration:none;font-size:1.2rem;font-weight:800;text-align:center}\n.url{color:#b8c4d0;font-size:.92rem;line-height:1.5;text-align:center}\n.url code{color:#fff;background:#1c2a38;padding:.12rem .4rem;border-radius:.35rem}\nsection{background:#121c26;border:1px solid #22344a;border-radius:1rem;\npadding:1rem 1.1rem;margin-top:1rem}h2{font-size:1.08rem;margin:.1rem 0 .6rem}\np,li{color:#c9d6e2;line-height:1.5}ol{margin:.4rem 0;padding-left:1.3rem}\n.qr{text-align:center}.qr svg{border-radius:.6rem}\n.legend{font-weight:700;color:#fff}\n.pwr{color:#7db8ff;font-weight:800}.rst{color:#fca5a5;font-weight:800}\n.led{color:#fecaca;font-weight:700}a.alt{color:#9fc9ff}\n.center{text-align:center}.orga{opacity:.92}.orga summary{cursor:pointer;color:#9fb6c9;font-size:.95rem}.orga p{font-size:.9rem}#coin{position:fixed;top:.6rem;right:.6rem;z-index:5;display:flex;flex-direction:column;align-items:flex-end;gap:.45rem}#coin button{display:inline-flex;align-items:center;gap:.4rem;min-height:2.75rem;padding:.5rem .8rem;border-radius:999px;background:rgba(10,14,18,.72);color:#c7d2dd;border:1px solid rgba(255,255,255,.28);font:inherit;font-size:.88rem;opacity:.8}#coin button:hover,#coin button:focus-visible,#coin button[aria-expanded=true]{opacity:1;color:#fff}#coin nav{display:flex;flex-direction:column;min-width:13rem;background:rgba(13,18,24,.97);border:1px solid #33404e;border-radius:.8rem;padding:.35rem;box-shadow:0 8px 28px rgba(0,0,0,.55)}#coin nav[hidden]{display:none}#coin nav a{color:#eef4f9;text-decoration:none;border-radius:.55rem;padding:.8rem .85rem;font-size:.98rem}#coin nav a:hover,#coin nav a:focus-visible{background:#1e2a38}</style><style>__DV_STATUS_CSS__</style></head><body>__DV_STATUS_HTML__<div id="coin"><button id="coinBtn" type="button" aria-expanded="false" aria-controls="coinPanel"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="3.2"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M18.7 5.3l-2.1 2.1M7.4 16.6l-2.1 2.1"/></svg>Organisateur</button><nav id="coinPanel" aria-label="Organisateur" hidden><a href="/admin">Admin</a><a href="/recovery">Récupération mot de passe</a></nav></div><script>(function(){var b=document.getElementById(\'coinBtn\'),p=document.getElementById(\'coinPanel\');function set(o){p.hidden=!o;b.setAttribute(\'aria-expanded\',String(o));}b.addEventListener(\'click\',function(){set(p.hidden);});document.addEventListener(\'pointerdown\',function(e){if(!p.hidden&&!document.getElementById(\'coin\').contains(e.target))set(false);});document.addEventListener(\'keydown\',function(e){if(e.key===\'Escape\'&&!p.hidden){set(false);b.focus();}});})();</script><main>\n<div class="hero"><img src="/header.jpg" alt="droneviewer : le pilote, le drone et les spectateurs" style="max-width:100%;height:auto;border-radius:1rem">\n<h1>droneviewer</h1>\n<p class="sub">La caméra du drone en direct, sans rien installer.</p>\n<a class="btn" href="intent://__DV_AP_IP__/#Intent;scheme=http;action=android.intent.action.VIEW;end">▶ Ouvrir la vidéo</a>\n<p class="url">Si le bouton ne bascule pas, tapez <code>__DV_PORTAL_AP_URL__</code> ou <code>__DV_PORTAL_LOCAL_URL__</code>.</p>\n<p style="background:#3a2b00;border:1px solid #ffb020;border-radius:.8rem;padding:.9rem;text-align:left"><b>⚠ Avertissement du téléphone : normal.</b> Vidéo locale, pas d\'internet. Touchez <b>« Continuer »</b>. Aucun mot de passe.</p></div>\n\n<section><h2>Mode d\'emploi express</h2><ol>\n<li>Wi-Fi <b>__DV_AP_SSID__</b>, sans mot de passe.</li>\n<li><b>« Ouvrir la vidéo »</b> : direct plein écran.</li>\n<li>Icône <b>masque</b> : vue double SBS (Cardboard). Icône <b>film</b> : vidéos après le vol.</li>\n</ol><p>« Pas de vidéo » : le drone ne diffuse pas encore, patientez.</p></section>\n\n<section class="qr"><h2>Partager la connexion</h2>\n<svg viewBox="-4 -4 37 37" width="180" height="180" role="img" aria-label="QR code Wi-Fi droneviewer"><rect x="-4" y="-4" width="37" height="37" fill="#fff"/><path d="M0 0h7v1h-7zM9 0h1v1h-1zM11 0h1v1h-1zM19 0h1v1h-1zM22 0h7v1h-7zM0 1h1v1h-1zM6 1h1v1h-1zM8 1h6v1h-6zM15 1h3v1h-3zM20 1h1v1h-1zM22 1h1v1h-1zM28 1h1v1h-1zM0 2h1v1h-1zM2 2h3v1h-3zM6 2h1v1h-1zM8 2h6v1h-6zM16 2h1v1h-1zM18 2h1v1h-1zM22 2h1v1h-1zM24 2h3v1h-3zM28 2h1v1h-1zM0 3h1v1h-1zM2 3h3v1h-3zM6 3h1v1h-1zM10 3h1v1h-1zM12 3h1v1h-1zM14 3h2v1h-2zM17 3h1v1h-1zM22 3h1v1h-1zM24 3h3v1h-3zM28 3h1v1h-1zM0 4h1v1h-1zM2 4h3v1h-3zM6 4h1v1h-1zM9 4h1v1h-1zM11 4h2v1h-2zM14 4h1v1h-1zM18 4h2v1h-2zM22 4h1v1h-1zM24 4h3v1h-3zM28 4h1v1h-1zM0 5h1v1h-1zM6 5h1v1h-1zM10 5h1v1h-1zM12 5h1v1h-1zM16 5h2v1h-2zM19 5h1v1h-1zM22 5h1v1h-1zM28 5h1v1h-1zM0 6h7v1h-7zM8 6h1v1h-1zM10 6h1v1h-1zM12 6h1v1h-1zM14 6h1v1h-1zM16 6h1v1h-1zM18 6h1v1h-1zM20 6h1v1h-1zM22 6h7v1h-7zM16 7h3v1h-3zM20 7h1v1h-1zM1 8h3v1h-3zM5 8h2v1h-2zM9 8h2v1h-2zM13 8h5v1h-5zM19 8h2v1h-2zM26 8h2v1h-2zM2 9h4v1h-4zM8 9h1v1h-1zM11 9h3v1h-3zM16 9h1v1h-1zM19 9h6v1h-6zM27 9h1v1h-1zM1 10h1v1h-1zM4 10h1v1h-1zM6 10h2v1h-2zM9 10h2v1h-2zM13 10h1v1h-1zM15 10h1v1h-1zM21 10h1v1h-1zM23 10h2v1h-2zM27 10h1v1h-1zM1 11h1v1h-1zM3 11h3v1h-3zM7 11h1v1h-1zM11 11h6v1h-6zM18 11h3v1h-3zM22 11h2v1h-2zM27 11h1v1h-1zM0 12h3v1h-3zM4 12h8v1h-8zM17 12h1v1h-1zM20 12h2v1h-2zM23 12h2v1h-2zM26 12h1v1h-1zM5 13h1v1h-1zM7 13h2v1h-2zM11 13h2v1h-2zM14 13h1v1h-1zM16 13h1v1h-1zM18 13h2v1h-2zM21 13h2v1h-2zM27 13h2v1h-2zM1 14h2v1h-2zM4 14h4v1h-4zM11 14h2v1h-2zM14 14h1v1h-1zM17 14h1v1h-1zM19 14h2v1h-2zM24 14h1v1h-1zM27 14h2v1h-2zM2 15h1v1h-1zM5 15h1v1h-1zM10 15h6v1h-6zM19 15h2v1h-2zM25 15h1v1h-1zM27 15h1v1h-1zM3 16h2v1h-2zM6 16h3v1h-3zM10 16h1v1h-1zM12 16h3v1h-3zM16 16h2v1h-2zM19 16h3v1h-3zM24 16h1v1h-1zM26 16h2v1h-2zM2 17h2v1h-2zM5 17h1v1h-1zM7 17h1v1h-1zM9 17h1v1h-1zM12 17h1v1h-1zM14 17h1v1h-1zM16 17h1v1h-1zM20 17h1v1h-1zM23 17h1v1h-1zM26 17h3v1h-3zM0 18h1v1h-1zM4 18h3v1h-3zM8 18h2v1h-2zM12 18h1v1h-1zM15 18h4v1h-4zM20 18h7v1h-7zM2 19h1v1h-1zM4 19h1v1h-1zM7 19h1v1h-1zM9 19h1v1h-1zM11 19h4v1h-4zM17 19h3v1h-3zM22 19h1v1h-1zM25 19h3v1h-3zM1 20h2v1h-2zM4 20h5v1h-5zM10 20h1v1h-1zM12 20h1v1h-1zM14 20h1v1h-1zM17 20h1v1h-1zM19 20h9v1h-9zM8 21h2v1h-2zM12 21h2v1h-2zM20 21h1v1h-1zM24 21h2v1h-2zM27 21h2v1h-2zM0 22h7v1h-7zM9 22h2v1h-2zM12 22h1v1h-1zM14 22h1v1h-1zM16 22h2v1h-2zM19 22h2v1h-2zM22 22h1v1h-1zM24 22h1v1h-1zM27 22h1v1h-1zM0 23h1v1h-1zM6 23h1v1h-1zM8 23h2v1h-2zM11 23h2v1h-2zM14 23h3v1h-3zM20 23h1v1h-1zM24 23h1v1h-1zM0 24h1v1h-1zM2 24h3v1h-3zM6 24h1v1h-1zM10 24h1v1h-1zM13 24h1v1h-1zM15 24h1v1h-1zM18 24h1v1h-1zM20 24h5v1h-5zM27 24h2v1h-2zM0 25h1v1h-1zM2 25h3v1h-3zM6 25h1v1h-1zM8 25h1v1h-1zM10 25h5v1h-5zM16 25h1v1h-1zM21 25h1v1h-1zM24 25h2v1h-2zM27 25h1v1h-1zM0 26h1v1h-1zM2 26h3v1h-3zM6 26h1v1h-1zM8 26h1v1h-1zM10 26h2v1h-2zM13 26h5v1h-5zM20 26h1v1h-1zM25 26h2v1h-2zM28 26h1v1h-1zM0 27h1v1h-1zM6 27h1v1h-1zM8 27h1v1h-1zM10 27h3v1h-3zM14 27h1v1h-1zM16 27h1v1h-1zM19 27h2v1h-2zM23 27h3v1h-3zM27 27h1v1h-1zM0 28h7v1h-7zM9 28h1v1h-1zM11 28h1v1h-1zM14 28h8v1h-8zM23 28h2v1h-2zM27 28h1v1h-1z" fill="#000"/></svg>\n<p class="legend">Scannez pour rejoindre le Wi-Fi droneviewer</p>\n<p>Pour vos voisins : Wi-Fi <b>__DV_AP_SSID__</b>, sans mot de passe.</p></section>\n\n<section class="orga"><details><summary>Pour l\'organisateur — aide-mémoire boutons</summary>\n<div class="center"><svg viewBox="0 0 340 210" width="240" height="148" role="img" aria-label="Schéma de la Banana Pi M2 Zero et de ses boutons PWR et RST" style="max-width:100%;height:auto">\n<rect x="70" y="38" width="210" height="118" rx="10" fill="#14532d" stroke="#4ade80" stroke-width="2"/>\n<text x="175" y="58" text-anchor="middle" fill="#bbf7d0" font-size="13" font-weight="700">Banana Pi M2 Zero</text>\n<!-- antenna -->\n<path d="M96 44 L52 10" stroke="#e5e7eb" stroke-width="5" stroke-linecap="round"/>\n<rect x="38" y="2" width="18" height="34" rx="8" transform="rotate(-38 47 19)" fill="#e5e7eb"/>\n<text x="30" y="52" fill="#b8c4d0" font-size="11">antenne</text>\n<!-- SoC + wifi module -->\n<rect x="140" y="72" width="52" height="40" rx="4" fill="#1f2937" stroke="#9ca3af"/>\n<text x="166" y="90" text-anchor="middle" fill="#e5e7eb" font-size="11">H2+</text>\n<text x="166" y="104" text-anchor="middle" fill="#9ca3af" font-size="9">processeur</text>\n<rect x="206" y="72" width="58" height="34" rx="4" fill="#374151" stroke="#9ca3af"/>\n<text x="235" y="92" text-anchor="middle" fill="#e5e7eb" font-size="10">Wi-Fi / BT</text>\n<!-- GPIO -->\n<g fill="#fbbf24"><circle cx="86" cy="140" r="2.4"/><circle cx="96" cy="140" r="2.4"/><circle cx="106" cy="140" r="2.4"/><circle cx="116" cy="140" r="2.4"/><circle cx="126" cy="140" r="2.4"/><circle cx="136" cy="140" r="2.4"/><circle cx="146" cy="140" r="2.4"/><circle cx="156" cy="140" r="2.4"/><circle cx="166" cy="140" r="2.4"/><circle cx="176" cy="140" r="2.4"/><circle cx="186" cy="140" r="2.4"/><circle cx="196" cy="140" r="2.4"/></g>\n<text x="86" y="132" fill="#b8c4d0" font-size="10">GPIO</text>\n<!-- HDMI -->\n<rect x="252" y="118" width="34" height="14" rx="3" fill="#111827" stroke="#9ca3af"/>\n<text x="269" y="146" text-anchor="middle" fill="#b8c4d0" font-size="10">HDMI</text>\n<!-- LED -->\n<circle cx="252" cy="56" r="6" fill="#ef4444" stroke="#fecaca" stroke-width="2"/>\n<text x="252" y="46" text-anchor="middle" fill="#fecaca" font-size="11" font-weight="700">LED</text>\n<!-- buttons row bottom edge: PWR near LED/HDMI side, RST, micro-USB -->\n<rect x="232" y="156" width="30" height="16" rx="4" fill="#2563eb" stroke="#bfdbfe" stroke-width="2"/>\n<text x="247" y="168" text-anchor="middle" fill="#fff" font-size="11" font-weight="800">PWR</text>\n<rect x="192" y="156" width="30" height="16" rx="4" fill="#7f1d1d" stroke="#fca5a5" stroke-width="2"/>\n<text x="207" y="168" text-anchor="middle" fill="#fff" font-size="11" font-weight="800">RST</text>\n<rect x="138" y="156" width="40" height="16" rx="4" fill="#111827" stroke="#9ca3af"/>\n<text x="158" y="168" text-anchor="middle" fill="#e5e7eb" font-size="9">micro-USB</text>\n<path d="M247 172 v14" stroke="#60a5fa" stroke-width="2"/><circle cx="247" cy="189" r="3" fill="#60a5fa"/>\n<path d="M207 172 v8" stroke="#f87171" stroke-width="2"/>\n<text x="247" y="205" text-anchor="middle" fill="#bfdbfe" font-size="11" font-weight="700">bascule Wi-Fi</text>\n</svg></div>\n<p><span class="pwr">PWR</span> (près <span class="led">LED</span>/HDMI) : <b>court</b> = mode Wi-Fi suivant (client → point d\'accès → point d\'accès + client → client), <b>long ≥ 3 s</b> = arrêt propre. <span class="rst">RST</span> : ne pas toucher.</p>\n<p><span class="led">LED rouge</span> : <b>fixe</b> = cliente d\'un réseau connu, <b>clignotante</b> = point d\'accès actif, <b>trois éclats courts puis un long</b> = point d\'accès + client.</p>\n<p class="center"><a class="alt" href="__DV_PORTAL_AP_URL__">Continuer ici, sans changer de navigateur</a></p>\n</details></section>\n</main>__DV_STATUS_SCRIPT__</body></html>'

# Adresse/SSID affiches : depuis droneviewer.conf, jamais en dur.
CAPTIVE_PAGE = (CAPTIVE_PAGE
    .replace("__DV_STATUS_CSS__", statusbar.CSS)
    .replace("__DV_STATUS_HTML__", statusbar.HTML)
    .replace("__DV_STATUS_SCRIPT__",
             statusbar.script("/api/status.json"))
    .replace("__DV_AP_IP__", CONF["DV_AP_IP"])
    .replace("__DV_PORTAL_AP_URL__", CONF["DV_PORTAL_AP_URL"])
    .replace("__DV_PORTAL_LOCAL_URL__", CONF["DV_PORTAL_LOCAL_URL"])
    .replace("__DV_AP_SSID__", CONF["DV_AP_SSID"]))


# ---------- Envoi vers une TV Cast, depuis la carte ----------
# Le navigateur ne peut pas le faire depuis la page http locale :
# le SDK Google Cast exige une page HTTPS. La carte, elle, est sur
# le reseau maison en mode client : elle decouvre les TV Cast
# (mDNS _googlecast._tcp), leur demande d'ouvrir le recepteur
# media par defaut et de lire le flux HLS du portail. Le spectateur
# ne voit qu'un bouton et le nom de sa TV, aucune adresse.
# Protocole Cast v2 : TLS port 8009, messages protobuf simples
# (champs ci-dessous), charges JSON par espace de noms.
CAST_NS_CONNECTION = "urn:x-cast:com.google.cast.tp.connection"
CAST_NS_HEARTBEAT = "urn:x-cast:com.google.cast.tp.heartbeat"
CAST_NS_RECEIVER = "urn:x-cast:com.google.cast.receiver"
CAST_NS_MEDIA = "urn:x-cast:com.google.cast.media"
_cast_lock = threading.Lock()
_cast_cache = {"ts": 0.0, "devices": []}
CAST_CACHE_TTL = 20  # decouverte mDNS/DIAL couteuse, cache court
_cast_sessions = {}         # TV servies, par id : nom, session
# Plusieurs ecrans peuvent recevoir le direct en meme temps :
# chaque envoi et chaque arret vise un appareil, jamais le
# premier venu par defaut quand il y en a plusieurs.


def _dns_name(data, pos):
    """Nom DNS avec compression, retourne (nom, position suivante)."""
    labels, jumped, end = [], False, pos
    for _ in range(64):
        size = data[pos]
        if size == 0:
            if not jumped:
                end = pos + 1
            break
        if size & 0xC0 == 0xC0:
            if not jumped:
                end = pos + 2
            pos = ((size & 0x3F) << 8) | data[pos + 1]
            jumped = True
            continue
        labels.append(data[pos + 1:pos + 1 + size].decode(
            "utf-8", "replace"))
        pos += 1 + size
    return ".".join(labels), end


def _cast_video_capable(txt):
    """Capacite video annoncee dans le TXT mDNS Cast.

    Le champ ca est un masque : bit 0 = sortie video, bit 2 =
    sortie audio. Une enceinte audio seule annonce ca sans le
    bit video ; on ne la propose pas pour envoyer une video.
    Champ absent ou illisible : on garde l'appareil, mieux vaut
    proposer un ecran incertain que cacher une vraie TV.
    """
    try:
        return bool(int(txt.get("ca")) & 1)
    except (TypeError, ValueError):
        return True


def _cast_discover(board_ip, seconds=2.5):
    """TV Cast du reseau maison : [{id, name, model, ip, port}]."""
    query = bytearray(struct.pack(">HHHHHH", 0, 0, 1, 0, 0, 0))
    for label in ("_googlecast", "_tcp", "local"):
        query.append(len(label))
        query += label.encode()
    query += struct.pack(">HH", 12, 1)          # PTR, IN
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(0.3)
    try:
        if board_ip:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                            socket.inet_aton(board_ip))
    except OSError:
        pass
    instances, hosts = {}, {}
    deadline = time.time() + seconds
    try:
        sock.sendto(bytes(query), ("224.0.0.251", 5353))
        while time.time() < deadline:
            try:
                data, _addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                _id, _flags, qd, an, ns, ar = struct.unpack(
                    ">HHHHHH", data[:12])
                pos = 12
                for _ in range(qd):
                    _name, pos = _dns_name(data, pos)
                    pos += 4
                for _ in range(an + ns + ar):
                    name, pos = _dns_name(data, pos)
                    rtype, _cls, _ttl, rdlen = struct.unpack(
                        ">HHIH", data[pos:pos + 10])
                    pos += 10
                    rdata, start = data[pos:pos + rdlen], pos
                    pos += rdlen
                    if rtype == 1 and rdlen == 4:            # A
                        hosts[name] = socket.inet_ntoa(rdata)
                    elif rtype == 33 and rdlen > 6:          # SRV
                        port = struct.unpack(">H", rdata[4:6])[0]
                        target, _ = _dns_name(data, start + 6)
                        instances.setdefault(name, {}).update(
                            port=port, host=target)
                    elif rtype == 16:                        # TXT
                        txt, i = {}, 0
                        while i < len(rdata):
                            n = rdata[i]
                            item = rdata[i + 1:i + 1 + n].decode(
                                "utf-8", "replace")
                            i += 1 + n
                            if "=" in item:
                                k, v = item.split("=", 1)
                                txt[k] = v
                        instances.setdefault(name, {})["txt"] = txt
            except Exception:
                continue        # reponse mDNS illisible : ignoree
    finally:
        sock.close()
    devices = []
    for inst in instances.values():
        txt = inst.get("txt") or {}
        ip = hosts.get(inst.get("host", ""))
        if not ip or not inst.get("port"):
            continue
        if not _cast_video_capable(txt):
            continue            # enceinte audio seule, pas d'ecran
        ident = hashlib.sha256(("%s:%s:%s" % (
            ip, inst["port"], txt.get("id", ""))).encode()
            ).hexdigest()[:12]
        devices.append({
            "id": ident,
            "name": txt.get("fn") or txt.get("md") or "TV",
            "model": txt.get("md", ""),
            "ip": ip, "port": inst["port"]})
    devices.sort(key=lambda d: d["name"].lower())
    return devices



def _cast_discover_dial(board_ip, seconds=2.5):
    """Repli decouverte : SSDP/DIAL, quand le mDNS est filtre par
    la box (vu sur Livebox : aucun _googlecast, TV Philips trouvee
    en DIAL). On ne garde que les ecrans dont le port Cast repond."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(0.3)
    try:
        if board_ip:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                            socket.inet_aton(board_ip))
    except OSError:
        pass
    request = ("M-SEARCH * HTTP/1.1\r\n"
               "HOST: 239.255.255.250:1900\r\n"
               'MAN: "ssdp:discover"\r\nMX: 2\r\n'
               "ST: urn:dial-multiscreen-org:service:dial:1\r\n\r\n")
    locations = {}
    deadline = time.time() + seconds
    try:
        sock.sendto(request.encode(), ("239.255.255.250", 1900))
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(65535)
            except (socket.timeout, OSError):
                continue
            for line in data.decode("utf-8", "replace").splitlines():
                if line.lower().startswith("location:"):
                    locations[addr[0]] = line.split(":", 1)[1].strip()
    finally:
        sock.close()
    devices = []
    for ip, location in locations.items():
        if ip == board_ip:
            continue
        try:
            probe = socket.create_connection((ip, 8009), timeout=1.5)
            probe.close()
        except OSError:
            continue            # DIAL sans Cast : decodeur, etc.
        name, model = "TV", ""
        try:
            parsed = urllib.parse.urlparse(location)
            conn = http.client.HTTPConnection(
                parsed.hostname, parsed.port or 80, timeout=3)
            conn.request("GET", parsed.path or "/")
            text = conn.getresponse().read(65536).decode(
                "utf-8", "replace")
            conn.close()
            found = re.search(r"<friendlyName>([^<]+)</friendlyName>",
                              text)
            if found:
                name = html_mod.unescape(found.group(1)).strip()
            found = re.search(r"<modelName>([^<]+)</modelName>", text)
            if found:
                model = html_mod.unescape(found.group(1)).strip()
            found = re.search(
                r"<manufacturer>([^<]+)</manufacturer>", text)
            if found:
                maker = html_mod.unescape(found.group(1)).strip()
                if maker and maker.lower() not in name.lower():
                    name = maker + " " + name
        except Exception:
            pass
        ident = hashlib.sha256(("%s:8009:dial" % ip).encode()
                               ).hexdigest()[:12]
        devices.append({"id": ident, "name": name, "model": model,
                        "ip": ip, "port": 8009})
    return devices


def _cast_cached_devices(board_ip, refresh=False):
    """Decouverte en cache 20 s : ouvrir le panneau ou relire
    l'etat ne relance pas mDNS+DIAL a chaque fois. refresh=True
    (bouton Rafraichir) force une vraie decouverte."""
    now = time.time()
    if not refresh and _cast_cache["devices"] and \
            now - _cast_cache["ts"] < CAST_CACHE_TTL:
        return [dict(d) for d in _cast_cache["devices"]]
    devices = _cast_all_devices(board_ip)
    _cast_cache.update(ts=now, devices=[dict(d) for d in devices])
    return devices


def _cast_all_devices(board_ip):
    """mDNS d'abord, DIAL en complement, une entree par ecran."""
    found = {}

    def run(key, finder):
        try:
            found[key] = finder(board_ip)
        except Exception:
            found[key] = []

    threads = [threading.Thread(target=run, args=(key, finder))
               for key, finder in (("mdns", _cast_discover),
                                   ("dial", _cast_discover_dial))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    by_key = {}
    for device in found.get("mdns", []):
        by_key[(device["ip"], device["port"])] = device
    for device in found.get("dial", []):
        by_key.setdefault((device["ip"], device["port"]), device)
    if not by_key:
        # La decouverte est parfois manquee du premier coup
        # (box qui filtre le multicast) : un second tour DIAL.
        try:
            for device in _cast_discover_dial(board_ip, 3.5):
                by_key.setdefault((device["ip"], device["port"]),
                                  device)
        except Exception:
            pass
    return sorted(by_key.values(),
                  key=lambda d: (d["name"].lower(), d["port"]))


def _varint(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _cast_field(number, payload):
    if isinstance(payload, str):
        payload = payload.encode()
    return _varint((number << 3) | 2) + _varint(len(payload)) + payload


def _cast_send(sock, namespace, payload, destination="receiver-0"):
    """Un message CastMessage : version, source, destination,
    espace de noms, type texte, charge JSON."""
    body = b"".join((
        _varint((1 << 3) | 0) + _varint(0),          # version 2
        _cast_field(2, "sender-0"),
        _cast_field(3, destination),
        _cast_field(4, namespace),
        _varint((5 << 3) | 0) + _varint(0),          # charge texte
        _cast_field(6, json.dumps(payload))))
    sock.sendall(struct.pack(">I", len(body)) + body)


def _cast_recv(sock):
    """Message suivant : (espace de noms, charge JSON ou {})."""
    header = b""
    while len(header) < 4:
        chunk = sock.recv(4 - len(header))
        if not chunk:
            raise OSError("TV fermee")
        header += chunk
    size = struct.unpack(">I", header)[0]
    if size > 1048576:
        raise OSError("message TV trop grand")
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise OSError("TV fermee")
        data += chunk
    fields, pos = {}, 0
    while pos < len(data):
        key, shift = 0, 0
        while True:
            byte = data[pos]
            pos += 1
            key |= (byte & 0x7F) << shift
            shift += 7
            if not byte & 0x80:
                break
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, shift = 0, 0
            while True:
                byte = data[pos]
                pos += 1
                value |= (byte & 0x7F) << shift
                shift += 7
                if not byte & 0x80:
                    break
            fields[number] = value
        elif wire == 2:
            length, shift = 0, 0
            while True:
                byte = data[pos]
                pos += 1
                length |= (byte & 0x7F) << shift
                shift += 7
                if not byte & 0x80:
                    break
            fields[number] = data[pos:pos + length]
            pos += length
        else:
            raise OSError("message TV illisible")
    try:
        payload = json.loads(fields.get(6, b"{}").decode(
            "utf-8", "replace"))
    except ValueError:
        payload = {}
    return fields.get(4, b"").decode("utf-8", "replace"), payload


def _cast_connect(device):
    ctx = ssl._create_unverified_context()   # certificat de la TV
    raw = socket.create_connection(
        (device["ip"], device["port"]), timeout=8)
    sock = ctx.wrap_socket(raw, server_hostname=device["ip"])
    sock.settimeout(8)
    _cast_send(sock, CAST_NS_CONNECTION, {"type": "CONNECT"})
    return sock


def _cast_wait(sock, wanted, seconds=15):
    """Attend un type de message, repond aux battements de coeur."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        sock.settimeout(max(0.5, deadline - time.time()))
        namespace, payload = _cast_recv(sock)
        if namespace == CAST_NS_HEARTBEAT:
            if payload.get("type") == "PING":
                _cast_send(sock, CAST_NS_HEARTBEAT, {"type": "PONG"})
            continue
        if payload.get("type") in wanted:
            return payload
        if payload.get("type") in ("LOAD_FAILED", "LAUNCH_ERROR",
                                   "INVALID_REQUEST"):
            reason = payload.get("reason") or ""
            raise OSError(payload.get("type") +
                          (":" + reason if reason else ""))
    raise OSError("TV sans reponse")


def cast_send_to(device, media_url, subtitles_url=None,
                 content_type="application/x-mpegURL",
                 stream_type="LIVE", title="droneviewer — direct",
                 duration=None):
    """Ouvre le recepteur media de la TV et lance la video.

    Le HLS de go2rtc comme celui de la galerie est en MP4
    fragmente : sans hlsSegmentFormat=FMP4, le recepteur generique
    attend des segments MPEG-TS et reste fige sur son logo.
    """
    sock = _cast_connect(device)
    try:
        app_id = CONF.get("DV_CAST_RECEIVER_APP_ID", "CC1AD845")
        # Certaines TV (Philips Titan OS via Casting by
        # AirServer, verifie en reel le 2026-12-23) repondent
        # en Cast mais n'acceptent qu'une liste d'applications
        # de services connus : le recepteur media par defaut
        # reste APP_UNAVAILABLE et LAUNCH_ERROR NOT_FOUND,
        # meme application d'ecoute ouverte au premier plan.
        # On le dit clairement, avec le repli navigateur TV,
        # au lieu de renvoyer vers AirServer en boucle.
        _cast_send(sock, CAST_NS_RECEIVER, {
            "type": "GET_APP_AVAILABILITY", "requestId": 0,
            "appId": [app_id]})
        avail = _cast_wait(sock, ("GET_APP_AVAILABILITY",), 8)
        if (avail.get("availability") or {}).get(app_id) != \
                "APP_AVAILABLE":
            raise OSError("APP_UNAVAILABLE")
        _cast_send(sock, CAST_NS_RECEIVER, {
            "type": "LAUNCH", "requestId": 1, "appId": app_id})
        status = _cast_wait(sock, ("RECEIVER_STATUS",))
        apps = (status.get("status") or {}).get("applications") or []
        if not apps:
            raise OSError("recepteur non ouvert")
        app = apps[0]
        transport = app.get("transportId") or "receiver-0"
        session = app.get("sessionId", "")
        _cast_send(sock, CAST_NS_CONNECTION, {"type": "CONNECT"},
                   transport)
        _cast_send(sock, CAST_NS_MEDIA, {
            "type": "LOAD", "requestId": 2, "sessionId": session,
            "autoplay": True,
            "media": {
                "contentId": media_url,
                "streamType": stream_type,
                "contentType": content_type,
                **({"duration": duration} if duration else {}),
                **({"hlsSegmentFormat": "FMP4",
                    "hlsVideoSegmentFormat": "FMP4"}
                   if content_type == "application/x-mpegURL"
                   else {}),
                "metadata": {"metadataType": 0,
                             "title": title},
                # Piste WebVTT du direct : le recepteur Cast
                # standard sait l'afficher ; un recepteur qui
                # l'ignore joue simplement sans sous-titres.
                "tracks": ([{
                    "trackId": 1, "type": "TEXT",
                    "trackContentId": subtitles_url,
                    "trackContentType": "text/vtt",
                    "name": "Français", "language": "fr-FR",
                    "subtype": "SUBTITLES"}]
                    if subtitles_url else [])},
            "activeTrackIds": [1] if subtitles_url else []},
            transport)
        _cast_wait(sock, ("MEDIA_STATUS",))
        return session
    finally:
        sock.close()


def cast_stop(device, session):
    sock = _cast_connect(device)
    try:
        if not session:
            _cast_send(sock, CAST_NS_RECEIVER,
                       {"type": "GET_STATUS", "requestId": 1})
            status = _cast_wait(sock, ("RECEIVER_STATUS",), 8)
            apps = (status.get("status") or {}).get(
                "applications") or []
            session = apps[0].get("sessionId", "") if apps else ""
        if session:
            _cast_send(sock, CAST_NS_RECEIVER, {
                "type": "STOP", "requestId": 2, "sessionId": session})
            time.sleep(0.5)
    finally:
        sock.close()


_demo_cache = {"ts": 0.0, "active": False}
_demo_lock = threading.Lock()


def demo_active():
    """Vrai si la demo galerie est le producteur du flux.

    Le nom du fichier demo ne sort jamais dans l'etat public :
    seul ce booleen sert a distinguer demo et flux externe dans
    le journal debug. Cache court, car la page interroge l'etat
    debug toutes les deux secondes pendant un diagnostic.
    """
    now = time.monotonic()
    with _demo_lock:
        if now - _demo_cache["ts"] < 2:
            return _demo_cache["active"]
        try:
            result = subprocess.run(
                ["systemctl", "is-active",
                 "droneviewer-demo.service"],
                capture_output=True, text=True, timeout=1)
            active = result.stdout.strip() == "active"
        except Exception:
            active = False
        _demo_cache.update(ts=now, active=active)
        return active


def debug_public_state(board=None):
    """Session debug plus etat carte utile au journal navigateur.

    Aucun SSID, aucune adresse, aucun nom de fichier : mode,
    presence d'un producteur RTMP/RTSP, demo et moteur suffisent
    a comprendre ce que le spectateur devrait voir.
    """
    if board is None:
        board = {}
        try:
            with open(CONF["DV_RUN_DIR"] + "/state.json") as f:
                board = json.load(f)
        except Exception:
            pass
    config = {}
    try:
        with open(CONF["DV_ETC_DIR"] + "/config.json") as f:
            config = json.load(f)
    except Exception:
        pass
    state = debugjournal.public_state()
    state["board"] = {
        "mode": board.get("mode"),
        "stream_active": bool(board.get("stream_active")),
        "demo_active": demo_active(),
        "video_engine": config.get("video_engine")
                        or board.get("video_engine")
                        or "go2rtc",
    }
    return state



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


# Lecture galerie par tranches : un navigateur qui demande
# "bytes=0-" ne doit pas recevoir tout le fichier avant de
# demarrer. Deux Mio suffisent a demarrer et a chercher, puis
# le navigateur demande la tranche suivante. Le telechargement
# explicite (dl=1) n'est pas borne.
MEDIA_CHUNK = 2 * 1024 * 1024


def cap_range(parsed, size, limit=MEDIA_CHUNK):
    if parsed is None:
        return None
    start, end, code = parsed
    if end - start + 1 > limit:
        return (start, start + limit - 1, 206)
    if code == 200 and size > limit:
        return (0, limit - 1, 206)
    return parsed


def whep_target(engine):
    """(port boucle locale, chemin WHEP) du moteur choisi."""
    stream = urllib.parse.quote(CONF["DV_STREAM_NAME"], safe="")
    if engine == "mediamtx":
        return (dvconfig.get_int("DV_MEDIAMTX_WHEP_PORT", 8889),
                "/" + stream + "/whep")
    return (dvconfig.get_int("DV_GO2RTC_PORT", 1984),
            "/api/webrtc?src=" + stream)



class DualStackHTTPServer(ThreadingHTTPServer):
    """Écoute IPv6 et IPv4 sur le même port.

    Le bloc Réseau de l'administration propose chaque adresse
    portée par la carte, IPv6 comprises : le portail doit donc
    répondre aussi en IPv6, pas seulement sur 0.0.0.0.
    """

    address_family = socket.AF_INET6
    daemon_threads = True

    def server_bind(self):
        self.socket.setsockopt(
            socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


class HttpsServer(DualStackHTTPServer):
    """HTTPS dont la negociation TLS se fait dans le fil de
    chaque connexion, jamais dans la boucle d'acceptation.

    Enrober le socket d'ecoute (ctx.wrap_socket(server.socket))
    fait negocier TLS pendant accept() : une seule connexion
    abandonnee ou lente, par exemple un telephone qui ferme
    avant la fin du handshake, bloque alors tout le HTTPS
    indefiniment, sans journal, pendant que le HTTP continue.
    Ici chaque connexion negocie dans son fil, avec un delai
    maximal, et un echec ne touche que cette connexion."""

    daemon_threads = True
    handshake_timeout = 5

    def __init__(self, address, handler, tls_context):
        self.tls_context = tls_context
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        thread = threading.Thread(
            target=self._tls_request,
            args=(request, client_address), daemon=True)
        thread.start()

    def _tls_request(self, request, client_address):
        try:
            request.settimeout(self.handshake_timeout)
            tls = self.tls_context.wrap_socket(
                request, server_side=True)
        except (ssl.SSLError, OSError):
            # Handshake abandonne, refuse ou trop lent : on
            # ferme cette connexion, les autres continuent.
            try:
                request.close()
            except OSError:
                pass
            return
        try:
            self.finish_request(tls, client_address)
        except Exception:
            self.handle_error(tls, client_address)
        finally:
            self.shutdown_request(tls)


GALLERY_SCRIPT = '<script>\n(function(){\n  // HLS VOD quand le navigateur le lit nativement : demarrage\n  // sur les premiers segments, sans parcourir tout le MP4\n  // fragmente. Sinon le MP4 progressif par tranches reste.\n  document.querySelectorAll("video[data-hls]").forEach(function(v){\n    if (v.canPlayType("application/vnd.apple.mpegurl"))\n      v.src = v.dataset.hls;\n  });\n  // Bouton Cast natif du lecteur conserve, PiP compris.\n  // Envoi TV par la carte en repli si le recepteur ne sait\n  // pas ouvrir l\'adresse du navigateur (admin, HTTPS).\n  async function send(name, device, state){\n    state.textContent = "Envoi vers " + device.name + "…";\n    var resp = await fetch("/api/cast/send", {method:"POST",\n      headers:{"Content-Type":"application/json"},\n      body:JSON.stringify({id:device.id, name:name})});\n    var data = await resp.json().catch(function(){return {};});\n    if (!resp.ok) throw new Error(data.error || "Envoi impossible.");\n    state.textContent = "Vidéo sur " + data.name + ".";\n  }\n  document.querySelectorAll(".cast-gallery").forEach(function(btn){\n    btn.addEventListener("click", async function(){\n      var state = btn.parentElement.querySelector(".cast-state");\n      btn.disabled = true;\n      try {\n        state.textContent = "Recherche d\'un écran…";\n        var resp = await fetch("/api/cast/devices?refresh=1");\n        var data = await resp.json().catch(function(){return {};});\n        var devices = data.devices || [];\n        if (!devices.length)\n          throw new Error("Aucune TV trouvée sur le réseau maison.");\n        if (devices.length === 1) {\n          await send(btn.dataset.name, devices[0], state);\n        } else {\n          state.textContent = "Choisissez l\'écran : ";\n          devices.forEach(function(device){\n            var choice = document.createElement("button");\n            choice.className = "cast-choice";\n            choice.textContent = device.name;\n            choice.addEventListener("click", async function(){\n              try { await send(btn.dataset.name, device, state); }\n              catch(e) { state.textContent = e.message; }\n            });\n            state.appendChild(choice);\n          });\n        }\n      } catch(e) { state.textContent = e.message; }\n      btn.disabled = false;\n    });\n  });\n})();\n</script>'


class Handler(BaseHTTPRequestHandler):
    timeout = 20  # un client lent ne garde pas un fil pour toujours

    def log_message(self, *a):
        pass

    def handle_one_request(self):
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

    def _send(self, code, body, ctype="text/html; charset=utf-8",
              extra=None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _read_body(self, limit):
        """Corps borne : bytes, ou None apres reponse 400/413."""
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            length = -1
        if length < 0 or length > limit:
            self._send(413 if length > limit else 400, "",
                       "text/plain")
            return None
        return self.rfile.read(length) if length else b""

    def _called_base(self):
        """URL réellement appelée, validée, pour tous les liens.

        Le nom déduit du réseau local ne doit jamais remplacer
        le nom utilisé par le navigateur. En point d'accès, le
        repli reste l'adresse fixe des spectateurs ; en client,
        le nom mDNS local.
        """
        scheme = ("https" if isinstance(self.connection,
                                        ssl.SSLSocket)
                  else "http")
        fallback = (CONF["DV_AP_IP"] if self._wifi_mode() in ("ap", "ap_client")
                    else CONF["DV_LOCAL_HOSTNAME"])
        return request_origin.called_base(
            scheme, self.headers.get("Host", ""),
            self.server.server_address[1], fallback,
            via_portal=True)

    def _called_links(self):
        return request_origin.links(
            self._called_base(),
            portal_port=dvconfig.get_int("DV_PORTAL_PORT", 80),
            admin_port=dvconfig.get_int("DV_ADMIN_PORT", 8080),
            https_port=certmode.https_port())

    def _proxy_headers(self):
        """En-têtes transmis à l'administration locale.

        L'IP réelle et l'URL appelée sont posées par ce proxy
        en écrasant toute valeur entrante ; l'administration ne
        les croit que venant de la boucle locale.
        """
        blocked = ("host", "content-length", "connection",
                   "x-droneviewer-client-ip",
                   "x-droneviewer-called-scheme",
                   "x-droneviewer-called-host",
                   "x-droneviewer-called-port",
                   "x-droneviewer-via-portal")
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in blocked}
        base = self._called_base()
        headers["X-Droneviewer-Client-IP"] = \
            request_origin.normalize_client_ip(
                self.client_address[0])
        headers["X-Droneviewer-Called-Scheme"] = base["scheme"]
        headers["X-Droneviewer-Called-Host"] = base["host"]
        headers["X-Droneviewer-Called-Port"] = str(base["port"])
        headers["X-Droneviewer-Via-Portal"] = "1"
        return headers

    def _captive_page(self):
        """Page d'accueil captive, adresse appelée en client.

        En point d'accès, seul ou combiné, les sondes arrivent
        sous des noms de contrôle : on garde alors l'adresse
        fixe et le nom local annoncés aux spectateurs. En mode
        client, l'adresse affichée est celle réellement
        appelée, sauf nom de sonde connu.
        """
        base = self._called_base()
        if (self._wifi_mode() != "client"
                or base["hostname"] in PROBE_HOSTS):
            return CAPTIVE_PAGE
        origin = html_mod.escape(base["origin"], quote=True)
        page = CAPTIVE_PAGE.replace(
            "tapez <code>%s</code> ou <code>%s</code>"
            % (CONF["DV_PORTAL_AP_URL"],
               CONF["DV_PORTAL_LOCAL_URL"]),
            "tapez <code>%s/</code>" % origin)
        page = page.replace(
            'href="intent://%s/#Intent;scheme=http;'
            % CONF["DV_AP_IP"],
            'href="intent://%s%s/#Intent;scheme=%s;'
            % (base["host"],
               "" if base["port"] in (80, 443)
               else ":%d" % base["port"], base["scheme"]))
        page = page.replace(
            'href="%s">Continuer ici' % CONF["DV_PORTAL_AP_URL"],
            'href="%s/">Continuer ici' % origin)
        return page

    def _proxy_admin(self):
        """Reverse proxy /admin -> admin service on 127.0.0.1:8080, so
        the admin is reachable on the portal port (no :8080 to type).
        Basic auth and POST forms pass through; absolute links in the
        admin HTML are rewritten under /admin. HTML borne en
        memoire, tout le reste (videos galerie) en flux chunk par
        chunk, Range transmis tel quel."""
        path = self.path
        upstream = path[len("/admin"):] or "/"
        if not upstream.startswith("/"):
            upstream = "/" + upstream
        body = self._read_body(MAX_PROXY_BYTES)
        if body is None:
            return
        headers = self._proxy_headers()
        conn = http.client.HTTPConnection(
            "127.0.0.1", dvconfig.get_int("DV_ADMIN_PORT", 8080),
            timeout=10)
        try:
            conn.request(self.command, upstream, body=body,
                         headers=headers)
            resp = conn.getresponse()
        except OSError:
            conn.close()
            self._send(502, "<h1>Admin indisponible</h1><p>L'admin ne "
                            "répond pas pour le moment, réessayez dans "
                            "quelques secondes.</p>")
            return
        try:
            ctype = resp.getheader(
                "Content-Type", "text/html; charset=utf-8")
            extra = {}
            for h in ("WWW-Authenticate", "Content-Disposition",
                      "Location", "Content-Range", "Accept-Ranges"):
                v = resp.getheader(h)
                if v:
                    if h == "Location" and v.startswith("/"):
                        v = "/admin" + ("" if v == "/" else v)
                    extra[h] = v
            if "text/html" in ctype:
                data = resp.read(2097153)
                if len(data) > 2097152:
                    self._send(502, "<h1>Admin indisponible</h1>")
                    return
                text = data.decode("utf-8", "replace")
                text = text.replace('href="/analytics',
                                    'href="/admin/analytics')
                text = text.replace('src="/analytics',
                                    'src="/admin/analytics')
                text = text.replace('data-src="/analytics',
                                    'data-src="/admin/analytics')
                text = text.replace('src="/media',
                                    'src="/admin/media')
                text = text.replace('href="/media', 'href="/admin/media')
                text = text.replace('href="/debug-journal',
                                    'href="/admin/debug-journal')
                text = text.replace("href='/media", "href='/admin/media")
                text = text.replace("src='/media", "src='/admin/media")
                text = text.replace('src="/wiki-images',
                                    'src="/admin/wiki-images')
                text = text.replace('href="/"', 'href="/admin"')
                text = text.replace('action="/', 'action="/admin/')
                text = text.replace("action='/", "action='/admin/")
                text = text.replace('fetch("/analytics',
                                    'fetch("/admin/analytics')
                self._send(resp.status, text.encode(), ctype, extra)
                return
            length = resp.getheader("Content-Length")
            self.send_response(resp.status)
            self.send_header("Content-Type", ctype)
            if length:
                self.send_header("Content-Length", length)
            self.send_header("Cache-Control", "no-store")
            for k, v in extra.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command == "HEAD":
                return
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()

    def _proxy_recovery(self):
        """Page publique de recuperation, servie par le service
        admin sans authentification : guidage terrain et etat.
        Le mot de passe temporaire ne s'active qu'apres envoi
        Bluetooth confirme vers l'appareil teste."""
        body = self._read_body(MAX_PROXY_BYTES)
        if body is None:
            return
        headers = self._proxy_headers()
        conn = http.client.HTTPConnection(
            "127.0.0.1", dvconfig.get_int("DV_ADMIN_PORT", 8080),
            timeout=10)
        try:
            conn.request(self.command, self.path, body=body,
                         headers=headers)
            resp = conn.getresponse()
            data = resp.read(1048577)
            if len(data) > 1048576:
                raise OSError("reponse trop grande")
        except OSError:
            self._send(502, "<h1>Récupération indisponible</h1>"
                            "<p>Réessayez dans quelques secondes.</p>")
            return
        finally:
            conn.close()
        self._send(resp.status, data,
                   resp.getheader("Content-Type",
                                  "text/html; charset=utf-8"))

    def _proxy_whep(self):
        """Same-origin WHEP proxy to the selected video engine.

        The portal page never calls another port, so no CORS
        allowance is needed whatever IP/name the board has (AP,
        LAN, .local, .home). go2rtc and MediaMTX both stay behind
        this proxy; only their loopback WHEP endpoints differ.
        """
        body = self._read_body(MAX_PROXY_BYTES)
        if body is None:
            return
        config = {}
        try:
            with open(CONF["DV_ETC_DIR"] + "/config.json") as f:
                config = json.load(f)
        except Exception:
            pass
        port, path = whep_target(config.get("video_engine"))
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("POST", path,
                         body=body,
                         headers={"Content-Type": "application/sdp"})
            resp = conn.getresponse()
            data = resp.read(262145)
            if len(data) > 262144:
                raise OSError("reponse trop grande")
        except OSError:
            self._send(502, "", "text/plain")
            return
        finally:
            conn.close()
        self._send(resp.status, data, "application/sdp")



    def _wifi_mode(self):
        """Mode Wi-Fi courant publie par le gestionnaire reseau."""
        try:
            with open(CONF["DV_RUN_DIR"] + "/state.json") as f:
                return json.load(f).get("mode")
        except Exception:
            return None

    def _cast_allowed(self):
        """Cast needs the home network: plain client or AP+client,
        never plain AP. In AP+client the spectator AP stays up."""
        return self._wifi_mode() in ("client", "ap_client")

    def _board_state(self):
        try:
            with open(CONF["DV_RUN_DIR"] + "/state.json") as f:
                return json.load(f)
        except Exception:
            return {}

    def _cast_devices(self):
        """TV du reseau maison, client ou AP+client seulement."""
        if not self._cast_allowed():
            self._send(404, json.dumps({"error": "client seulement"}),
                       "application/json")
            return
        query = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query)
        devices = _cast_cached_devices(
            self._board_state().get("ip"),
            refresh=query.get("refresh", [""])[0] == "1")
        seen = {d["id"] for d in devices}
        # Un ecran deja servi mais plus decouvert reste dans la
        # liste, pour pouvoir l'arreter depuis le panneau.
        with _cast_lock:
            sessions = {k: dict(v) for k, v in _cast_sessions.items()}
        for ident, served in sessions.items():
            if ident not in seen:
                devices.append({"id": ident,
                                "name": served["name"],
                                "model": served.get("model", "")})
        devices.sort(key=lambda d: d["name"].lower())
        public = [{"id": d["id"], "name": d["name"],
                   "model": d.get("model", ""),
                   "active": d["id"] in sessions}
                  for d in devices]
        self._send(200, json.dumps({
            "devices": public,
            "active": [d["name"] for d in public if d["active"]]}),
            "application/json")

    def _cast_action(self, action):
        """Envoyer le direct a une TV choisie, ou arreter.

        Decouverte et dialogue TV hors verrou : un envoi lent ne
        bloque ni la liste des ecrans ni un arret. Le verrou ne
        protege que le dictionnaire des sessions, par instantane."""
        if not self._cast_allowed():
            self._send(404, json.dumps({"error": "client seulement"}),
                       "application/json")
            return
        raw = self._read_body(4096)
        if raw is None:
            return
        try:
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                body = {}
        except Exception:
            body = {}
        state = self._board_state()
        try:
            if action == "stop":
                with _cast_lock:
                    sessions = {k: dict(v)
                                for k, v in _cast_sessions.items()}
                ident = body.get("id")
                if not ident and len(sessions) == 1:
                    ident = next(iter(sessions))
                served = sessions.get(ident or "")
                if served is None:
                    self._send(404, json.dumps(
                        {"error": "Choisissez l'écran à arrêter."}),
                        "application/json")
                    return
                cast_stop({"ip": served["ip"],
                           "port": served["port"]},
                          served.get("session", ""))
                with _cast_lock:
                    _cast_sessions.pop(ident, None)
                self._send(200, json.dumps(
                    {"ok": True, "name": served["name"]}),
                    "application/json")
                return
            devices = _cast_cached_devices(state.get("ip"))
            device = next((d for d in devices
                           if d["id"] == body.get("id")), None)
            if device is None and len(devices) == 1:
                device = devices[0]
            if device is None:
                self._send(404, json.dumps(
                    {"error": "TV introuvable"}),
                    "application/json")
                return
            board_ip = state.get("ip") or socket.gethostbyname(
                socket.gethostname())
            name = os.path.basename(str(body.get("name") or ""))
            if name:
                # Video de galerie : le recepteur vient chercher
                # une adresse HTTP publique de la carte, jamais
                # l'administration authentifiee ni le HTTPS
                # auto-signe, qu'il ne sait pas ouvrir.
                full = os.path.join(self.MEDIA_DIR, name)
                if not name.endswith(".mp4") or \
                        name.endswith(".part.mp4") or \
                        not os.path.isfile(full):
                    self._send(404, json.dumps(
                        {"error": "Vidéo introuvable"}),
                        "application/json")
                    return
                quoted = urllib.parse.quote(name)
                if media_hls.segments(full):
                    media_url = (
                        "http://%s/media/hls?name=%s"
                        % (board_ip, quoted))
                    content_type = "application/x-mpegURL"
                else:
                    media_url = (
                        "http://%s/media/file?name=%s"
                        % (board_ip, quoted))
                    content_type = "video/mp4"
                vtt = name[:-4] + ".vtt"
                subtitles_url = (
                    "http://%s/media/file?name=%s"
                    % (board_ip, urllib.parse.quote(vtt))
                    if os.path.isfile(os.path.join(
                        self.MEDIA_DIR, vtt)) else None)
                session = cast_send_to(
                    device, media_url, subtitles_url,
                    content_type=content_type,
                    stream_type="BUFFERED",
                    title="droneviewer — " + name,
                    duration=media_hls.duration(full))
            else:
                with _cast_lock:
                    already = device["id"] in _cast_sessions and \
                        not _cast_sessions[device["id"]].get("media")
                if already:
                    self._send(200, json.dumps(
                        {"ok": True, "name": device["name"]}),
                        "application/json")
                    return
                media_url = "http://%s%s" % (
                    board_ip, CONF.get("DV_CAST_HLS_PATH",
                                       "/cast/live.m3u8"))
                session = cast_send_to(
                    device, media_url,
                    "http://%s/subtitles/live.vtt" % board_ip)
            with _cast_lock:
                _cast_sessions[device["id"]] = {
                    "name": device["name"],
                    "model": device.get("model", ""),
                    "ip": device["ip"], "port": device["port"],
                    "session": session, "media": name}
            print("droneviewer-portal: video envoyee a la TV",
                  flush=True)
            self._send(200, json.dumps(
                {"ok": True, "name": device["name"]}),
                "application/json")
        except Exception as exc:
            # Journal sobre : type d'erreur seulement, ni nom
            # d'appareil ni adresse dans les logs publics.
            print("droneviewer-portal: envoi TV refuse :",
                  type(exc).__name__, flush=True)
            if "APP_UNAVAILABLE" in str(exc) or \
                    "NOT_FOUND" in str(exc):
                message = ("Cette TV n'accepte pas l'envoi "
                           "direct du flux. Ouvrez l'adresse "
                           "ci-dessous dans le navigateur de "
                           "la TV.")
            else:
                message = "La TV n'a pas pris la vidéo. Réessayez."
            self._send(502, json.dumps({"error": message}),
                       "application/json")
    def _proxy_cast_hls(self, head_only=False):
        """Flux HLS du direct pour Chromecast / Android TV.

        Client ou AP+client seulement, jamais en point d'acces
        seul : sans liaison au reseau maison, aucun ecran Cast
        n'est joignable. Le navigateur envoie au recepteur
        l'URL /cast/live.m3u8 de ce portail ; le recepteur vient
        chercher playlist et segments ici, proxifies depuis go2rtc
        en local, sans transcoder. Latence HLS superieure au
        WebRTC des spectateurs, assumee pour un ecran TV.
        CORS ouvert : le recepteur Cast charge depuis une autre
        origine, go2rtc le fait deja pour Chromecast."""
        if not self._cast_allowed():
            self._send(404, "", "text/plain")
            return
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        routes = {
            CONF.get("DV_CAST_HLS_PATH", "/cast/live.m3u8"):
                "/api/stream.m3u8",
            "/cast/hls/playlist.m3u8": "/api/hls/playlist.m3u8",
            "/cast/hls/segment.ts": "/api/hls/segment.ts",
            "/cast/hls/init.mp4": "/api/hls/init.mp4",
            "/cast/hls/segment.m4s": "/api/hls/segment.m4s",
        }
        upstream = routes.get(parsed.path)
        if upstream is None:
            self._send(404, "", "text/plain")
            return
        params = {}
        if parsed.path == CONF.get("DV_CAST_HLS_PATH",
                                   "/cast/live.m3u8"):
            params["src"] = CONF["DV_STREAM_NAME"]
            if "mp4" in query:
                params["mp4"] = ""
        elif query.get("id"):
            params["id"] = query["id"][0]
        if params:
            upstream += "?" + urllib.parse.urlencode(params)
        conn = http.client.HTTPConnection(
            "127.0.0.1", dvconfig.get_int("DV_GO2RTC_PORT", 1984),
            timeout=10)
        try:
            conn.request("GET", upstream)
            resp = conn.getresponse()
        except OSError:
            conn.close()
            self._send(502, "", "text/plain")
            return
        try:
            ctype = resp.getheader(
                "Content-Type", "application/vnd.apple.mpegurl")
            extra = {}
            if parsed.path.endswith(".m3u8"):
                data = resp.read(262145)
                if len(data) > 262144:
                    self._send(502, "", "text/plain")
                    return
                if resp.status == 200:
                    # Garder playlist et segments sous /cast/ : le
                    # recepteur ne connait que l'adresse du portail.
                    text = data.decode("utf-8", "replace")
                    text = text.replace("/api/hls/", "/cast/hls/")
                    text = text.replace("hls/playlist.m3u8",
                                        "/cast/hls/playlist.m3u8")
                    text = text.replace("hls/segment.",
                                        "/cast/hls/segment.")
                    text = text.replace("hls/init.mp4",
                                        "/cast/hls/init.mp4")
                    if "/cast/hls/playlist.m3u8" not in text:
                        text = text.replace(
                            "playlist.m3u8?id=",
                            "/cast/hls/playlist.m3u8?id=")
                    data = text.encode()
                if head_only:
                    self.send_response(resp.status)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    for k, v in extra.items():
                        self.send_header(k, v)
                    self.end_headers()
                    return
                self._send(resp.status, data, ctype, extra)
                return
            # Segments : flux chunk par chunk, jamais en memoire.
            self.send_response(resp.status)
            self.send_header("Content-Type", ctype)
            length = resp.getheader("Content-Length")
            if length:
                self.send_header("Content-Length", length)
            self.send_header("Cache-Control", "no-store")
            for k, v in extra.items():
                self.send_header(k, v)
            self.end_headers()
            if head_only:
                return
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
    def do_OPTIONS(self):
        # Préflight accepté partout : portail, média, sous-titres,
        # Cast, debug et transcription spectateur.
        self._send(204, "", "text/plain")

    def do_HEAD(self):
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/cast/"):
            self._proxy_cast_hls(head_only=True)
            return
        if path == "/media/file":
            query = urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query)
            self._media_file(query, head_only=True)
            return
        if path == "/":
            path = "/index.html"
        rel = os.path.normpath(path).lstrip("/")
        full = os.path.join(ROOT, rel)
        if full.startswith(ROOT) and os.path.isfile(full):
            self._send_static(full, rel, head_only=True)
            return
        self._send(404, "", "text/plain")

    def _send_static(self, full, rel, head_only=False):
        """Fichier statique en flux, Range, ETag et cache.

        Page et scripts en no-cache (revalidation ETag : une
        mise a jour est vue tout de suite, sans retelecharger
        si rien n'a change). Images et video d'attente en cache
        un jour. attente.mp4 n'est jamais chargee en memoire."""
        st = os.stat(full)
        size = st.st_size
        etag = '"%x-%x"' % (int(st.st_mtime), size)
        ctype = "text/html; charset=utf-8"
        cache = "no-cache"
        if rel.endswith(".js"):
            ctype = "text/javascript"
        elif rel.endswith(".css"):
            ctype = "text/css"
        elif rel.endswith(".json"):
            ctype = "application/json"
        elif rel.endswith(".jpg"):
            ctype, cache = "image/jpeg", "public, max-age=86400"
        elif rel.endswith(".png"):
            ctype, cache = "image/png", "public, max-age=86400"
        elif rel.endswith(".ico"):
            ctype, cache = "image/x-icon", "public, max-age=86400"
        elif rel.endswith(".mp4"):
            ctype, cache = "video/mp4", "public, max-age=86400"
        if self.headers.get("If-None-Match", "").strip() == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        parsed = parse_range(self.headers.get("Range", ""), size)
        if parsed is None:
            self.send_response(416)
            self.send_header("Content-Range", "bytes */%d" % size)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        start, end, code = parsed
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache)
        if code == 206:
            self.send_header("Content-Range",
                             "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        if head_only:
            return
        with open(full, "rb") as f:
            f.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = f.read(min(65536, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    MEDIA_DIR = "/var/lib/droneviewer/media"

    def _live_subtitles(self):
        """WebVTT du direct pour lecteur et recepteur Cast.

        Phrases transcrites recentes, relatives a maintenant :
        le recepteur les affiche au fil de l'eau. Sans phrase,
        une page de contexte suffit a garder la piste valide.
        Aucune adresse, aucun identifiant."""
        now = time.time()
        cues = []
        try:
            import transcription as _tr
            for cue in _tr.cues_between(now - 120, now + 30):
                begin = max(0.0, cue["start"] - (now - 120))
                finish = max(begin + 1.0, cue["end"] - (now - 120))
                def _t(sec):
                    sec = max(0.0, sec)
                    return "%02d:%02d:%02d.%03d" % (
                        int(sec) // 3600, (int(sec) // 60) % 60,
                        int(sec) % 60, int(round((sec % 1) * 1000)) % 1000)
                cues.append("%s --> %s\n%s\n" % (
                    _t(begin), _t(finish), cue["text"]))
        except Exception:
            cues = []
        if not cues:
            cues.append("00:00:00.000 --> 00:02:00.000\n"
                        "droneviewer — direct\n")
        self._send(200, "WEBVTT\n\n" + "\n".join(cues),
                   "text/vtt; charset=utf-8")

    def _media_list(self):
        """Page media publique : meme style sombre et cartes que
        la galerie admin, sans action de suppression."""
        try:
            names = sorted((n for n in os.listdir(self.MEDIA_DIR)
                            if n.endswith(".mp4")
                            and not n.endswith(".part.mp4")), reverse=True)
        except OSError:
            names = []
        rows = ""
        for n in names:
            fp = os.path.join(self.MEDIA_DIR, n)
            try:
                st = os.stat(fp)
                size = st.st_size
                date = time.strftime("%d/%m/%Y %H:%M",
                                     time.localtime(st.st_mtime))
            except OSError:
                size = 0
                date = ""
            q = urllib.parse.quote(n)
            vtt = n[:-4] + ".vtt"
            track = ("<track kind='subtitles' srclang='fr' "
                     "label='Français' default "
                     "src='/media/file?name=%s'>"
                     % urllib.parse.quote(vtt)
                     if os.path.isfile(os.path.join(
                         self.MEDIA_DIR, vtt)) else "")
            sub_link = ("<a class='download' "
                        "href='/media/file?name=%s&dl=1'>"
                        "Sous-titres (.vtt)</a>"
                        % urllib.parse.quote(vtt) if track else "")
            rows += ("<li class='card'><video controls "
                     "preload='metadata' playsinline "
                     ""
                     "data-hls='/media/hls?name=%s' "
                     "src='/media/file?name=%s'>%s</video>"
                     "<div class='meta'><b>%s</b>"
                     "<span>%s%s%.1f Mio</span>"
                     "<a class='download' "
                     "href='/media/file?name=%s&dl=1'>Télécharger</a> "
                     "<button class='download cast-gallery' "
                     "data-name='%s'>Envoyer à la TV</button>"
                     "<span class='cast-state' aria-live='polite'>"
                     "</span> %s</div></li>"
                     % (q, q, track, html_mod.escape(n), date,
                        " · " if date else "", size / 1048576, q,
                        html_mod.escape(n, quote=True), sub_link))
        if not rows:
            rows = ("<li class='empty'>Aucune vidéo enregistrée "
                    "pour le moment.</li>")
        self._send(200, "<!doctype html><html lang='fr'><head>"
                        "<meta charset='utf-8'><meta name='viewport' "
                        "content='width=device-width,initial-scale=1'>"
                        "<title>droneviewer — vidéos</title>"
                        "<link rel='icon' type='image/x-icon' "
                        "href='/favicon.ico'><style>"
                        "*{box-sizing:border-box}body{font-family:system-ui,"
                        "-apple-system,'Segoe UI',Roboto,sans-serif;"
                        "margin:0 auto;padding:1rem;max-width:72rem;"
                        "background:#0b0f14;color:#eef4f9;line-height:1.5}"
                        "header{display:flex;align-items:center;gap:1rem;"
                        "flex-wrap:wrap}h1{margin:.2rem auto .2rem 0;"
                        "font-size:1.5rem}.back{display:inline-flex;"
                        "align-items:center;min-height:2.75rem;"
                        "padding:.55rem .95rem;border-radius:999px;"
                        "background:#1c2a38;border:1px solid #2c4258;"
                        "color:#eef4f9;font-weight:700;text-decoration:none}"
                        ".intro{color:#c9d6e2;margin:.4rem 0 0}"
                        "ul{display:grid;grid-template-columns:"
                        "repeat(auto-fill,minmax(min(100%,17rem),1fr));"
                        "gap:1rem;list-style:none;padding:0;margin:1rem 0}"
                        ".card{background:#121c26;border:1px solid #22344a;"
                        "border-radius:1rem;overflow:hidden;"
                        "box-shadow:0 10px 28px rgba(0,0,0,.32)}"
                        ".card video{display:block;width:100%;"
                        "aspect-ratio:16/9;object-fit:cover;background:#000}"
                        ".meta{padding:.8rem .9rem 1rem}"
                        ".meta b{display:block;overflow-wrap:anywhere}"
                        ".meta span{display:block;color:#9fb6c9;"
                        "font-size:.92rem;margin:.3rem 0 .7rem}"
                        ".download{display:inline-flex;align-items:center;"
                        "justify-content:center;min-height:2.75rem;"
                        "padding:.55rem .95rem;border-radius:999px;"
                        "background:#1f8fff;color:#fff;font-weight:700;"
                        "text-decoration:none}"
                        ".empty{background:#121c26;border:1px dashed #2c4258;"
                        "border-radius:1rem;padding:1rem;color:#c9d6e2}"
                        + ".cast-gallery{border:0;cursor:pointer;"
                        "font:inherit}.cast-state{display:block;"
                        "margin-top:.5rem;color:#9fb6c9}"
                        ".cast-choice{margin:.3rem .3rem 0 0;"
                        "padding:.5rem .8rem;border-radius:999px;"
                        "border:1px solid #2c4258;background:#1c2a38;"
                        "color:#eef4f9;cursor:pointer}"
                        + statusbar.CSS +
                        "</style></head><body>" + statusbar.HTML +
                        "<header>"
                        "<h1>🎞️ Vidéos enregistrées</h1>"
                        "<a class='back' href='/'>← Retour au direct</a>"
                        "</header><p class='intro'>Segments fermés, "
                        "plus récents d'abord.</p><ul>" + rows +
                        "</ul>" + statusbar.script("/api/status.json") +
                        GALLERY_SCRIPT + "</body></html>")

    def _media_hls(self, query):
        name = os.path.basename(query.get("name", [""])[0])
        full = os.path.join(self.MEDIA_DIR, name)
        if not name.endswith(".mp4") or \
                name.endswith(".part.mp4") or \
                not os.path.isfile(full):
            self._send(404, "introuvable", "text/plain")
            return
        text = media_hls.playlist(
            full, "/media/file?name=" + urllib.parse.quote(name))
        if text is None:
            self._send(404, "pas de HLS pour ce fichier",
                       "text/plain")
            return
        self._send(200, text, "application/vnd.apple.mpegurl")

    def _media_file(self, query, head_only=False):
        name = os.path.basename(query.get("name", [""])[0])
        full = os.path.join(self.MEDIA_DIR, name)
        if not name.endswith((".mp4", ".vtt", ".srt")) \
                or name.endswith(".part.mp4") \
                or not os.path.isfile(full):
            self._send(404, "introuvable", "text/plain")
            return
        size = os.path.getsize(full)
        st = os.stat(full)
        etag = '"%x-%x"' % (st.st_mtime_ns, size)
        if self.headers.get("If-None-Match", "").strip() == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        parsed = parse_range(self.headers.get("Range", ""), size)
        if parsed is None:
            self.send_response(416)
            self.send_header("Content-Range", "bytes */%d" % size)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if name.endswith(".mp4") and not query.get("dl"):
            parsed = cap_range(parsed, size)
        start, end, code = parsed
        length = end - start + 1
        self.send_response(code)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control",
                         "public, max-age=86400")
        self.send_header("Content-Type",
                         "text/vtt; charset=utf-8"
                         if name.endswith(".vtt") else
                         "text/plain; charset=utf-8"
                         if name.endswith(".srt") else "video/mp4")
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range",
                             "bytes %d-%d/%d" % (start, end, size))
        if query.get("dl"):
            self.send_header("Content-Disposition",
                             'attachment; filename="%s"' % name)
        self.end_headers()
        if head_only:
            return
        with open(full, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(262144, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def _debug_state(self):
        self._send(200, json.dumps(debug_public_state()),
                   "application/json")

    def _debug_logs(self):
        """Reception d'un lot debug, meme origine seulement.

        Le navigateur envoie par fetch/sendBeacon en JSON. Le
        CORS permissif accepte aussi une page ouverte sous une
        autre adresse de la carte ; les lots restent bornes et
        nettoyes cote serveur.
        """
        ctype = self.headers.get("Content-Type", "").split(";", 1)[0]
        if ctype.strip().lower() != "application/json":
            self._send(415, "", "text/plain")
            return
        raw = self._read_body(debugjournal.batch_max_bytes())
        if raw is None:
            return
        try:
            data = json.loads(raw or b"{}")
            if not isinstance(data, dict):
                raise ValueError
        except Exception:
            self._send(400, "", "text/plain")
            return
        code, result = debugjournal.append_batch(
            data.get("session_id"), data.get("client_id"),
            data.get("events"))
        if code == 200:
            result = dict(result)
            result["board"] = debug_public_state()["board"]
        self._send(code, json.dumps(result), "application/json")

    def _transcription_logs(self):
        """Phrases finales des navigateurs spectateurs volontaires.

        Meme forme que les journaux debug : lots JSON bornes,
        autre adresse de la carte acceptee. Le texte part dans
        l'unique WebVTT
        du segment ; aucun identifiant spectateur n'est garde.
        """
        ctype = self.headers.get("Content-Type", "").split(";", 1)[0]
        if ctype.strip().lower() != "application/json":
            self._send(415, "", "text/plain")
            return
        raw = self._read_body(transcription.MAX_BYTES)
        if raw is None:
            return
        try:
            data = json.loads(raw or b"{}")
            if not isinstance(data, dict):
                raise ValueError
        except Exception:
            self._send(400, "", "text/plain")
            return
        code, result = transcription.append_batch(data.get("events"))
        self._send(code, json.dumps(result), "application/json")

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/admin" or path.startswith("/admin/"):
            self._proxy_admin()
            return
        if path == "/recovery" or path.startswith("/recovery/"):
            self._proxy_recovery()
            return
        if path == "/api/webrtc":
            self._proxy_whep()
            return
        if path == "/api/cast/send":
            self._cast_action("send")
            return
        if path == "/api/cast/stop":
            self._cast_action("stop")
            return
        if path == "/api/debug/logs":
            self._debug_logs()
            return
        if path == "/api/transcription/logs":
            self._transcription_logs()
            return
        if path != "/api/analytics":
            self._send(404, "", "text/plain")
            return
        raw = self._read_body(8192)
        if raw is None:
            return
        try:
            data = json.loads(raw or b"{}")
            if not isinstance(data, dict):
                raise ValueError
        except Exception:
            self._send(400, "", "text/plain")
            return
        rec = {k: data[k] for k in BEACON_FIELDS if k in data}
        ua = self.headers.get("User-Agent", "")[:300]
        rec["ip"] = request_origin.normalize_client_ip(
            self.client_address[0])
        rec["ua"] = ua
        rec["os"], rec["browser"] = parse_ua(ua)
        rec["ualang"] = self.headers.get("Accept-Language", "")[:40]
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            sock.settimeout(0.2)
            sock.sendto(json.dumps(rec).encode(), ANALYTICS_SOCK)
            sock.close()
        except OSError:
            pass  # collector absent: beacon dropped, portal unaffected
        self._send(204, "", "text/plain")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/admin" or path.startswith("/admin/"):
            self._proxy_admin()
            return
        if path == "/recovery" or path.startswith("/recovery/"):
            self._proxy_recovery()
            return
        if path == "/api/debug/state":
            self._debug_state()
            return
        if path == "/api/status.json":
            self._send(200, json.dumps(statusbar.payload()),
                       "application/json")
            return
        if path == "/api/cast/devices":
            self._cast_devices()
            return
        if path.startswith("/cast/"):
            self._proxy_cast_hls()
            return
        if path == "/media":
            self._media_list()
            return
        if path == "/subtitles/live.vtt":
            self._live_subtitles()
            return
        if path == "/media/hls":
            self._media_hls(urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query))
            return
        if path == "/media/file":
            self._media_file(urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query))
            return
        if path in PROBES:
            # Android/iOS captive-portal mini-browsers render the full
            # portal poorly and often block WebRTC/fullscreen: serve a
            # light landing page that hands off to the real browser.
            self._send(200, self._captive_page())
            return
        if path == "/api/state.json":
            # Etat public reduit aux champs dont la page a besoin :
            # ni config complete, ni SSID IG, ni historique, ni
            # port API go2rtc (boucle locale seulement).
            board = self._board_state()
            config = {}
            try:
                with open(CONF["DV_ETC_DIR"] + "/config.json") as f:
                    config = json.load(f)
            except Exception:
                pass
            called = self._called_links()
            base = self._called_base()
            https_url = called.get("https_mask")
            if base and base["hostname"] in PROBE_HOSTS:
                # Sonde captive : le lien masque vise la carte,
                # jamais le nom public de contrôle du téléphone.
                host = (CONF["DV_LOCAL_HOSTNAME"]
                        if board.get("mode") == "client"
                        else CONF["DV_AP_IP"])
                https_url = (request_origin.format_origin(
                    "https", host, certmode.https_port()) + "/")
            state = {
                "mode": board.get("mode"),
                "ip": board.get("ip"),
                "stream_active": bool(board.get("stream_active")),
                "demo_active": demo_active(),
                "video_engine": config.get("video_engine")
                                or board.get("video_engine")
                                or "go2rtc",
                "called_origin": called.get("origin"),
                "url": called.get("portal"),
                "admin_url": called.get("admin"),
                "recovery_url": called.get("recovery"),
                "https_url": https_url,
                "cert_mode": certmode.mode(),
                "debug": debug_public_state(board),
                "transcription_allowed": transcription.allowed(),
                "server_time_ms": int(time.time() * 1000),
                "https_port": certmode.https_port(),
                "public_config": {
                    k: CONF[k] for k in (
                        "DV_AP_IP", "DV_STREAM_NAME", "DV_RTMP_PORT",
                        "DV_MEDIAMTX_WHEP_PORT", "DV_CAST_HLS_PATH",
                        "DV_HTTPS_URL_TEMPLATE")},
            }
            self._send(200, json.dumps(state), "application/json")
            return
        if path == "/":
            path = "/index.html"
        # static files, no directory traversal
        rel = os.path.normpath(path).lstrip("/")
        full = os.path.join(ROOT, rel)
        if not full.startswith(ROOT) or not os.path.isfile(full):
            self._send(302, "", extra={
                "Location": self._called_links()["portal"]})
            return
        self._send_static(full, rel)

if __name__ == "__main__":
    # Portail captif HTTP toujours : c'est lui que les telephones
    # ouvrent tout seuls, jamais redirige vers HTTPS. HTTPS ecoute
    # aussi toujours, provisionne d'avance quel que soit le choix
    # certificat coche et le mode Wi-Fi, meme page et memes proxys,
    # pour le contexte securise (capteurs SBS, geolocalisation).
    # Echec HTTPS : le HTTP continue, jamais l'inverse.
    ctx, state = certmode.https_context()
    print("droneviewer-portal:", state, flush=True)
    if ctx is not None:
        try:
            https = HttpsServer(
                ("::", certmode.https_port()), Handler, ctx)
            threading.Thread(target=https.serve_forever,
                             daemon=True, name="portal-https").start()
        except OSError as exc:
            print("droneviewer-portal: HTTPS non demarre :", exc,
                  flush=True)
    server = DualStackHTTPServer(("::", 80), Handler)
    server.daemon_threads = True
    server.serve_forever()
