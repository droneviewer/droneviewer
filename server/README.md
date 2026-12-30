# droneviewer-server


> **Architecture contestée, à trancher.** Le serveur social
> actuel stocke des données personnelles dans une base SQLite.
> Ce choix est contesté par le porteur du projet : la cible est
> que tout passe par l'invitation du calendrier kSuite, sans
> persistance de données personnelles sur le serveur. Tant que
> cette architecture n'est pas tranchée, ne pas étendre la base
> SQLite ni présenter le social comme réglé ou prêt à publier.

Serveur de rendez-vous de vol de la fonctionnalité sociale
droneviewer : les opérateurs publient volontairement une session
(pseudo, position, horaires) comme un rendez-vous, à l'avance ou
au dernier moment. Organisateur et spectateurs reçoivent une invitation
d'agenda iTIP (`METHOD:REQUEST`, participant explicite,
`RSVP=TRUE`) à accepter ou refuser, avec rappel ; les
spectateurs s'annoncent comme invités, et après la session
organisateur et invités se notent mutuellement. L'historique est
conservé : les entrées ne pèsent rien.

Identifiant de session : UUIDv7 (RFC 9562), horodatage + aléatoire,
unique sans coordination, triable par création. Il sert d'UID
iCalendar : un horaire déplacé met à jour le même rendez-vous
chez les participants (`SEQUENCE` incrémentée), une annulation le
passe en `STATUS:CANCELLED`.

**Statut : développé et testé localement, dépôt de code publié
(github.com/droneviewer/droneviewer), serveur non déployé.**
Conception complète dans la page wiki « Social et serveur » du
projet. Ce serveur vit dans le sous-répertoire `server/` du dépôt
droneviewer : même licence, même processus de release.

Un seul fichier, `server.py`, Python bibliothèque standard
uniquement, stockage SQLite. Pas de compte, pas de messagerie, pas
de flux vidéo, rien d'autre.
Code volontairement simple et auditable de bout en bout.

## Lancement local

```sh
cd server
python3 server.py            # http://127.0.0.1:8899/
python3 -m unittest test_server -v
```

## Déploiement WSGI

L'application WSGI est l'objet `application` de `server.py`.
Chez l’hébergeur : créer un site de type Python WSGI pointant sur
`server.py`, variable d'environnement `DRONEVIEWER_SERVER_DB`
vers un chemin inscriptible hors du répertoire servi si possible.
Aucune dépendance à installer, aucun démon permanent.
Déployer avec `server.py` : `dvconfig.py` et le fichier unique
`config/droneviewer.conf` du dépôt, copié à côté de `server.py`
(toutes les URL et limites du serveur y vivent, aucune en dur).

Configuration personnelle : copiez `.env.example` (à la racine
du dépôt et dans `server/`, sans valeurs) en `.env` à côté de
`server.py`, ou définissez les mêmes variables chez l'hébergeur.
Elle couvre tous les services : admin, SMTP, API mail, boîte du
projet, formulaire, agenda Infomaniak/kSuite, hCaptcha, Web Push
VAPID, domaine/certificat et toutes les surcharges `DV_*` de la
carte. Les lignes vides sont ignorées. Une valeur
d'environnement/.env prime sur les réglages stockés en base :
les secrets peuvent ainsi rester hors de SQLite et de ses
sauvegardes. Protégez le vrai `.env` (droits 600), ne le versionnez
jamais.

Variables principales :

- `DRONEVIEWER_SERVER_DB` : chemin du fichier SQLite
  (défaut : `sessions.sqlite3` à côté de `server.py`) ;
- `DRONEVIEWER_SERVER_PORT` : port du lancement local
  (défaut : `DV_SERVER_PORT` de `config/droneviewer.conf`) ;
- `DRONEVIEWER_SERVER_URL` : URL publique de base pour les liens
  dans les `.ics` (sinon déduite de la requête) ;
- `DRONEVIEWER_REPO_URL` : dépôt de code lié depuis la page
  publique (défaut : `DV_GITHUB_REPO_URL` du fichier unique) ;
- `DRONEVIEWER_ADMIN_TOKEN` : jeton d'accès à `/admin`
  (sans lui, `/admin` répond 503).

La page publique présente le projet, lie le dépôt de code et
affiche le contact (`project_email` réglé dans `/admin`) : c'est
la page à donner à un relecteur externe, par exemple pour une
demande de domaine.

## Passerelle gratuite sans nom de domaine

