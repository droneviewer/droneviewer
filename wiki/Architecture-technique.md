# Architecture technique

```text
DJI Fly™ ──RTMP/H.264──▶ go2rtc ──WebRTC──▶ navigateurs des spectateurs
                           │
                           ├─ enregistrement MP4 sur SD (sans transcodage)
                           └─ relais RTMP sortant optionnel

Carte Linux : hostapd + dnsmasq (AP) / wpa_supplicant + dhcpcd (client)
              portail + admin + analytics en Python (bibliothèque standard)
              services systemd natifs, pas de conteneur requis
```

Le principe directeur est de ne jamais réencoder la vidéo sur la carte. Le
flux H.264 reçu est réemballé et redistribué tel quel ; le SBS est dessiné
côté spectateur à partir d’un seul décodage.

## Langages utilisés

À titre indicatif, un inventaire réalisé le 25 décembre 2026 sur
l'ensemble du projet — carte, serveur, plugin droneviewer3d et wiki,
hors données, images, binaires et copie embarquée du wiki pour éviter
les doublons — comptait 124 fichiers texte et environ 34 900 lignes.

| Langage | Fichiers | Lignes | Part |
|---|---:|---:|---:|
| Python | 42 | 27 273 | 78 % |
| Markdown (documentation et wiki) | 29 | 3 088 | 9 % |
| HTML | 4 | 2 271 | 6,5 % |
| Bash / shell | 6 | 680 | 2 % |
| YAML (Ansible et CI) | 16 | 354 | 1 % |
| Java (prototype APK Android) | 1 | 347 | 1 % |
| Jinja2 (gabarits Ansible) | 18 | 342 | 1 % |
| CSS | 1 | 210 | 0,6 % |
| JavaScript | 2 | 155 | 0,4 % |
| Configuration, texte, XML, INI | 5 | 202 | 0,6 % |

En pratique, Python porte tout le côté serveur et système, HTML, CSS
et JavaScript les interfaces, Bash l'installation et les scripts,
YAML et Jinja2 Ansible, et Markdown la documentation. Java ne concerne
que le prototype Android, et du SQL est embarqué dans le Python pour la
base debug éphémère.

Le classement se fait par fichier : le HTML, le CSS et le JavaScript
embarqués dans les fichiers Python sont donc comptés comme du Python.
On y estimait alors environ 835 lignes de JavaScript et 413 lignes de
CSS dans les blocs `<script>` et `<style>`, sans compter le HTML généré
en chaînes Python, substantiel dans l'administration et le portail.
Ces proportions sont une photographie datée, pas un objectif du projet.

Les fonctionnalités dépendent fortement du matériel, CPU, radio Wi-Fi,
Bluetooth, antenne, stockage, thermique, LED et bouton : voir la
[Matrice matérielle](Matrice-materielle), qui situe la Banana Pi M2 Zero
de référence par rapport à d'autres classes de petites cartes Linux, et
liste ce qui n'a pas été mis en œuvre faute de matériel embarqué.

## Configuration unique

Toutes les URL appelées ou affichées (admin, portail captif, page
publique du serveur social, scripts, installation) et les paramètres
partagés vivent dans `config/droneviewer.conf`, une clé par ligne
commentée. Aucune URL en dur ailleurs dans le code, contrôle
automatique dans `scripts/check.sh`, exceptions commentées dans
`scripts/url-exceptions.txt`. Sur la carte, surcharges opérateur
possibles dans `/etc/droneviewer/droneviewer.conf`, jamais écrasées
par une mise à jour. Aucun secret dans ce fichier.

## Limites connues

- Le prototype de référence est validé sur Banana Pi M2 Zero / Armbian.
  D’autres cartes et OS sont visés, pas garantis : bouton, LED, Bluetooth
  et mode AP+client simultané dépendent du matériel et du pilote Wi-Fi.
- La radio de référence est en 2,4 GHz uniquement. Un partage de connexion
  utilisé comme Internet Gateway doit donc émettre en 2,4 GHz.
- AP et client simultanés partagent un seul canal radio ; l’attachement de
  l’Internet Gateway peut provoquer une micro-coupure chez les spectateurs.
- WebRTC ne traverse pas un simple reverse proxy HTTP public : exposer la
  page ne suffit pas à exposer la vidéo. Voir le retour d’expérience.
- Un point d’accès ouvert est un choix d’usage, pas une frontière de
  sécurité. L’administration et SSH doivent être protégés en conséquence, et
  l’appareil ne doit pas être exposé publiquement sans réflexion.
- La fluidité dépend fortement de l’encodage source. Un flux temps réel sans
  B-frames se comporte bien ; un fichier encodé pour l’archivage peut
  saccader malgré un débit identique. Réglage de référence dans
  le [Retour d'expérience](Retour-d-experience).
- Le test en conditions réelles de vol reste la validation décisive :
  portée radio, thermique au soleil, comportement du téléphone pilote sans
  Internet et latence perçue ne se déduisent pas d’un banc d’essai.

---

*DJI et DJI Fly sont des marques de SZ DJI Technology Co., Ltd. droneviewer est un projet indépendant, sans affiliation avec SZ DJI Technology Co., Ltd., et n'est ni approuvé ni parrainé par elle.*
