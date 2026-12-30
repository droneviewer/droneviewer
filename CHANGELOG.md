# Changelog

Format inspiré de [Keep a Changelog](https://keepachangelog.com/fr/),
versions en [semver](https://semver.org/lang/fr/) : `MAJEUR.MINEUR.CORRECTIF`.
Une version n'est publiée (tag + release GitHub) qu'après test sur la
carte de référence, plusieurs jours et itérations, dans les contextes
d'usage réels — voir le processus de release dans le wiki.

*DJI™ et DJI Fly™ sont des marques de SZ DJI Technology Co., Ltd. droneviewer est un projet indépendant, sans affiliation avec SZ DJI Technology Co., Ltd., et n'est ni approuvé ni parrainé par elle.*

## [Non publié]

### Ajouté
- Barre de statut : charge batterie estimée en pourcentage,
  préfixée ~, calibrée sur les mesures réelles selon la charge
  système et la capacité déclarée, intégrée sur l'échantillon
  analytics existant sans coût ajouté. Charge au branchement
  déclarable dans Admin Système Alimentation, estimation
  coupable sur secteur.
- Post-production 3D après les sous-titres : nuage de points
  coloré expérimental, reprenable, disque plafonné, progression
  et restitution Three.js en galerie d'administration.

### Corrigé
- Galerie d'administration : un échec du calcul 3D n'efface plus
  l'état de post-production des sous-titres de toutes les vidéos.

### Changé
- Présentation de l'administration harmonisée sur tous les
  onglets : mêmes panneaux, cartes, blocs repliables, titres,
  formulaires, boutons et tableaux.
- Sous-titres au format WebVTT (.vtt), lisibles directement par
  le lecteur intégré public et administration, piste du direct
  transmise au récepteur Cast standard. Transcription
  navigateur locale et privée d abord ; service du navigateur
  seulement en repli explicitement accepté.

### Corrigé
- Debug navigateur : les journaux copiés à la main étaient
  presque vides, même pendant la démo, car seuls le chargement
  de page et les erreurs étaient instrumentés. La connexion
  vidéo, la piste reçue, la lecture, la démo, les reconnexions
  et les statistiques média sont désormais journalisées selon
  la verbosité choisie.

### Ajouté
- Post-production 3D après les sous-titres : en silence complet,
  vidéos traitées une par une des plus anciennes aux plus
  récentes, passes reprenables après interruption, disque borné
  (chantier, modèle, plafond global et réserve), nuage de points
  PLY consultable en galerie d'administration avec Three.js
  embarqué hors ligne, barre de progression dédiée, validation,
  suppression pour recalcul et invalidation sans recalcul.
  Bouton de purge des sous-titres IA en icône bulle/cerveau barrée.
  Frontal photogrammétrique frugal : binaire C générique optimisé
  processeur/NEON (FAST multi-échelle, BRIEF binaire, Hamming),
  images 640×360 traitées une à une sans stockage du lot, paires
  décalées, focale jugée aux triangulations, rejet par
  reprojection, déduplication par voxel ; repli Python pur.
  GPU Mali-400 écarté faute de calcul général, profondeur IA
  monoculaire écartée à ce stade pour taille, RAM et relativité.
- Transcription locale de la bande-son d'origine des vidéos, en
  post-production et en silence complet : modèle français léger
  Vosk téléchargé une fois avec empreinte vérifiée, utilisé hors
  ligne sur la carte, phrases fusionnées dans le WebVTT.
  Priorités des enrichissements : bande-son d'origine,
  commentaires spectateurs, métadonnées, mentions des modèles
  d'IA d'image ; le contexte télétexte reste le fond.
- Modèle de scènes Places365 ResNet18 en post-production : maison,
  château, immeuble, village, forêt, champ, lac, montagne et autres
  paysages ajoutés aux sous-titres par les mêmes cycles, échantillonnés
  à des instants différents à chaque cycle. Poids CSAILVision sous
  CC BY, conversion ONNX épinglée et empreinte vérifiée, environ
  4 s par image mesurées sur la carte en priorité basse. Les vidéos
  déjà traitées repassent pour ce nouveau modèle seul. Arbres et
  buissons sont reconnus au niveau de la scène, pas isolément.
- Analyse d’image locale et post-production des vidéos de la
  galerie, cochée dans Enregistrement SD. File des vidéos anciennes
  et importées, travail quand la carte est libre ou à charge
  complète, en priorité basse ; mentions fusionnées
  dans le WebVTT, créé si absent. Listes déroulantes séparées :
  XS 320 seul retenu pour un direct rapide, S 320, XS 416 et S 416
  pour la post-production selon leur spécialité.
- Enregistrement **Debug** démarré et arrêté depuis l'onglet
  Système, verbosité **Essentiel / Détaillé / Très détaillé**
  à côté du bouton et applicable en cours de session. Le
  portail affiche seulement « Debug en cours » ; les
  navigateurs envoient leurs événements par lots Ajax à la
  carte, sans copier-coller. Services droneviewer, système et
  instantanés réseau (Wi-Fi, Bluetooth en nombres seulement, compteurs, résumé de sockets)
  sont réunis sur la même horloge dans une petite base SQLite
  éphémère en mémoire volatile, jamais sur la carte SD.
  Vue administration filtrée par source, niveau et recherche,
  marqueur d'instant T, téléchargements NDJSON et texte.
  Plafonds durs : 4 Mio, 20 000 événements,
  1 200 événements/min, arrêt automatique après 30 minutes,
  collecteur basse priorité mesuré. Aucune capture de paquets,
  sans IP, MAC, SSID, nom Bluetooth, secret, SDP ni candidat ICE.

### Sécurité et robustesse
- API et RTSP de go2rtc en boucle locale seulement (RTMP et
  WebRTC restent ouverts pour le drone et les spectateurs),
  protection CSRF par origine sur les POST admin, corps HTTP
  bornés, Range invalide en 416, état public réduit, confirmations
  avant arrêt, redémarrage, bascules et suppressions.
- Mise à jour : verrou, HTTPS et hôtes autorisés, téléchargement
  borné en flux, extraction qui refuse liens et fichiers spéciaux,
  rollback récursif complet, marqueur d'installation incomplète,
  contrôle de santé vidéo et HTTP après installation.

### Terrain et performance
- Watchdog nourri pendant les longues attentes réseau, scan Wi-Fi
  filtré par signal avant score, pas de scan complet Internet
  Gateway pendant un flux, baux dnsmasq en mémoire vive, caches
  admin, fichiers statiques servis en flux avec ETag, découverte
  Cast en cache, segments d'enregistrement orphelins nettoyés,
  relais et démo fermés en cas d'état incertain.

### Ajouté
- Wiki embarqué dans l'admin : boutons classés par intérêt
  opérationnel (modes d'emploi en premier), clic qui défile
  jusqu'au contenu, bouton permanent en bas d'écran pour revenir
  au menu, et rendu Markdown complet hors ligne (tableaux,
  images, listes, citations, code).
- Mode Wi-Fi **point d'accès + client** dans l'administration :
  spectateurs sur le Wi-Fi ouvert à adresse fixe pendant que la
  carte reste cliente d'une box connue, même canal radio, sans
  redistribution d'Internet. Le choix coché est le mode en cours,
  le démarrage est inchangé et le mode combiné n'y est jamais
  imposé. Bouton PWR, appui court : mode suivant du cycle
  client → point d'accès → point d'accès + client → client.
  LED : fixe en client, clignotante en point d'accès, trois
  éclats courts puis un long en boucle en mode combiné.
  Sans box connue attachée, l'administration recommande après un
  court délai, par une popup non bloquante, de basculer en point
  d'accès seul ; l'action est directe et la popup peut être fermée
  pour l'épisode en cours.

### Interface
- Administration : **Galerie** devient un sous-onglet de Direct et
  **Analytics** un sous-onglet de Système, avec retour exact après
  action. Galerie admin, page publique `/media` et Analytics
  partagent un style sombre en cartes, lisible sur téléphone.
- Glisser manuel SBS prioritaire sur les capteurs, Lentille −
  ne rallume plus une correction éteinte, menu masque compact en
  paysage bas, panneau Cast accessible (Échap, rafraîchir),
  copie des logs de debug honnête. Au démarrage SBS en HTTP, une
  petite mention dans chaque œil rappelle que HTTPS simplifie la
  navigation, le mot HTTPS étant le lien correspondant, puis
  s'efface ; en vue unique et mode client, une mention similaire
  rappelle que HTTPS simplifie le Cast.

### Modifié
- Admin alignée sur le style de la page kiosque : fond sombre,
  cartes arrondies, boutons pilule bleus, même palette.

### Ajouté
- Serveur social : page publique `/confidentialite` (données
  traitées, durées, droits, droit à l'image ; adresse de contact
  à compléter avant mise en service), modération des sessions
  dans `/admin` (annulation confirmée et journalisée, sans email
  ni coordonnées exactes affichés), sauvegarde cohérente de la
  base téléchargeable par l'admin (`/admin/sauvegarde.sqlite3`,
  API backup SQLite ; procédure d'export planifié et de
  restauration dans le wiki, aucun cron configuré).
- Bouton **Mise à jour** dans l'admin, à côté d'un champ **URL du
  dépôt source** éditable (dépôt GitHub en cible ; URL de manifeste
  de release acceptée pour tester le flux avant publication) :
  vérifie la dernière release, télécharge, vérifie le checksum
  quand il est publié,
  sauvegarde le code actuel, installe, redémarre les services,
  revient en arrière automatiquement en cas d'échec. Refusé pendant
  un flux. Configuration, réseaux connus et vidéos intacts.
- Versionnement du projet (`VERSION`, ce changelog), pipeline CI/CD
  complet : CI à chaque push/pull request, CD par tag de release
  (archive, checksum, notes), déploiement par le bouton de mise à
  jour, porte humaine de test terrain avant tout tag, gabarits de
  pull request et de retour d'expérience, Dependabot.

## [0.9.1] - 2026-12-21

### Modifié
- News : flux des derniers commits du dépôt GitHub à la place
  d'Helicomicro, lien « droneviewer server » en tête.
- Social : lieu de session plaçable à l'avance sur une vignette
  OpenStreetMap déplaçable (cible H fixe), email organisateur
  obligatoire, serveur par défaut et bouton « Enregistrer le
  serveur ».
- Page captive : image d'en-tête du projet ; DLNA « hors vol ».
- Mise à jour : l'image d'en-tête du portail est installée aussi.

## [0.9.0] - 2026-12-19

Première version préparée pour publication. Prototype validé sur
Banana Pi M2 Zero : portail captif AP ouvert, bascule client/AP au
bouton, Internet Gateway AP+client, RTMP DJI vers WebRTC sans
transcodage, vue SBS Cardboard, admin toujours disponible,
enregistrement SD et galeries, relais RTMP sortant avec audio
silencieux optionnel, mode démo, analytics, DLNA au calme, annonce
Bluetooth, page d'accueil grand public. Push RTMP depuis un vrai
drone DJI encore à valider en conditions réelles.
