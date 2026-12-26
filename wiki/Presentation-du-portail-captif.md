# Présentation du portail captif

droneviewer est un petit boîtier qui partage le vol en direct avec les
accompagnants, sur place, sans rien installer sur leur téléphone.

## Le principe en trois temps

1. La carte émet son propre Wi-Fi ouvert, `droneviewer`, sans mot de
   passe. Les spectateurs s'y connectent comme à n'importe quel réseau.
2. Le téléphone du pilote envoie la vidéo du drone au boîtier, en RTMP
   depuis DJI Fly™.
3. La page d'accueil du portail captif s'ouvre sur la vidéo plein écran.
   Un bouton bascule en vue double SBS pour un masque type Cardboard.

Pas d'application à installer pour les spectateurs : c'est un choix
assumé, le navigateur de leur téléphone suffit.

![Portail vidéo plein écran](images/portail.png)

![Vue SBS pour masque type Cardboard](images/sbs.png)

![Vue SBS pendant un flux de test généré avec les personnages du projet](images/sbs-flux-test.jpg)

*Capture d'un flux de test généré, pas d'un vol réel : la même image est centrée pour les deux yeux.*

## Ce que voit le spectateur

- La vidéo en direct, plein écran, dès la connexion au Wi-Fi.
- La vue SBS, même image centrée pour les deux yeux, dessinée à partir
  d'un seul décodage : synchronisation parfaite par construction.
- Après le vol, la galerie des vidéos enregistrées, à revoir et
  télécharger sur place.

Le détail pas à pas : [Mode d'emploi spectateur](Mode-d-emploi-spectateur).

## Ce que fait l'opérateur

- Un appui court sur le bouton physique passe au mode Wi-Fi
  suivant (client → point d'accès → point d'accès + client →
  client) ; la LED dit le mode : fixe cliente, clignotante point
  d'accès, trois éclats courts puis un long en mode combiné.
- L'administration web reste disponible pendant le vol : enregistrement,
  relais RTMP sortant optionnel, Internet Gateway via le hotspot du
  téléphone, météo et conditions de vol, mise à jour.
- Les réglages se font au calme, en mode client ; sur le terrain, en
  point d'accès, l'administration ne montre d'abord que l'utile du moment.

Le détail pas à pas :
[Mode d'emploi organisateur](Mode-d-emploi-organisateur) et
[Sur le terrain en mode point d'accès](Sur-le-terrain-en-mode-point-d-acces).

## Sous le capot, en une phrase

Le flux H.264 du drone n'est jamais réencodé sur la carte : il est
réemballé et redistribué tel quel en WebRTC, pour une latence minimale
sur un matériel très modeste. Le détail :
[Architecture technique](Architecture-technique).

---

*DJI et DJI Fly sont des marques de SZ DJI Technology Co., Ltd. droneviewer est un projet indépendant, sans affiliation avec SZ DJI Technology Co., Ltd., et n'est ni approuvé ni parrainé par elle.*
