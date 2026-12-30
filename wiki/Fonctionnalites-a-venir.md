# Fonctionnalités à venir

Cette page rassemble les évolutions envisagées le 25 décembre 2026 :
autonomie sur batterie, barre de statut, clé de diffusion du relais
RTMP et liens wiki dans l'administration. Elle distingue ce qui est
déjà livré, ce qui est seulement conçu et ce qui reste à mesurer ou
à tester en conditions réelles.

| Sujet | État | Prochaine preuve attendue |
|---|---|---|
| Liens wiki dans chaque bloc de l'administration | Livré avec cette page | Confirmation visuelle dans l'administration connectée |
| Batterie et autonomie | Conception et protocole de calibration | Mesures avec les batteries réelles |
| Barre de statut portail et administration | Première version livrée, activée à 30 secondes | Confirmation visuelle et mesure pendant un flux réel |
| Relais RTMP avec clé de diffusion séparée | Champs séparés livrés, expérimentaux | Test explicite sur une destination non publique |
| Sous-titres WebVTT de contexte | Livrés en option d'enregistrement | Lecture avec un segment réel |
| Occupation de la carte SD dans la barre de statut | Livrée | Confirmation visuelle |
| Protection du flux entrant par une clé | Décision séparée, non implémentée | Choix de l'opérateur avant tout changement d'adresse |
| Android connecté en USB plutôt qu'en Wi-Fi | Conception, non implémentée | Essai câblé avec le téléphone de l'opérateur |

Le principe commun est simple : aucune de ces fonctions ne doit
compromettre le direct local, l'administration, l'enregistrement ou
la récupération. Elles seront donc désactivables, bornées en
fréquence et en ressources, et arrêtées ou dégradées avant le cœur
métier si la carte est sous pression.

## Batterie et autonomie

### Ce que la carte sait, et ce qu'elle ne sait pas

La Banana Pi ne possède pas de jauge de batterie exploitable pour une
batterie externe USB ordinaire. Une powerbank de 5 000, 10 000 ou
20 000 mAh, un téléphone ou une tablette peuvent alimenter la carte
sans lui communiquer de façon fiable leur niveau restant. Le niveau
affiché devra donc être présenté comme une estimation, jamais comme
une mesure, sauf si un appareil précis fournit une télémétrie
vérifiée.

Le profil d'alimentation sera choisi par l'opérateur :

- type de source : powerbank 5 000, 10 000 ou 20 000 mAh, téléphone,
  tablette, autre batterie ou secteur ;
- charge initiale déclarée, en pourcentage ;
- capacité nominale si elle diffère du profil ;
- réserve à conserver, par exemple 15 ou 20 % ;
- date et résultat de la dernière calibration de ce profil.

L'estimation de base sera :

```text
énergie utile (Wh) =
  capacité (mAh) × tension nominale des cellules (V) / 1 000
  × rendement de conversion
  × fraction réellement utilisable

autonomie estimée (h) = énergie utile / puissance moyenne mesurée (W)
```

La capacité annoncée d'une powerbank concerne en général ses
cellules internes, pas l'énergie effectivement livrée en 5 V après
conversion. Le rendement, l'âge de la batterie, le câble, la
température et le seuil de coupure font donc partie de la
calibration. À titre d'ordre de grandeur seulement, avant mesure :
une source de 5 000 mAh représente environ 18,5 Wh nominaux en
cellules ; si 70 % arrivent utilement à la carte et si celle-ci
consomme entre 2 et 4 W, l'autonomie serait de l'ordre de 3 à 6 h.
Les profils 10 000 et 20 000 mAh doubleraient et quadrupleraient
grossièrement cette plage, sans garantir le résultat d'un exemplaire
précis. Un téléphone ou une tablette ajoutent leurs propres
consommations et limites de partage d'énergie : leur capacité
nominale ne suffit pas.

### Calibration à faire

Chaque source sera testée dans deux états de charge initiale,
pleine et faible, et dans deux niveaux de service. « Charge faible »
et « pleine charge » désignent ici l'état de départ de la batterie ;
« services minimum » et « tous les services » désignent la charge de
travail de la carte.

| Profil de service | Contenu |
|---|---|
| Minimum métier | Point d'accès ou client, portail, administration, moteur vidéo, un spectateur ; Bluetooth, DLNA, analytics, debug, social et relais arrêtés |
| Session complète | Flux réel ou démo représentative, plusieurs spectateurs, enregistrement, relais si internet, Bluetooth disponible, analytics ; debug seulement dans un essai séparé |

