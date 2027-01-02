# Mode d'emploi organisateur / admin

## Un appareil pour piloter, un autre pour gérer

Pendant le vol, l'opérateur est concentré sur le pilotage et son
téléphone est déjà occupé par DJI Fly™. Il est donc recommandé de
dédier un autre appareil — tablette, second téléphone ou ordinateur
— à la gestion de droneviewer : portail, administration, réglages et
vérifications. Basculer entre DJI Fly et droneviewer sur le même
téléphone pendant le vol perturbe le pilotage et fait perdre le
retour vidéo au moment où l'on en a besoin.

Préparez les réglages avant le décollage. Si vous n'avez qu'un seul
appareil, réglez tout au sol et ne revenez à l'administration
qu'après l'atterrissage, sauf urgence.


## Vue opérateur simplifiée

Quand l'appareil de gestion a déjà une session d'administration
ouverte, la vue opérateur simplifiée démarre d'elle-même à
l'arrivée du flux du drone, en plein écran. La barre de statut
reste affichée. Les deux tiers de l'écran portent de grands
boutons icônes labellisés d'un texte court : enregistrer, portail
spectateurs, galerie, mode Wi-Fi, administration complète,
quitter la vue. Une poignée bien visible entre les boutons et
le QR code se glisse au doigt ou à la souris pour régler leur
proportion, surtout sur mobile ; le réglage est mémorisé sur
l'appareil. Le reste affiche un QR code que les
visiteurs flashent pour rejoindre le Wi-Fi ouvert droneviewer ;
ce n'est pas un lien URL, le portail captif prend ensuite le
relais.

Depuis l'administration détaillée, le bouton flottant
**Portail / Opérateur** en haut à droite offre les deux choix :
retour au **Portail** public ou affichage de cette vue avec
**Opérateur**, à tout moment. Dans la vue
simplifiée, le bouton flottant **Admin** au même emplacement
revient à l'administration détaillée, barre de statut inchangée.
Quitter la vue pendant un flux ne la rouvre pas avant la fin du
flux suivant.

## Les modes Wi-Fi

- **Au démarrage**, la carte cherche un réseau Wi-Fi connu (box) : trouvé,
  elle s'y connecte en cliente ; sinon elle émet son point d'accès ouvert
  `droneviewer` (192.168.4.1).
- **Administration, rubrique Mode Wi-Fi** : trois choix, **Client**,
  **Point d'accès** et **Point d'accès + client**. Le choix coché est
  toujours le mode en cours. Le mode combiné garde les spectateurs sur
  le Wi-Fi ouvert `droneviewer` pendant que la carte est aussi cliente
  d'une box connue, sur le même canal radio ; il facilite les tests
  sans faire changer les spectateurs de Wi-Fi. Il n'est jamais imposé
  au démarrage, dont la règle ci-dessus est inchangée.
- **Bouton PWR** de la carte : appui court = mode Wi-Fi suivant du
  cycle client → point d'accès → point d'accès + client → client,
  sans condition ; appui de 1 à 3 s = rien ; appui long (≥ 3 s) =
  arrêt propre. Le bouton RST est un reset matériel, ne pas y
  toucher.
- **LED** : fixe en mode client, clignotante en mode point d'accès,
  trois éclats courts puis un long en boucle en mode point
  d'accès + client.
- **Mode combiné sans box** : si aucune box connue n'est attachée
  après un court délai, l'administration affiche une recommandation
  non bloquante de basculer en point d'accès seul, car les recherches
  répétées peuvent perturber les spectateurs. Le bouton de la popup
  applique cette bascule ; « Rester en mode combiné » la ferme pour
  l'épisode en cours.
- **Bluetooth** : en début de session, l'annonce indique le mode et
  l'adresse, par exemple `droneviewer AP droneviewer 192.168.4.1`.

## Adresses utiles

| Usage | Adresse |
|---|---|
| Portail vidéo | `http://192.168.4.1/` en AP, sinon IP de la carte ou `droneviewer.local` |
| Administration | `/admin` sur la même adresse (ou port 8080, voir ci-dessous) |
| Galerie publique | `/media` |
| Flux DrVr (RTMP) | `rtmp://192.168.4.1:1935/DrVr` en AP, `rtmp://droneviewer.local:1935/DrVr` en client, à saisir en RTMP personnalisé dans l'application de vol, 720P recommandé |
| SSH | `ssh droneviewer@192.168.4.1` en AP |

Les liens affichés par le portail et l'administration suivent
l'adresse réellement appelée dans le navigateur, avec son
protocole et son port. Si vous arrivez par un autre nom ou une
autre adresse de la carte, les liens du portail, de
l'administration, de la récupération et du masque gardent ce
même nom, au lieu de revenir au nom déduit du réseau local.
En point d'accès, l'adresse fixe des spectateurs reste
`192.168.4.1`.

## Qualité vidéo dans l'application de vol : 720P ou 1080P

Dans l'écran de diffusion RTMP personnalisée de l'application de vol,
le choix **720P / 1080P** mérite attention, ainsi que le débit qui
l'accompagne. Sur un drone dont le retour vidéo est en 720p, le
1080P n'apporte pas de détail supplémentaire : l'image est agrandie,
mais chaque spectateur doit décoder une image plus grande. Le
**720P est donc le réglage recommandé**, avec le débit le plus bas
qui reste agréable à regarder.

Le parcours dans DJI Fly est le suivant :

