# Gestion de projet — historique et chronologie

## Avant ce dépôt

Le projet a commencé bien avant sa mise en forme actuelle.
La première carte mémoire, relue en lecture seule le
20 décembre 2026, date les essais : **septembre 2025**, sur la
même Banana Pi M2 Zero, sous Armbian bookworm. Le nom
`droneviewer`, le point d'accès du même nom, l'entrée RTMP du
drone et la lecture dans le navigateur existaient déjà.

Ce qui a été gardé : le nom, la carte, le point d'accès, le
RTMP en entrée, le flux de test Big Buck Bunny, l'idée SBS,
le réflexe de documenter les commandes dans un README.
Ce qui a changé : Docker, nginx-rtmp et SRS ont laissé la
place à des services natifs et à WebRTC, la latence HLS de
quelques secondes à une fraction de seconde, et le
transcodage SBS sur la carte à une duplication côté
téléphone. Les bonnes idées de 2025 — segments HLS d'une
seconde, copie sans transcodage, ffmpeg minimal compilé sur
mesure, scripts de démarrage à la publication du flux —
annonçaient déjà les choix de 2026.

## Chronologie

- **2 septembre 2025** — la carte prend le nom
  `droneviewer`, point d'accès Wi-Fi du même nom.
- **3 septembre 2025** — premier serveur vidéo : nginx-rtmp
  en conteneur Docker, lecture HLS dans le navigateur,
  page de test.
- **7 septembre 2025** — images Docker maison, ffmpeg
  compilé, première page SBS.
- **12 au 14 septembre 2025** — configurations nginx
  datées, contexte de construction complet : SRS compilé,
  ffmpeg minimal, scripts copie et SBS lancés à la
  publication du flux.
- **16 septembre 2025** — exploration de SRS en source.
- **18 septembre 2025** — README de l'auteur : URLs de
  push et de lecture, commandes Docker, flux de test,
  variante SRS et flux SBS.
- **Octobre 2025** — la carte continue de vivre et de se
  mettre à jour, puis le projet sommeille jusqu'en
  décembre 2026.
- **16 décembre 2026** — formulation du projet : portail
  captif éphémère sur petite carte Linux, flux d'un drone
  grand public partagé avec les accompagnants sur leur propre
  téléphone, vue casque Cardboard, vols conviviaux.
- **17 décembre 2026** — première image système, premier
  démarrage, point d'accès et portail captif fonctionnels,
  vidéo reçue et affichée, enregistrement sur carte,
  bascule point d'accès / client au bouton, passerelle
  internet par le hotspot du téléphone, relais vers les
  plateformes de streaming testé localement.
- **18 décembre 2026** — fiabilité : chien de garde matériel,
  correctifs de la passerelle internet, nom de domaine local
  déduit du réseau domestique, réglage vidéo de référence
  jugé très convenable.
- **19 décembre 2026** — professionnalisation : processus de
  release avec porte de test terrain, intégration et
  déploiement continus, bouton Mise à jour dans
  l'administration, licences MIT et CC BY 4.0, simulation de
  reproduction des deux modes de déploiement, administration
  réorganisée par rubriques repliables selon le contexte,
  onglets Météo, Wiki et News, volet social repensé en
  rendez-vous agenda.
- **20 décembre 2026** — identité du projet et cadre de
  délégation documentés, runbook de mise en place, page
  publique préparée, déclinaison Android sans root construite
  pour un ancien téléphone, demande de domaine gratuit en
  préparation.

La suite suit le [runbook](Runbook) : adresse du projet,
dépôt public, page visible, domaine, serveur d'invitations,
tests terrain, première release après validation.

## Remerciements

Ce projet non lucratif tient grâce aux services et plans
gratuits qui ont permis, et permettront, sa réalisation.
Par ordre d'importance dans le projet :

- **Banana Pi** — la petite carte qui porte le point d'accès,
  le portail et la vidéo sur le terrain.
- **Debian** — le système de base, libre et sobre.
- **Armbian** — l'image système communautaire pour la carte.
- **Raspberry Pi** et **Raspbian** — l'écosystème des petites
  cartes Linux qui a rendu ce type de projet possible, et la
  machine d'appui du développement.
- **Infomaniak** — adresse, boîte et agenda du projet en
  offre gratuite, hébergés en Suisse.
- **GitHub** — dépôt public, intégration continue, releases
  et page du projet, en offre gratuite.
- **EU.org** — le domaine gratuit des projets non lucratifs,
  demandé pour le site, le serveur d'invitations et le
  certificat HTTPS.
- **alwaysdata** — hébergement envisagé du serveur
  d'invitations, en offre gratuite.
- **Google** — formulaires et tableur du retour d'expérience
  et de la capitalisation des sessions, en offre gratuite.
- **Mailjet** — passerelle d'envoi gratuite gardée en réserve
  si la réputation d'envoi doit un jour être isolée.
- **OpenStreetMap**, **IGN Géoplateforme**, **Open-Meteo** et
  **NOAA Space Weather** — carte des restrictions, météo et
  indice K de l'onglet conditions de vol, données ouvertes.
- **Helicomicro** — l'actualité drone de l'onglet News.
- **Muse (muse.ai)** — assistant utilisé pendant le
  développement, cité à titre d'exemple : le projet se
  reproduit sans lui, par les méthodes documentées dans ce
  wiki.