Pour chaque essai, relever :

1. source, capacité nominale, charge initiale, câble et température
   ambiante ;
2. heure de départ, mode Wi-Fi, nombre de spectateurs, résolution et
   débit du flux, enregistrement et relais actifs ou non ;
3. énergie réellement livrée si un compteur USB est disponible,
   sinon durée jusqu'au seuil choisi ou jusqu'à coupure ;
4. redémarrages, chutes de tension suspectées, température de la
   carte et perte éventuelle de spectateurs ;
5. durée utile avant réserve, puis durée totale si l'essai va
   jusqu'à coupure.

La calibration ne doit pas être faite pendant un vol important. Un
premier essai peut s'arrêter à la réserve choisie ; un essai jusqu'à
coupure se fait au sol, avec une copie de la carte et sans données
uniques, car l'arrêt brutal reste le cas normal à protéger mais ne
doit pas devenir un test destructeur.

Le résultat stocké localement sera une puissance moyenne et une
fourchette, par source et par profil de service, par exemple
« 2 h 40 à 3 h 20 avant réserve », plutôt qu'un compte à rebours
faussement précis. Les essais suivants resserreront la fourchette.
Si le profil est inconnu, l'interface affichera « batterie inconnue »
plutôt qu'un pourcentage inventé.

### Comportement en session

- À l'ouverture de session, l'opérateur choisit la source et sa
  charge initiale ; le secteur reste le profil par défaut.
- L'estimation tient compte du temps écoulé et du profil de service
  réellement actif.
- Des seuils d'alerte sobres signalent l'approche de la réserve.
- En réserve basse, les fonctions non essentielles sont proposées à
  l'arrêt dans cet ordre : debug, analytics, DLNA, relais sortant,
  puis services de confort. Le direct local et l'administration
  restent prioritaires.
- Aucun arrêt automatique pendant un flux sans décision explicite de
  l'opérateur. Si un arrêt propre est choisi, fermer d'abord le
  segment d'enregistrement et prévenir les spectateurs si possible.

## Barre de statut

### Présentation envisagée

Une barre fine, de l'ordre de 24 à 28 px, plaquée de bord à bord
tout en haut de l'écran, sans arrondi, dans le portail et
l'administration, avec des icônes standard et le minimum d'espace
occupé :

| Position | Indicateurs |
|---|---|
| À gauche | Processeur, mémoire vive, charge système |
| Au centre | « ON AIR » lié à Now playing, affiché seulement pendant un flux réel ou une démo, rien sinon |
| À droite | Bluetooth, Wi-Fi, batterie estimée |

Chaque indicateur aura une jauge ou un pourcentage approximatif, un
libellé accessible et une infobulle courte. Aucun SSID, aucune
adresse MAC, aucune adresse IP et aucun nom d'appareil Bluetooth ne
seront affichés dans cette barre. En plein écran et en vue SBS, elle
sera masquée pour ne pas polluer l'image ; elle pourra réapparaître
avec les commandes.

Le centre ne doit pas confondre les états : un flux réel reçu est
« ON AIR », une démo est « DÉMO », l'absence de flux est neutre, et
le relais vers internet est un point ou un libellé distinct. Now
playing reste la source de vérité de cet état.

### Réglages dans l'administration

- Activer ou désactiver la barre, séparément pour le portail et
  l'administration si le réglage reste simple.
- Affichage persistant, ou masquage automatique après un délai
  paramétrable en secondes.
- Fréquence d'actualisation : 30 secondes, 1 minute, ou temps réel
  déconseillé.
- Le « temps réel » sera borné à une lecture toutes les 2 à
  5 secondes, seulement quand la page est visible, jamais en SBS ni
  pendant un masquage automatique.

La première version livrée est activée par défaut dans le portail et
l'administration, avec actualisation à 30 secondes et affichage
persistant. L'administration permet de la désactiver, de passer à
1 minute ou au temps réel borné à 2 secondes et déconseillé, et de
choisir un masquage automatique après un délai de 3 à 60 secondes.
Le réglage est conservé dans la surcharge opérateur.

