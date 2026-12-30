# droneviewer

![Un opérateur, son drone, la carte droneviewer et deux spectateurs regardant la vidéo sur leurs téléphones](docs/header.jpg)

**droneviewer** transforme une petite carte Linux — à l’origine une
Banana Pi M2 Zero — en portail vidéo éphémère pour les personnes qui
accompagnent un pilote de drone. Le drone envoie son retour caméra en RTMP
vers la carte ; celle-ci émet un point d’accès Wi-Fi ouvert et sert
immédiatement la vidéo, en WebRTC, dans le navigateur du téléphone ou de
l’ordinateur de chaque spectateur. Aucune application à installer — Il n'y a pas d'application téléphone pour les spectateurs : c'est un choix assumé, une volonté de ne pas les obliger à installer quoi que ce soit. Le navigateur de leur téléphone suffit. Aucun mot
de passe Wi-Fi à saisir, aucun compte à créer.

![Deux spectateurs en pique-nique, l’un regardant la vidéo sur son téléphone et l’autre équipé d’un masque VR en carton](docs/spectateurs-masque-vr.jpg)

Le même flux peut être affiché en plein écran ou en vue **SBS**
(side-by-side) pour un masque de type Cardboard. Les deux yeux montrent la
même image, centrée et parfaitement synchrone par construction : il s’agit
d’une immersion monoculaire, pas d’une vraie stéréoscopie.

![Les mêmes personnages devant un téléviseur montrant la vue aérienne du village, la carte droneviewer sur la table](docs/salon.jpg)

## Actualités

**21 décembre 2026 — droneviewer est en développement actif, à environ
70 % du chemin avant la publication de ses premiers builds release.**
La première release build publique est en préparation, sans date annoncée.
Page publique du projet : le serveur social configuré par l’opérateur

## Respect du matériel et des garanties

droneviewer a été pensé dans le plus strict respect de l'intégrité du
drone, de l'application DJI™ et du téléphone du pilote, afin de maintenir
leurs garanties respectives. La solution n'est **absolument pas
intrusive** : aucune modification du drone, aucun firmware alternatif,
aucune application modifiée, aucun root, aucun contournement.

Seules les **fonctionnalités natives** sont exploitées : la diffusion
RTMP personnalisée prévue par l'application du constructeur, le Wi-Fi
standard du téléphone, et le navigateur des spectateurs. Tout le reste
se passe sur la carte droneviewer, un appareil séparé, qui reçoit le
flux et le redistribue localement.

## Intention

Un vol de drone est souvent solitaire pour le pilote, et contemplatif et
passif pour les accompagnants, qui ne voient qu’un point dans le ciel. L’intention de
droneviewer est simple : **rendre le vol convivial et moins égoïste**, en
partageant le retour caméra avec les personnes présentes, sur leurs propres
appareils, sans friction.

Les contraintes qui ont guidé le projet :

- solution la plus légère possible sur une carte peu puissante ;
- latence minimale, donc pas de transcodage sur la carte ;
- zéro mot de passe Wi-Fi pour les spectateurs ;
- arrivée directe sur la vidéo unique, en plein écran ;
- bascule simple entre point d’accès de terrain et client Wi-Fi à domicile ;
- administration possible au calme comme pendant une diffusion ;
- usage occasionnel : l’appareil doit rester compréhensible après des mois
  sans y toucher.

## Contexte

Le projet a été conçu autour d’un **DJI Mini 2 SE** et de l’application
DJI Fly, capable de pousser un flux RTMP personnalisé. Le téléphone du
pilote reste relié à la télécommande ; la carte droneviewer reçoit le flux
sur son propre réseau local et le redistribue aux spectateurs.

Le matériel de référence est une **Banana Pi M2 Zero** (Allwinner H2+,
512 Mio de RAM, module Wi-Fi/Bluetooth AP6212 en 2,4 GHz, antenne externe)
sous Armbian/Debian. Ce choix n’est pas une obligation : l’architecture vise
les petites cartes Linux comparables sous Debian ou un dérivé,
avec les réserves indiquées plus bas.

