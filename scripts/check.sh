#!/bin/sh
# Contrôles locaux et CI : syntaxe Python/shell, YAML Ansible si
# disponible, recherche de secrets évidents. Aucun test matériel ici :
# la validation se fait sur la vraie carte (voir processus de release).
set -eu
cd "$(dirname "$0")/.."

echo "== Python =="
python3 -W error::SyntaxWarning -m py_compile \
    roles/app/files/*.py tools/serve_docs.py \
    server/server.py server/dvconfig.py server/test_server.py

echo "== JavaScript (admin, publique, minimale, config) =="
python3 scripts/check-js.py
echo "== Récupération mot de passe =="
python3 scripts/test_recovery.py
echo "== Mot de passe unique admin et SSH =="
python3 scripts/test_password_sync.py
echo "== Liens selon URL appelée =="
python3 scripts/test_request_origin.py
echo "== Certificat, trois choix =="
python3 scripts/test_certmode.py
python3 scripts/test_https_handshake.py
echo "== Rationalisation (Range, CSRF, updater, scan, recorder, cast) =="
python3 scripts/test_rationalisation.py
echo "== Modes Wi-Fi client / AP / AP+client =="
python3 scripts/test_wifi_modes.py
echo "== Moteur vidéo MediaMTX et segment rapide =="
python3 scripts/test_video_engine.py
echo "== Mode démo MP4 classique et fragmenté =="
python3 scripts/test_demo_mp4.py
echo "== Wiki embarque (ordre, navigation, markdown) =="
python3 scripts/test_wiki.py
python3 scripts/test_wiki_links.py
echo "== Sous-onglets, galerie, media, analytics =="
python3 scripts/test_subtabs_media.py
python3 scripts/test_update_block.py
echo "== Deconnexion admin =="
python3 scripts/test_logout.py
echo "== Enregistrement debug borne, toggle admin, indicateur portail =="
python3 scripts/test_debug_journal.py
echo "== Barre de statut bornee ==="
python3 scripts/test_statusbar.py
echo "== Relais RTMP, sous-titres, disque, ON AIR demo =="
python3 scripts/test_relay_subtitles.py
python3 scripts/test_transcription.py
python3 scripts/test_image_analysis.py
python3 scripts/test_audio_transcription.py
python3 scripts/test_model3d.py
echo "== Transfert debug navigateur et copie lien TV =="
if command -v node >/dev/null 2>&1; then
    node scripts/test_debug_transfer.mjs
else
    echo "node absent, transfert debug non teste (node strict en CI)"
fi
echo "== Configuration personnelle .env =="
python3 scripts/test_env_config.py
echo "== Serveur social (tests) =="
python3 server/test_server.py

echo "== Listes de fichiers coherentes =="
python3 - <<'PYEOF'
import ast, re, sys
sys.path.insert(0, "roles/app/files")
import updater
install = open("scripts/install.sh").read()
ansible = open("roles/app/tasks/main.yml").read()
for name in updater.APP_FILES:
    assert name in install, ("install.sh", name)
    assert name in ansible, ("ansible", name)
    assert __import__("os").path.isfile(
        "roles/app/files/" + name), name
for name in updater.BINARY_FILES:
    assert name in install, ("install.sh binary", name)
    assert name in ansible, ("ansible binary", name)
    assert __import__("os").path.isfile(
        "roles/app/files/" + name), name
for name in updater.PORTAL_FILES:
    assert name in install, ("install.sh portal", name)
    assert name in ansible, ("ansible portal", name)
for needle in ("droneviewer-set-password", "analytics.html",
               "wiki"):
    assert needle in install and needle in ansible, needle
assert "bt_agent.py" in updater.APP_FILES
# certsync : conception non deployee, jamais installee/activee.
assert "certsync" not in install
assert "certsync" not in ansible
assert "NON DEPLOYEE" in open(
    "roles/app/files/certsync.py").read()
print("listes updater/install/Ansible : OK")
PYEOF

echo "== Configuration sourcee par le shell =="
# droneviewer.conf doit pouvoir etre source tel quel (install.sh
# le fait) : valeurs quotees, aucun & ou # qui casse le shell.
sh -c '. ./config/droneviewer.conf; test -n "$DV_OSM_LINK"; test -n "$DV_GO2RTC_PORT"'
if grep -nE '^DV_[A-Z0-9_]*=[^"]' config/droneviewer.conf; then
  echo "Valeur non quotee dans droneviewer.conf" >&2
  exit 1
fi
echo "droneviewer.conf sourceable : OK"

echo "== Rendu go2rtc sans Jinja residuel =="
python3 - <<'PYEOF'
import re
tpl = open("roles/video/templates/go2rtc.yaml.j2").read()
rendered = re.sub(r"\{\{ droneviewer_(\w+)_port \| default\((\d+)\) \}\}",
                  r"\2", tpl)
rendered = rendered.replace("{{ droneviewer_stream_name }}", "DrVr")
assert "{{" not in rendered, rendered
assert 'api: {listen: "127.0.0.1:1984"}' in rendered
assert 'rtsp: {listen: "127.0.0.1:8554"}' in rendered
assert 'rtmp: {listen: ":1935"}' in rendered
assert 'webrtc: {listen: ":8555"}' in rendered
install = open("scripts/install.sh").read()
for needle in ("droneviewer_go2rtc_port", "droneviewer_rtsp_port",
               "droneviewer_rtmp_port", "check_rendered"):
    assert needle in install, needle
print("go2rtc API/RTSP boucle locale, rendu propre : OK")
PYEOF

echo "== Frontal photogrammétrique C =="
if command -v gcc >/dev/null 2>&1; then
    gcc -O2 -Wall -Wextra -fsyntax-only \
        roles/app/files/model3d-helper.c
    echo "model3d-helper.c : OK"
else
    echo "gcc absent, syntaxe C non vérifiée"
fi

echo "== Shell =="
for f in scripts/*.sh roles/app/files/video.sh; do
    sh -n "$f"
done

echo "== YAML =="
python3 - <<'PY'
import glob, sys
try:
    import yaml
except ImportError:
    print("pyyaml absent, YAML non vérifié")
    sys.exit(0)
for path in sorted(glob.glob("**/*.yml", recursive=True)):
    with open(path) as f:
        yaml.safe_load(f)
