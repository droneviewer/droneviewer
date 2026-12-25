#!/usr/bin/env python3
"""Barre de statut : reglages, cache et integration sobre."""
import os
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
    assert "ssid" not in str(first).lower()
    try:
        statusbar.save_settings(True, 5, "persistent", 8)
    except ValueError:
        pass
    else:
        raise AssertionError("actualisation libre acceptee")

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
