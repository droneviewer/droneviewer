# droneviewer — reproduction par Ansible

Reconstruit droneviewer (portail captif vidéo DJI™ : AP Wi-Fi ouvert, bascule client/Internet Gateway, RTMP vers WebRTC sans transcodage, SBS, admin, enregistrement SD, relais RTMP, démo, analytics, DLNA, Bluetooth, Avahi) sur une petite carte Linux type Banana Pi M2 Zero (Armbian), et plus largement Debian armhf/arm64/amd64 et dérivés.

> Présentation du projet : [Accueil du wiki](Home) · Retour d’expérience : [Retour d'expérience](Retour-d-experience) · Installation sans Ansible : le script `scripts/install.sh` du dépôt principal

## Aperçu

Les adresses, SSID, MAC et noms de fichiers personnels sont pixelisés sur ces visuels.

![Portail vidéo plein écran](images/portail.png)
*Portail vidéo : frame réelle capturée du flux de démonstration, icônes plein écran / masque SBS / galerie reconstituées fidèlement.*

![Vue SBS Cardboard](images/sbs.png)
*Vue SBS pour masque type Cardboard : même frame réelle, recadrage centré dupliqué pour les deux yeux, synchrone par construction.*

![Page d'accueil captive](images/captive.png)
*Page d'accueil du portail captif grand public (maquette fidèle au code, adresses pixelisées).*

![Galerie publique](images/galerie.png)
*Galerie publique lecture seule : structure réelle de la page, vignettes issues du flux de démonstration, noms de fichiers pixelisés.*

![Administration](images/admin.png)
*Administration protégée par mot de passe (maquette fidèle au code, données simulées, SSID masqués, adresses pixelisées).*

![Page analytics de dépannage avec courbes système, réseau, clients et sessions, données simulées](images/analytics.png)
*Analytics de dépannage : CPU, température, réseau, débit WebRTC et sessions sur une même timeline, données simulées.*


## Prérequis
- Board flashée avec un OS Debian-like à jour, SSH accessible, utilisateur sudo.
- Carte Wi-Fi capable AP+client simultanés pour l'Internet Gateway (vérifiez `iw list` : AP et managed, un canal partagé). 2,4 GHz suffit pour 720p.
- Ansible >= 2.15 sur le poste de contrôle.

## Démarrage
```bash
cp inventory.example.ini inventory.ini   # adaptez la cible
cp group_vars/all.example.yml group_vars/all.yml
ansible-vault create group_vars/vault.yml  # mots de passe Wi-Fi, hash admin
ansible-playbook site.yml --check --diff   # mode check d'abord
ansible-playbook site.yml
ansible-playbook site.yml --tags app       # déploiement partiel
```

## Secrets
Aucun secret dans ce dépôt. SSID/mots de passe Wi-Fi, hash admin et clés de stream vivent dans `group_vars/vault.yml` (chiffré) ou sont saisis dans l'admin. `.gitignore` couvre inventory réel et vault. Ne versionnez jamais `all.yml` rempli de secrets en clair.

## Variables principales
Voir `group_vars/all.example.yml` commenté : utilisateur, interface Wi-Fi, SSID/IP/canal AP, pays, moteur vidéo, bouton optionnel (LED, Bluetooth, DLNA, analytics, enregistreur, relais, démo et Avahi sont toujours installés et se règlent dans l'admin), réseaux connus, versions go2rtc/MediaMTX et checksums à épingler.

## Limites OS/board, honnêtement
- Testé à l'origine sur Banana Pi M2 Zero, Armbian Debian 13 armhf, AP6212 2,4 GHz.
- Autres cartes et dérivés Debian : paquets et systemd identiques, mais bouton, LED et chemins sysfs diffèrent ; désactivez bouton/LED ou adaptez les variables. Le mode AP+client simultané dépend du pilote et du firmware Wi-Fi, à vérifier sur la carte.
- NetworkManager/systemd-networkd sont désactivés car droneviewer pilote hostapd/wpa_supplicant/dhcpcd lui-même : n'appliquez pas sur une machine dont le réseau doit rester géré autrement.
- Le flux DJI réel, la thermique et la portée radio dépendent du matériel, pas du playbook.
- Épinglez les checksums des binaires go2rtc/MediaMTX depuis les releases officielles avant production.
- MediaMTX est une alternative de test comparatif : Ansible et le script d'installation rendent `/etc/droneviewer/mediamtx.yml`, mais son binaire doit être installé et vérifié avant de basculer le moteur dans l'admin. Sans lui, la bascule échoue et il faut revenir à go2rtc. Enregistrement, relais, démo et Cast restent avec go2rtc.

## Licence
Code sous licence MIT, documentation sous CC BY 4.0 (voir `LICENSE` et `LICENSE-docs.md` dans le dépôt principal).

---

*DJI et DJI Fly sont des marques de SZ DJI Technology Co., Ltd. droneviewer est un projet indépendant, sans affiliation avec SZ DJI Technology Co., Ltd., et n'est ni approuvé ni parrainé par elle.*
