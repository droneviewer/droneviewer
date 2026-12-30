# Certificat HTTPS — les trois choix de l'administration

HTTP et HTTPS écoutent toujours, en mode point d'accès comme en
mode client, quel que soit le choix coché dans l'admin. Les
certificats auto-signés sont provisionnés d'avance sur la carte
au démarrage du portail, avant la première requête HTTPS, pour
les noms et adresses connus : nom seul, noms locaux probables
en `.local`, `.home`, `.lan`, `.box` et `.internal`, adresse du
point d'accès, adresse cliente et nom/adresse réseau maillé si
détectables, sans nom public ni certificat standard. Chaque nom a son propre certificat,
cohérent avec l'URL appelée : naviguer vers le nom maison ne
présente plus le certificat du nom local. Le nom demandé par le
navigateur, en SNI, choisit le certificat ; pour une URL en
adresse IP, sans SNI, l'adresse locale visée choisit. Un nom
local nouveau mais valide peut recevoir son certificat à la
première requête, dans une limite de nombre et de fréquence qui
empêche un balayage de noms de remplir la carte ; un nom public
ne reçoit aucun certificat auto-signé. Clés en droits 600,
générées et gardées sur la carte, jamais exportées. Cette
solution auto-signée est éphémère, en attente du certificat
standard du domaine acquis, donc sa durée est très longue,
100 ans par défaut, sans gestion dédiée : la carte ne régénère
un certificat que si son expiration approche, à moins de
30 jours par défaut, ou si le certificat ou sa clé devient
illisible ou incohérent. Le choix
règle le comportement proposé, pas l'existence de l'écoute.

Dans l'admin, onglet Système, rubrique « Certificat »,
catégorie en soi :

- **Pas de certificat** : les spectateurs restent en HTTP sans
  alerte et aucun lien HTTPS n'est proposé, mais l'adresse
  HTTPS sur le port standard 443 répond si on la saisit.
- **Certificat auto-signé** : l'administration et le menu
  organisateur proposent volontairement les liens HTTPS pour
  l'opérateur et la vue masque, avec l'alerte du navigateur à
  accepter, puis le contexte devient sécurisé pour les capteurs
  SBS et la géolocalisation. Les spectateurs restent en HTTP.
- **Certificat standard** : toutes fonctionnalités sans
  alertes — coming soon. Choix grisé, indisponible.

Le portail captif reste en HTTP, ouvert tout seul par les
téléphones, et il n'est jamais redirigé vers le HTTPS
auto-signé. HTTPS sert la même page, l'admin par `/admin` et la
récupération par `/recovery`. Aucun certificat, aucune clé et
aucun domaine personnel dans le projet public : mécanisme
générique seulement, clé auto-signée générée et gardée sur la
carte.

## Chaîne retenue

1. L'hébergeur du serveur du projet (hébergeur choisi par l opérateur)
   porte le renouvellement Let's Encrypt du domaine.
2. À chaque renouvellement, le **certificat public** est
   poussé dans le dépôt GitHub du projet.
3. Chaque droneviewer le redescend lors des mises à jour, et
   par une synchronisation planifiée régulière : au démarrage
   et chaque jour (`droneviewer-certsync.timer`, persistant).
4. Résidence sur la carte : `/var/lib/droneviewer/cert.pem`.
   État de synchro visible dans l'administration de la carte
   et rappelé dans l'administration du serveur.

## Rattrapage après péremption

La récupération se fait en HTTPS vers GitHub, vérifiée par les
autorités du système, **jamais avec le certificat local**.
Elle fonctionne donc quand le certificat local est périmé,
par exemple après un long rangement sans internet : dès que
la carte retrouve internet, en mode client ou par la
passerelle, la synchro au démarrage ou quotidienne rattrape
et remplace le certificat périmé. Aucune action de
l'opérateur n'est requise.

## Point de vigilance : la clé privée

Un certificat public seul ne permet pas de servir du HTTPS :
il faut aussi la clé privée correspondante. Elle ne doit
**jamais** être poussée dans le dépôt public, ni partagée
telle quelle entre toutes les cartes : une fuite
compromettrait tout le parc. Architectures possibles, à
trancher avant déploiement :

- certificat par opérateur, obtenu par défi DNS avec un jeton
  limité au sous-domaine de sa carte ;
- clé privée distribuée par un canal authentifié propre à
  chaque carte, jamais par le dépôt ;
- HTTPS limité au serveur du projet, la carte gardant le HTTP
  local assumé et le GPS par position mémorisée.

La synchronisation du certificat public est prête ; le choix
de la clé privée conditionne l'activation du HTTPS sur la
carte.

## Variables d'environnement

Le nom de domaine retenu vit en variable d'environnement,
jamais en dur dans le code :

- `DRONEVIEWER_DOMAIN` : domaine du projet, par exemple
  le domaine du projet, une fois réglé ;
- `DRONEVIEWER_CERT_URL` : URL du certificat public dans le
  dépôt GitHub du projet.

Elles sont prioritaires sur `/etc/droneviewer/cert.json`
(champs `domain` et `url`). Le serveur d'invitations lit de
même `DRONEVIEWER_DOMAIN` pour ses liens publics.

## Cohérence hostname / certificat

Le nom sous lequel l'administration est jointe en HTTPS doit
être couvert par le certificat : domaine du projet
(`DRONEVIEWER_DOMAIN`) ou sous-domaine de la carte, joker
`*.domaine` accepté. La synchronisation vérifie les noms du
certificat (SAN, sinon CN) contre le domaine attendu et le
hostname de la carte, et signale toute incohérence dans
l'état affiché par l'administration. Un certificat valide
pour un autre nom ne doit jamais être présenté comme bon :
le navigateur refuserait, et le GPS resterait bloqué.
