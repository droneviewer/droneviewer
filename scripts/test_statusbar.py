#!/usr/bin/env python3
"""Barre de statut : reglages, cache et integration sobre."""
import os
import struct
import sys
import tempfile

sys.path.insert(0, "roles/app/files")
import dvconfig
import statusbar

with tempfile.TemporaryDirectory() as tmp:
    conf = os.path.join(tmp, "droneviewer.conf")
    with open(conf, "w") as f:
        f.write('DV_AUTRE="garde"\n')
    dvconfig.CONF["DV_OPERATOR_CONF_FILE"] = conf
    statusbar.CONF["DV_OPERATOR_CONF_FILE"] = conf
    saved = statusbar.save_settings(False, 60, "auto", 12)
    assert saved == {"enabled": False, "refresh_sec": 60,
                     "display": "auto", "hide_after_sec": 12}
    assert statusbar.payload()["enabled"] is False
    assert 'DV_AUTRE="garde"' in open(conf).read()
    saved = statusbar.save_settings(True, 2, "persistent", 999)
    assert saved["refresh_sec"] == 2
    assert saved["hide_after_sec"] == 60
    first = statusbar.payload()
    second = statusbar.payload()
    assert first["collected_at"] == second["collected_at"]
    assert set(first) >= {"cpu_percent", "ram_percent", "load1",
                          "on_air", "bluetooth", "wifi", "battery"}
    assert set(first["wifi"]) >= {"client_ssid", "ap_ssid",
                                  "detail_expanded"}
    try:
        statusbar.save_settings(True, 5, "persistent", 8)
    except ValueError:
        pass
    else:
        raise AssertionError("actualisation libre acceptee")

# Mesure Bluetooth : parsing HCI sans identite, jauge RSSI
# seulement quand un appareil est lie, sinon etat reel honnete.
raw = bytearray(96)
struct.pack_into("I", raw, 16, 0x1D)  # up, running, PSCAN, ISCAN
struct.pack_into("10I", raw, 52, 1, 2, 214, 214, 0, 0, 0, 0, 2441, 35382)
info = statusbar._parse_hci_devinfo(bytes(raw))
assert info == {"up": True, "running": True, "connectable": True,
                "discoverable": True, "errors": 3, "events": 214,
                "bytes": 37823}
assert statusbar._parse_hci_devinfo(b"court") is None
saved_hci = statusbar._hci_snapshot
saved_rssi = statusbar._bluetooth_rssi
try:
    statusbar._hci_snapshot = lambda: dict(
        info, connected=0, errors=0, events=100)
    statusbar._bluetooth_rssi = lambda connected: None
    bt = statusbar._bluetooth()
    # Sur une machine sans hci0, present vaut False : on ne teste
    # alors que la forme, jamais un faux "pret".
    assert bt["percent"] is None and bt["rssi"] is None
    assert bt["compact"] in ("prêt", "off")
    assert "actif" not in bt["detail"].lower() or "prêt" in bt["detail"]
    statusbar._hci_snapshot = lambda: dict(
        info, connected=2, errors=0, events=100)
    statusbar._bluetooth_rssi = lambda connected: -60
    bt = statusbar._bluetooth()
    if bt["present"]:
        assert bt["percent"] == 50 and bt["level"] == "warn"
        assert "signal -60 dBm" in bt["detail"]
        assert "2 appareil(s) lié(s)" in bt["detail"]
finally:
    statusbar._hci_snapshot = saved_hci
    statusbar._bluetooth_rssi = saved_rssi
assert "_state" not in str(statusbar.payload().get("bluetooth", {}))

# SSID en barre compacte (client/combine) et detail, selon le mode et
# seulement pour un lien client reellement attache.
wifi = statusbar._wifi({"mode": "ap_client", "ap_clients": 3,
                        "ap_ssid": "droneviewer",
                        "uplink": {"kind": "client",
                                   "ssid": "box-maison",
                                   "attached": True}})
assert wifi["client_ssid"] == "box-maison"
assert wifi["ap_ssid"] == "droneviewer"
assert "cliente de « box-maison »" in wifi["detail_expanded"]
assert "point d'accès « droneviewer »" in wifi["detail_expanded"]
assert "box-maison" not in wifi["detail"]
wifi = statusbar._wifi({"mode": "client", "ap_ssid": "droneviewer",
                        "uplink": {"kind": "client",
                                   "ssid": "box-maison",
                                   "attached": True}})
