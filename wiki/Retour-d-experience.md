# Retour d’expérience

Ce document raconte ce qui a été appris en construisant droneviewer, pour
permettre de reproduire la démarche — notamment en « vibe coding » avec un
assistant IA — sans redécouvrir chaque piège. Il ne contient ni identifiants,
ni réseaux personnels, ni secrets.

> Projet personnel partagé tel quel : aucun support, aucune maintenance,
> aucune garantie, aucune responsabilité. Voir le README principal.

## Ce qui a marché

- **Ne jamais transcoder sur la carte.** Recevoir le H.264 en RTMP et le
  ressortir en WebRTC tel quel tient sur une carte à 512 Mio de RAM, avec
  une latence faible. go2rtc s’est révélé léger et rapide à servir une image
  à un spectateur qui arrive en cours de flux, grâce à son cache d’images
  clés. MediaMTX est une alternative crédible, mais il a refusé en WebRTC
  un flux H.264 contenant des B-frames pendant les simulations. Au premier
  test DJI™ réel, il ne démarrait même pas : chiffrement HTTP local laissé
  implicite, il cherchait `auto.crt` dans le répertoire courant protégé
  par systemd. La configuration rendue désactive donc explicitement ce
  chiffrement local pour API, RTSP, RTMP, HLS et WebRTC, et le portail
  relaie WHEP vers le moteur choisi. MediaMTX reste un test comparatif
  du direct, pendant que go2rtc porte enregistrement, relais, démo et Cast.
- **SBS côté spectateur.** Un seul flux décodé, dessiné deux fois dans le
  même canvas, recadrage « cover » centré sur le centre de l’image source :
  les deux yeux sont synchrones par construction, sans coût côté carte.
- **Services natifs plutôt que conteneurs.** systemd, Python en bibliothèque
  standard pour le portail, l’administration, l’enregistreur, le relais, la
  démo, les analytics et même un petit serveur DLNA maison : l’ensemble
  reste léger et inspectable sur la carte.
- **Machine à états Wi-Fi simple.** Au démarrage : si un réseau connu est
  visible, la carte s’y connecte en client ; sinon elle émet son point
  d’accès. Ensuite, un appui court sur le bouton physique bascule de mode,
  sans conditions cachées. Les règles compliquées — délais, forçages
  temporaires, verrous — ont créé plus de confusion qu’elles n’en ont résolu.
- **Internet Gateway opportuniste.** En mode point d’accès, la carte peut en
  plus s’attacher au partage de connexion du téléphone (AP+client
  simultanés, même canal) pour avoir Internet elle-même — relais sortant,
  météo, mises à jour — sans redistribuer cette connexion aux spectateurs.
- **Itérer en direct sur la vraie carte**, après un premier boot prudent,
  plutôt que reconstruire une image à chaque correction. En contrepartie :
  cloner la carte SD dès que l’essentiel est validé, car l’image initiale ne
  contient plus les correctifs.
- **Mesurer avant de conclure.** Plusieurs « évidences » se sont révélées
  fausses une fois les octets, les timestamps et les journaux regardés.

## Pièges rencontrés et leçons

### CORS : la vidéo invisible alors que tout semble marcher

Le portail était servi sur le port 80, le point d’entrée WebRTC (WHEP) sur
un autre port. Pour le navigateur, ce sont deux origines différentes : la
requête qui négocie la vidéo exige alors des en-têtes CORS, absents par
défaut. Résultat : flux reçu par la carte, aucun spectateur accroché, page
vide.

Leçon : servir la négociation WebRTC **en même origine** que le portail, par
un reverse proxy local (`/api/webrtc`), plutôt qu’ouvrir CORS à toutes les
origines. Même vigilance pour l’administration servie sous `/admin` :
redirections et requêtes relatives doivent être vérifiées depuis les deux
points d’entrée.

### Processus Wi-Fi fantômes après bascule

Après une bascule client → point d’accès, d’anciens processus
`wpa_supplicant` et `dhcpcd` daemonisés survivaient et gardaient
l’association à l’ancien réseau. L’état affiché disait « Internet Gateway
attachée », la radio disait le contraire, et le téléphone ne voyait aucun
client.

Leçon : à chaque bascule, tuer explicitement les processus réseau orphelins,
exiger une association au SSID exact attendu, purger les adresses avant de
demander un bail DHCP frais, et ne jamais annoncer une adresse link-local
(`169.254.x.x`) comme si c’était l’adresse de la carte. Un état affiché doit
être recoupé avec la radio réelle (`iw dev`), pas seulement avec les
variables du programme.

