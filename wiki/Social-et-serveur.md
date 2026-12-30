# Fonctionnalité sociale et droneviewer-server (conception)

Statut : serveur développé et testé localement dans `server/`,
onglet Social présent dans l'admin, rien n'est publié ni déployé.

> **Architecture contestée, à trancher.** Le serveur social
> actuel stocke des données personnelles dans une base SQLite.
> Ce choix est contesté par le porteur du projet : la cible est
> que tout passe par l'invitation du calendrier externe, sans
> persistance de données personnelles sur le serveur. Tant que
> cette architecture n'est pas tranchée, ne pas étendre la base
> SQLite ni présenter le social comme réglé ou prêt à publier.


## Idée

Un opérateur droneviewer peut, s'il le choisit explicitement,
publier une session de vol comme un **rendez-vous** : « je volerai
ici, à telle heure, venez assister au vol en vrai ». Il peut
l'anticiper, la préparer à l'avance ; les participants l'ajoutent
à leur agenda au format standard **iCalendar (.ics, RFC 5545)**
avec un **rappel préalable**, ou s'abonnent au calendrier complet
des sessions.

Ce n'est pas un réseau social : pas de compte, pas d'amis, pas de
fil, pas de messagerie. Un rendez-vous, un pseudo, un lieu, des
invités qui s'annoncent, et une notation croisée après la session.
Rien d'autre.

## Les deux pièces

- **Bloc « Social » dans l'admin**, en priorité basse : pseudo,
  date et heure du rendez-vous (vide = maintenant), durée, bouton
  « Publier mon invitation », bouton « Terminer », état. La position GPS est récupérée par le navigateur de
  l'opérateur au moment de la souscription (le téléphone qui ouvre
  l'admin), jamais en continu, jamais sans le geste explicite.
  Publier exige internet : Internet Gateway attachée en mode AP, ou
  mode client. Sans internet, le bloc explique pourquoi il est
  inactif.
- **droneviewer-server**, projet parallèle tout aussi ouvert,
  publié avec le projet : il reçoit les invitations, sert la page
  publique des sessions, expire les sessions terminées. Hébergement
  chez l’hébergeur choisi par l’opérateur. Le serveur est volontairement minuscule :
  pas de démon permanent, une application web classique
  (PHP ou Python + SQLite suffisent), déployable ailleurs en
  quelques minutes par quiconque veut héberger le sien. L'admin
  pointe vers l'URL du serveur choisie, comme pour la source de
  mise à jour : aucun serveur central obligatoire.

## Page publique des sessions

- Historique conservé, lecture paginée : les entrées ne pèsent
  rien, on ne purge pas.
- Sessions **à venir et en cours en couleur**, **passées et
  annulées en gris**.
- Chaque rendez-vous : pseudo, position, horaires, invités
  annoncés, notes moyennes, et lien « Ajouter à mon agenda »
  (.ics avec rappel 30 min par défaut).
- Aucun .ics en téléchargement public : l'invitation ne part que par email depuis l'adresse du projet. Ce n'est pas un simple fichier à importer : organisateur et spectateur reçoivent chacun une invitation iTIP `METHOD:REQUEST`, avec eux-mêmes en participant et `RSVP=TRUE`, à accepter ou refuser depuis leur agenda.
- Aucune donnée personnelle au-delà du pseudo choisi et de la
  position publiée volontairement.

## Avertissement, affiché avant toute publication

Texte à valider, affiché dans l'onglet Social, case à cocher
obligatoire avant le premier envoi :

> En publiant, votre pseudo et votre position deviennent publics :
> des spectateurs pourront venir vous rejoindre pour assister au
> vol, c'est le but. Comme toute rencontre avec des inconnus,
> volez dans un lieu dégagé et autorisé, jamais en zone urbanisée ni au-dessus du public, les spectateurs à vos côtés, et gardez un œil sur votre matériel.
> Vous publiez sous votre responsabilité ; les auteurs du projet
> ne sont pas responsables des rencontres qui en résultent.

