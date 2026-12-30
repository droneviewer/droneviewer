#!/bin/sh
# droneviewer — installation par scripting système (sans Ansible).
#
# Projet personnel partagé tel quel : aucun support, aucune maintenance,
# aucune garantie, aucune responsabilité. Lisez ce script avant de
# l'exécuter en root, adaptez les variables ci-dessous, et comprenez ce
# qu'il change sur votre machine (paquets, utilisateur, services systemd,
# gestionnaires réseau concurrents si vous l'autorisez explicitement).
#
# Usage, depuis la racine du dépôt, sur la carte cible (Debian / Armbian
# et dérivés) :
#   sudo sh scripts/install.sh
#   sudo DV_DISABLE_NETWORK_MANAGERS=0 sh scripts/install.sh  # garder les gestionnaires réseau concurrents
#
# Secrets : ce script n'en contient aucun et n'en demande aucun.
# - Réseaux Wi-Fi connus : créez éventuellement, hors dépôt,
#   /etc/droneviewer/known-networks.json (format : liste JSON d'objets
#   {"ssid": "...", "psk": "...", "ig": false}), permissions 600.
#   Le script ne l'écrase jamais s'il existe.
# - Accès SSH : clé publique recommandée, elle fonctionne sans mot
#   de passe. L'authentification par mot de passe n'est pas interdite,
#   mais ce mot de passe est le même que celui de l'admin web :
#   choisissez-le robuste, il ouvre aussi SSH.
# - Mot de passe unique admin et SSH : définissez-le après
#   installation avec droneviewer-set-password. Un changement par
#   l'admin, le Bluetooth ou `passwd` en SSH pose le même partout.
# - Clés SSH : déposez vos clés publiques vous-même dans le compte créé.

set -eu

# ---------------------------------------------------------------- variables
DV_USER="${DV_USER:-droneviewer}"
DV_TIMEZONE="${DV_TIMEZONE:-Europe/Paris}"
# URL et parametres partages : fichier unique config/droneviewer.conf
# (surchageable par variables d'environnement DV_* avant lancement).
REPO_DIR_EARLY=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# shellcheck disable=SC1091
. "$REPO_DIR_EARLY/config/droneviewer.conf"
DV_AP_CHANNEL="${DV_AP_CHANNEL:-6}"
DV_COUNTRY="${DV_COUNTRY:-FR}"
DV_VIDEO_ENGINE="${DV_VIDEO_ENGINE:-go2rtc}"   # go2rtc uniquement ici
DV_GO2RTC_VERSION="${DV_GO2RTC_VERSION:-1.11.0}"
DV_GO2RTC_SHA256="${DV_GO2RTC_SHA256:-}"       # à épingler, recommandé
DV_ENABLE_BUTTON="${DV_ENABLE_BUTTON:-0}"      # 1 si bouton GPIO/evdev
# droneviewer pilote hostapd/wpa_supplicant/dhcpcd lui-même : les
# gestionnaires concurrents (NetworkManager, systemd-networkd et
# les unités système hostapd/dnsmasq/wpa_supplicant) sont désactivés
# par défaut, sinon ils se battent pour l'interface Wi-Fi.
# DV_DISABLE_NETWORK_MANAGERS=0 pour ne pas y toucher.
DV_DISABLE_NETWORK_MANAGERS="${DV_DISABLE_NETWORK_MANAGERS:-1}"
DV_START_SERVICES="${DV_START_SERVICES:-1}"

# ------------------------------------------------------------------ contrôles
[ "$(id -u)" = "0" ] || { echo "À lancer en root (sudo)." >&2; exit 1; }
command -v apt-get >/dev/null || { echo "apt-get introuvable : OS Debian-like requis." >&2; exit 1; }
command -v systemctl >/dev/null || { echo "systemd requis." >&2; exit 1; }
[ "$DV_VIDEO_ENGINE" = "go2rtc" ] || {
  echo "Ce script n'installe que go2rtc ; pour MediaMTX, voir le wiki, page Reproduction Ansible." >&2
  exit 1
}

REPO_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
APP_FILES="$REPO_DIR/roles/app/files"
TEMPLATES="$REPO_DIR/roles"
[ -d "$APP_FILES" ] || { echo "Code applicatif introuvable dans $APP_FILES" >&2; exit 1; }