## Genèse

droneviewer est né d’un chantier personnel resté longtemps en sommeil, puis
repris et mené jusqu’à un prototype fonctionnel en quelques jours, en
décembre 2026, avec l’aide intensive d’un assistant IA. Le travail a combiné
préparation d’une image système, simulation du flux vidéo, premier boot sur
la vraie carte, puis itérations en direct : correction de la bascule Wi-Fi,
administration pendant la diffusion, enregistrement sur carte SD, galeries,
page d’accueil grand public, Internet Gateway, relais RTMP sortant, mode
démo et analytics de dépannage.

Cette genèse fait partie du projet. Le retour d’expérience, y compris les
erreurs et les impasses, est documenté dans
le wiki du projet pour permettre à d’autres de
reproduire la démarche, pas seulement le résultat.

## Objectif

L’objectif n’est pas de fournir un produit, ni un service, ni un logiciel
maintenu. Il est de partager :

1. une idée d’usage et l’objet qui l’incarne ;
2. une architecture légère et compréhensible ;
3. des voies concrètes pour la reproduire ou l’adapter ;
4. les pièges rencontrés, afin d’éviter de les redécouvrir à ses frais.

## Résultat

Le prototype de référence sait notamment :

- émettre un point d’accès Wi-Fi ouvert `droneviewer` et servir un portail
  captif dont la page d’accueil explique l’usage en langage grand public ;
- recevoir un flux RTMP H.264, par exemple depuis DJI Fly, et le ressortir
  en WebRTC sans réencodage, via go2rtc (MediaMTX reste une
  alternative dont le binaire et la configuration doivent être
  installés avant toute bascule de moteur) ;
- afficher la vidéo en plein écran et en SBS centré pour masque Cardboard ;
- basculer entre mode point d’accès et mode client Wi-Fi, au démarrage
  selon les réseaux connus puis par bouton ou administration, avec en
  plus, par l’administration seulement, un mode point d’accès + client
  simultanés sur le même canal pour garder les spectateurs sur le
  Wi-Fi du boîtier pendant les tests ; le choix coché dans l’admin est
  le mode en cours et le démarrage reste inchangé ;
- en mode point d’accès, s’attacher en plus à un « Internet Gateway »
  optionnel, typiquement le partage de connexion du téléphone, pour donner
  Internet à la carte seule, sans le redistribuer aux spectateurs ;
- annoncer son mode et son adresse en Bluetooth en début de session, et
  signaler son mode par la LED : fixe en cliente, clignotante en point d’accès ;
- enregistrer, si l’opérateur le coche (décoché par défaut), la session
  de vol sur la carte SD sans transcodage, avec quota dynamique et
  rotation FIFO, puis servir une galerie web et DLNA hors vol ;
  cocher l’enregistrement active d’office les sous-titres : chaque segment reçoit un fichier de sous-titres `.vtt` WebVTT du même
  nom, faisant défiler en boucle le contexte connu de la carte (date, heure,
  lieu et coordonnées de la session d'invitation si elle est active, format
  du flux, mode Wi-Fi), lisible directement dans le lecteur intégré ;
  un spectateur volontaire peut y contribuer en direct par la
  transcription de la parole captée autour du pilote, souvenir
  collectif de la session, encore en balbutiements best efforts ;
  l’opérateur peut aussi cocher une post-production locale :
  uniquement quand la carte n’a aucune activité, en priorité basse, elle transcrit d’abord la bande-son d’origine de chaque vidéo sur la carte, en français et hors ligne, puis analyse les vidéos de la galerie et ajoute
  aux sous-titres les objets et scènes reconnus sur la carte ;
  quand les enrichissements se recouvrent, la priorité est bande-son, commentaires spectateurs, métadonnées, mentions image ;
  une fois les sous-titres totalement traités, la même veille utile génère ensuite, vidéo par vidéo des plus anciennes aux plus récentes, un nuage de points 3D expérimental consultable dans la galerie d'administration avec Three.js local ; calcul reprenable après interruption, disque borné, modèle à valider, supprimer pour recalculer ou invalider sans recalcul ; le frontal photogrammétrique est un petit binaire C générique optimisé pour le processeur (coins FAST multi-échelle, descripteurs BRIEF binaires, appariements Hamming, NEON sur Cortex-A7, repli Python pur), le GPU Mali-400 OpenGL ES 2.0 sans calcul général n'étant pas utilisable pour cette géométrie et une profondeur monoculaire IA de 80 à 100 Mio étant écartée à ce stade pour la RAM et son caractère seulement relatif ;
  (personne, vélo, voiture, chat, chien, maison, château, immeuble,
  village, forêt, champ…), avec un modèle léger rapide en direct, priorité moindre que les spectateurs, et tous les modèles en post-production, qui n'est pas remplacée ; les arbres et buissons
  sont reconnus au niveau de la scène (forêt, verger, parc, jardin),
  pas isolément ;
  lorsque l’application de vol envoie une bande son, elle est conservée dans
  l’enregistrement : lors du premier essai réel, c’était celle captée par le
  micro du téléphone de l’opérateur ;