## Garde-fous de conception

- **Opt-in explicite à chaque session**, jamais de publication
  automatique, jamais de position en continu.
- **Rendez-vous stable** : identifiant unique **UUIDv7**
  (horodatage + aléatoire, triable par création), qui sert d'UID
  iCalendar. Horaire déplacé = même rendez-vous mis à jour chez
  les participants (`SEQUENCE` incrémentée) ; annulation =
  `STATUS:CANCELLED`, pas une disparition silencieuse.
- **Notation croisée** : une fois la session commencée,
  l'organisateur note chaque invité, chaque invité note
  l'organisateur (1 à 5, commentaire optionnel sans lien). Une
  note par couple, modifiable. Sans compte, le jeton fait foi :
  signal de confiance léger, pas une identité vérifiée.
- **Précision au choix de l'opérateur** : coordonnées exactes, ou
  position approchée (rayon d'environ 500 m) pour inviter sans se
  désigner au mètre près. Le choix est explicite dans le formulaire.
- **Anti-abus côté serveur** : limitation de débit par adresse,
  pseudo filtré (longueur, caractères), pas de lien cliquable dans
  le pseudo, suppression manuelle possible par l'hébergeur.
- **Historique conservé** (sessions, invités, notes), aucun compte
  donc aucune donnée de compte à protéger ou à fuiter.
- Le serveur ne reçoit **jamais** le flux vidéo, ni l'accès à la
  carte droneviewer : une invitation, rien d'autre.

## Contribution à Drone-Spot

Case à cocher optionnelle dans l'onglet Social : « Contribuer à
[drone-spot.tech](https://www.drone-spot.tech/) », communauté qui
recense les spots de vol et la réglementation aérienne. Sans API
publique connue de leur côté, la contribution réaliste est un lien
guidé : ouvrir Drone-Spot sur la zone du vol pour y déclarer ou
consulter le spot, plutôt qu'un envoi automatisé dans leur base
sans leur accord. À confirmer avec eux si le projet avance.

## Email et notifications push

Email opérateur pour recevoir sa propre invitation iTIP à
accepter ou refuser, lien « Recevoir l'invitation » vers un
formulaire email spectateur, qui reçoit lui aussi son
invitation iTIP personnalisée (email stocké pour l'invitation et le retour
d'expérience, supprimé par la purge 30 jours après la fin ;
notification de téléchargement à l'organisateur
avec l'email du spectateur s'il a laissé le sien), et notifications push natives du
site (Web Push, abonnement après accord du navigateur, envoi si
clés VAPID et `pywebpush` sont configurés sur l'hébergeur).

## Retour d'expérience sur la session

Pas de notation des personnes : un retour sur la session prévue.
Après la session, l'organisateur reçoit un email avec lien
formulaire (formulaire externe si `feedback_form_url` configuré dans
`/admin`, sinon formulaire du serveur) et les choix : aucun
spectateur inscrit / des inscriptions mais lapin / tout le monde
était là et en a profité. Le spectateur inscrit reçoit aussi :
venu mais pas d'organisateur / super, j'ai découvert une
chouette activité.

La boîte email du projet (`project_email` dans `/admin`) est
l'organisateur qui reçoit les réponses Accepter/Refuser.
Avec un jeton API calendrier limité au calendrier et
l'identifiant du calendrier du projet réglés dans `/admin` du
serveur, chaque session est créée directement dans l'agenda
agenda externe du projet dès sa publication : un email iTIP envoyé à
la boîte du projet par elle-même ne suffit pas à y créer
l'événement. Organisateur et spectateurs inscrits sont
participants à confirmer et reçoivent l'invitation de l agenda externe
à accepter ou refuser ; inscription, déplacement et annulation
mettent à jour ou suppriment ce même événement en les
notifiant. Sans ces réglages, repli sur les invitations iTIP
par email (`METHOD:REQUEST`, `SEQUENCE` incrémentée au
déplacement, `METHOD:CANCEL` à l'annulation).

## Lieu exact

Le serveur doit donc forcément pouvoir envoyer des emails :
passerelle SMTP ou API mail HTTP, au choix de l'hébergeur.

Jamais affiché côté serveur, seulement le lieu nommé. Les
coordonnées exactes et liens carte ne voyagent que dans le
`.ics` envoyé par email au spectateur qui a donné son adresse.

## API

Détail complet dans `server/README.md`. En résumé :
`POST /api/sessions` (avec `starts_at` optionnel),
`POST /api/sessions/<id>/guests`,
`POST /api/sessions/<id>/ratings`,
`POST /api/sessions/<id>/heartbeat`,
`DELETE /api/sessions/<id>`, `GET /api/sessions` paginé, `GET /`.

## Décisions

- Le serveur vit dans le sous-répertoire `server/` du dépôt
  droneviewer : même licence, même processus de release.

## Questions ouvertes

- Précision par défaut : exacte comme demandé, ou approchée avec
  exacte en option consciente ?
- Durée par défaut et renouvellement automatique tant que le flux
  est actif ?
- Vignette de position : tuiles OpenStreetMap (dépendance externe,
  vie privée des visiteurs) ou carte statique générée côté serveur ?
- Langue de la page publique : français d'abord, comme le reste.


## Synchronisation Google Sheet et purge

À l'initiative de Google Sheet : un script Apps Script du
tableur (déclencheur horaire, `UrlFetchApp`) appelle
`GET /admin/export.json` avec le jeton admin en
`Authorization: Bearer`, écrit les sessions dans le tableur,
puis appelle `POST /admin/purge`. L'export minimise les données
personnelles : aucun email, coordonnées arrondies à environ
5 km, pseudos, lieu nommé, nombre d'inscrits et retours
seulement. La purge, pour les sessions terminées depuis plus de
30 jours, supprime emails organisateur et spectateurs, arrondit
les coordonnées en base et invalide les jetons. Côté front
public, les données personnelles sont déjà minimisées : lieu
nommé seulement, coordonnées exactes uniquement dans le `.ics`
envoyé par email.


## Confidentialité, RGPD et droit à l'image

Page publique `/confidentialite` servie par le serveur, liée
depuis la page des sessions et la page d'invitation. Elle décrit
ce que le serveur fait réellement : pseudo, lieu nommé,
coordonnées approximatives ou exactes selon le canal (exactes
uniquement dans le `.ics` envoyé par email au spectateur qui l'a
demandé, à l'organisateur et en copie à la boîte du projet si
configurée), email si laissé (invitation + retour d'expérience,
puis purge 30 jours après la fin), abonnement push anonyme sans
email, retours d'expérience, IP en mémoire une heure pour la
limitation de débit. Finalités, durées, destinataires
(hébergeur, passerelle mail, captcha si activé, tableur/
formulaire externe si configurés, en agrégats minimisés),
droits d'accès, de rectification et d'effacement via l'adresse
de contact du projet. Pas de revente, pas de publicité, pas de
liste de diffusion : le message exceptionnel part en push
uniquement.

Limites assumées : ce n'est pas une conformité juridique
certifiée. Avant la mise en service publique, compléter le
responsable du traitement et l'adresse de contact (la page
affiche automatiquement la boîte du projet `project_email`
quand elle est configurée dans `/admin`, sinon un « à
compléter » explicite), et faire relire la page.

Droit à l'image : la phrase « la scène peut être filmée ou
enregistrée pendant la session ; si vous ne souhaitez pas
apparaître, prévenez l'organisateur avant le vol » figure sur la
page d'invitation, dans l'email spectateur et dans le `.ics`.
Ton voulu : encourager les rencontres, pas la méfiance.

## Modération côté admin serveur

Dans `/admin` (jeton admin existant), section « Modération des
sessions » : les 50 sessions les plus récentes, pseudo, lieu
nommé, date et état seulement — ni email, ni coordonnées
exactes, ce n'est pas nécessaire pour modérer. Action
« Annuler / retirer » en POST authentifié avec confirmation
explicite à cocher : même effet que l'annulation par
l'organisateur (session marquée annulée, `SEQUENCE`
incrémentée, agendas des participants en `CANCELLED`, historique
conservé). Chaque retrait est journalisé dans la table
`admin_actions` (action, identifiant de session, date, sans
donnée personnelle). Sans authentification ou sans
confirmation, rien ne se passe.

## Sauvegarde de la base du serveur social

Bouton dans `/admin` : `GET /admin/sauvegarde.sqlite3`
(authentifié) télécharge une copie cohérente de la base via
l'API backup de sqlite3 — jamais une copie de fichier à chaud —
au nom daté `droneviewer-server-AAAAMMJJ-HHMMSS.sqlite3`. Le
téléchargement est journalisé dans `admin_actions`.

**La sauvegarde contient des données personnelles (emails,
coordonnées) et les réglages du serveur, secrets compris
(mots de passe SMTP, clés). La protéger comme un secret :
chiffrer avant tout envoi ou stockage hors de l'hébergeur, ne
jamais la publier ni la joindre à un dépôt.**

Procédure envisagée au déploiement (rien n'est configuré pour
l'instant, aucun cron réel) :

1. Tâche planifiée chez l'hébergeur (tâches
   planifiées / cron), par exemple quotidienne, qui appelle
   l'endpoint avec le jeton admin lu depuis un fichier de
   droits 600, jamais en clair dans la crontab :

   ```sh
   # Exemple à adapter au déploiement, pas installé.
   curl -fsS -H "Authorization: Bearer $(cat ~/.droneviewer-admin-token)" \
     https://<domaine-du-projet>/admin/sauvegarde.sqlite3 \
     -o ~/sauvegardes/droneviewer-server-$(date +%Y%m%d).sqlite3
   ```

2. Chiffrer la copie (par exemple `age` ou `gpg` vers la clé du
   propriétaire du projet), puis l'exporter vers la boîte du
   projet ou un kDrive, avec une rotation simple (garder par
   exemple 7 quotidiennes et 4 hebdomadaires, supprimer le
   reste). Ne pas envoyer la base en clair par email.
3. Vérifier de temps en temps qu'une sauvegarde s'ouvre :
   `sqlite3 sauvegarde.sqlite3 "PRAGMA integrity_check;"`
   doit répondre `ok`.

Restauration : arrêter le service chez l'hébergeur, déchiffrer
la sauvegarde, la placer au chemin `DRONEVIEWER_SERVER_DB`
(droits restreints, hors répertoire servi si possible),
redémarrer, puis vérifier la page publique et `/admin`. Les
sessions créées après la sauvegarde restaurée sont perdues :
c'est le prix d'une restauration, à annoncer aux utilisateurs
si le cas se présente.

## Annulation par l'agenda

L'adresse mail du projet est systématiquement invitée comme
participant facultatif à chaque rendez-vous et accepte
automatiquement l'invitation .ics. Quand l'opérateur refuse
ou annule l'invitation depuis son agenda, la réponse iTIP
(METHOD:CANCEL ou PARTSTAT=DECLINED) arrive dans la boîte du
projet ; droneviewer se désinscrit, passe la session en
annulée et notifie les participants inscrits ayant accepté :
« L'opérateur a annulé la session de drone. » Email
individuel et notification push. La relève IMAP de la boîte
relève de l'exploitation, le parseur iTIP est dans le serveur.


## Configuration personnelle (.env)

Les réglages personnels d'instance et les secrets de tous les
services — serveur social, SMTP, API mail, boîte du projet,
formulaire, agenda externe, captcha, Web Push VAPID,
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
