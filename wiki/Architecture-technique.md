# Architecture technique

```text
DJI Fly ──RTMP/H.264──▶ go2rtc ──WebRTC──▶ navigateurs des spectateurs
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