En tirant la barre vers le bas, au doigt ou à la souris, ou en
touchant son bouton ▾, un panneau se déplie sous la barre avec des
icônes plus grandes et chaque indicateur libellé en texte clair :
processeur, mémoire vive, charge système, diffusion, Bluetooth,
Wi-Fi et batterie, avec leur valeur. Il se referme en tirant vers
le haut, par le bouton « Refermer », par le bouton ▴ ou avec la
touche Échap. Le bouton est accessible au clavier et annonce son
état déplié ou replié.

Chaque indicateur est coloré selon son état : vert quand la mesure
est bonne, orange quand elle devient moyenne, rouge quand elle est
mauvaise. Les seuils sont propres à chaque indicateur : processeur
orange dès 60 % et rouge dès 85 %, mémoire orange dès 70 % et rouge
dès 90 %, charge orange dès 0,7 par cœur et rouge au-delà de 1 par
cœur, Wi-Fi orange sous 60 % et rouge sous 35 %, batterie orange
sous 40 % et rouge sous 20 %. Sans jauge matérielle, la batterie affiche un
pourcentage estimé depuis la charge déclarée au branchement,
calibré sur les mesures réelles : décharge %/h =
(2 500 / capacité déclarée mAh) × (6,0 + 6,0 × charge système).
L'intégration est greffée sur l'échantillon analytics déjà pris
chaque minute au repos, sans processus ni sondage ajoutés, et
l'état vit en mémoire volatile. Le préfixe ~ dit que c'est une
estimation, orange sous 40 % et rouge sous 20 %.

Bluetooth ne se résume pas à marche ou arrêt. Sans appareil lié,
il n'existe aucun signal à mesurer sans lancer un scan, ce que la
barre ne fait jamais : elle affiche alors « prêt », le nombre
d'appareils liés, la visibilité, les erreurs du contrôleur et
l'activité en événements par minute, relevés dans les compteurs
du noyau. Quand un appareil est lié, la jauge devient le signal
réel du lien le plus faible, lu sur le lien déjà tenu, sans
scan. Sur un lien Bluetooth classique, le contrôleur ne donne
pas un niveau en dBm mais l'écart à sa plage de réception
idéale : zéro veut dire « dans la plage idéale », pas « aucun
signal », un écart négatif dit de combien de dB le lien est
sous la plage. Le pourcentage en est déduit, 80 % dans la
plage, orange sous 60 % et rouge sous 35 % comme le Wi-Fi, et
le panneau déplié dit l'écart en toutes lettres. Bluetooth est rouge
s'il est bloqué, absent ou arrêté, orange s'il n'est plus visible
ou connectable, ou si des erreurs nouvelles apparaissent. Aucune
adresse ni aucun nom d'appareil n'est affiché ni conservé.

### Collecte sans pénaliser le métier

Un seul instantané est calculé côté carte et mis en cache dix
secondes, ou deux secondes en temps réel ; tous les navigateurs
lisent le même résultat. Il n'y a aucune commande externe par
spectateur ni par actualisation. Les sources sont les compteurs
système déjà présents : processeur et mémoire dans `/proc`, charge
moyenne, état Wi-Fi dans `/proc`, état et compteurs Bluetooth du
noyau, et état du flux déjà publié par le gestionnaire. Seule
exception bornée : si un appareil Bluetooth est déjà lié, son
signal est relu au plus toutes les trente secondes, sans scan et
sans conserver son adresse ni son nom. Sans jauge matérielle, la batterie est
estimée depuis la charge déclarée, comme ci-dessus, jamais
présentée comme mesurée.

Garde-fous :

- collecte en basse priorité, avec délais courts et échec silencieux ;
- aucune écriture sur la carte SD pour la barre de statut ;
- pause quand la page est cachée, en plein écran ou en SBS ;
- recul automatique si le processeur est saturé ou si le flux est
  actif et que la collecte prend trop de temps ;
- indicateur « données anciennes » si l'instantané dépasse son âge
  prévu, plutôt qu'un chiffre présenté comme frais ;
- budget d'impact à prouver avant activation par défaut : collecte
  négligeable à 30 s et 1 min, aucun effet mesurable sur la latence
  du direct.

## Relais RTMP et clé de diffusion

### Deux sens à ne pas confondre

Aujourd'hui, l'application de vol envoie le flux à la carte à
l'adresse `DrVr`, sans clé de diffusion séparée. Séparément, la
carte peut relayer ce flux vers une plateforme internet. C'est ce
relais sortant qui utilise l'adresse du serveur et la clé de
diffusion de la plateforme.