print("YAML OK")
PY

echo "== Secrets évidents =="
if grep -rniE "BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}" \
        --exclude-dir=.git . ; then
    echo "Secret potentiel trouvé, publication refusée." >&2
    exit 1
fi
echo "Aucun secret évident."
echo "== Configuration unique =="
# Le lecteur dvconfig existe en deux copies (carte et serveur
# social deploye seul) : elles doivent rester identiques.
cmp roles/app/files/dvconfig.py server/dvconfig.py
python3 - <<'PYEOF'
import sys
sys.path.insert(0, "roles/app/files")
import dvconfig
assert len(dvconfig.CONF) >= 50, dvconfig.CONF
for key in ("DV_GITHUB_REPO_URL",
            "DV_OSM_TILE_BASE", "DV_ADMIN_PORT", "DV_RTMP_AP_URL"):
    assert dvconfig.CONF.get(key), key
for key in ("DV_SOCIAL_SERVER_DEFAULT",
            "DV_SOCIAL_MAP_DEFAULT_LAT", "DV_SOCIAL_MAP_DEFAULT_LON"):
    assert not dvconfig.CONF.get(key), (key, "reglage personnel versionne")
print("droneviewer.conf :", len(dvconfig.CONF), "cles")
PYEOF

echo "== Aucune URL en dur hors config/droneviewer.conf =="
# Perimetre : code executable du projet. Documentation exclue
# (voir scripts/url-exceptions.txt) et bibliotheque tierce
# embarquee telle quelle : three.min.js, restitution 3D locale.
hits=$(grep -rnE 'https?://|rtmps?://' \
    roles/app/files roles/video server/server.py server/dvconfig.py \
    scripts/install.sh scripts/make-release.sh \
    --include='*.py' --include='*.js' --include='*.html' \
    --include='*.sh' --include='*.yml' --include='*.j2' \
    --exclude='three.min.js' \
    | grep -v __pycache__ || true)
if [ -n "$hits" ]; then
  while IFS= read -r line; do
    skip=0
    while IFS= read -r exc; do
      case "$exc" in ''|'#'*) continue;; esac
      pat=${exc%% #*}
      case "$line" in *"$pat"*) skip=1;; esac
    done < scripts/url-exceptions.txt
    [ "$skip" = 1 ] || echo "URL en dur : $line"
  done <<EOF
$hits
EOF
fi
# Echec si une ligne non exceptee subsiste.
bad=$(printf '%s\n' "$hits" | while IFS= read -r line; do
  [ -n "$line" ] || continue
  skip=0
  while IFS= read -r exc; do
    case "$exc" in ''|'#'*) continue;; esac
    pat=${exc%% #*}
    case "$line" in *"$pat"*) skip=1;; esac
  done < scripts/url-exceptions.txt
  [ "$skip" = 1 ] || echo "$line"
