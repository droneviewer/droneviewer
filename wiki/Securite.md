# Sécurité — modèle de menace assumé

## Le portail captif est ouvert, c'est voulu

Le point d'accès spectateurs est sans mot de passe et le
portail en HTTP : c'est la condition pour que des
accompagnants non techniciens voient la vidéo en quelques
secondes, sans compte ni application. Cette fragilité
apparente est assumée et nécessaire. Elle est bornée :

- le portail ne sert que la vidéo, la page d'accueil et les
  médias en lecture seule ;
- aucun transfert de trafic spectateur vers internet, pas de
  NAT, `ip_forward=0` : la passerelle internet sert la carte
  seule ;
- l'administration est protégée par mot de passe, toujours
  disponible pour l'opérateur, et le mot de passe Wi-Fi des
  réseaux connus n'est jamais réaffiché ;
- les secrets vivent dans des fichiers 600 root : réseaux
  connus, URL de relais, jeton social, configuration de mise
  à jour ;
- l'accès système recommandé est la clé SSH, sans saisie de
  mot de passe, dès la première installation ; l'authentification
  SSH par mot de passe reste autorisée, avertissement : c'est le
  même mot de passe que l'admin web, un seul secret partout,
  à choisir robuste. Changement dans l'admin, par Bluetooth ou
  par `passwd` en SSH : le même est posé partout, effet immédiat,
  hash seul, jamais en clair. La clé reste le garde-fou,
  utilisable sans mot de passe dans tous les cas ;
- la récupération du mot de passe admin est accessible depuis
  la partie publique du portail, sans compte, sans appui sur la
  carte : le bouton « Test Bluetooth » ouvre la fenêtre Bluetooth
  de 5 minutes. Rien à
  préparer à l'avance, association préalable non requise :
  d'abord « Test Bluetooth », la carte purge ses anciennes
  associations Bluetooth non connectées, candidat compris,
  qui peuvent bloquer l'envoi sans demande visible, puis
  demande elle-même l'association, l'opérateur accepte sur
  son téléphone. Un appareil connecté, partage Bluetooth
  Internet en cours ou appareil utile, n'est pas purgé.
  L'historique de scoring, nom et passé associé, est
  conservé. Puis fichier de
  test sans secret poussé par la
  carte vers le téléphone retenu, envoi réessayé pendant
  5 minutes, annulation possible. Si plusieurs téléphones sont
  possibles, le premier qui répond et accepte obtient le
  fichier. Un téléphone déjà associé à la carte par le passé,
  même désappairé depuis, au nom Bluetooth connu et cohérent,
  passe nettement devant les inconnus dans le choix du
  candidat et est sollicité directement à son adresse connue,
  même invisible au balayage ; un nom seul ne prouve rien,
  signal parmi d'autres. Pendant les réessais, la sélection
  est réévaluée à chaque tour, un appareil qui vient de
  s'associer prend la main, et un candidat sans service
  fichier est écarté. En mode point d'accès, le partage de
  connexion Internet de l'opérateur est exploité comme signal
  fort : nom du partage ou de la station égal au nom Bluetooth
  connu, passerelle voisine, ou partage actif et téléphone déjà
  associé. Si le partage vient d'un autre appareil, ce signal
  peut désigner ce dernier ; le test reçu et l'acceptation du
  fichier restent la confirmation. L'historique d'association et les noms
  restent locaux à la carte. L'opérateur, à l'initiative, est très probablement
  ce premier ; sinon il recommence, nouveau temporaire, ancien
  invalidé. 3 tests au plus par fenêtre.
  Seulement après ce
  test reçu sur son téléphone, et après un court délai anti
  double appui, l'opérateur demande l'envoi puis le confirme
  explicitement par une case à cocher et un second bouton :
  le premier appui ne génère et n'envoie rien. La confirmation
  est courte, liée à la fenêtre et à l'appareil confirmé, et
  à usage unique. La carte génère alors un temporaire robuste, alphabet sans
  caractères ambigus, usage unique, et pousse le fichier vers
  cet appareil confirmé, 2 envois au plus par fenêtre. Le
  temporaire n'est activé qu'après transfert Bluetooth confirmé
  complet, hash seul conservé, 10 minutes, cinq essais de
  connexion au plus ; échec ou refus = temporaire jeté, non
  activé. Il n'ouvre que le changement forcé, par une page dédiée
  sans Basic Auth, le navigateur pouvant garder l'ancien mot de
  passe en cache, puis il est refusé. Un ancien mot de passe
  renvoyé automatiquement ne brûle pas les cinq essais. La carte ne reçoit plus
  aucun fichier de récupération. Aucune MAC n'est saisie : le
  scoring local et auditable est un signal, pas une preuve, une
  MAC se falsifie et les téléphones en randomisent. Le risque
  est borné par la proximité directe, la courte fenêtre et la
  confirmation de l'appareil par le test reçu. Sans appui
  physique, toute personne à portée Bluetooth et sur la page
  peut déclencher un test, et si son appareil est le candidat
  confirmé et qu'elle accepte le fichier, recevoir le
  temporaire, qui ne sert qu'au changement forcé : c'est le
  prix assumé du parcours facile, à ne pas laisser traîner
  une carte allumée sans surveillance au milieu d'inconnus.
  L'association Bluetooth est acceptée automatiquement en
  permanence, sans code : la carte n'a ni écran ni clavier, et
  l'opérateur veut que ça marche du premier coup. Associer un
  téléphone ne donne accès à aucune donnée. Le seul profil
  connectable est un profil de présence HID dont le
  descripteur ne déclare aucune touche, aucun bouton et aucun
  axe : il maintient le lien authentifié d'un appareil déjà
  appairé, sans contacts, audio ni partage Internet, et
  n'envoie jamais de rapport spontané. Les fichiers de
  récupération sont poussés par la carte après confirmation
  par le test, jamais reçus. Le vrai envoi reste vérifié par
  Test Bluetooth avant, appareil confirmé et acceptation du
  fichier sur ce téléphone.
  Hors flux et hors récupération, une reconnexion automatique
  bornée peut rouvrir le lien d'un téléphone encore appairé,
  connu de l'historique local, au nom cohérent et annonçant le
  service fichier, invisible au balayage ou vu avec un signal
  suffisant :
  balayage court espacé de plusieurs minutes, un essai, attente
  croissante jusqu'à une heure après échecs. Elle n'envoie aucun
  fichier, n'ouvre aucune fenêtre et ne crée aucun temporaire ;
  le test reçu et la confirmation restent obligatoires pour le
  vrai envoi.
  iOS ne reçoit pas de fichier Bluetooth : secours SSH
  par clé ou téléphone Android.
  Réinitialisation SSH par clé déjà installée :
  `sudo droneviewer-set-password`, invite masquée deux fois,
  8 caractères minimum, même mot de passe admin et SSH, hash
  seul, effet immédiat, temporaire actif invalidé. Un `passwd`
  en SSH met aussi l'admin à jour, et un changement admin ou
  Bluetooth pose le même sur le compte système. Sans clé ni
  mot de passe, cette voie est fermée.