### B-frames et saccades : le fichier n’est pas le flux

Une vidéo de drone convertie en 720p, fluide dans VLC, devenait
insupportable une fois poussée en RTMP vers le portail : secousses, saccades
à chaque image clé. Le réseau n’était pas en cause, ni la carte.

Causes cumulées, démêlées par essais successifs :

- images clés énormes (environ 300 Ko) envoyées en rafale, saturant le
  chemin Wi-Fi/WebRTC toutes les deux secondes ;
- **B-frames**, qui réordonnent les images et que le temps réel WebRTC
  déteste, alors qu’un lecteur de fichier s’en moque ;
- débit et tampon VBV pensés pour l’archivage, pas pour le direct.

Réglage de référence obtenu, « très convenable et regardable » : 720p,
30 images/s à rythme constant, **zéro B-frame**, environ 2,5 Mbit/s, GOP de
2 secondes, slices uniques. Exemple générique :

```bash
ffmpeg -i entree.mp4 -an \
  -vf "scale=1280:720:flags=lanczos,fps=30" -fps_mode cfr \
  -c:v libx264 -preset veryfast -profile:v high -level 3.1 \
  -pix_fmt yuv420p -bf 0 \
  -b:v 2500k -maxrate 2500k -bufsize 2500k \
  -g 60 -keyint_min 60 -sc_threshold 0 \
  -x264-params "sliced-threads=0" \
  -movflags +faststart sortie-720p.mp4
```

Leçon : un vrai flux de drone temps réel naît sans B-frames ; un fichier de
test doit imiter le flux, pas l’archive. Et le gain se joue à la création du
fichier, pas à l’envoi.

### Intra-refresh : image noire parfaite

Pour étaler les images clés, l’intra-refresh semblait idéal. Résultat :
écran noir dans le navigateur, même en navigation privée, alors que VLC
lisait le fichier sans peine. Sans vraie image clé complète, un spectateur
WebRTC qui arrive en cours de flux ne peut jamais commencer à décoder.

Leçon : en diffusion temps réel, il faut des images clés complètes et
régulières. Tout encodage « malin » doit être validé par un spectateur qui
arrive en retard, pas seulement par un lecteur qui lit depuis le début.

### Bourrage CBR et slices : noir aussi

Un autre essai, débit strictement constant avec bourrage (`nal-hrd=cbr`) et
réglage `zerolatency`, produisait un flux décodable par les outils, images
clés présentes, mais noir dans le navigateur : paquets quasi dupliqués et
slices multiples par image, signature de ces réglages.

Leçon : « décodable par ffmpeg/VLC » ne prouve pas « décodable par le
décodeur WebRTC d’un navigateur ». Tester tôt, dans le navigateur cible,
avec un spectateur tardif.

### Funnel / reverse proxy public : la page passe, pas la vidéo

Exposer le portail via un tunnel HTTPS public sert
bien la page et la galerie, mais pas la vidéo : WebRTC transporte les médias
en UDP direct, avec des adresses locales comme candidates, injoignables
depuis Internet.

Leçon : pour partager hors réseau local, il faut HLS (latence de plusieurs
secondes), un serveur TURN, ou un VPN partagé avec les spectateurs. Et
réfléchir avant d’exposer publiquement une administration protégée par un
mot de passe simple : la facilité d’exposition n’est pas une raison de le
faire.

### apt : la question de configuration dans un terminal fermé

Une mise à jour système lancée le soir est restée bloquée des heures sur une
question de fichier de configuration modifié, dans un terminal fermé. Le
redémarrage était refusé par l’inhibiteur APT, à juste titre.

Leçon : ne jamais forcer un redémarrage pendant qu’APT travaille. Regarder
le processus, le journal d’APT, puis terminer proprement en conservant ses
configurations (`--force-confold`) si c’est le choix voulu. Et décider en
conscience de sa politique de mise à jour : les failles sont découvertes en
continu, attendre indéfiniment n’est pas neutre non plus.

### Élaguer une image casse des services discrets

L’image système avait été allégée agressivement. Conséquence tardive :
Avahi (mDNS, `droneviewer.local`) échouait depuis le premier boot —
utilisateur système et politique D-Bus absents — sans que ce soit visible au
quotidien, la box locale résolvant le nom à sa place.

Leçon : chaque service annoncé doit être vérifié actif après boot, pas
seulement installé. Un nom qui « marche chez soi » peut marcher pour de
mauvaises raisons et échouer sur le terrain.