done)
if [ -n "$bad" ]; then
  echo "URL en dur hors config/droneviewer.conf, controle refuse." >&2
  exit 1
fi
echo "Aucune URL en dur hors du fichier unique."

echo "== Portail SBS et attente =="
python3 - <<'PYEOF'
import os, re
html = open("roles/app/files/portal/index.html").read()
for needle in ("attente.mp4", "waitVideo", "reticle", "sbsMenu",
               "deviceorientation", "devicemotion",
               "isSecureContext", "sensor-note", "pointermove",
               "applyGaze", "gazeX", "boutons fixes", "droneviewer.optics.v1",
               "fullscreenchange", "recalibrateHead", "setSbs",
               "stepLens", "fullscreenForSbs", "isSecureContext",
               "maskPosture", "updateHeadPosture", "headReady",
               "quatFromOrientation", "gazeAngles",
               "Placez le téléphone en paysage, vertical, dans le masque",
               "sbsHttpsNote", "Navigation simplifiée en",
               "castHttpsNote", "Cast simplifié en",
               'location.protocol !== "http:"', "showSbsHttpsNote",
               "updateCastHttpsNote", "httpsMaskUrl"):
    assert needle in html, needle
# Boutons fixes, cible mobile : plus aucun deplacement du menu.
# Etat unique : un seul ecouteur SBS, optique persistante, les
# transitions plein ecran ne reinitialisent ni mode ni optique.
assert html.count('btnSbs.addEventListener') == 1
assert html.count('function setSbs') == 1
assert "localStorage.setItem(OPTICS_KEY" in html
assert "document.body.classList.toggle(\"sbs\", on)" in html
assert "applyMenuOffset" not in html
assert "sbsMenu.style.transform" not in html
# Rappel HTTPS discret au demarrage SBS, http seulement, lien
# correspondant calcule par la carte et effacement automatique.
assert html.count("showSbsHttpsNote();") == 1
assert "sbsHttpsNote.hidden = true" in html
assert "8000" in html
# Le mot HTTPS lui-meme est le lien, dans le masque comme en vue
# unique pour le Cast ; aucun lien affiche en toutes lettres.
assert html.count('class="https-link" href="#">HTTPS</a>') == 1
assert 'id="castHttpsLink" href="#">HTTPS</a>' in html
assert "a.textContent = url" not in html
assert 'castState.mode === "ap_client"' in html
assert "castHttpsShown" in html
portal_state = open("roles/app/files/portal.py").read()
assert '"https_url": https_url' in portal_state
assert "PROBE_HOSTS" in portal_state
# Pointeur initialise seulement en paysage vertical tenu dans le
# masque : jamais en portrait, jamais telephone a plat, et les
# transitions plein ecran ne prennent pas une nouvelle reference.
assert html.count("headBase = headNow") == 1
assert "if (!headReady)" in html
assert "sensorSeen && !headReady && !manualGaze" in html
size = os.path.getsize("roles/app/files/portal/attente.mp4")
# Plafond releve le 2026-12-22 : village recree 2560x1440, video 1920x1080 boucle 40 s, net de pres.
# Fichier local, en pause des que le direct joue.
assert 0 < size < 5_000_000, size
for rel in ("scripts/install.sh", "roles/app/tasks/main.yml",
            "roles/app/files/updater.py"):
    assert "attente.mp4" in open(rel).read(), rel
print("attente.mp4 :", size, "octets")
# Bouton Cast : client ou AP+client, jamais en point d'acces seul,
# hors SBS, flux HLS du portail, recepteur Cast par defaut.
for needle in ("btnCast", "castBox.hidden = !client",
               'castState.mode === "ap_client"',
               "Envoyer à la TV", "/api/cast/devices",
               "/api/cast/send", "/api/cast/stop", "castFallback",
               # Plusieurs ecrans : choix du spectateur, etat et
               # arret par appareil, jamais le premier par defaut.
               "Choisissez l'écran", "renderCastDevices",
               "device.active", "castStop(device)"):
    assert needle in html, needle
assert "devices.length === 1 && !devices[0].active" in html
# Aucune adresse ni SDK navigateur : la carte envoie, page http locale.
assert "cast_sender" not in html and "PresentationRequest" not in html
portal = open("roles/app/files/portal.py").read()
for needle in ("_proxy_cast_hls", "_cast_allowed",
               '"ap_client"', "_cast_discover", "cast_send_to",
               "Access-Control-Allow-Origin",
               "_cast_sessions", '"active": d["id"] in sessions'):
    assert needle in portal, needle
assert "_cast_session." not in portal
print("cast client ou AP+client : OK")
PYEOF

echo "Contrôles OK."