1. Dans **Transmission**, ouvrir **Plateformes de diffusion en direct**.

   ![DJI Fly, onglet Transmission et entrée Plateformes de diffusion en direct](images/dji-fly-transmission.jpg)

2. Choisir **RTMP**.

   ![DJI Fly, choix de la plateforme RTMP](images/dji-fly-plateformes-rtmp.jpg)

3. Saisir l'adresse du flux, laisser la clé de diffusion vide, puis
   choisir la définition et le débit avant de démarrer. La capture
   montre l'adresse en mode client et le réglage 1080P / Haute
   qualité du premier essai réel ; en point d'accès, l'adresse est
   `rtmp://192.168.4.1:1935/DrVr`, et le réglage recommandé reste
   **720P avec un débit modéré**.

   ![DJI Fly, paramètres RTMP, adresse DrVr, choix 1080P ou 720P et débit](images/dji-fly-parametres-rtmp.jpg)

Ce qui charge le réseau, c'est d'abord le **débit** du flux. Lors du
premier essai réel du 24 décembre 2026, le flux reçu en 1920×1080
représentait environ **5,2 Mbit/s** en moyenne, bande son comprise.
À débit égal, passer de 720P à 1080P change peu la bande passante,
mais si le 1080P s'accompagne d'un débit plus élevé, toutes les
conséquences ci-dessous augmentent en proportion.

- **Réseau local et nombre de spectateurs** : chaque spectateur
  reçoit sa propre copie du flux. En point d'accès, l'unique radio
  de la carte porte en même temps la réception du téléphone pilote
  et l'émission vers chaque spectateur, sur le même canal. À
  5,2 Mbit/s, trois spectateurs représentent déjà environ
  5,2 Mbit/s en réception plus 15,6 Mbit/s en émission, avant les
  retransmissions Wi-Fi. Réduire le débit, par exemple vers
  2 à 3 Mbit/s en 720P, laisse donc de la place à davantage de
  spectateurs et réduit le risque de délai ou de saccades.
- **Relais vers un service Internet** : renvoyer le flux vers un
  service Internet consomme le débit du flux en données montantes,
  en continu. À 5,2 Mbit/s, comptez environ **2,3 Go par heure** ;
  à 2,5 Mbit/s, environ **1,1 Go par heure**. C'est la connexion
  qui sert de sortie Internet qui paie cette consommation.
- **Nécessité d'une Internet Gateway (IG)** : en mode point
  d'accès seul, la carte n'a pas d'accès Internet, donc le relais
  vers un service Internet est impossible sans Internet Gateway,
  par exemple le partage de connexion du téléphone pilote. Dans ce
  cas, la radio porte en plus ce trafic de relais, et la
  consommation de données est celle du forfait du téléphone qui
  partage sa connexion. En mode client d'une box, ou en mode point
  d'accès + client attaché à une box, la sortie Internet passe par
  la box et l'Internet Gateway n'est pas nécessaire pour ce relais.

En résumé : **720P, débit modéré, et relais Internet seulement si
une sortie Internet est réellement disponible** — box en mode
client ou combiné, Internet Gateway en point d'accès terrain.

## Les moments

- **Point d'accès (AP)** : le rush, l'action, le grand moment. Sur le
  terrain, spectateurs connectés, flux en cours. L'admin y montre
  d'abord l'opérationnel, en peu de clics et peu de scroll : textes
  courts, l'opérateur a mieux à faire que lire.
- **Client d'un réseau connu** : le moment plus calme, au chaud,
  moins de stress. C'est là qu'on prend le temps de réfléchir aux
  réglages, de mettre à jour, de préparer la prochaine sortie.
- **Point d'accès + client** : les spectateurs restent sur le Wi-Fi
  `droneviewer` à l'adresse fixe 192.168.4.1 pendant que la carte
  garde son adresse sur le réseau connu pour l'administration, le
  Cast et Internet. Une seule radio impose le même canal ; un
  changement de canal peut couper brièvement les spectateurs, et
  Internet n'est jamais redistribué au point d'accès.

L'admin s'adapte à ces moments : rubriques ouvertes, refermées
et ordonnées selon le mode, du plus utile au moins nécessaire.

## Administration

L'admin, protégée par mot de passe, reste disponible pendant la diffusion.
Le bouton « Portail », en haut à droite au même emplacement que le bouton
« Organisateur » du portail, ramène à la partie publique ; symétriquement,
le bouton « Organisateur » ouvre l'admin. En bas à droite, le bouton
« ↑ Haut » apparaît après défilement et ramène en haut de la page.
En haut, le « Now playing » dit d'un coup d'œil ce qui se passe : source du
flux, débit, spectateurs, mode Wi-Fi, Internet Gateway, enregistreur,
relais. Un globe indique l'accès Internet, avec la température météo quand
elle est connue.

![Administration pendant un flux de test, Now playing](images/admin-now-playing.jpg)

*Administration pendant un flux de test généré ; adresses et nom du réseau client masqués.*