### Autres leçons courtes

- Le mini-navigateur de portail captif d’Android est limité et bloque
  souvent WebRTC et le plein écran : servir une page d’accueil légère qui
  envoie vers le vrai navigateur, avec un mode d’emploi grand public et un
  QR code de partage du Wi-Fi.
- Un certificat auto-signé pour une adresse IP locale produit un écran
  rouge effrayant pour le public. En local, un encadré clair expliquant
  l’avertissement HTTP vaut mieux.
- Le mode démo ne doit être ni enregistré ni relayé comme un vrai flux :
  sinon la galerie se remplit toute seule et le relais public peut partir
  sans pilote. Il doit aussi relire les enregistrements de la galerie :
  ce sont des MP4 fragmentés, dont les échantillons sont décrits par les
  fragments `moof`, et non par les tables classiques du `moov`, qui sont
  alors vides.
- La LED doit dire le mode sans sortir un téléphone. Règle finale, après
  usage réel : fixe = cliente d’un réseau connu, clignotante = point
  d’accès actif. Un appareil d’usage occasionnel doit rester lisible sans
  mode d’emploi.
- Les analytics de dépannage valent de l’or le jour où « ça ne marche pas »,
  à condition d’être légères, locales et sans secrets.

## Reproduire en vibe coding

### Point de départ à donner à l’assistant

Décrivez l’intention et les contraintes, pas une solution toute faite.
Exemple générique, à adapter :

> Je veux transformer une petite carte Linux [modèle, RAM, Wi-Fi] en portail
> vidéo éphémère. Un drone [modèle] pousse son retour caméra en RTMP via
> [application]. Les accompagnants se connectent à un point d’accès Wi-Fi
> ouvert émis par la carte et voient la vidéo dans leur navigateur, sans
> application ni mot de passe. Contraintes : latence minimale, aucun
> transcodage sur la carte, vue plein écran et SBS centrée pour masque type
> Cardboard, bascule simple entre point d’accès et client Wi-Fi, usage
> occasionnel. Propose une architecture légère, dis ce que tu écartes et
> pourquoi, puis avançons par étapes testables sur la vraie carte.

### Questions qui font gagner du temps

- « Quelles sont les caractéristiques exactes du flux source : résolution,
  débit, GOP, B-frames, audio ? Comment les mesurer plutôt que les supposer ? »
- « Qu’est-ce qui doit se passer quand un spectateur arrive en cours de flux ? »
- « Comment la carte annonce-t-elle son adresse dans chaque mode, sans
  réservation DHCP ni configuration du réseau d’accueil ? »
- « Que se passe-t-il si le réseau connu disparaît, si le flux s’arrête, si
  la carte SD est pleine, si l’alimentation coupe ? »
- « Quels services tournent pendant la diffusion, lesquels hors vol, et
  pourquoi ? »
- « Comment vérifier, par une mesure, que ce que tu affirmes marche sur la
  vraie carte ? »

### Méthode qui a fonctionné

1. **Simuler d’abord** avec une vidéo libre et un flux synthétique, pour
   comparer les moteurs vidéo et mesurer latence et mémoire — en sachant
   qu’une simulation ne valide ni la radio, ni la thermique, ni le GPIO.
2. **Préparer une première image** ou une première installation, avec un
   seul utilisateur, des clés SSH, et aucun secret personnel dans les
   artefacts partageables.
3. **Premier boot prudent**, puis itérations en direct sur la carte, une
   correction à la fois, journal à l’appui.
4. **Tester les cas réels d’usage** : spectateur tardif, navigateur mobile,
   portail captif, bascule de mode pendant un flux, disparition du réseau.
5. **Cloner la carte SD** dès que l’essentiel est validé, et noter les
   réglages qui marchent — notamment l’encodage vidéo de référence.
6. **Écrire le retour d’expérience** au fur et à mesure, y compris les
   impasses. C’est ce qui rend la reproduction suivante plus rapide.

### Garde-fous

- Ne donnez à l’assistant ni mots de passe, ni clés privées, ni clés de
  stream. Les secrets vivent dans des fichiers de configuration protégés,
  jamais dans le code, les journaux ou les dépôts.
- Exigez des mesures, pas des affirmations : « montre-moi le journal, le
  débit, les octets reçus, l’état de la radio ».
- Méfiez-vous des réglages « optimaux » copiés d’un autre contexte : radio,
  encodage et navigateur ont chacun leurs pièges, démontrés ci-dessus.