**Mailjet** : offre gratuite 200 emails/jour, 6000/mois, sans
carte bancaire, et une simple adresse d'expéditeur validée suffit,
aucun domaine ni DNS requis. Réglages : hôte
`in-v3.mailjet.com`, port 587, utilisateur = clé API, mot de passe
= clé secrète, expéditeur = adresse validée. Mailgun gratuit, en
revanche, limite l'envoi sans domaine/carte à 5 destinataires
autorisés : inutilisable pour des spectateurs inconnus.

## Retour d'expérience sur la session

Pas de notation des personnes : un retour sur la session prévue.
Après la session, l'organisateur reçoit un email avec lien
formulaire (Google Forms si `google_form_url` configuré dans
`/admin`, sinon formulaire du serveur) et les choix : aucun
spectateur inscrit / des inscriptions mais lapin / tout le monde
était là et en a profité. Le spectateur inscrit reçoit aussi :
venu mais pas d'organisateur / super, j'ai découvert une
chouette activité.

La boîte email du projet (`project_email` dans `/admin`) est
l'organisateur qui reçoit les réponses Accepter/Refuser.
Avec un jeton API Infomaniak limité au calendrier et
l'identifiant du calendrier du projet réglés dans `/admin`
(`infomaniak_calendar_token`, `infomaniak_calendar_id`,
`infomaniak_calendar_timezone`), chaque session est créée
directement dans l'agenda kSuite du projet dès sa publication.
Organisateur et spectateurs inscrits y sont participants
`NEEDS-ACTION` et reçoivent l'invitation Infomaniak à accepter
ou refuser ; inscription, déplacement et annulation mettent à
jour ou suppriment ce même événement en les notifiant.
Sans ces réglages, repli sur les invitations iTIP par email
(`METHOD:REQUEST`, déplacement avec `SEQUENCE` incrémentée,
annulation `METHOD:CANCEL`). Un email iTIP envoyé à la boîte
du projet par elle-même ne suffit pas à créer l'événement dans
son agenda : c'est la synchronisation calendrier qui le fait.

## Administration du serveur

`/admin` : réglages SMTP, API mail, agenda, hCaptcha et clés
VAPID, plus envoi d'un email de test. Protégée par le jeton
`DRONEVIEWER_ADMIN_TOKEN` défini chez l'hébergeur ou dans le
`.env` ; sans lui, `/admin` répond 503. Les réglages saisis ici
sont stockés en base et les secrets ne sont jamais réaffichés
(vide = inchangé), mais l'environnement/.env prime : c'est la
voie recommandée pour les secrets.

## API

