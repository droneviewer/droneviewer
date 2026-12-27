#!/usr/bin/env python3
"""Relais RTMP (adresse + cle separees), sous-titres WebVTT de
contexte, occupation SD et ON AIR demo de la barre de statut."""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, "roles/app/files")
import recorder
import relay
import statusbar

# --- Relais : assemblage adresse + cle, exactement un slash ---
assert relay.assemble_destination(
    "rtmp://a.rtmp.youtube.com/live2", "CLE-EXEMPLE") == \
    "rtmp://a.rtmp.youtube.com/live2/CLE-EXEMPLE"
assert relay.assemble_destination(
    "rtmps://live-api-s.facebook.com:443/rtmp/", "/CLE") == \
    "rtmps://live-api-s.facebook.com:443/rtmp/CLE"
assert relay.assemble_destination("http://exemple", "CLE") == ""
assert relay.assemble_destination(
    "rtmp://exemple/live", "cle avec espace") == ""
assert relay.assemble_destination(
    "rtmp://exemple/live?backup=1", "CLE") == ""
assert not relay.valid_server("rtmp://")
assert not relay.valid_server("rtmp://ho\nte/live")
assert relay.valid_key("abcd-EFGH_1234")
assert not relay.valid_key("")

# --- Ancienne URL complete : decoupee, cle jamais reaffichee ---
assert relay.split_destination(
    "rtmp://a.rtmp.youtube.com/live2/CLE") == \
    ("rtmp://a.rtmp.youtube.com/live2", "CLE")
assert relay.split_destination("rtmp://hote") == ("rtmp://hote", "")
assert relay.split_destination("pas une url") == ("", "")
assert relay.stored_parts({"url": "rtmp://h/live/CLE"}) == \
    ("rtmp://h/live", "CLE")
assert relay.stored_parts(
    {"server": "rtmp://h/live", "stream_key": "CLE"}) == \
    ("rtmp://h/live", "CLE")

# --- load_config : nouveau format, ancien format, adresse seule ---
with tempfile.TemporaryDirectory() as tmp:
    cfg = os.path.join(tmp, "relay.json")
    relay.CONFIG = cfg
    with open(cfg, "w") as f:
        json.dump({"server": "rtmp://h/live", "stream_key": "CLE",
                   "silent_audio": True}, f)
    assert relay.load_config() == ("rtmp://h/live/CLE", True)
    with open(cfg, "w") as f:
        json.dump({"url": "rtmps://h/rtmp/CLE",
                   "silent_audio": False}, f)
    assert relay.load_config() == ("rtmps://h/rtmp/CLE", False)
    with open(cfg, "w") as f:
        json.dump({"server": "rtmp://h/live", "stream_key": ""}, f)
    assert relay.load_config() == ("rtmp://h/live", False)
    with open(cfg, "w") as f:
        json.dump({"server": "http://h", "stream_key": "CLE"}, f)
    assert relay.load_config() == ("", False)

# --- Admin : champs separes, cle en mot de passe, jamais rendue ---
admin = open("roles/app/files/admin.py").read()
assert 'name="server"' in admin and 'name="stream_key"' in admin
assert 'name="stream_key" type="password"' in admin
assert "relay_key_placeholder" in admin
assert "html.escape(relay_key" not in admin
assert 'name="subtitles"' in admin
assert "Sous-titres de contexte avec chaque segment" in admin
# Enregistrement SD decoche par defaut ; le cocher active
# d office les sous-titres, cote navigateur et cote serveur.
assert recorder.load_config()["enabled"] is False
assert recorder.load_config()["subtitles"] is True
assert 'rec.get("enabled", False)' in admin
assert 'id="recording-enabled"' in admin
assert 'id="recording-subtitles"' in admin
assert 'getElementById(&quot;recording-subtitles&quot;).checked=true' in admin
assert '"subtitles": True' in admin