La barre de statut, plaquée en haut de l'écran, se déplie au doigt pour libeller processeur, mémoire, charge, carte SD, diffusion, Bluetooth, Wi-Fi et batterie. Dans l'administration seulement, toucher une tuile dépliée ouvre l'onglet et déplie le bloc correspondant ; dans le portail public, les tuiles restent informatives. Le bloc **Alimentation** de l'onglet Système déclare la capacité de la batterie externe en mAh, 5 000 par défaut ; l'alimentation USB depuis une tablette ou un ordinateur viendra ultérieurement. En mode client ou point d'accès + client, la barre affiche le SSID auquel la carte est attachée, à côté de l'icône Wi-Fi ; la tuile dépliée nomme aussi le SSID du point d'accès émis, selon le mode en cours. ON AIR n'y paraît que pendant un flux ou une démo ; la batterie affiche un pourcentage estimé, préfixé ~, depuis la charge déclarée au branchement dans le bloc Alimentation ; enregistrer ce bloc relance l'estimation, et la décocher sur secteur la coupe.

![Barre de statut dépliée pendant un flux de test](images/barre-statut-depliee.jpg)

Six onglets : **Direct**, **Météo**, **Social**, **News**, **Wiki**,
**Système**. Direct, le premier, ne contient que le cœur —
streaming, multimédia, portail : Now playing, relais,
enregistrement, démo, mode Wi-Fi, Wi-Fi connus / Internet Gateway,
DLNA. Son sous-onglet **Galerie** liste les vidéos enregistrées en cartes lisibles, avec lecture, téléchargement et suppression. Tout le très système vit dans l'onglet Système, à
droite : bloc **Réseau** listant en liens cliquables toutes les adresses IP disponibles de la carte, point d'accès, cliente Wi-Fi, Internet Gateway, Bluetooth, USB, Ethernet ou autre interface, mise à jour et retour en arrière, moteur vidéo, services
techniques, accès à l'administration (port 8080, mot de
passe, récupération), redémarrage / arrêt. La rubrique Moteur vidéo
y donne l'adresse du flux **DrVr** — droneviewer, côté masque VR —
à saisir en RTMP personnalisé dans l'application de vol :
`rtmp://192.168.4.1:1935/DrVr` en point d'accès,
`rtmp://droneviewer.local:1935/DrVr` en client. C'est la seule
adresse à utiliser, l'ancien chemin n'est plus accepté. Une pastille sur le bouton
Système signale des commits en attente, sans polluer l'onglet Direct ;
le compteur détaillé reste dans le titre de la rubrique Mise à jour. À l'ouverture de l'administration, ce compteur est actualisé en sous-requête après l'affichage de la page, afin de ne pas ralentir son ouverture. Les trois sous-onglets de Système tiennent sur une seule ligne : l'icône circuit intégré vert ouvre le panneau principal, suivie d'**Analytics** et de **Debug**. Le sous-onglet **Analytics** intègre le tableau de bord de diagnostic : CPU, température, réseau, débit WebRTC et sessions. La page publique `/media` présente les mêmes vidéos en cartes, en lecture et téléchargement seulement.

![Galerie de l’administration, segment de test avec sous-titres](images/galerie-admin.jpg)

*Galerie de l’administration : lecture, téléchargement de la vidéo et de ses sous-titres .vtt, suppression du segment fermé.*

L’enregistrement SD est décoché par défaut. Le cocher active d’office les sous-titres WebVTT pour chaque segment. Les sous-titres sont placés en bas de l’image, centrés, dans le direct comme dans les galeries.

La **post-production** a son bloc repliable dédié, juste
après **Enregistrement SD**.

Le principe est simple : **la post-production remplace la veille**.
Quand la carte n’a aucune activité, son temps libre sert à enrichir
les sous-titres, y compris avec les modèles les plus lents et les
plus consommateurs. Elle transcrit d’abord, sur la carte même,
la **bande-son d’origine** de chaque vidéo qui en porte une, en
français, avec le modèle léger Vosk téléchargé une fois puis
utilisé hors ligne : aucune voix ne part sur le réseau. Les
phrases reconnues avec assez de confiance rejoignent le fichier
WebVTT de la vidéo ; sans piste audio ou sans parole sûre, rien
n’est inventé. La case du bloc permet de couper cette
transcription. Vérifiée sur un enregistrement réel le 30 décembre 2026, la transcription est approximative, avec des mots parfois déformés, mais acceptable pour suivre la bande-son. Quand plusieurs enrichissements se recouvrent,
la priorité est : **bande-son d’origine, commentaires des
spectateurs, métadonnées, mentions des modèles d’IA d’image**.
Les pages de contexte télétexte restent le fond qui remplit les
silences et s’efface devant tout le reste. Dès qu’une activité apparaît, elle se suspend ;
l’accès à l’administration reste prioritaire et préservé. Elle passe sur toutes les vidéos de la
galerie, anciennes et importées comprises, y compris celles sans
sous-titres, avec les modèles cochés dans le bloc, tous cochés par défaut.
Uniquement quand la carte n’a aucune activité, par exemple la nuit,
sans flux, spectateur, portail, administration ni surchauffe, un service en
priorité basse échantillonne quelques images de chaque vidéo et y
cherche tout ce que ses modèles savent remarquer : les 80 classes
d'objets COCO des modèles PP-PicoDet et les 365 classes de scènes
Places365, sans liste de mots clés restrictive. Les seuils de score
et la confirmation sur images voisines restent les garde-fous contre
le bruit. Les
mentions retenues, par exemple « [image : un chien, une voiture] »,
sont fusionnées dans le fichier WebVTT de la vidéo, créé s'il
n'existait pas, sans écraser les phrases transcrites par les
spectateurs et sans effacer ce qu'un autre modèle avait trouvé.
L'administration est toujours prioritaire : dès qu'elle est
ouverte ou utilisée, l'analyse est suspendue immédiatement et ne
reprend qu'après le délai de silence réglé dans le bloc. Toute activité la met aussi en pause : flux, enregistrement, relais, démo, spectateur, portail, charge externe ou carte chaude ; elle reprendra plus tard sans perdre
les images déjà échantillonnées.

