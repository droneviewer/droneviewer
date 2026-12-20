# Gestion déléguée et réversibilité

Le projet peut être géré au quotidien par un assistant, humain ou
IA, sans dépendance exclusive à un outil particulier.

## Principe

- Tous les accès de l'assistant aux services du projet (mail,
  agenda, dépôt de code, hébergement, passerelle d'envoi)
  passent par un sas étroit hébergé sur une machine du
  propriétaire. Les secrets restent chez le propriétaire :
  l'assistant utilise les services sans observer ni récupérer
  les mots de passe, jetons ou clés.
- Le propriétaire crée les comptes et franchit les étapes
  d'identité. Il peut révoquer chaque accès à tout moment.
- Aucune action irréversible sans accord explicite du
  propriétaire : suppression, publication, envoi en masse,
  changement de mot de passe ou de coordonnées.

## Journal des actions

Chaque action de gestion est consignée dans un journal daté,
lisible par le propriétaire : quoi, quand, sur quel service,
résultat, et comment revenir en arrière quand c'est possible.
Le journal ne contient aucun secret.

## Reprise en main et passation

- Le propriétaire peut reprendre la main à tout moment : les
  comptes sont à lui, les accès de l'assistant sont révocables,
  la documentation du projet suffit à continuer sans assistant.
- La gestion peut être confiée à un autre assistant, humain ou
  IA : ce wiki, le journal des actions et l'inventaire des
  services et accès constituent le dossier de passation.
- Les formats restent ouverts et standards : email IMAP,
  agenda CalDAV et fichiers .ics, tableur exportable, code et
  documentation dans un dépôt git public.