case "$(uname -m)" in
  armv7l) DV_ARCH=arm ;;
  aarch64) DV_ARCH=arm64 ;;
  x86_64) DV_ARCH=amd64 ;;
  *) echo "Architecture non gérée : $(uname -m)" >&2; exit 1 ;;
esac

echo "droneviewer : installation pour $DV_USER, AP $DV_AP_SSID ($DV_AP_IP), go2rtc $DV_GO2RTC_VERSION ($DV_ARCH)"

# -------------------------------------------------------------------- paquets
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  python3 hostapd dnsmasq wpasupplicant dhcpcd5 iw iproute2 \
  avahi-daemon bluez python3-dbus python3-gi openssl ca-certificates curl tzdata openssh-server ffmpeg libonnxruntime1.21 qrencode

# ---------------------------------------------------------------- utilisateur
if ! id "$DV_USER" >/dev/null 2>&1; then
  useradd --create-home --shell /bin/bash "$DV_USER"
fi
install -d -o "$DV_USER" -m 0700 "/home/$DV_USER/.ssh"
touch "/home/$DV_USER/.ssh/authorized_keys"
chown "$DV_USER" "/home/$DV_USER/.ssh/authorized_keys"
chmod 0600 "/home/$DV_USER/.ssh/authorized_keys"

# ---------------------------------------------------------------- répertoires
install -d -o "$DV_USER" -m 0755 \
  /etc/droneviewer /usr/local/lib/droneviewer \
  /usr/local/share/droneviewer/portal /usr/local/share/droneviewer/admin \
  /usr/local/share/droneviewer/wiki \
  /var/lib/droneviewer/media

# Hors-ligne (chroot) comme sur la carte : timedatectl exige systemd en PID 1.
ln -sf "/usr/share/zoneinfo/$DV_TIMEZONE" /etc/localtime
printf '%s\n' "$DV_TIMEZONE" > /etc/timezone

# ------------------------------------------------------------- code applicatif
for f in dvconfig.py certmode.py debugjournal.py statusbar.py transcription.py subtitles.py audio_transcription.py image_analysis.py model3d.py image-detector-armhf model3d-helper-armhf request_origin.py media_hls.py gallery.py manager.py button.py bt_agent.py admin.py portal.py recorder.py relay.py \
         demo.py analytics.py dlna.py silence_aac.py updater.py video.sh; do
  install -m 0755 "$APP_FILES/$f" "/usr/local/lib/droneviewer/$f"
done
# Configuration unique de la version ; surcharges operateur possibles
# dans /etc/droneviewer/droneviewer.conf, jamais ecrasees ici.
install -m 0644 "$REPO_DIR/config/droneviewer.conf" \
  /usr/local/lib/droneviewer/droneviewer.conf
# Exemple de configuration personnelle, sans valeurs. Le vrai
# /etc/droneviewer/.env de l'operateur n'est jamais ecrase.
install -m 0644 "$REPO_DIR/.env.example" \
  /etc/droneviewer/.env.example
for f in index.html index-minimal.html style.css config.js header.jpg favicon.ico attente.mp4; do
  install -m 0644 "$APP_FILES/portal/$f" "/usr/local/share/droneviewer/portal/$f"
done
install -m 0644 "$APP_FILES/admin/analytics.html" \
  /usr/local/share/droneviewer/admin/analytics.html
install -m 0644 "$APP_FILES/admin/three.min.js" \
  /usr/local/share/droneviewer/admin/three.min.js