Le travail avance par cycles complets : un cycle, pour une vidéo,
c'est le passage de chaque modèle coché. Le cycle suivant
échantillonne les images à d'autres instants, entre ceux du cycle
précédent, pour regarder ce qui avait pu passer entre deux images.
Après le nombre réglé de cycles complets consécutifs sans aucun
changement des sous-titres, quatre par défaut, la vidéo est
considérée comme traitée et ne fait plus partie des cycles
suivants. Si un cycle modifie les sous-titres, le
compteur repart à zéro. Au plus tard après trois fois ce nombre
de cycles, douze par défaut, la vidéo sort aussi des cycles :
échantillonner toujours plus fin finit par trouver une nouveauté,
vraie ou fausse, et elle ne doit pas rester en file indéfiniment.
Chaque mention image est courte : quatre secondes au plus, trois
étiquettes au plus, une seule à la fois, puis deux secondes de
silence avant la suivante. Les cycles décalés retrouvent souvent
la même scène ; leurs doublons sont fusionnés au lieu de se
superposer et de couvrir l'image. Elle dit ce qui a été vu à cet
instant, pas sur toute la vidéo. Avion, bus,
train et bateau, facilement confondus avec des toits ou des
routes en vue aérienne, exigent un score élevé confirmé sur
deux images voisines. Une nouvelle vidéo entre au premier cycle,
même si les anciennes en sont déjà plus loin. L'état des cycles est
conservé sur la carte, donc un arrêt brutal ne fait pas repartir le
travail de zéro. Dans la galerie de l'administration, chaque vidéo
porte son indicateur de complétude : pourcentage vers l'état
traitée, cycle en cours, modèles terminés dans ce cycle et cycles
sans changement. Seule une vidéo traitée affiche 100 % ; si un
cycle enrichit encore les sous-titres, le pourcentage peut reculer.
Quand un modèle de post-production détecte un sujet confirmé,
la zone correspondante est capturée en JPEG dans la vidéo
d’origine, avec du contexte autour du sujet. Les captures vont
dans un répertoire du même nom que le fichier sous-titres,
sans son extension : pour `drone-….mp4` et `drone-….vtt`,
le répertoire est `drone-…`.
Chaque image est nommée par l’instant dans la vidéo, en secondes,
puis le modèle et le sujet, par exemple
`000012.000s-picodet-s-320-une-personne-1.jpg`. Pour une scène
Places365, la capture est le recadrage central que le modèle a vu.
Les captures suivent la vidéo en suppression et en rotation FIFO.
Toutes les détections confirmées alimentent un registre par vidéo,
puis une sélection globale unique arbitre les vignettes : couverture
par tranches de dix secondes d'abord, diversité des étiquettes et des
modèles ensuite, score en départage, budget global borné. Chaque vidéo
reçoit le premier modèle avant qu'une seule enchaîne tous les siens,
et une vidéo traitée avant l'arrivée des captures reçoit un cycle de
rattrapage unique : toutes les vidéos ont leurs popups, pas seulement
celles forcées à la main. Dans la galerie de l'administration, le bouton
icône bulle/cerveau barrée d'une vidéo retire toutes les mentions image de
ses sous-titres, ses captures et son état de cycles, en gardant la
parole transcrite : la post-production repart de zéro pour elle.
Pendant la lecture dans les galeries publique et d’administration, chaque capture apparaît en popup éphémère au moment où le sujet a été détecté, avec son libellé et son instant, puis disparaît seule après quelques secondes. Un retour en arrière dans la vidéo la rejoue.
Quand les sous-titres sont totalement traités, bande-son comprise, et qu'aucune tâche de sous-titres ne reste en file, la même veille utile passe au **modèle 3D** si la case du bloc Post-production est cochée. Les vidéos sont traitées une par une, des plus anciennes aux plus récentes, en passes successives : extraction des images les plus nettes autour de chaque instant visé, points caractéristiques XFeat, appariements, géométrie par paires et pistes multi-vues, densification par profondeur ancrée, fusion et export. Chaque sous-étape est conservée sur la carte : une sortie de veille, un arrêt brutal ou un redémarrage reprend là où le calcul en était, sans reprendre depuis le début. La patience est assumée, le calcul peut être long et reste en priorité basse, administration toujours prioritaire. Le nombre d'images est calculé depuis la durée du flux vidéo, pas celle du conteneur : une bande-son plus longue que l'image ne demande pas d'images au-delà de la fin du flux, et un chantier déjà commencé dans ce cas est ramené aux images existantes sans perdre les points déjà calculés, environ 3,2 images par seconde : 384 images et de l'ordre de six heures pour une vidéo de deux minutes, proportionnellement plus pour une vidéo plus longue, avec des bornes de garde-fou disque et mémoire. Les paires gardent des bases temporelles d'environ 1,25 s et 2,5 s pour préserver la parallaxe, le chantier est plafonné et le modèle à 60 000 points et 4 Mio.