L'administration présente, comme les plateformes et DJI Fly™, deux
champs distincts :

1. adresse du serveur RTMP ou RTMPS, non secrète ;
2. clé de diffusion, secrète, saisie en mot de passe et jamais
   réaffichée.

La carte assemble les deux en mémoire au moment de publier, en
ajoutant exactement un `/` entre l'adresse et la clé. Une URL
complète collée dans le champ adresse reste acceptée, et une
destination enregistrée sous l'ancien format continue de
fonctionner. La résolution et le débit ne sont pas touchés : ils
restent à l'initiative de DJI Fly.

### Ce que disent DJI, YouTube, Facebook et RTMP

DJI indique pour DJI Fly d'obtenir l'adresse du serveur RTMP et le
code de diffusion auprès de la plateforme, puis de les réunir dans
le champ RTMP Address avec un `/` entre les deux, sans doubler le
slash si l'adresse en finit déjà par un. DJI rappelle aussi que
l'application doit avoir accès à internet pour démarrer la diffusion
et que le compte doit avoir la permission de diffuser sur la
plateforme. Source : [guide de diffusion DJI Fly](https://support.dji.com/help/content?customId=01700006727&spaceId=17).

YouTube distingue l'URL du flux et la clé de flux dans Live Control
Room. Son aide recommande RTMPS, H.264, images clés toutes les
2 secondes sans dépasser 4 secondes, audio AAC ou MP3 et débit
constant. La clé peut être réinitialisée ; une clé personnalisée
peut aussi porter des réglages de résolution. Source :
[réglages d'encodeur YouTube](https://support.google.com/youtube/answer/2853702?hl=en-GB).

Facebook Live Producer fournit une URL de serveur RTMPS et une clé
de diffusion. La clé ordinaire est liée à la diffusion créée ; une
clé persistante, si l'opérateur l'active dans les réglages avancés,
peut être réutilisée pour la même destination. Le RTMP non chiffré
n'est pas la voie à retenir pour Facebook : copier l'URL RTMPS
exactement comme Live Producer l'affiche, car le nom d'hôte peut
varier. Cette partie devra être revérifiée le jour d'un test réel,
les menus des plateformes évoluant.

Dans RTMP lui-même, il n'y a pas de champ « token » séparé au sens
d'une authentification moderne. L'encodeur se connecte à une
application du serveur, puis publie un flux nommé ; les plateformes
utilisent ce nom de publication comme clé de diffusion. Autrement
dit, la clé est un secret porteur : qui la possède peut publier sur
la destination correspondante. RTMPS chiffre le transport, mais ne
remplace pas le secret de la clé. RTMP n'est pas une norme IETF avec
RFC ; c'est la spécification Adobe RTMP 1.0 et les usages des
plateformes qui font foi en pratique.

### Réalisation du relais

- Adresse du serveur visible et modifiable, clé en champ mot de
  passe à usage unique de saisie : vide signifie « conserver la clé
  enregistrée », un bouton séparé efface la destination, et une
  adresse vide désactive le relais.
- Validation locale : schéma `rtmp://` ou `rtmps://`, hôte présent,
  pas d'espace, pas de retour à la ligne, longueur bornée, pas de
  requête dans l'adresse.
- Stockage de l'adresse et de la clé dans le fichier secret
  existant, droits restreints. Jamais de clé dans les journaux,
  l'état du relais, le debug, les analytics, les captures ou le
  wiki. Seuls l'hôte et l'état sont affichés.
- Publication sans transcodage par le moteur actuel, piste audio
  silencieuse optionnelle pour les plateformes qui l'exigent, démo
  jamais relayée.
- Le relais exige internet : box en mode client ou combiné, ou
  Internet Gateway en point d'accès seul. Il consomme le débit du
  flux en données mobiles si le téléphone pilote sert de sortie.
- Un bouton de test, s'il est ajouté, commencera par des contrôles
  sans publication : résolution du nom, connexion TCP et TLS pour
  RTMPS, sans envoyer la clé. Un vrai test de publication ne se fera
  que sur demande explicite, vers une diffusion non publique quand
  la plateforme le permet.
- Rotation : après fuite supposée, réinitialiser la clé chez la
  plateforme puis la ressaisir ; effacer l'ancienne destination ne
  suffit pas à invalider une clé déjà copiée ailleurs.

L'opérateur a indiqué qu'il ne testerait probablement pas cette
fonction. Elle restera donc marquée expérimentale tant qu'un test
réel, au minimum vers une destination non publique, n'aura pas été
fait. Le code ne doit pas annoncer YouTube ou Facebook « compatibles »
au-delà de ce qui aura été prouvé.

### Et une clé pour le flux entrant ?

Exiger une clé après `DrVr` dans l'adresse saisie dans DJI Fly
protégerait l'entrée contre un émetteur voisin sur le même réseau,
mais changerait l'adresse actuelle, le nom du flux interne et les
habitudes de terrain. Ce n'est pas la même fonction que la clé du
relais sortant. Elle ne sera envisagée que sur décision séparée,
avec un mode de transition et un test DJI Fly réel.

## Sous-titres de contexte et occupation de la carte SD

En cochant « Sous-titres WebVTT (.vtt) » dans le bloc Enregistrement SD,
chaque segment fermé reçoit un fichier `.vtt` WebVTT du même nom, à
télécharger dans la galerie avec la vidéo. Il fait défiler en
boucle, façon télétexte, le contexte connu de la carte : date et
heure, lieu et coordonnées quand une session d'invitation active
les fournit, format du flux et débit moyen, mode Wi-Fi et
spectateurs, hôte du relais, température au départ. Aucune
adresse, aucun SSID et aucun identifiant n'y figurent.

La bande-son d'origine des vidéos enregistrées est transcrite
sur la carte, en post-production seulement, quand elle n'a
aucune activité : modèle français léger Vosk, téléchargé une
fois avec empreinte vérifiée puis utilisé hors ligne, phrases
fusionnées dans le WebVTT de la vidéo avec la priorité la plus
forte, devant les commentaires des spectateurs, les
métadonnées et les mentions des modèles d'IA d'image. Pendant
le direct, en revanche, aucune transcription ne tourne sur la
carte : elle peut être déportée chez un spectateur volontaire,
si l'opérateur coche l'autorisation dans Enregistrement SD.

Le spectateur compatible voit alors une icône document et micro
dans le portail. En la touchant, il consent explicitement ; son
navigateur reçoit la piste audio du flux WebRTC et la donne à
`SpeechRecognition.start(piste)`. Ce n'est jamais son propre
microphone. Les phrases finales reviennent à la carte par lots
bornés, comme les journaux debug ; plusieurs spectateurs peuvent
transcrire, leurs phrases sont dédupliquées et fusionnées dans
l'unique fichier WebVTT du segment, le contexte télétexte remplissant
les silences. Aucun identifiant spectateur n'est conservé.

Limites réelles : transcrire une piste plutôt que le micro
demande Chrome ou Edge 135 ou plus, en contexte sécurisé HTTPS ;
Safari sait transcrire son micro mais ignore la piste fournie,
il est donc exclu pour ne jamais écouter le spectateur à son
insu. La reconnaissance locale sur l'appareil
(`processLocally`, Chrome bureau 139 ou plus, pack de langue
français installé avec l'accord du spectateur) est demandée en
premier ; à défaut, le service du fournisseur du navigateur n'est qu'un
repli proposé explicitement au spectateur, jamais silencieux :
s'il refuse, rien n'est envoyé. En point d'accès
sans internet, seule la reconnaissance locale déjà installée
peut fonctionner. Sans volontaire, le sous-titre reste le
contexte en boucle.

C'est aussi, à notre connaissance, une plus-value inédite :
les spectateurs ne regardent plus seulement le vol, ils
contribuent en direct, par la parole captée autour du pilote,
à écrire le souvenir collectif de la session. Leurs phrases
deviennent les sous-titres de l'enregistrement, relisibles
avec la vidéo dans le lecteur intégré. Ce sont encore des
balbutiements, en best efforts : selon les navigateurs, le
bruit ambiant et la reconnaissance disponible, des phrases
peuvent manquer ou être approximatives, sans jamais dégrader
le direct. Il suit sa vidéo en suppression et en
rotation FIFO.

La barre de statut affiche aussi l'occupation de la carte SD en
pourcentage, icône dossier et base de données, verte sous 80 %,
orange de 80 à 91 %, rouge à partir de 92 % ; le panneau déplié
donne les gigaoctets libres et totaux. ON AIR ne paraît que
pendant un flux réel ou une démo en cours.

## Android connecté en USB plutôt qu'en Wi-Fi

### Idée

Relier le téléphone de l'opérateur à la carte par un câble USB,
et faire passer le réseau par ce câble plutôt que par le Wi-Fi :
partage de connexion USB côté Android, ou interface réseau USB
selon ce que le téléphone expose. Le flux de DJI Fly arriverait
alors par le fil, et l'unique radio 2,4 GHz de la carte resterait
entièrement aux spectateurs. C'est le pendant câblé du mode point
d'accès + client : moins de contention radio, adresse stable,
aucun mot de passe Wi-Fi à saisir côté pilote. Le Wi-Fi resterait
le repli si le câble est absent, trop court ou refusé par le
téléphone.

Points à mesurer avant tout engagement : alimentation et charge
du téléphone pendant le vol, tenue du câble sur la télécommande,
adresse obtenue des deux côtés, latence réelle comparée au
Wi-Fi, comportement au branchement et au débranchement en pleine
session, et ce que DJI Fly accepte comme adresse RTMP sur ce
réseau USB.

### ADB sans écran, seulement avec consentement

Une variante plus poussée utiliserait ADB, l'outil de débogage
Android, depuis la carte en mode sans écran : vérifier l'état du
téléphone, aider à l'association, éventuellement relire des
informations de session pour les sous-titres de contexte.
ADB donne un accès profond au téléphone ; il ne sera jamais
activé en silence.

- Première connexion : Android affiche une confirmation avec
  l'empreinte RSA de la clé de la carte. L'opérateur compare
  l'empreinte affichée sur le téléphone avec celle que
  l'administration de la carte présente, puis accepte ou refuse
  sur le téléphone. Sans cet accord explicite, rien ne se passe.
- Association enregistrée : si l'opérateur coche « toujours
  autoriser », Android mémorise la clé de la carte ; les
  branchements suivants sont alors reconnus sans nouvelle
  confirmation. Cette mémorisation se révoque côté téléphone
  (révocation des autorisations de débogage USB), et la carte
  doit proposer d'oublier sa propre clé pour repartir propre.
- Débogage sans fil : l'association par code à six chiffres
  qu'Android propose pour le Wi-Fi suit la même règle, code saisi
  par l'opérateur, jamais deviné ni contourné.
- Périmètre borné : commandes nommées et journalisées, lecture
  d'état seulement par défaut. Aucune installation d'application,
  aucun accès aux fichiers, contacts ou messages, aucun
  enregistrement d'écran ou de son par ADB. L'enregistrement du
  vol reste celui du flux reçu, avec son option sous-titres.
- Sécurité : le débogage USB activé rend le téléphone plus
  exposé à tout ordinateur branché ; l'administration doit le
  dire plainement, rappeler de le désactiver après la session si
  l'opérateur le souhaite, et ne jamais exiger ADB pour le
  fonctionnement de base. Le câble réseau seul, sans ADB, doit
  rester le mode simple et suffisant.

### État

Conception seulement, rien n'est implémenté. La première preuve
attendue est un essai câblé au calme : réseau USB établi,
adresse RTMP joignable depuis DJI Fly, latence comparée, charge
du téléphone observée, puis seulement la question ADB, avec la
confirmation d'empreinte vécue en vrai par l'opérateur.

## Liens wiki dans l'administration

Chaque bloc de fonctionnalité de l'administration porte désormais un
petit lien discret « Wiki » qui ouvre la page embarquée concernée,
lisible hors ligne sur la carte. Le lien ne quitte pas
l'administration : il bascule vers l'onglet Wiki et charge la page
demandée. Les blocs sans page dédiée pointent vers le mode d'emploi
organisateur, l'architecture, le dépannage ou cette page de
fonctionnalités à venir, selon le sujet.

## Ordre de réalisation proposé

1. Liens wiki dans l'administration : fait, à confirmer visuellement.
2. Profils batterie et protocole de calibration : d'abord mesurer,
   ensuite afficher une estimation.
3. Barre de statut : prototype désactivé par défaut, collecte en
   cache, mesure d'impact à 30 s, 1 min et temps réel borné.
4. Champs séparés adresse et clé du relais : livrés, test non
   public seulement si l'opérateur le souhaite.
5. Décision séparée sur une éventuelle clé du flux entrant.

---

*DJI et DJI Fly sont des marques de SZ DJI Technology Co., Ltd. droneviewer est un projet indépendant, sans affiliation avec SZ DJI Technology Co., Ltd., et n'est ni approuvé ni parrainé par elle.*