- Gardez la main sur les décisions d’exposition : point d’accès ouvert,
  administration, accès distant. L’assistant propose, vous disposez.

## Professionnalisation et simulation de reproduction

Une fois le prototype validé sur le terrain, le projet a été durci :
versionnement sémantique, changelog, CI à chaque modification, release
automatique sur tag, bouton de mise à jour dans l'administration avec
checksum, sauvegarde et retour arrière, licences MIT (code) et CC BY 4.0
(documentation). La règle qui ne change pas : **aucune release sans
plusieurs jours de test sur la vraie carte**, dans les contextes réels.
Voir [Processus de release](Processus-de-release).

Avant publication, les deux voies d'installation ont été rejouées de zéro
dans un Debian armhf émulé (qemu-arm, chroot), puis une image disque
assemblée depuis le système installé. Résultats : installation complète
par Ansible et par scripting, portail et administration répondant en
HTTP, authentification vérifiée, mise à jour simulée de bout en bout
(checksum, sauvegarde, installation), flux RTMP synthétique 720p30 reçu
et ressorti en H.264 sans réencodage.

La simulation a surtout trouvé des bugs qu'aucune relecture n'avait vus :

- **Nom d'asset go2rtc.** Pour un processeur armv7l, le binaire publié
  s'appelle `go2rtc_linux_arm`, pas `go2rtc_linux_armv7` : les deux
  installateurs téléchargeaient un 404. Leçon : vérifier les noms
  d'assets réels de chaque architecture, pas les deviner.
- **Fuseau horaire hors-ligne.** `timedatectl` exige systemd en PID 1 ;
  dans un chroot de construction d'image, il échoue (Ansible) ou est
  silencieusement ignoré (scripting). Le lien `/etc/localtime` plus
  `/etc/timezone` donnent le même résultat partout.
- **Unité bouton jamais activée** côté Ansible : le fichier d'unité
  était créé, mais aucun `enable` ne le lançait au boot. Leçon :
  comparer les deux voies d'installation service par service.
- **Serveur SSH absent** de la liste de paquets : sur un OS minimal, la
  reproduction n'aurait eu ni SSH ni moyen de définir le mot de passe
  d'administration. Et l'unité de régénération des clés d'hôte SSH
  n'était pas activée : pensez à retirer `/etc/ssh/ssh_host_*` avant de
  cloner une image, sinon toutes les copies partagent les mêmes clés.
- **Archive de release trop bavarde.** Hors dépôt git, le script
  d'archive embarquait les fichiers locaux de configuration, secrets
  possibles compris. Leçon : exclure explicitement tout ce qui est
  local à l'utilisateur, et vérifier le contenu de l'archive produite.

Limites assumées de l'exercice : l'émulation ne valide ni la radio
Wi-Fi (point d'accès et client simultanés, bascules, coupures), ni le
Bluetooth, ni le bouton/LED GPIO, ni la thermique, ni le flux réel du
drone, ni le démarrage systemd complet. Une image assemblée en
simulation n'est pas une image bootable validée : bootloader, noyau et
firmware radio restent à éprouver sur la vraie carte.

## Mise à jour qui échoue en silence (24 décembre 2026)

Le bouton Mettre à jour a échoué plusieurs fois de suite sans que le
compteur de commits en attente retombe : l'updater déduisait la racine
du dépôt extrait de `roles/app/files` en remontant quatre niveaux au
lieu de trois, donc il cherchait `wiki/Home.md` à côté de l'archive
au lieu de dedans, échouait après avoir déjà copié le code, puis
revenait proprement en arrière. Le retour en arrière a fait son
travail, la carte n'a jamais été cassée, mais le message d'échec
n'était visible que dans le journal. Leçons : vérifier la présence de
tous les fichiers attendus avant la moindre copie, et tester
l'installation complète sur une arborescence simulée fidèle au dépôt,
pas seulement les fonctions isolées.

## Boucle vertueuse

Si cette expérience vous a fait gagner du temps, partagez la vôtre :
matériel, OS, architecture retenue, mesures, pièges nouveaux, réglages
validés. Le projet n’a ni support ni maintenance ; sa seule dynamique
possible est celle des retours d’expérience de celles et ceux qui le
reproduisent.

---

*DJI et DJI Fly sont des marques de SZ DJI Technology Co., Ltd. droneviewer est un projet indépendant, sans affiliation avec SZ DJI Technology Co., Ltd., et n'est ni approuvé ni parrainé par elle.*