- `POST /api/sessions` : `{"pseudo", "lat", "lon", "precision",
  "duration_min", "starts_at"}`. `starts_at` optionnel (epoch ou
  ISO 8601, 90 jours à l'avance maximum) : c'est le rendez-vous.
  `precision` `"exact"` ou `"approx"` (arrondi ~500 m avant
  stockage). `duration_min` 15 à 480, défaut 120.
  Réponse 201 : `{"id", "token", "starts_at", "ends_at", "ics_url"}`,
  jeton organisateur stocké haché (SHA-256).
  (`DTSTART`/`DTEND`, `GEO`, `VALARM` de rappel,
  `?reminder_min=30` par défaut, 0 pour aucun).
  et en cours.
- `POST /api/sessions/<id>/guests` : un spectateur s'annonce,
  `{"pseudo"}` → `{"guest_id", "token", "ics_url"}`.
- `POST /api/sessions/<id>/ratings` : notation croisée une fois la
  session commencée, 1 à 5, commentaire optionnel sans lien.
  Jeton organisateur + `guest_id` note cet invité ; jeton d'invité
  note l'organisateur. Une note par couple, renvoyer la remplace.
- `POST /api/sessions/<id>/heartbeat` : jeton organisateur,
  prolonge ou déplace le rendez-vous.
- `DELETE /api/sessions/<id>` : jeton organisateur, annule le
  rendez-vous, historique et notes conservés.
- `GET /api/sessions?limit=100&offset=0` : historique paginé,
  états `upcoming`/`ongoing`/`past`/`cancelled`, invités et notes
  moyennes. Aucun jeton exposé.
- `GET /` : page publique, lien `.ics` par session à venir,
  abonnement calendrier, notes, aucun JavaScript.

## Email et notifications push

- **Le serveur doit pouvoir envoyer des emails** : c'est le canal
  du lieu exact. Deux passerelles au choix de l'hébergeur :
  SMTP (`DRONEVIEWER_SMTP_HOST`, `_PORT`, `_USER`, `_PASSWORD`,
  `_FROM`, `_TLS`) ou API mail HTTP générique
  (`DRONEVIEWER_MAIL_API_URL`, `DRONEVIEWER_MAIL_API_TOKEN`,
  POST JSON `{from, to, subject, text, attachments}`).
  Sans passerelle, aucun envoi simulé, la réponse dit
  `email_sent: false` et le lieu exact ne part pas.
- Email opérateur à la création (`organizer_email`, jamais
  affiché) : il reçoit sa propre invitation iTIP à accepter ou
  refuser, pas seulement un fichier `.ics` à importer.
- Le `.ics` contient un lien « Recevoir l'invitation par email »
  vers `/invite/<id>` : le spectateur saisit son email, reçoit
  son invitation iTIP personnalisée à accepter ou refuser ; l'email est stocké pour l'invitation et le retour
  d'expérience, puis supprimé par la purge (30 jours après la fin),
  jamais de liste de diffusion ; si l'organisateur a laissé le
  sien, il reçoit une notification de téléchargement avec
  l'email du spectateur.
- Notifications push natives du site (Web Push) : bouton sur la
  page publique, service worker `/sw.js`, abonnements stockés via
  `POST /api/push/subscribe`. L'envoi exige les clés VAPID
  (`DRONEVIEWER_VAPID_PUBLIC_KEY`, `_PRIVATE_KEY`, `_SUBJECT`) et
  `pywebpush` sur l'hébergeur ; sans eux, l'acceptation est
  stockée mais rien n'est envoyé, et la page le dit.

## Lieu exact

Côté serveur, le lieu exact et ses coordonnées ne sont jamais
affichés : seulement le lieu nommé. Les coordonnées exactes et
les liens carte (OpenStreetMap, Google Maps, Waze) ne sont
embarqués que dans le `.ics` envoyé par email au spectateur qui
a donné son adresse, et dans celui de l'organisateur. Le `.ics`
téléchargé directement et le calendrier public n'en contiennent
pas.

## Garde-fous et limites assumées

- Validation stricte : pseudo 1-32 caractères sans lien,
  coordonnées et durée bornées, corps de requête limité à 4 Kio.
- Limitation de débit : 10 créations par heure et par adresse IP
  (en mémoire, remise à zéro au redémarrage du processus — c'est
  un garde-fou simple, pas une protection anti-abus complète).
- Aucune purge : sessions, invités et notes conservés, lecture
  paginée.
- Sans compte, une note prouve la possession du jeton, pas une
  identité vérifiée : signal de confiance léger.
- Échappement HTML systématique, en-têtes de sécurité de base,
  aucune ressource externe chargée par la page publique.
- Le serveur ne reçoit jamais le flux vidéo ni l'accès à la carte
  droneviewer. La modération reste manuelle par l'hébergeur
  (suppression directe en base si besoin).
- Avant un déploiement réel : choisir l'hébergeur et le domaine,
  servir en HTTPS, décider la précision par défaut côté admin,
  et relire l'avertissement affiché sur la page publique.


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


## Confidentialité, modération, sauvegarde

- `GET /confidentialite` : page publique décrivant les données
  traitées (pseudo, lieu nommé, coordonnées selon le canal,
  email si laissé, abonnement push anonyme, retours), les
  finalités, les durées (purge 30 jours), les droits via
  l'adresse de contact du projet (`project_email` si configurée,
  sinon « à compléter » avant mise en service) et le droit à
  l'image. Pas de revente, pas de liste de diffusion, pas de
  conformité juridique certifiée. Liée depuis la page publique
  et la page d'invitation ; la phrase droit à l'image figure
  aussi dans l'email spectateur et le `.ics`.
- Modération dans `/admin` : sessions récentes (pseudo, lieu
  nommé, date, état ; ni email ni coordonnées exactes),
  `POST /admin/moderation/cancel` authentifié avec confirmation
  explicite, session annulée comme par l'organisateur
  (`SEQUENCE` incrémentée), journal `admin_actions`.
- `GET /admin/sauvegarde.sqlite3` : sauvegarde cohérente de la
  base (API backup sqlite3, nom daté), authentifiée et
  journalisée. Elle contient données personnelles et secrets
  des réglages : à chiffrer avant export. Procédure d'export
  planifié chez l'hébergeur (tâche planifiée chez l’hébergeur, vers
  boîte du projet / kDrive) et restauration : wiki, page
  « Social et serveur ». Aucun cron n'est configuré par ce code.