assert wifi["client_ssid"] == "box-maison"
assert wifi["ap_ssid"] is None
wifi = statusbar._wifi({"mode": "ap", "ap_clients": 1,
                        "ap_ssid": "droneviewer",
                        "uplink": {"kind": "ig", "ssid": "hotspot",
                                   "attached": True}})
assert wifi["client_ssid"] == "hotspot"
assert "Internet Gateway cliente de « hotspot »" in \
    wifi["detail_expanded"]
wifi = statusbar._wifi({"mode": "ap_client", "ap_clients": 0,
                        "ap_ssid": "droneviewer",
                        "uplink": {"kind": "client",
                                   "ssid": "box-maison",
                                   "attached": False}})
assert wifi["client_ssid"] is None
assert "cliente en recherche" in wifi["detail_expanded"]
# Cliente seule : SSID a la racine de l'etat, uplink vide.
wifi = statusbar._wifi({"mode": "client", "ssid": "box-maison",
                        "client_ip": "192.0.2.10",
                        "uplink": {"kind": None, "ssid": None,
                                   "attached": False}})
assert wifi["client_ssid"] == "box-maison"
assert "cliente de \u00ab box-maison \u00bb" in wifi["detail_expanded"]
wifi = statusbar._wifi({"mode": "client", "ssid": "box-maison",
                        "client_ip": None, "uplink": {}})
assert wifi["client_ssid"] is None
assert "cliente en recherche" in wifi["detail_expanded"]
assert "wifi.detail_expanded" in statusbar.script("status.json")
script = statusbar.script("status.json")
assert "dvStatusWifiSsid" in script
assert "wifi.mode==='client'" in script
assert "wifi.mode==='ap_client'" in script
assert "wifi.client_ssid" in script
assert "dv-status-ssid" in statusbar.CSS
assert 'id="dvStatusWifiSsid"' in statusbar.HTML
assert "wifi.detail_expanded" in open(
    "roles/app/files/portal/index.html").read()

admin = open("roles/app/files/admin.py").read()
portal = open("roles/app/files/portal.py").read()
index = open("roles/app/files/portal/index.html").read()
style = open("roles/app/files/portal/style.css").read()
for needle in ('id="dvStatusbar"', "ON AIR", "dvStatusCpu",
               "dvStatusBattery", "/api/status.json"):
    assert needle in index, needle
assert "body.sbs #dvStatusbar" in style
for css in (statusbar.CSS, style):
    assert "position:fixed;top:0;left:0;right:0" in css
    assert "border-radius:0" in css
    assert "border-radius:999px" not in css.split(".dv-statusbar{", 1)[1].split("}", 1)[0]
    assert "body.dv-statusbar-on{padding-top:" in css
assert "classList.add('dv-statusbar-on')" in statusbar.script("status.json")
# Depuis /admin (sans slash final), "status.json" relatif
# viserait /status.json sur le portail : le script doit
# resoudre sous /admin, sinon la barre reste masquee.
assert "'/admin/'" in statusbar.script("status.json")
assert "classList.add('dv-statusbar-on')" in index
assert 'path == "/api/status.json"' in portal
assert 'path == "/status.json"' in admin
assert 'path == "/status-bar"' in admin
assert "Temps réel (déconseillé)" in admin
assert "statusbar.py" in open("roles/app/files/updater.py").read()
assert "statusbar.py" in open("scripts/install.sh").read()
assert "statusbar.py" in open("roles/app/tasks/main.yml").read()
# Panneau déplié en tirant vers le bas : libellés en texte
# clair, geste tactile/souris, bouton accessible, refermeture.
for needle in ('id="dvStatusPanel"', 'id="dvStatusToggle"',
               'aria-expanded', "Processeur", "Mémoire vive",
               "Charge système", "Diffusion", "Bluetooth",
               "Wi-Fi", "Batterie", "Refermer"):
    assert needle in statusbar.HTML, needle
    assert needle in index, needle
script = statusbar.script("status.json")
for needle in ("pointerdown", "pointerup", "Escape",
               "setOpen", "dvDetailCpu"):
    assert needle in script, needle
    assert needle in index, needle
