# Runbook — mise en place du projet

Actions dans l'ordre, avec le pourquoi et les dépendances.
« Amont » : ce qui doit exister avant. « Aval » : ce que
l'action débloque.

| # | Action | Pourquoi | Amont | Aval |
|---|--------|----------|-------|------|
| 1 | Créer l'adresse du projet chez Infomaniak (my kSuite gratuit, @ik.me) | Identité propre du projet, acceptée par eu.org contrairement à Gmail, boîte et agenda du projet | Téléphone du propriétaire | 2, 3, 4, 5, 9 |
| 2 | Créer le compte GitHub dédié sur cette adresse | Publier le dépôt, CI/CD, releases, bouton Mise à jour | 1 | 6, 7 |
| 3 | Passerelle d'envoi : SMTP Infomaniak de l'adresse du projet par défaut, Mailjet seulement si besoin d'isoler la réputation d'envoi | Envoyer invitations et notifications, gratuitement | 1 | 8 |
| 4 | Préparer l'hébergement DNS externe (deSEC ou Cloudflare) pour la zone eu.org | eu.org exige des serveurs DNS déjà autoritaires avant la demande | Choix du nom (droneviewer.eu.org ou .fr.eu.org) | 5 |
| 5 | Demander le domaine eu.org avec justification et URL temporaire du projet (page publique déjà préparée dans `docs/index.html` du livrable, hébergée sur le serveur alwaysdata du projet et référençant le dépôt GitHub, contact droneviewer@ik.me) | Nom propre gratuit, certificat HTTPS, GPS météo, serveur social sur domaine | 1, 4, page temporaire visible | 8, 10 |
| 6 | Initialiser le dépôt GitHub depuis le livrable nettoyé, CI verte, wiki | Source publique unique, processus de release | 2, validation terrain des mises à jour | 7 |
| 7 | Première release après période de test terrain et approbation | Bouton Mise à jour alimenté par les releases | 6, tests plusieurs jours/contextes | Cartes à jour en autonomie |
| 8 | Déployer le serveur social (alwaysdata envisagé) et remplir son /admin : SMTP Infomaniak (Mailjet seulement si besoin), boîte du projet, formulaire de retour | Invitations, lieu exact par email, retour d'expérience, copies agenda | 1, 3, 5 (domaine et HTTPS) | 9, 11 |
| 9 | Compte Google du projet pour Forms et Sheets, synchro Apps Script vers le serveur | Formulaire de retour et capitalisation des sessions | 1 (adresse de contact) | 11 |
| 10 | Certificat HTTPS du domaine déposé sur la carte, renouvelé via internet | GPS météo dans l'admin, admin en HTTPS propre | 5 | Fin des contournements HTTPS temporaires |
| 11 | Page de progression de la communauté, agrégée et sans données personnelles | Montrer la croissance en nombre et géographiquement | 8, 9, historique de sessions | Communication du projet |
| 12 | Tests terrain : AP + Internet Gateway, vrai flux DJI™, bouton Mise à jour, APK Android | Valider ce que la simulation ne peut pas prouver | Carte et téléphone pilote | 6, 7 |

En continu, dès la première action : accès de l'assistant par
le sas chez le propriétaire, journal des actions daté, aucune
action irréversible sans accord explicite. Voir
[Gestion déléguée](Gestion-deleguee).

---

*DJI et DJI Fly sont des marques de SZ DJI Technology Co., Ltd. droneviewer est un projet indépendant, sans affiliation avec SZ DJI Technology Co., Ltd., et n'est ni approuvé ni parrainé par elle.*