- relayer éventuellement le flux vers une plateforme RTMP externe, adresse
  du serveur et clé de diffusion saisies séparément comme la plateforme les
  donne, clé jamais réaffichée, avec une piste audio silencieuse optionnelle
  pour les plateformes qui l’exigent ; la résolution et le débit restent
  ceux envoyés par l'application de vol ;
- jouer une vidéo de la galerie en mode démo pour tester sans drone ;
- en mode client ou point d’accès + client, envoyer le direct vers un écran
  Cast du réseau maison (choix explicite si plusieurs écrans), avec
  repli par le navigateur de la TV quand l'écran refuse l'envoi ;
- servir la page en HTTP (portail captif, jamais redirigé) et en
  HTTPS, certificat auto-signé local volontaire ou aucun par
  défaut ; le certificat standard attend un domaine stable.
- fournir une administration web protégée, un « now playing » lisible d’un
  coup d’œil et des analytics légères de dépannage.

### Aperçu

![Portail vidéo plein écran](wiki/images/portail.png)
*Portail vidéo : frame réelle du flux de démonstration, adresses pixelisées.*

![Vue SBS Cardboard](wiki/images/sbs.png)
*Vue SBS pour masque type Cardboard : même image centrée pour les deux yeux.*

![Page d'accueil captive](wiki/images/captive.png)
*Page d'accueil du portail captif : bienvenue, bouton vidéo, mode d'emploi express.*

![Page analytics de dépannage avec courbes système, réseau, clients et sessions, données simulées](wiki/images/analytics.png)
*Analytics de dépannage : CPU, température, réseau, débit WebRTC et sessions sur une même timeline, données simulées.*

## Configuration unique

Toutes les URL appelées ou affichées par droneviewer — admin, portail
captif, page publique du serveur social, scripts, installation — et les
paramètres partagés (ports, adresses locales, emplacements, limites du
serveur) vivent dans un **unique fichier de référence** :
[`config/droneviewer.conf`](config/droneviewer.conf), une clé par ligne,
avec un commentaire léger disant à quoi elle sert. **Aucune URL en dur
ailleurs dans le code** : c'est une règle du projet, contrôlée
automatiquement par `scripts/check.sh` (exceptions assumées et
commentées dans `scripts/url-exceptions.txt` ; la documentation cite
les adresses à titre d'exemple pour l'humain).

Sur la carte, le fichier de la version est installé à côté du code ;
l'opérateur peut surcharger n'importe quelle clé dans
`/etc/droneviewer/droneviewer.conf`, jamais écrasé par une mise à jour,
pas plus que les réglages enregistrés dans l'admin. Le serveur social
déploie ce même fichier à côté de `server.py`. Aucun secret n'y figure :
seuls les emplacements des secrets sont nommés, jamais leurs valeurs.

## Documentation

Le détail vit dans le **wiki** du projet (onglet Wiki sur GitHub) : modes
d'emploi spectateur et organisateur, séquence terrain en mode point
d'accès avec captures, architecture technique, matrice matérielle
comparant les cartes, trois voies de reproduction
(vibe coding, Ansible, scripting système), retour d'expérience et
dépannage. Les pages du wiki sont aussi versionnées dans le dossier
[`wiki/`](wiki/) de ce dépôt, prêtes à publier.

## Avertissement et responsabilité

droneviewer est un projet personnel, partagé à titre documentaire et
expérimental, **tel quel**, sans aucune garantie d’aucune sorte, explicite
ou implicite.

- **Aucun support** n’est fourni : pas d’assistance, pas de dépannage, pas
  de réponse promise aux questions ou aux rapports de bug.
- **Aucune maintenance** n’est promise : pas de corrections, pas de mises à
  jour, pas d’évolution, pas de compatibilité future.
- **Aucune responsabilité** n’est acceptée pour les dommages directs ou
  indirects, pertes de données, interruptions, atteintes à la sécurité ou
  tout autre préjudice résultant de l’utilisation, de l’installation ou de
  l’adaptation de ce projet.
- Vous êtes seul responsable de vérifier la conformité de votre usage :
  réglementation applicable aux drones et au vol, règles d’émission radio et
  d’usage des fréquences Wi-Fi dans votre pays, vie privée des personnes
  filmées ou connectées, sécurité de votre réseau et protection de vos
  identifiants.
- Un point d’accès ouvert, une administration web et un accès SSH sont des
  surfaces d’attaque. Ne déployez pas ce projet sur un réseau ou vers
  Internet sans comprendre exactement ce que vous exposez.

Si ces conditions ne vous conviennent pas, n’utilisez pas ce projet.

## Licence

- **Code** : licence **MIT** (voir `LICENSE`) — réutilisation large,
  y compris commerciale, avec mention de copyright, sans aucune
  garantie.
- **Documentation et visuels** (README, wiki, captures) : licence
  **Creative Commons Attribution 4.0 International, CC BY 4.0**
  (voir `LICENSE-docs.md`) — partage et adaptation libres avec
  attribution, sans aucune garantie.

## Remerciements

Merci à Muse, l’assistant IA utilisé pendant la genèse du projet, cité ici
à titre d’exemple et de remerciement. droneviewer ne dépend d’aucun outil
en particulier, et surtout pas d’un seul de façon exclusive : la démarche
est documentée pour être reproduite avec tout assistant comparable, avec
Ansible, en scripting système, ou sans assistant du tout.

## Pas de contributions tierces

Ce projet n'est pas ouvert aux contributions tierces : pas de pull
request, pas de demande de fusion, pas de support. Il est publié
pour être lu, reproduit et adapté librement selon ses licences.
Si vous le reprenez, forkez-le et menez votre version comme vous
l'entendez, sans attendre d'approbation de qui que ce soit.

*This project is documented in French. Machine translation works well: [Google Translate](https://translate.google.com/) · [DeepL](https://www.deepl.com/translator).*

---

*DJI et DJI Fly sont des marques de SZ DJI Technology Co., Ltd. droneviewer est un projet indépendant, sans affiliation avec SZ DJI Technology Co., Ltd., et n'est ni approuvé ni parrainé par elle.*


## Configuration personnelle (.env)

Les réglages personnels d'instance et les secrets de tous les
services — serveur social, SMTP, API mail, boîte du projet,
formulaire, agenda Infomaniak/kSuite, hCaptcha, Web Push VAPID,
domaine/certificat, carte, portail, admin, flux, météo et modèles
IA — se définissent dans un fichier `.env` personnel, jamais
versionné. Le dépôt ne contient que `.env.example`, sans valeurs :
copiez-le, remplissez uniquement les lignes utiles, protégez le
vrai fichier en droits 600. Sur la carte, l'emplacement recommandé
est `/etc/droneviewer/.env` ; pour le serveur social, `.env` à côté
de `server.py` ou les variables de l'hébergeur. Les lignes vides
sont ignorées, l'environnement/.env prime sur les réglages admin
stockés en base, et les mises à jour n'écrasent jamais le vrai
`.env`.
