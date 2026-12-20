# Reproduction par vibe coding

Reproduire le projet avec un assistant IA, en partant de l'intention et des
contraintes plutôt que du code existant. C'est la voie qui a produit le
prototype de référence, et celle qui permet le mieux d'adapter l'idée à
votre matériel. Aucun assistant en particulier n'est requis : tout outil
comparable, du scripting système classique, ou aucun assistant du tout,
peuvent aboutir au même résultat.

La méthode, les prompts types, les questions à poser et les pièges à
surveiller sont dans le [Retour d'expérience](Retour-d-experience), qui
documente la genèse réelle du projet, erreurs comprises.

## Où en est le projet

Depuis le prototype, le projet est entré dans une phase plus rigoureuse,
que la voie vibe coding doit intégrer dès le départ si vous visez un
résultat durable :

- **CI/CD avec porte humaine.** Intégration continue à chaque
  modification (syntaxe, YAML, recherche de secrets), archive de release
  et checksum produits automatiquement sur tag — mais aucune release sans
  une période de test sur la vraie carte, plusieurs jours, plusieurs
  itérations et les contextes d'usage réels (voir
  [Processus de release](Processus-de-release)). L'automatisation ne
  remplace pas l'épreuve du terrain.
- **Mise à jour depuis l'administration.** Un bouton « Mise à jour » tire
  la dernière release publiée, vérifie son checksum, sauvegarde le code
  actuel, installe, contrôle la santé des services et revient en arrière
  automatiquement en cas d'échec. Configuration, secrets et vidéos ne
  sont jamais touchés.
- **Licences.** Code sous licence MIT, documentation et visuels sous
  CC BY 4.0 : vous pouvez reprendre, adapter et redistribuer, en citant
  la source pour la documentation.
- **Simulation de reproduction.** Les deux voies d'installation
  (Ansible et scripting) ont été rejouées de zéro dans un système
  Debian armhf émulé (qemu-arm), image disque assemblée comprise.
  La simulation a prouvé l'installation complète, le portail,
  l'administration authentifiée, le bouton de mise à jour et un flux
  RTMP synthétique ressorti sans réencodage. Elle a aussi trouvé de
  vrais bugs avant publication (voir le retour d'expérience). Elle ne
  prouve ni la radio Wi-Fi AP+client, ni le Bluetooth, ni le bouton et
  la LED GPIO, ni la thermique, ni le vrai flux du drone : cela reste
  l'affaire du test sur la vraie carte.

Si vous empruntez cette voie, partagez à votre tour ce qui a marché et ce
qui a échoué : c'est la boucle vertueuse visée par ce projet.