# Wiki embarque : documentation lisible hors-ligne dans l'admin.
for f in "$REPO_DIR"/wiki/*.md; do
  [ -f "$f" ] && install -m 0644 "$f" /usr/local/share/droneviewer/wiki/
done
# Images du wiki embarque (tableaux et captures lisibles hors ligne).
if [ -d "$REPO_DIR/wiki/images" ]; then
  (cd "$REPO_DIR/wiki" && find images -type f \
      \( -name '*.png' -o -name '*.jpg' -o -name '*.jpeg' \
         -o -name '*.gif' -o -name '*.webp' -o -name '*.svg' \) \
      -exec install -D -m 0644 {} \
        /usr/local/share/droneviewer/wiki/{} \;)
fi
install -m 0755 "$APP_FILES/droneviewer-set-password" \
  /usr/local/sbin/droneviewer-set-password
# SSH : clé recommandée et sans mot de passe, mot de passe autorisé
# (même secret que l'admin, voir avertissement ci-dessus).
install -d -m 0755 /etc/ssh/sshd_config.d
cat > /etc/ssh/sshd_config.d/60-droneviewer.conf <<'SSHD'
PubkeyAuthentication yes
PasswordAuthentication yes
KbdInteractiveAuthentication no
SSHD
chmod 0644 /etc/ssh/sshd_config.d/60-droneviewer.conf
sshd -t 2>/dev/null || /usr/sbin/sshd -t 2>/dev/null || \
  echo "AVERTISSEMENT : configuration SSH non validée par sshd -t." >&2
# Version et depot GitHub des releases (bouton Mise a jour de l'admin).
# DV_GITHUB_REPO au format OWNER/droneviewer, vide = bouton inactif.
install -m 0644 "$REPO_DIR/VERSION" \
  /etc/droneviewer/version 2>/dev/null || echo "0.0.0" > /etc/droneviewer/version
# Source de mise à jour choisie par l'opérateur : jamais écrasée
# par une réinstallation.
if [ ! -e /etc/droneviewer/update.json ]; then
  printf '{"repo": "%s"}\n' "${DV_GITHUB_REPO:-}" > /etc/droneviewer/update.json
fi
chmod 0644 /etc/droneviewer/update.json

# Migration récupération : la carte pousse le temporaire, elle ne
# reçoit plus de fichier. Ancien enrôlement et réception retirés.
# Bluetooth sobre : pas de profils telephone/contacts/SIM/audio ;
# seul profil connectable, presence HID sans entree utilisable,
# envoi du fichier de recuperation en RFCOMM direct par l'admin.
mkdir -p /etc/systemd/system/bluetooth.service.d
cat > /etc/systemd/system/bluetooth.service.d/droneviewer.conf <<'EOF'
[Service]
ExecStart=
ExecStart=/usr/libexec/bluetooth/bluetoothd --noplugin=sap,pbap,avrcp,a2dp,hfp,hsp,input
EOF
if grep -q '^Class =' /etc/bluetooth/main.conf; then
  sed -i 's/^Class =.*/Class = 0x000508/' /etc/bluetooth/main.conf
else
  sed -i '/^\[General\]/a Class = 0x000508' /etc/bluetooth/main.conf
fi
# Association toujours acceptee, y compris re-association quand
# le telephone a oublie la carte mais pas l'inverse (residuel).
if grep -q '^JustWorksRepairing =' /etc/bluetooth/main.conf; then
  sed -i 's/^JustWorksRepairing =.*/JustWorksRepairing = always/' /etc/bluetooth/main.conf
else
  sed -i '/^\[General\]/a JustWorksRepairing = always' /etc/bluetooth/main.conf
fi
# Bouton PWR proprietaire de la touche (button.py) : logind ignore Power.
mkdir -p /etc/systemd/logind.conf.d /etc/systemd/journald.conf.d
cat > /etc/systemd/logind.conf.d/droneviewer.conf <<'EOF'
[Login]
HandlePowerKey=ignore
HandlePowerKeyLongPress=ignore
EOF
# Journal synchronise toutes les 10 s : les logs survivent a une
# coupure brutale (retour d experience terrain).
cat > /etc/systemd/journald.conf.d/droneviewer.conf <<'EOF'
[Journal]
Storage=persistent
SyncIntervalSec=10s
SystemMaxUse=64M
SystemKeepFree=256M
RuntimeMaxUse=32M
MaxRetentionSec=14day
EOF
# Disparitions completes sans surchauffe (2026-12-29/30) : repartir
# seul si noyau ou PID 1 se fige, au lieu d'attendre un debranchement.
# RuntimeWatchdogSec n'agit que si /dev/watchdog existe.
mkdir -p /etc/systemd/system.conf.d /etc/sysctl.d
cat > /etc/systemd/system.conf.d/droneviewer-watchdog.conf <<'EOF'
[Manager]
RuntimeWatchdogSec=60s
RebootWatchdogSec=5min
EOF
cat > /etc/sysctl.d/60-droneviewer-watchdog.conf <<'EOF'
kernel.panic = 10
kernel.panic_on_oops = 1
kernel.hung_task_panic = 1
kernel.hung_task_timeout_secs = 120
EOF
sysctl -p /etc/sysctl.d/60-droneviewer-watchdog.conf >/dev/null 2>&1 || true
# Répertoire volatile partagé entre services, créé au boot.
mkdir -p /etc/tmpfiles.d
printf 'd /run/droneviewer 0775 root %s -\n' "$DV_USER" \
  > /etc/tmpfiles.d/droneviewer.conf
