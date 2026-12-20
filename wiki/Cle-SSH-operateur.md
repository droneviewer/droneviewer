# Clé SSH de l'opérateur — quand et comment l'installer

L'utilisateur système `droneviewer` est l'unique compte de la
carte. L'accès SSH se fait par clé publique, déposée dans
`/home/droneviewer/.ssh/authorized_keys`. La clé privée ne
quitte jamais l'ordinateur de l'opérateur.

## À quel moment

- **Avant le premier démarrage, idéalement** : pendant la
  préparation de l'image ou le déploiement Ansible/scripting,
  en renseignant la clé publique dans la configuration
  (`droneviewer_ssh_authorized_keys` en Ansible). La carte
  démarre alors directement accessible en SSH par clé.
- **Sinon, au premier accès** : écran et clavier sur la carte,
  ou mot de passe de secours défini à l'installation, puis
  dépôt de la clé et vérification avant de fermer la session.
- **Jamais après coup sans accès de secours** : sans clé ni
  mot de passe connu, il faut ressortir la carte mémoire.

## Comment

1. Générer une paire de clés sur son ordinateur si besoin :
   `ssh-keygen -t ed25519`
2. Copier la clé **publique** (`~/.ssh/id_ed25519.pub`, une
   ligne) dans `/home/droneviewer/.ssh/authorized_keys`.
3. Droits stricts, sinon SSH refuse la clé :
   dossier `.ssh` en 700, fichier `authorized_keys` en 600,
   propriétaire `droneviewer`, dossier personnel non
   inscriptible par le groupe.
4. Tester depuis un second terminal **avant** de fermer la
   session en cours : `ssh droneviewer@192.168.4.1` en mode
   point d'accès, ou l'adresse du réseau domestique en mode
   client.
5. Définir ensuite le mot de passe de secours, qui sert aussi
   d'accès à l'administration web :
   `sudo droneviewer-set-password`, ou le formulaire
   « Mot de passe admin » de l'administration.

Plusieurs clés publiques peuvent coexister, une par ligne :
celle de l'opérateur, et si souhaité celle d'un assistant de
gestion, révocable en supprimant sa ligne.
