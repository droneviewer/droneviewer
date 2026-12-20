# Sur le terrain, en mode point d'accès

Séquence réelle, dans l'ordre chronologique, depuis l'annonce Bluetooth
jusqu'à l'administration. Les mentions personnelles — réseaux et appareils
voisins, nom du téléphone, opérateur, adresses et noms de fichiers — sont
pixelisées ; seuls `droneviewer` et l'adresse par défaut du point d'accès
restent lisibles.

| # | Screenshot | Description |
|---:|---|---|
| 1 | <img src="images/terrain/etape-01-bluetooth-client.jpg" width="180" alt="Annonce Bluetooth en mode client"> | Avant la bascule, l'annonce Bluetooth indique que la carte est en mode client, avec le réseau rejoint et son adresse (pixelisés). |
| 2 | <img src="images/terrain/etape-02-bluetooth-ap.jpg" width="180" alt="Annonce Bluetooth en mode point d'accès"> | Après bascule, l'annonce Bluetooth devient `droneviewer AP droneviewer 192.168.4.1` : le point d'accès est prêt. |
| 3 | <img src="images/terrain/etape-03-liste-wifi.jpg" width="180" alt="Liste Wi-Fi du téléphone"> | Dans la liste Wi-Fi du téléphone, le réseau ouvert `droneviewer` apparaît sans cadenas, au milieu des réseaux voisins (pixelisés). |
| 4 | <img src="images/terrain/etape-04-connexion-wifi.jpg" width="180" alt="Connexion au réseau droneviewer"> | Connexion au réseau `droneviewer`, sans mot de passe à saisir. |
| 5 | <img src="images/terrain/etape-05-page-captive.jpg" width="180" alt="Page d'accueil du portail captif"> | Le portail captif affiche sa page d'accueil grand public, avec le bouton « Ouvrir la vidéo » et l'encadré rassurant sur l'avertissement http. |
| 6 | <img src="images/terrain/etape-06-avertissement-android.jpg" width="180" alt="Avertissement Android"> | Android peut demander de confirmer l'ouverture dans le navigateur : toucher « Continuer quand même dans le navigateur ». |
| 7 | <img src="images/terrain/etape-07-connecte.jpg" width="180" alt="Notification de connexion"> | Notification « droneviewer — Connecté » : retour à la page d'accueil, prête à ouvrir la vidéo. |
| 8 | <img src="images/terrain/etape-08-portail-video.jpg" width="180" alt="Portail vidéo en direct"> | Le portail affiche le direct en plein écran, avec les icônes plein écran, masque SBS, correction lentille, galerie et lien Admin. |
| 9 | <img src="images/terrain/etape-09-galerie.jpg" width="180" alt="Galerie des vidéos enregistrées"> | La galerie publique liste les vidéos enregistrées sur la carte SD, en visualisation ou téléchargement, sans bouton supprimer. |
| 10 | <img src="images/terrain/etape-10-sbs.jpg" width="320" alt="Vue SBS plein écran"> | Vue SBS plein écran pour masque type Cardboard : même image centrée pour les deux yeux, synchrone par construction. |
| 11 | <a href="images/terrain/etape-11-admin.jpg"><img src="images/terrain/etape-11-admin.jpg" width="180" alt="Administration complète, cliquer pour agrandir"></a> | Administration complète (cliquer pour agrandir) : « Now playing », réseaux connus et Internet Gateway pixelisés, mode Wi-Fi, moteur vidéo, enregistrement SD, relais RTMP, services, système et mode démo. |




![Page d'accueil captive](images/captive.png)
*Page d'accueil grand public (maquette fidèle au code, adresses pixelisées).*

![Galerie publique](images/galerie.png)
*Galerie publique lecture seule, noms de fichiers pixelisés.*