chmod 0644 /etc/tmpfiles.d/droneviewer.conf
systemd-tmpfiles --create /etc/tmpfiles.d/droneviewer.conf 2>/dev/null || true
systemctl --global disable obex.service 2>/dev/null || true
systemctl disable --now droneviewer-obex 2>/dev/null || true
rm -f /etc/systemd/system/droneviewer-obex.service \
  /etc/droneviewer/recovery.json
rm -rf /var/lib/droneviewer/recovery-inbox

# --------------------------------------------------------------- configuration
# Rendu minimal des templates Jinja2 du dépôt (variables simples uniquement).
render() {
  sed \
    -e "s|{{ droneviewer_user }}|$DV_USER|g" \
    -e "s|{{ droneviewer_wifi_iface }}|$DV_WIFI_IFACE|g" \
    -e "s|{{ droneviewer_ap_ssid }}|$DV_AP_SSID|g" \
    -e "s|{{ droneviewer_ap_ip }}|$DV_AP_IP|g" \
    -e "s|{{ droneviewer_ap_channel }}|$DV_AP_CHANNEL|g" \
    -e "s|{{ droneviewer_country }}|$DV_COUNTRY|g" \
    -e "s|{{ droneviewer_stream_name }}|$DV_STREAM_NAME|g" \
    -e "s|{{ droneviewer_video_engine }}|$DV_VIDEO_ENGINE|g" \
    -e "s|{{ droneviewer_go2rtc_port | default(1984) }}|$DV_GO2RTC_PORT|g" \
    -e "s|{{ droneviewer_rtsp_port | default(8554) }}|$DV_RTSP_PORT|g" \
    -e "s|{{ droneviewer_rtmp_port | default(1935) }}|$DV_RTMP_PORT|g" \
    -e "s|{{ droneviewer_mediamtx_api_port | default(9997) }}|$DV_MEDIAMTX_API_PORT|g" \
    -e "s|{{ droneviewer_mediamtx_hls_port | default(8888) }}|$DV_MEDIAMTX_HLS_PORT|g" \
    -e "s|{{ droneviewer_mediamtx_whep_port | default(8889) }}|$DV_MEDIAMTX_WHEP_PORT|g" \
    -e "s|{{ droneviewer_mediamtx_ice_udp_port | default(8189) }}|$DV_MEDIAMTX_ICE_UDP_PORT|g" \
    "$1"
}
# Aucun Jinja résiduel dans un fichier rendu : un gabarit non
# substitué casserait le service en silence.
check_rendered() {
  if grep -q '{{' "$1"; then
    echo "Gabarit non rendu dans $1 :" >&2
    grep '{{' "$1" >&2
    exit 1
  fi
}

# Choix opérateur (moteur vidéo...) : jamais écrasé.
if [ ! -e /etc/droneviewer/config.json ]; then
  render "$TEMPLATES/network/templates/config.json.j2" \
    > /etc/droneviewer/config.json
  check_rendered /etc/droneviewer/config.json
fi
chmod 0644 /etc/droneviewer/config.json

# Toujours rendu : c'est la migration explicite des écoutes
# go2rtc (API et RTSP en boucle locale, RTMP/WebRTC ouverts).
render "$TEMPLATES/video/templates/go2rtc.yaml.j2" \
  > /etc/droneviewer/go2rtc.yaml
check_rendered /etc/droneviewer/go2rtc.yaml
chmod 0644 /etc/droneviewer/go2rtc.yaml
# MediaMTX reste basculable pour comparaison : sa configuration est
# rendue aussi, sans chiffrement HTTP local ni certificat auto.*
# a generer dans un repertoire protege du service.
render "$TEMPLATES/video/templates/mediamtx.yml.j2" \
  > /etc/droneviewer/mediamtx.yml
