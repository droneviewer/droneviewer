# Processus de release

droneviewer est un projet personnel partagé tel quel, sans support ni
maintenance garantis (voir [Avertissement](Avertissement-et-responsabilite)).
Ce processus décrit comment une modification devient une version
publiée, pour que le bouton **Mise à jour** de l'admin ne tire jamais
du code non éprouvé.

## Principe

1. **Modifier** : le changement est préparé hors de la branche stable
   (`main`). `main` ne contient que du code testé et approuvé.
2. **Tester sur la carte de référence** (Banana Pi M2 Zero) :
   déploiement du changement sur la vraie carte, pas seulement en
   simulation.
3. **Éprouver plusieurs jours, plusieurs itérations, plusieurs
   contextes** avant publication. Contextes minimaux selon le
   changement :
   - démarrage à froid, mode AP et mode client ;
   - connexion d'un spectateur au portail captif, vidéo, vue SBS ;
   - flux présent et absence de flux, arrivée d'un spectateur en
     cours de flux ;
   - bascule AP/client au bouton et depuis l'admin ;
   - Internet Gateway : attache, perte, réattache du partage de
     connexion ;
   - admin pendant le flux, enregistrement et galeries, mode démo ;
   - redémarrage propre, coupure d'alimentation, retour du service ;
   - usage terrain réel quand le changement touche au vol.
4. **Approuver** : le changement est jugé bon en conditions réelles.
   Sinon, retour à l'étape 1, sans publication.
5. **Publier** : commit, push, fusion dans `main`, incrément de
   `VERSION` (semver), entrée dans `CHANGELOG.md`, tag `vX.Y.Z`,
   release GitHub avec l'archive `droneviewer-vX.Y.Z.tar.gz` et son
   `droneviewer-vX.Y.Z.tar.gz.sha256`.
6. **Mettre à jour les cartes** : depuis l'admin, bouton
   **Mise à jour** — la carte tire le code le plus récent
   (commits `main` en attente, sinon dernière release publiée),
   vérifie le checksum quand il est publié, installe, redémarre
   et revient en arrière
   toute seule si quelque chose casse (copie locale légère du code
   précédent sur la carte, dans
   `/var/lib/droneviewer/backup-<version-installée>-<AAAAMMJJ-HHMMSS>/`
   — `app/`, `portal/`, `version`, `installed-commit` — deux
   dernières conservées, détail dans le mode d'emploi organisateur). Jamais
   pendant un flux, jamais automatique : seulement sur intention
   explicite, carte connectée à internet. L'admin montre l'URL
   complète du dépôt, le compteur de commits en attente par rapport
   au commit réellement installé, enregistré à chaque déploiement,
   mise à jour ou retour en arrière, et un lien vers l'onglet News. Sous-section repliable
   **Retour en arrière**, repliée par défaut dans la section
   Mise à jour : repartir sur un commit précédent choisi dans la
   liste, non releasé, mêmes garde-fous.

## Règles

- Aucune release depuis du code seulement simulé ou testé quelques
  minutes.
- Aucun secret dans le dépôt : ni SSID/mots de passe Wi-Fi, ni hash
  admin, ni clé de stream, ni clé privée. La CI recherche les motifs
  évidents, la relecture fait le reste.
- Une release ne contient que le code applicatif, les rôles Ansible,
  les scripts et la documentation. La mise à jour par le bouton ne
  touche ni la configuration, ni les réseaux connus, ni les vidéos.
- Les changements d'unités systemd ou de paquets système passent par
  le playbook Ansible ou le script d'installation, pas par le bouton.
- Le wiki est publié dans le dépôt wiki associé ; sa source versionnée
  reste le dossier `wiki/` du dépôt principal.

## Le pipeline CI/CD

- **CI** (`.github/workflows/ci.yml`) : à chaque push et pull request,
  syntaxe Python/shell/YAML, syntaxe du playbook Ansible, recherche de
  secrets évidents. Un échec CI bloque la fusion.
- **Porte humaine** : le test terrain plusieurs jours sur la vraie
  carte, décrit ci-dessus. Aucune automatisation ne la remplace : la
  CI ne sait pas voler.
- **CD** (`.github/workflows/release.yml`) : le push d'un tag
  `vX.Y.Z` déclenche la publication — cohérence tag/`VERSION`
  vérifiée, contrôles relancés, archive et checksum construits, notes
  extraites du `CHANGELOG.md`, release GitHub créée avec les deux
  fichiers joints.
- **Déploiement** : le bouton **Mise à jour** de l'admin de chaque
  carte tire le code le plus récent (commits `main` en attente,
  sinon dernière release), vérifie le checksum quand il est
  publié, installe, redémarre, revient en arrière en cas d'échec.
  Le déploiement reste une décision de l'organisateur, jamais
  automatique pendant un vol.
- **Modèle de pull request** : la checklist des contextes de test est
- **Retours d'expérience** : gabarit d'issue dédié, matériel et
  mesures d'abord.
- **Maintenance du pipeline** : Dependabot surveille les actions
  GitHub utilisées, une fois par mois.

Réglages conseillés du dépôt à la création : protéger `main`
(pull request et CI verte obligatoires), activer le wiki, laisser les
releases publiques pour que le bouton de mise à jour puisse les tirer
sans authentification.