assert "dv-status-panel" in statusbar.CSS
assert "dv-status-panel" in style
# ON AIR seulement pendant un flux ou une démo, sinon rien.
assert "air.hidden=!d.on_air" in script
assert "air.hidden=!d.on_air" in index
# Couleurs selon seuils par indicateur.
for needle in ("dv-ok", "dv-warn", "dv-bad", "lowGood", "highGood"):
    assert needle in script, needle
    assert needle in index, needle
assert "cpu_count" in open("roles/app/files/statusbar.py").read()
print("barre de statut : OK")

# Icone Bluetooth standard en SVG, barre un peu plus lisible.
for text in (statusbar.HTML, index):
    assert 'class="dv-bt-icon"' in text
    assert "M12 3v26" in text
    assert "ᛒ" not in text
for css in (statusbar.CSS, style):
    assert "font:600 .8rem/1.15" in css
    assert "min-height:calc(1.85rem" in css
    assert ".dv-bt-icon" in css
for needle in ("bt.compact", "bt.percent", "btLevel", "bt.detail"):
    assert needle in statusbar.script("status.json"), needle
    assert needle in index, needle

# Icones CPU circuit integre (meme que l'onglet Systeme) et
# RAM barrette diagonale simplifiee, barre et panneau, portail
# et administration.
for text in (statusbar.HTML, index):
    assert text.count('class="dv-cpu-icon"') == 2
    assert text.count('class="dv-ram-icon"') == 2
    assert "▦" not in text and "▤" not in text
assert 'class="chip-icon"' in open(
    "roles/app/files/admin.py").read()
print("Icones CPU et RAM barre de statut OK.")

for text in (statusbar.HTML, index):
    assert text.count('class="dv-load-icon"') == 2
    assert "≋" not in text
print("Icone charge moniteur courbe OK.")

# Icones Wi-Fi (arcs et point) et batterie (contour, charge,
# eclair) d'apres les images de l'operateur, barre et panneau.
for text in (statusbar.HTML, index):
    assert text.count('class="dv-wifi-icon"') == 2
    assert text.count('class="dv-battery-icon"') == 2
    assert "⌁" not in text and "▭" not in text
print("Icones Wi-Fi et batterie barre de statut OK.")

# Tuiles dépliées : liens seulement dans l'administration, vers le
# bloc correspondant ouvert ; portail public purement informatif.
admin_script = statusbar.script("status.json", admin_links=True)
public_script = statusbar.script("/api/status.json")
assert "var adminLinks=true;" in admin_script
assert "var adminLinks=false;" in public_script
for detail_id, tab, block in (
        ("dvDetailCpu", "systeme", "services"),
        ("dvDetailRam", "systeme", "services"),
        ("dvDetailLoad", "systeme", "services"),
        ("dvDetailDisk", "direct", "enregistrement"),
        ("dvDetailOnAir", "direct", "now-playing"),
        ("dvDetailBt", "systeme", "motdepasse"),
        ("dvDetailWifi", "direct", "mode"),
        ("dvDetailBattery", "systeme", "alimentation")):
    needle = "%s:['%s','%s'" % (detail_id, tab, block)
    assert needle in admin_script, needle
    assert 'summary id="%s"' % block in admin, block
assert "window.dvGo(target[0],target[1])" in admin_script
assert "dv-status-tile-link" in admin_script
assert "dv-status-tile-link" in statusbar.CSS
assert admin.count('admin_links=True') == 2
assert "admin_links" not in portal
assert "dv-status-tile-link" not in index
assert "targets={" not in index
# Carte SD lisible en deux lignes, virgule française, partout.
for text in (admin_script, public_script, index):
    assert "function diskDetail(disk)" in text
    assert "detail('dvDetailDisk',diskDetail(disk));" in text
    assert "Go libres sur" in text
    # Saut de ligne echappe : un vrai retour a la ligne dans la
    # chaine JS casse tout le script et la barre disparait.
    assert "occupé" + chr(92) + "n" in text
    assert "occupé" + chr(10) not in text
for css in (statusbar.CSS, style):
    assert "white-space:pre-line" in css
disk = statusbar._disk()
if disk["percent"] is not None:
    assert "," in disk["detail"] or disk["free_gb"] == int(disk["free_gb"])
    assert "Go libres sur" in disk["detail"]
print("Tuiles admin vers blocs et Carte SD lisible OK.")