check_rendered /etc/droneviewer/mediamtx.yml
chmod 0644 /etc/droneviewer/mediamtx.yml

# Réseaux connus : jamais écrasés, aucun secret dans ce script.
if [ ! -e /etc/droneviewer/known-networks.json ]; then
  printf '[]\n' > /etc/droneviewer/known-networks.json
  echo "Réseaux connus : aucun. Éditez /etc/droneviewer/known-networks.json (600) ou passez par l'admin."
fi
chown root /etc/droneviewer/known-networks.json
chmod 0600 /etc/droneviewer/known-networks.json

# --------------------------------------------------------------------- go2rtc
GO2RTC_URL=$(printf '%s' "$DV_GO2RTC_DOWNLOAD_URL" | sed \
  -e "s|{version}|$DV_GO2RTC_VERSION|g" -e "s|{arch}|$DV_ARCH|g")
TMP_BIN=$(mktemp)
trap 'rm -f "$TMP_BIN"' EXIT INT TERM
curl -fsSL "$GO2RTC_URL" -o "$TMP_BIN"
if [ -n "$DV_GO2RTC_SHA256" ]; then
  echo "$DV_GO2RTC_SHA256  $TMP_BIN" | sha256sum -c -
else
  echo "AVERTISSEMENT : checksum go2rtc non épinglé (DV_GO2RTC_SHA256 vide)." >&2
fi
install -m 0755 "$TMP_BIN" /usr/local/bin/go2rtc

# -------------------------------------------------------------------- systemd
for unit in net portal admin video dlna analytics recorder image-analysis relay demo hostkeys bt-agent; do
  render "$TEMPLATES/app/templates/droneviewer-$unit.service.j2" \
    > "/etc/systemd/system/droneviewer-$unit.service"
  check_rendered "/etc/systemd/system/droneviewer-$unit.service"
  chmod 0644 "/etc/systemd/system/droneviewer-$unit.service"
done
if [ "$DV_ENABLE_BUTTON" = "1" ]; then
  render "$TEMPLATES/app/templates/droneviewer-button.service.j2" \
    > /etc/systemd/system/droneviewer-button.service
  check_rendered /etc/systemd/system/droneviewer-button.service
  chmod 0644 /etc/systemd/system/droneviewer-button.service
fi

if [ "$DV_DISABLE_NETWORK_MANAGERS" = "1" ]; then
  for mgr in NetworkManager systemd-networkd hostapd dnsmasq wpa_supplicant; do
    systemctl disable --now "$mgr" 2>/dev/null || true
  done
else
  echo "Gestionnaires réseau concurrents non touchés (DV_DISABLE_NETWORK_MANAGERS=0)."
  echo "S'ils gèrent le Wi-Fi, droneviewer ne pourra pas piloter l'AP."
fi

systemctl daemon-reload
for unit in net portal admin video analytics recorder image-analysis relay hostkeys bt-agent; do
  systemctl enable "droneviewer-$unit.service" >/dev/null
done
if [ "$DV_ENABLE_BUTTON" = "1" ]; then
  systemctl enable droneviewer-button.service >/dev/null
fi

if [ "$DV_START_SERVICES" = "1" ]; then
  for unit in net portal admin video analytics recorder image-analysis relay bt-agent; do
    systemctl restart "droneviewer-$unit.service" || \
      echo "Service droneviewer-$unit non démarré : voir journalctl -u droneviewer-$unit" >&2
  done
  if [ "$DV_ENABLE_BUTTON" = "1" ]; then
    systemctl restart droneviewer-button.service || true
  fi
fi

cat <<EOF

Installation terminée.
- Portail : $DV_PORTAL_AP_URL en mode point d'accès, ou l'adresse obtenue en mode client.
- Admin : /admin sur la même adresse. Clé SSH recommandée, sans mot
  de passe. Mot de passe autorisé, même secret admin et SSH,
  robuste : définissez-le avec :
    sudo droneviewer-set-password
- Flux entrant : $DV_RTMP_AP_URL
- Journaux : journalctl -u droneviewer-net -u droneviewer-video -u droneviewer-portal

Rappel : projet personnel, aucun support, aucune maintenance, aucune
garantie, aucune responsabilité. Vérifiez ce que vous exposez.
EOF