Le disque est maîtrisé : un seul chantier à la fois, répertoire de travail plafonné, images traitées une à une et supprimées dès leurs points extraits, modèle final plafonné, plafond global pour tous les modèles et réserve d'espace libre vérifiée avant chaque passe. Le frontal principal est XFeat, petit réseau appris de points et descripteurs (Apache-2.0) exécuté par ONNX Runtime déjà présent, post-traitement et appariements cosinus en C optimisé NEON ; si le modèle est indisponible, le frontal FAST/BRIEF puis un repli Python pur prennent le relais. La focale est lue dans les métadonnées quand elle y est, sinon jugée aux triangulations ; les paires quasi stationnaires sont rejetées faute de parallaxe, les appariements sont chaînés en pistes multi-vues et un ajustement épars alterne recalage des paires et moyenne robuste des pistes pour limiter la dérive d'échelle. Enfin MiDaS v2.1 Small (MIT) densifie quelques images clés : sa profondeur inverse relative est ancrée sur les points réellement triangulés, et la densification est sautée si l'ancrage est faible, pour ne pas inventer de relief. Le GPU Mali-400, OpenGL ES 2.0 sans calcul général, ne peut pas faire cette géométrie. Les modèles IA sont téléchargés une fois, taille et empreinte vérifiées. Le résultat stocké est un nuage de points coloré au format PLY ; la page de restitution en dérive dans le navigateur un maillage de surface coloré, sans recalcul sur la carte, et les boutons **Nuage de points** et **Modèle 3D** affichent l'un, l'autre ou les deux : une vidéo sans parallaxe, stationnaire ou en rotation pure, donne un modèle pauvre ou échoue proprement. Dans la galerie de l'administration, chaque vidéo porte une seconde barre de progression pour le modèle 3D, une case **Calculer le modèle 3D pour cette vidéo** cochée par défaut — la décocher désactive le calcul pour cette seule vidéo dès la passe suivante, sans supprimer modèle ni chantier déjà calculés, et la recocher la remet en file à son rang d'ancienneté — et, quand il existe, un lien **Modèle 3D** vers sa restitution Three.js embarquée, utilisable hors ligne : glisser pour tourner, zoom à la molette, au pincement à deux doigts ou avec les boutons + et −. Le menu de restitution permet de **valider** le modèle, de le **supprimer en vue d'un recalcul**, ou de l'**invalider** : le fichier 3D est alors supprimé et ne sera pas recalculé. Un modèle validé n'est jamais recalculé. Le bouton de purge des sous-titres IA est l'icône bulle de sous-titres et cerveau-circuit barrés ; à côté, quand un modèle 3D existe, l'icône cube barré le supprime en vue d'un recalcul, après confirmation ; une décision 3D explicite, validé ou invalidé, survit à cette purge.

Le bloc règle aussi la finesse
d'échantillonnage, le silence complet avant reprise, la température
et la charge externe maximales, et permet de
relancer tous les cycles, y compris les vidéos traitées.

Dans **Enregistrement SD**, la case d'enrichissement par IA locale
ne concerne que le **live** : elle utilise un modèle léger et
rapide pendant le vol, en priorité moindre que les spectateurs, et
dépose ses mentions dans la même file que la transcription
spectateur. La liste des modèles live concernés est dans ce même
bloc : **PP-PicoDet-XS 320** le plus léger, **S 320** l'équilibré
et **XS 416** pour les petits sujets. Cette case ne commande pas
la post-production, qui garde son bloc et son réglage propres.
Dans ce bloc, les modèles des cycles se cochent un par un, tous
cochés par défaut : les trois modèles live ci-dessus, plus
**S 416** le plus précis mais plus lent et **Places365 ResNet18**
pour les scènes du paysage, le plus lent des cinq : environ quatre
secondes par image mesurées sur la carte en priorité basse, donc
réservés à la post-production. Un cycle ne fait passer que les
modèles cochés ; décocher tous les modèles conserve la sélection
précédente. Quand un nouveau modèle rejoint le catalogue, les
vidéos déjà traitées repassent un cycle pour ce modèle seul, sans
refaire les anciens.
Les modèles PP-PicoDet officiels PaddlePaddle/PaddleDetection
(licence Apache-2.0) sont téléchargés une fois depuis la source
officielle avec empreinte SHA-256 vérifiée, puis utilisés hors
ligne. Places365 est le modèle de scènes du projet CSAILVision
(MIT CSAIL) : poids sous licence CC BY, conversion ONNX documentée,
révision épinglée et empreinte vérifiée, puis usage hors ligne.
Attribution : B. Zhou et al., « Places: A 10 Million Image Database
for Scene Recognition », IEEE Transactions on Pattern Analysis and
Machine Intelligence, 2017, et la page du projet Places365. Les
arbres et buissons n’ont pas de classe propre : ils sont reconnus au
niveau de la scène, forêt, verger, parc ou jardin, pas isolément.
Vu d’un drone, les petits sujets en vue plongeante peuvent aussi
échapper aux modèles. Aucune personne n’est identifiée, la mention
dit seulement « une personne ».

L’onglet **Météo** réunit les restrictions de vol à vérifier sur la source officielle et l’indice K planétaire, qui signale une précision GPS possiblement dégradée à partir de 5.

![Indice K planétaire dans l’onglet Météo](images/meteo-indice-k.jpg)

*Indice K dans l’onglet Météo ; capture recadrée sans carte ni position.*

L'onglet **Wiki** est la documentation embarquée, lisible hors ligne : les modes d'emploi d'abord, un toucher sur un bouton amène directement au contenu de la page, et le bouton « ↑ Menu wiki » en bas d'écran ramène aux boutons.