# Alimentation : capacité déclarée, 5 000 mAh par défaut.
assert statusbar.battery_capacity_mah() == 5000
with tempfile.TemporaryDirectory() as tmp:
    conf = os.path.join(tmp, "droneviewer.conf")
    statusbar.CONF["DV_OPERATOR_CONF_FILE"] = conf
    dvconfig.CONF["DV_OPERATOR_CONF_FILE"] = conf
    assert statusbar.save_battery_capacity(10000) == 10000
    assert statusbar.battery_capacity_mah() == 10000
    assert "DV_BATTERY_CAPACITY_MAH" in open(conf).read()
    try:
        statusbar.save_battery_capacity(50)
    except ValueError:
        pass
    else:
        raise AssertionError("capacité trop faible acceptée")
assert statusbar._battery()["capacity_mah"] == 5000
for needle in ("Alimentation", "capacity_mah", "5000",
               "tablette ou un ordinateur : ultérieurement",
               "/alimentation"):
    assert needle in admin, needle
assert "DV_BATTERY_CAPACITY_MAH=" + chr(34) + "5000" + chr(34) in open(
    "config/droneviewer.conf").read()
print("Bloc Alimentation 5000 mAh par défaut OK.")

# Estimation batterie calibree : (2500/capacite) x (6,0 + 6,0 x
# charge) %/h, integree sur l'echantillon analytics existant.
with tempfile.TemporaryDirectory() as tmp:
    conf = os.path.join(tmp, "droneviewer.conf")
    statusbar.CONF["DV_OPERATOR_CONF_FILE"] = conf
    statusbar.CONF["DV_RUN_DIR"] = tmp
    dvconfig.CONF["DV_OPERATOR_CONF_FILE"] = conf
    statusbar.save_battery_capacity(5000, 100, True)
    # Une heure a charge 0,89 (nuit post-production mesuree) :
    # (2500/5000) x (6,0 + 6,0 x 0,89) = 5,7 % consommes.
    for _ in range(60):
        statusbar.battery_estimate_tick(0.89, 60)
    bat = statusbar._battery()
    assert bat["estimated"] and bat["percent"] == 94, bat
    assert "~94 % estimé" in bat["detail"]
    # Charge severe 7,09 pendant une heure : 24 % de plus.
    for _ in range(60):
        statusbar.battery_estimate_tick(7.09, 60)
    assert statusbar._battery()["percent"] == 70
    # Rebrancher plein relance depuis 100.
    statusbar.save_battery_capacity(5000, 100, True)
    assert statusbar._battery()["percent"] == 100
    # Depart partiel declare et estimation coupee sur secteur.
    statusbar.save_battery_capacity(2500, 59, True)
    assert statusbar._battery()["percent"] == 59
    statusbar.save_battery_capacity(5000, 100, False)
    bat = statusbar._battery()
    assert bat["percent"] is None and not bat["estimated"]
    try:
        statusbar.save_battery_capacity(5000, 101, True)
    except ValueError:
        pass
    else:
        raise AssertionError("charge de depart > 100 acceptee")
for needle in ("start_percent", "Estimer la charge",
               "battery_estimate_tick"):
    assert needle in admin or needle in open(
        "roles/app/files/analytics.py").read(), needle
assert "dv-battery-fill" in statusbar.HTML
assert "bat.estimated?'~':''" in statusbar.script("status.json")
print("Estimation batterie calibree OK.")

# Barre visible des le HTML servi quand activee, sans attendre
# le premier sondage ; masquee si le reglage est coupe.
_saved_settings = statusbar.settings
try:
    statusbar.settings = lambda: {"enabled": True}
    assert 'id="dvStatusbar"' in statusbar.html()
    assert 'aria-label="État de la carte" hidden' not in statusbar.html()
    statusbar.settings = lambda: {"enabled": False}
    assert 'aria-label="État de la carte" hidden' in statusbar.html()
finally:
    statusbar.settings = _saved_settings
assert "/api/status.json" in statusbar.script("status.json", True)


# Regression admin 2026-12-27 : booleen Python invalide en JS,
# bouton generique admin epaisissant la barre, place non reservee.
assert ".dv-statusbar button{min-height:0;margin:0}" in statusbar.CSS
assert "dv-statusbar-on" in statusbar.html()