## Risques connus et acceptés

- **Écoute locale en mode point d'accès** : un spectateur
  malveillant connecté au point d'accès ouvert peut observer
  le trafic HTTP, y compris l'authentification de
  l'administration si l'opérateur l'ouvre depuis ce réseau.
  Parade terrain : administrer depuis le mode client ou
  changer le mot de passe après une session publique ;
  parade durable : certificat HTTPS du domaine du projet.
- **Mot de passe d'administration simple** : choix de
  l'opérateur, à renforcer dès que le HTTPS sera en place.
- **Médias publics en lecture seule** : galerie et DLNA sont
  visibles des connectés au point d'accès. Ne pas y laisser
  d'enregistrement sensible.
- **Mise à jour** : l'archive est vérifiée par somme de
  contrôle quand elle est publiée, l'extraction refuse les
  chemins dangereux, retour arrière automatique si la santé
  échoue. La confiance repose sur la source configurée par
  l'opérateur : ne renseigner que le dépôt officiel.
- **Serveur d'invitations** : jetons stockés hachés,
  coordonnées exactes uniquement dans l'invitation envoyée
  par email, lieu nommé seul en public, limitation de débit
  des créations, échappement HTML, en-têtes de sécurité,
  purge des emails et arrondi des coordonnées après 30 jours,
  message exceptionnel en push uniquement sans liste
  d'adresses, page `/confidentialite` décrivant les données
  traitées et le droit à l'image, modération admin des sessions
  (confirmation explicite, journal `admin_actions`, ni email ni
  coordonnées exactes affichés), sauvegarde cohérente de la base
  par l'API backup SQLite réservée à l'admin — elle contient
  données personnelles et secrets des réglages, donc à chiffrer
  avant tout export.
- **Délégation** : accès de l'assistant par sas chez le
  propriétaire, secrets jamais observés, journal daté,
  révocation à tout moment, rien d'irréversible sans accord.

## À renforcer, par priorité

1. HTTPS de l'administration avec le domaine du projet.
2. Mot de passe d'administration plus fort une fois le HTTPS
   en place.
3. Somme de contrôle épinglée du moteur vidéo téléchargé.
4. Relecture des en-têtes et du CSRF de l'administration du
   serveur avant déploiement public.

## CDN et WAF devant le serveur

Le serveur d'invitations public sera placé derrière un CDN
avec pare-feu applicatif, type Cloudflare en offre gratuite :
absorption des abus et des dénis de service, filtrage des
robots, cache de la page publique, TLS en façade. Le domaine
du projet pointera vers le CDN, qui relaiera vers
l'hébergeur ; l'origine ne doit pas être joignable
directement sans passer par le CDN quand l'hébergeur le
permet. Le captcha du formulaire d'invitation reste en place
en seconde ligne.

## Web Bluetooth et Puppeteer, écartés pour la récupération

Web Bluetooth parle au Bluetooth Low Energy en GATT depuis Chrome, en contexte sécurisé, avec sélection manuelle de l appareil. Il ne fait ni association Bluetooth classique, ni envoi de fichier OBEX Object Push vers le téléphone. Puppeteer automatise le sélecteur d appareils Chrome pour tester une application Web Bluetooth, avec un vrai appareil à portée. Utile un jour pour tester une fonction BLE, pas pour pousser le mot de passe temporaire, qui reste en Bluetooth classique côté carte.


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
