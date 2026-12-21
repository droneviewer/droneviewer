# Mode d'emploi organisateur / admin

## Les deux modes Wi-Fi

- **Au démarrage**, la carte cherche un réseau Wi-Fi connu (box) : trouvé,
  elle s'y connecte en cliente ; sinon elle émet son point d'accès ouvert
  `droneviewer` (192.168.4.1).
- **Bouton PWR** de la carte : appui court = bascule AP ↔ client, sans
  condition ; appui de 1 à 3 s = fenêtre de récupération Bluetooth ;
  appui long (≥ 3 s) = arrêt propre. Le bouton RST est un
  reset matériel, ne pas y toucher.
- **LED** : fixe en mode client, clignotante en mode point d'accès.
- **Bluetooth** : en début de session, l'annonce indique le mode et
  l'adresse, par exemple `droneviewer AP droneviewer 192.168.4.1`.

## Adresses utiles

| Usage | Adresse |
|---|---|
| Portail vidéo | `http://192.168.4.1/` en AP, sinon IP de la carte ou `droneviewer.local` |
| Administration | `/admin` sur la même adresse (ou port 8080, voir ci-dessous) |
| Galerie publique | `/media` |
| Push DJI Fly (RTMP) | `rtmp://192.168.4.1:1935/dji`, 720P recommandé |
| SSH | `ssh droneviewer@192.168.4.1` en AP |

## Les deux moments

- **Point d'accès (AP)** : le rush, l'action, le grand moment. Sur le
  terrain, spectateurs connectés, flux en cours. L'admin y montre
  d'abord l'opérationnel, en peu de clics et peu de scroll : textes
  courts, l'opérateur a mieux à faire que lire.
- **Client d'un réseau connu** : le moment plus calme, au chaud,
  moins de stress. C'est là qu'on prend le temps de réfléchir aux
  réglages, de mettre à jour, de préparer la prochaine sortie.

L'admin s'adapte à ces deux moments : rubriques ouvertes, refermées
et ordonnées selon le mode, du plus utile au moins nécessaire.

## Administration

L'admin, protégée par mot de passe, reste disponible pendant la diffusion.
Le bouton « Portail », dans l'en-tête à droite du globe Internet, ramène à la partie publique ;
symétriquement, le bouton « Organisateur » du portail ouvre l'admin.
En haut, le « Now playing » dit d'un coup d'œil ce qui se passe : source du
flux, débit, spectateurs, mode Wi-Fi, Internet Gateway, enregistreur,
relais. Un globe indique l'accès Internet, avec la température météo quand
elle est connue.

Les rubriques de la page s'ouvrent ou se referment toutes seules selon
que la carte est en point d'accès ou connectée à un réseau connu : on ne
voit d'abord que l'utile du moment. Toucher un titre ouvre ou referme la
rubrique. Les fonctionnalités métier, le service rendu, passent avant
les fonctionnalités techniques. En point d'accès, le streaming live
d'abord : relais, enregistrement, bascule, Internet Gateway, services
utiles au vol. En client, le multimédia d'abord : enregistrement,
démo, relais, services dont le DLNA hors vol. La rubrique Mise à jour
est repliée par défaut dans les deux modes ; son titre montre le nombre
de commits en attente par rapport au code réellement installé sur la
carte, pas seulement à la dernière release, et un bouton vers
l'onglet News ; le retour en arrière est dedans.

Chaque bouton d'action affiche « En cours… », puis la page revient
exactement où elle était — même onglet, même rubrique, même position —
avec un bandeau de résultat horodaté, succès ou échec. Pas de retour en
haut de page, pas de double envoi.

Dans la rubrique « Accès à l'administration », en bas de l'onglet
Admin, une case « Exposer aussi l'admin sur le port 8080 », cochée par
défaut : l'admin répond alors aussi en direct sur ce port depuis le
réseau local ou le point d'accès, protégée par son mot de passe.
Décochée, elle n'écoute qu'en local sur la carte et reste accessible
par `/admin` sur le portail. Le choix persiste et survit aux mises à
jour ; le service admin redémarre quelques secondes à l'enregistrement.

Mot de passe oublié : au calme, en mode client, générez le fichier de
récupération dans cette rubrique et gardez-le sur le téléphone. Fichier
en clair, mot de passe temporaire robuste à usage unique, 30 jours.
En terrain, depuis la partie publique du portail, bouton
« Organisateur » en coin, puis « Récupération mot de passe » : à côté
de la carte, appui PWR de 1 à 3 s, envoyez le
fichier en Bluetooth à droneviewer dans les 5 minutes, puis
connectez-vous à l'admin avec le mot de passe temporaire du fichier.
Le changement de mot de passe est demandé aussitôt, avant tout autre
accès, et le temporaire est ensuite refusé. Supprimez le fichier après
usage, régénérez-en un au calme. Aucune adresse MAC à saisir : la carte
détermine l'appareil de l'opérateur par scoring (fréquence
d'apparition, proximité avec les appareils ayant déjà ouvert l'admin,
présence Bluetooth/Wi-Fi). Le changement volontaire de mot de passe
reste indisponible en mode point d'accès.

Avant le vrai envoi, bouton « Test BT MAC » (page publique
Récupération ou rubrique Accès de l'admin) : fenêtre PWR ouverte,
écran Bluetooth des réglages du téléphone ouvert pour être visible,
puis le bouton. La carte désigne l'appareil candidat du scoring
(MAC tronquée, score et raisons affichés) et lui pousse un fichier
de test sans secret, `droneviewer-test.txt` : vérifiez qu'il arrive
bien sur votre téléphone et acceptez-le. Aucun mot de passe n'est
créé ni consommé par le test. En cas d'égalité de score, rien n'est
envoyé : connectez ou appairez le téléphone en Bluetooth,
rapprochez-le, réessayez. iOS ne reçoit pas de fichier OBEX.

Réglages principaux : réseaux Wi-Fi connus et colonne Internet Gateway
(radio exclusif, « Aucun » possible, hotspot téléphone en 2,4 GHz),
enregistrement SD (quota, rotation FIFO), relais RTMP sortant YouTube /
Facebook avec case « piste audio silencieuse (YouTube) », boutons
démarrer/arrêter des services, mode démo en bas de page, analytics de
dépannage.

![Administration](images/admin.png)
*Administration (maquette fidèle au code, données simulées, SSID masqués).*

![Analytics](images/analytics.png)
*Dashboard analytics (maquette, données simulées, identifiants pixelisés).*

## Internet Gateway

En mode point d'accès, la carte peut en plus s'attacher au partage de
connexion du téléphone pour avoir Internet (météo, relais YouTube) sans le
redistribuer aux spectateurs. AP et client partagent un seul canal radio :
l'attachement peut provoquer une micro-coupure chez les spectateurs.