Dans Direct, les rubriques s'ouvrent ou se referment toutes seules selon
que la carte est en point d'accès ou connectée à un réseau connu : on ne
voit d'abord que l'utile du moment. Toucher un titre ouvre ou referme la
rubrique. En point d'accès, le streaming live d'abord : relais,
enregistrement, bascule, Internet Gateway, DLNA, démo. En client, le
multimédia d'abord : enregistrement, démo, relais, DLNA, bascule,
réseaux. La rubrique Mise à jour, dans Système, est repliée par défaut
dans les deux modes ; son titre montre le nombre de commits en attente
par rapport au code réellement installé sur la carte, pas seulement à
la dernière release ; le bouton vers l'onglet News et le point sur
Système n'apparaissent que s'il y a au moins un commit en attente,
et le bouton **Mettre à jour** est grisé quand le code est à jour.
Après une mise à jour réussie, la recherche est relancée
automatiquement et le titre affiche explicitement « 0 commit en
attente · code à jour » quand il ne reste rien à installer. Le
retour en arrière est dedans.

### Mise à jour, en détail

Rien n'est automatique : la carte ne se met à jour que sur le bouton
**Mettre à jour** de la rubrique Mise à jour (onglet Système), carte
connectée à internet, et c'est refusé pendant un flux. Le bouton
**Vérifier les mises à jour** ne fait que comparer et relit le
compteur sans attendre l’expiration du cache. Le champ de
réglage de l'URL du dépôt source, sous ces boutons, ne sert qu'à
pointer vers un autre dépôt ou un manifeste de release.