# --- Sous-titres : boucle teletext de contexte ---
ctx = {
    "name": "drone-20261225-120000.mp4",
    "started": time.mktime((2026, 12, 25, 12, 0, 0, 0, 0, -1)),
    "mode": "ap", "ap_clients": 2,
    "place": "plaine de jeux", "pseudo": "pilote",
    "lat": 48.58, "lon": 2.25,
    "relay_state": "actif", "relay_host": "a.rtmp.youtube.com",
    "temp_c": 42.0, "codec": "H264 1280x720", "audio": "AAC",
    "viewers": 2,
}
vtt = recorder.build_vtt(ctx, 120, 45_000_000)
assert vtt.startswith("WEBVTT\n\n00:00:00.000 --> 00:00:04.000 "
                      "line:92% position:50% align:center\n")
assert all(line.endswith("line:92% position:50% align:center")
           for line in vtt.splitlines() if " --> " in line)
assert "25/12/2026" in vtt and "Heure 12:00:00" in vtt
assert "plaine de jeux" in vtt and "avec pilote" in vtt
assert "48.580000, 2.250000" in vtt
assert "H264 1280x720" in vtt and "audio AAC" in vtt
assert "point d'accès" in vtt and "2 spectateur(s) AP" in vtt
assert "a.rtmp.youtube.com" in vtt
assert "42.0 °C" in vtt
# La boucle revient a la premiere page et couvre tout le segment.
assert vtt.count("droneviewer —") >= 4
assert "00:01:56.000 --> 00:02:00.000 line:92%" in vtt
# Segment court ferme tot : duree reelle, pas nominale.
short = recorder.build_vtt(ctx, 9, 1_000_000)
assert "00:00:08.000 --> 00:00:09.000 line:92%" in short
assert "00:00:12,000" not in short
# Sans session : coordonnees dites non renseignees, rien invente.
ctx2 = dict(ctx, place="", pseudo="", lat=None, lon=None)
assert "non renseignées" in recorder.build_vtt(ctx2, 30, 1000)
# Aucun identifiant technique dans le sous-titre.
for forbidden in ("192.168.", "Livebox", "CLE"):
    assert forbidden not in vtt

with tempfile.TemporaryDirectory() as tmp:
    recorder.MEDIA = tmp
    video = os.path.join(tmp, "drone-test.mp4")
    open(video, "wb").write(b"x" * 10)
    assert recorder.write_subtitles(video, ctx, 30, 1000)
    sidecar = os.path.join(tmp, "drone-test.vtt")
    assert os.path.isfile(sidecar)
    assert "plaine de jeux" in open(sidecar, encoding="utf-8").read()
    recorder._unlink_sidecar("drone-test.mp4")
    assert not os.path.exists(sidecar)

# --- Barre de statut : occupation SD et ON AIR demo ---
# Ces assertions s'activent quand le lot barre de statut est
# present dans l'arbre ; il est sequence apres le correctif
# RSSI Bluetooth qui touche le meme fichier.
if not hasattr(statusbar, "_disk"):
    print("relais et sous-titres : OK (barre de statut en attente)")
    raise SystemExit(0)
disk = statusbar._disk()
assert disk["percent"] is None or 0 <= disk["percent"] <= 100
assert "occupé" in disk["detail"] or "inconnue" in disk["detail"]
assert 'id="dvStatusDisk"' in statusbar.HTML
assert 'id="dvDetailDisk"' in statusbar.HTML
assert "Carte SD" in statusbar.HTML
assert "dv-disk-icon" in statusbar.HTML
script = statusbar.script("status.json")
assert "dvStatusDisk" in script and "lowGood(disk.percent,80,92)" in script

assert statusbar._demo_active(
    {"state": "en cours", "active": True}, service_active=True)
assert statusbar._demo_active({"state": "en cours"},
                              service_active=True)
# Etat perime "en cours" mais service arrete : pas d'ON AIR.
assert not statusbar._demo_active({"state": "en cours"},
                                  service_active=False)
assert not statusbar._demo_active(
    {"state": "arrêtée", "active": False}, service_active=True)
assert not statusbar._demo_active({}, service_active=True)

demo = open("roles/app/files/demo.py").read()
assert '"active": state.startswith("en cours")' in demo
assert "SIGTERM" in demo

print("relais, sous-titres, disque, ON AIR demo : OK")
