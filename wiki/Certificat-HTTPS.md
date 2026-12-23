# Certificat HTTPS — les trois choix de l'administration

Dans l'admin, onglet Système, Accès à l'administration,
Certificat :

- **Pas de certificat** : situation actuelle, rien de
  particulier. HTTP local seulement, perte de fonctionnalités
  liée aux exigences des navigateurs (capteurs SBS,
  géolocalisation).
- **Certificat auto-signé** : généré sur la carte, valable
  localement seulement, aucune synchronisation serveur. Le
  navigateur affiche un avertissement pouvant perturber la
  confiance des spectateurs, puis le contexte devient sécurisé.
- **Certificat standard** : toutes fonctionnalités sans
  alertes. Synchronisation depuis le serveur à prévoir
  ultérieurement, quand le nom de domaine sera réglé ; pour
  l'instant le choix est présent, la synchro est inactive, et
  HTTPS démarre seulement si un certificat et sa clé ont été
  déposés sur la carte par l'opérateur.

Le portail captif reste en HTTP, ouvert tout seul par les
téléphones. HTTPS s'ajoute sur le port 8443, même page, admin
par `/admin`, récupération par `/recovery`, capteurs SBS en
contexte sécurisé. Aucun certificat, aucune clé et aucun
domaine personnel dans le projet public : mécanisme générique
seulement, clé auto-signée générée et gardée sur la carte.

## Chaîne retenue

1. L'hébergeur du serveur du projet (alwaysdata envisagé)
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
