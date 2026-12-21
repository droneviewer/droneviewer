# Mode d'emploi organisateur / admin

## Les deux modes Wi-Fi

- **Au démarrage**, la carte cherche un réseau Wi-Fi connu (box) : trouvé,
  elle s'y connecte en cliente ; sinon elle émet son point d'accès ouvert
  `droneviewer` (192.168.4.1).
- **Bouton PWR** de la carte : appui court = bascule AP ↔ client, sans
  condition ; appui de 1 à 3 s = rien ; appui long (≥ 3 s) =
  arrêt propre. Le bouton RST est un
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

Mot de passe oublié : rien à préparer à l'avance. En terrain,
depuis la partie publique du portail, bouton « Organisateur » en
coin, puis « Récupération mot de passe » : à côté de la carte,
aucun appui sur la carte, écran Bluetooth du téléphone ouvert,
bouton « Test BT MAC », qui ouvre lui-même la fenêtre Bluetooth.
Pas besoin d'avoir associé le téléphone avant : au début de la
séquence, la carte purge ses anciennes associations Bluetooth
non connectées, qui peuvent bloquer sans rien montrer, puis
demande elle-même l'association, acceptez sur le téléphone
(le nom Bluetooth affiché dépend du mode, client ou point
d'accès). Un appareil connecté, par exemple un partage
Bluetooth Internet en cours, n'est pas purgé. Puis elle pousse un fichier de test sans secret,
`droneviewer-test.txt`, vers le téléphone retenu et réessaie
pendant 5 minutes : acceptez le fichier, sans réappuyer.
Un disque façon camembert montre le temps restant, synchronisé
sur l'échéance de la carte, puis l'état expiré.
Bouton « Annuler » si besoin. Aucun mot de passe n'est créé par
le test. Un téléphone déjà associé à la carte par le passé, au nom
Bluetooth connu, passe loin devant les inconnus, même
désassocié et invisible au balayage : la carte le sollicite
directement à son adresse connue. Pendant les réessais, le
choix est réévalué : un téléphone qui vient de s'associer
prend la main aussitôt. En mode point d'accès, si vous partagez
votre connexion Internet avec la carte, ou si votre téléphone est
connecté à son point d'accès, ce téléphone passe encore plus
nettement devant les inconnus. Si plusieurs téléphones restent possibles, le premier qui
répond et accepte obtient le fichier : l'opérateur, à
l'initiative, est très probablement ce premier. Si ce n'était
pas votre téléphone, recommencez.

Seulement si le test est arrivé sur votre téléphone, bouton
« Envoyer le mot de passe temporaire à cet appareil » : la carte
génère un temporaire robuste, groupes lisibles sans caractères
ambigus, et pousse `droneviewer-recuperation.txt` vers ce téléphone
confirmé, association demandée par la carte si besoin et envoi
réessayé pendant 5 minutes. Acceptez le fichier. Sous le mot
de passe, seul sur sa ligne pour un copier-coller facile, le
fichier texte rappelle de le changer immédiatement,
de désappairer l'appareil ensuite, et donne le mode en cours,
AP ou Client, avec les adresses utiles dans ce mode. Le temporaire n'est actif
qu'après transfert confirmé complet, 10 minutes, usage unique,
cinq essais de connexion au plus ; échec ou refus de transfert =
temporaire jeté, non activé, pas de doute de réception.
Connectez-vous à l'admin avec le temporaire du fichier reçu : le
changement de mot de passe est demandé aussitôt, avant tout autre
accès, puis le temporaire est refusé. Supprimez le fichier reçu.
Aucune adresse MAC à saisir. iOS ne reçoit pas de fichier
Bluetooth : secours par SSH avec clé, ou téléphone Android à côté
de la carte. Le changement volontaire de mot de passe reste
indisponible en mode point d'accès.

Réinitialisation par SSH, si votre clé est déjà installée sur la
carte : connectez-vous par clé, `ssh droneviewer@192.168.4.1` en
mode point d'accès, ou `ssh droneviewer@droneviewer.local` en mode
client sur le réseau domestique, puis :

```sh
sudo droneviewer-set-password
```

La commande demande le nouveau mot de passe deux fois, sans
affichage, 8 caractères minimum. Elle pose le même mot de passe
pour l'admin web et SSH, hash seul conservé, effet immédiat,
aucun redémarrage, et invalide un temporaire de récupération
encore actif. Même chose dans l'autre sens : un `passwd` en SSH
met l'admin à jour, un changement dans l'admin ou par Bluetooth
pose le même sur le compte système. La clé SSH reste
recommandée et fonctionne sans mot de passe ; le mot de passe
reste autorisé, robuste, il ouvre aussi SSH. À utiliser quand le Bluetooth ne peut
pas servir, téléphone iOS par exemple, ou au calme depuis un
ordinateur. Limite : il faut la clé SSH déjà installée et sudo ;
sans clé ni mot de passe, cette voie est fermée. Ne tapez jamais
le mot de passe dans la commande elle-même, seulement à l'invite
masquée.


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

Partage Bluetooth : en mode point d'accès, le partage de connexion
Bluetooth du téléphone de l'opérateur est une autre voie Internet
pour la carte seule, sans occuper le Wi-Fi des spectateurs.
Associez le téléphone et activez son partage Bluetooth : si la
carte reçoit Internet par cette voie, l'admin l'indique simplement
« Internet par Bluetooth ». Débit faible et latence plus élevée
qu'en Wi-Fi : adapté aux services de la carte (météo, social,
mise à jour), pas au relais vidéo, jamais redistribué aux
spectateurs, le flux local n'est pas touché. Ce téléphone qui
partage passe aussi loin devant dans le choix de la récupération
par Bluetooth. Connexion automatique au partage Bluetooth non
validée à ce jour : association et activation restent manuelles.