Ensuite, dans l'ordre : s'il y a des commits en attente sur `main`
par rapport au code installé, la carte tire l'archive du commit
`main` le plus récent (correctifs déployés entre deux releases
compris, jamais de retour à une release plus ancienne que le code
en place) ; sinon elle tire la dernière release publiée du dépôt
source. Si l'archive de release et son fichier `.sha256` sont
publiés, le checksum SHA-256 est vérifié avant toute installation
(un checksum différent refuse la mise à jour ; sans checksum publié,
l'archive source GitHub est utilisée et l'absence de checksum est
signalée dans l'état affiché). Le code Python téléchargé est
contrôlé syntaxiquement avant de toucher à l'installation.

Juste avant d'installer, sauvegarde locale légère du code actuel sur
la carte, dans
`/var/lib/droneviewer/backup-<version-installée>-<AAAAMMJJ-HHMMSS>/`
(par exemple `backup-0.9.0-20261221-010954`) : elle contient `app/`
(copie de `/usr/local/lib/droneviewer`), `portal/` (assets du
portail), `version` et, s'il existe, `installed-commit`. Code
seulement, pas les données. Rotation : les deux dernières copies
sont conservées (`DV_UPDATE_BACKUP_KEEP=2` dans
`droneviewer.conf`), les plus anciennes de ces dossiers `backup-*`
sont effacées ; rien d'autre dans `/var/lib/droneviewer` n'est
touché par cette rotation.

L'installation ne touche que le code applicatif
(`/usr/local/lib/droneviewer`, assets portail et dashboard
analytics, `droneviewer-set-password`, fichier de version).
Configuration, secrets, réseaux Wi-Fi connus, enregistrements vidéo
et données analytics restent intacts. Unités systemd et paquets
système sont hors périmètre : ils passent par le playbook Ansible ou
le script d'installation. Les services redémarrent, leur santé est
contrôlée, et en cas d'échec la carte revient automatiquement à la
copie locale ci-dessus puis redémarre ; si même ce retour échoue, la
copie reste sur la carte au chemin indiqué. Le retour en arrière sur
un commit précédent, dans la même rubrique, suit les mêmes
garde-fous : sauvegarde avant, contrôle de santé, retour si échec,
refusé pendant un flux.

Chaque bouton d'action affiche « En cours… », puis la page revient
exactement où elle était — même onglet, même rubrique, même position —
avec un bandeau de résultat horodaté, succès ou échec. Pas de retour en
haut de page, pas de double envoi.

Dans la rubrique « Accès à l'administration », dans l'onglet
Système, une case « Exposer aussi l'admin sur le port 8080 », cochée par
défaut : l'admin répond alors aussi en direct sur ce port depuis le
réseau local ou le point d'accès, protégée par son mot de passe.
Décochée, elle n'écoute qu'en local sur la carte et reste accessible
par `/admin` sur le portail. Le choix persiste et survit aux mises à
jour ; le service admin redémarre quelques secondes à l'enregistrement.

Sous-onglet « Debug », onglet Système : l'enregistrement n'est jamais démarré par défaut, seulement à la demande de l'administrateur. Choisissez la verbosité à côté du bouton, puis **Démarrer l'enregistrement**. Le portail spectateur affiche seulement « Debug en cours », sans bouton à toucher ni copier-coller : chaque navigateur envoie automatiquement ses événements à la carte par petits lots Ajax. En parallèle, la carte enregistre sur la même horloge les journaux des services droneviewer, les avertissements système et des instantanés réseau, Bluetooth et système. **Marquer l'instant T** pose un repère commun ; la vue peut ensuite être filtrée par source, niveau ou recherche, ou limitée autour de T. **Arrêter l'enregistrement** termine la session ; le journal se lit, s'actualise, se télécharge en NDJSON ou en texte, ou s'efface dans le même sous-onglet. La verbosité peut aussi être appliquée pendant l'enregistrement.

![Portail spectateur pendant un flux de test, avec Debug en cours et ON AIR](images/portail-flux-test-debug.jpg)

*Côté spectateur, pendant un flux de test généré : seul l'indicateur « Debug en cours » paraît, sans bouton à toucher.*

- **Essentiel** : navigateurs (page, carte, démo, connexion vidéo, piste, lecture, erreurs), erreurs et avertissements des services et du système, instantanés toutes les 30 secondes.
- **Détaillé** : ajoute transitions WebRTC/ICE, événements vidéo fins, SBS/plein écran, statistiques média toutes les 15 secondes, journaux d'information des services et instantanés au même rythme.
- **Très détaillé** : ajoute chaque tentative de connexion, signalisation, instantanés vidéo, média, système et réseau toutes les 5 secondes, ports locaux en écoute et informations système.

Le réseau n'est jamais capturé en paquets : seuls le mode, le canal, le signal, le nombre de stations, l'état Bluetooth et les nombres d'appareils connectés ou appairés, les compteurs d'interface et un résumé des sockets sont relevés, sans nom ni adresse Bluetooth. Le journal vit dans une petite base SQLite éphémère en mémoire volatile, jamais sur la carte SD. Plafonds durs : 4 Mio, 20 000 événements, 1 200 événements par minute toutes sources, arrêt automatique après 30 minutes, conservation limitée après arrêt, rotation des événements anciens, effacement au nouveau départ ou au redémarrage. Le collecteur tourne en priorité basse, avec des lectures courtes et mesurées, pour ne pas perturber le flux. Il ne contient ni adresse IP, ni adresse MAC, ni SSID, ni nom Bluetooth, ni mot de passe, ni jeton, ni SDP, ni candidat ICE, ni nom de fichier de démo, ni nom d'écran Cast. Au démarrage, seule une minute de contexte des journaux système et services est reprise ; les événements navigateurs antérieurs ne sont pas transmis.

Dans la même rubrique, sous-section repliée « Se déconnecter de
l'admin », bouton « Déconnecter de l'admin » : retour immédiat au portail
public, et le mot de passe est redemandé au prochain retour
dans l'administration. Le même bouton est aussi dans le bloc
« Système — redémarrage / arrêt ».

Mot de passe oublié : rien à préparer à l'avance. En terrain,
depuis la partie publique du portail, bouton « Organisateur » en
coin, puis « Récupération mot de passe » : à côté de la carte,
aucun appui sur la carte, écran Bluetooth du téléphone ouvert,
bouton « Test Bluetooth », qui ouvre lui-même la fenêtre Bluetooth.
La partie récupération Bluetooth est la même en publique et
dans l'admin : mêmes boutons, états et sablier.
Pas besoin d'avoir associé le téléphone avant : au début de la
séquence, la carte purge ses anciennes associations Bluetooth
non connectées, qui peuvent bloquer sans rien montrer, puis
demande elle-même l'association, acceptez sur le téléphone
(la carte s'annonce « droneviewer » en entier dans la recherche
Bluetooth ; le mode et l'adresse restent dans son alias
classique). Un appareil connecté, par exemple un partage
Bluetooth Internet en cours, n'est pas purgé. Puis elle pousse un fichier de test sans secret,
`droneviewer-test-transfert.html` — test de transfert
seulement, aucun mot de passe dedans, avec les liens
cliquables et les IP comme le fichier temporaire — vers le téléphone
retenu et réessaie pendant 5 minutes : acceptez le fichier,
sans réappuyer. Le bouton d'envoi du mot de passe temporaire
reste grisé tant que ce test n'a pas réussi, transfert
confirmé, puis encore quelques secondes pour éviter un double
appui ; il devient actif ensuite, et se regrise en cas
d'annulation ou d'expiration. Le premier appui sur ce bouton
n'envoie encore rien : il affiche une confirmation explicite.
Cochez « Je veux recevoir un nouveau mot de passe temporaire
sur cet appareil », puis « Confirmer l'envoi du mot de passe
temporaire », seulement si c'est bien ce que vous voulez.
L'accès aux contacts ou à la SIM côté téléphone n'est pas
requis pour recevoir ce fichier : ce sont d'autres profils
Bluetooth, sans rapport avec l'envoi de fichier. Le
2026-12-21, ils avaient été activés à 22 h 43 et les envois
échouaient encore ensuite ; la réussite de 22 h 46 a suivi la
correction de l'envoi côté carte, en direct vers le service
fichier du téléphone. Ne les activez pas pour la récupération.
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

Si vous désassociez droneviewer sur le téléphone mais que la
carte le croit encore appairé, le premier envoi peut être
refusé avant tout transfert, sans demande d'association :
association résiduelle, cas réel du 2026-12-21 à 23 h 58.
La carte oublie alors son ancienne association, redemande
l'association au même téléphone et réessaie le fichier dans
le même sablier, sans s'élargir aux appareils inconnus ;
l'historique qui fait reconnaître votre téléphone est
conservé. Écran Bluetooth ouvert, acceptez la nouvelle
demande puis le fichier.

Côté Android, après l'association, le bouton « Connecter »
de droneviewer a un effet : la carte expose un profil de
présence Bluetooth, de type HID, en classe manette : c'est
l'icône générique de périphérique d'entrée affichée par
Android. Son descripteur est celui d'une manette standard,
mais la carte n'émet jamais aucun rapport : elle ne peut
donc ni taper, ni cliquer, ni déplacer quoi que ce soit sur
le téléphone. Il sert seulement à maintenir le lien
authentifié, pour réduire les manipulations et afficher un
vrai signal Bluetooth dans la barre de statut. Les profils
téléphone, contacts, SIM, audio et partage Internet restent
désactivés côté carte : n'autorisez pas l'accès aux contacts
pour droneviewer, il n'en a pas besoin. L'envoi de fichier
reste initié par la carte pendant la récupération.
Si chaque appui sur « Connecter » redemande un appairage
sans connecter, l'ancienne association est désynchronisée :
oubliez droneviewer dans les réglages Bluetooth du téléphone,
puis associez-le à nouveau depuis la recherche Bluetooth et
acceptez les demandes. Ne réactivez pas l'accès aux contacts.

Hors flux et hors récupération, la carte peut aussi rouvrir
d'elle-même la connexion Bluetooth d'un téléphone déjà associé,
encore appairé, connu de son historique local et annonçant le
service d'envoi de fichier, par le profil de présence
ci-dessus. Un téléphone appairé invisible au
balayage, cas fréquent sous Android, peut être sollicité
une fois à son adresse connue ; vu trop loin, il est écarté. Cela réduit les manipulations et permet d'afficher un
vrai signal dans la barre de statut, sans rien envoyer : aucun
fichier, aucune fenêtre de récupération, aucun mot de passe.
Le balayage est court et espacé de plusieurs minutes, un seul
essai de connexion est fait, puis l'attente grandit après les
échecs, jusqu'à une heure. Un appareil inconnu, désappairé,
vu trop loin, au nom incohérent ou sans service fichier n'est
jamais sollicité ainsi.

Le choix du téléphone repose sur un score interne, jamais
affiché à l'écran terrain : passé associé, nom cohérent,
fréquence et récence, visibilité, partage annoncé ou actif.
Pour un téléphone opérateur établi sur cette carte, la
référence interne est 185 ; le 2026-12-21, le téléphone de
l'opérateur était à 179, soit 97 % de cette référence, loin
devant les inconnus. Ce score classe seulement les
candidats, le premier qui répond et accepte obtient le
fichier en cas d'égalité.

Seulement si le test est arrivé sur votre téléphone, bouton
« Envoyer le mot de passe temporaire à cet appareil », puis
confirmation explicite avec case à cocher : la carte
génère alors un temporaire robuste, groupes lisibles sans caractères
ambigus, et pousse `droneviewer-recuperation.html` vers ce téléphone
confirmé, association demandée par la carte si besoin et envoi
réessayé pendant 5 minutes. Acceptez le fichier. C'est un unique fichier HTML léger, tout
intégré, style inline, aucune ressource externe,
ouverture hors ligne sur le téléphone. Le mot de passe, seul
en gros bloc sélectionnable, se copie manuellement : le bouton
copier, non fonctionnel sous Chrome Android, a été retiré.
Sous le mot de passe, le fichier
rappelle de le changer immédiatement dans l'admin, de
supprimer le fichier, de désappairer l'appareil ensuite, et
donne le mode en cours, AP ou Client, les URL portail et admin
cliquables, admin direct par le port 8080 quand il est exposé,
l'adresse du flux DrVr seule sur sa ligne dans un bloc
sélectionnable, l'IP de la carte, et, si le partage de connexion
Internet via Bluetooth du téléphone est actif, l'IP du
téléphone passerelle et celle de la carte sur ce partage. Le temporaire n'est actif
qu'après transfert confirmé complet, 10 minutes, usage unique,
cinq essais de connexion au plus ; échec ou refus de transfert =
temporaire jeté, non activé, pas de doute de réception.
Ouvrez le lien « Changer le mot de passe » du fichier, collez le
temporaire, choisissez le nouveau : page dédiée sans connexion
préalable, car le navigateur peut garder l'ancien mot de passe en
cache et ne jamais proposer la saisie du temporaire. Le temporaire
est ensuite refusé. Supprimez le fichier reçu.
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
enregistrement SD (quota, rotation FIFO, go2rtc seulement ; un segment
apparaît dans la galerie à sa fermeture, à la fin du segment ou dès
l'arrêt du flux ; case « Sous-titres WebVTT (.vtt) » pour un fichier de
contexte du même nom, à télécharger dans la galerie), relais RTMP
sortant YouTube / Facebook (adresse du serveur et clé de diffusion
saisies séparément, clé jamais réaffichée, case « piste audio
silencieuse (YouTube) »), boutons
démarrer/arrêter des services, mode démo en bas de page, analytics de
dépannage.

![Administration](images/admin.png)
*Administration (maquette fidèle au code, données simulées, SSID masqués).*

![Page analytics de dépannage avec courbes système, réseau, clients et sessions, données simulées](images/analytics.png)
*Analytics de dépannage : CPU, température, réseau, débit WebRTC et sessions sur une même timeline, données simulées.*

![Analytics pendant un test de charge réel](images/analytics-reel.jpg)

*Analytics pendant un test de charge : processeur et température, puis débit réseau, avec les périodes de flux actif en vert.*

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

---

*DJI et DJI Fly sont des marques de SZ DJI Technology Co., Ltd. droneviewer est un projet indépendant, sans affiliation avec SZ DJI Technology Co., Ltd., et n'est ni approuvé ni parrainé par elle.*
