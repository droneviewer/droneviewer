# Mode d'emploi spectateur

Vous accompagnez un pilote de drone et on vous propose de regarder le
retour caméra sur votre propre téléphone. Rien à installer, aucun compte,
aucun mot de passe Wi-Fi.

1. Ouvrez les réglages Wi-Fi de votre téléphone et connectez-vous au réseau
   ouvert **droneviewer**.
2. Une page d'accueil s'affiche automatiquement (portail captif). Touchez
   **« Ouvrir la vidéo »**. Si Android demande confirmation, touchez
   « Continuer quand même dans le navigateur ».
3. Votre téléphone peut afficher un avertissement de sécurité : c'est
   normal, la vidéo vient du boîtier du drone, juste à côté de vous, pas
   d'Internet. Touchez « Continuer ». Rien ne vous est demandé, aucun mot
   de passe.
4. La vidéo s'affiche. Icônes : plein écran, masque SBS pour visionnage
   type Cardboard, correction lentille, galerie des vidéos enregistrées.
   En masque, les boutons sont fixes dans chaque œil et une petite
   cible suit votre tête : visez un bouton environ une seconde pour
   le déclencher. Sans mouvement, l'interface
   disparaît pour libérer la vue ; un mouvement la fait revenir.
   Selon le navigateur, le gyroscope peut demander une autorisation
   ou rester indisponible en http local (Chrome Android refuse les
   capteurs hors contexte sécurisé) : un message le dit dans le
   masque, glissez alors le doigt pour déplacer la cible sur les
   boutons, ou touchez directement le bouton. En HTTPS (certificat
   auto-signé accepté), les capteurs sont disponibles. La cible
   ne s'initialise que lorsque le téléphone est en paysage et
   vertical, dans le masque : un message sobre le demande tant
   que cette posture n'est pas tenue, puis la cible repart au
   centre des deux yeux. En portrait ou téléphone à plat, elle
   ne prend pas de référence décalée.
   L'entrée en masque demande le plein écran paysage ; quitter le
   plein écran ne quitte pas le masque. Les boutons Lentille − et +
   du menu masque règlent la correction optique : le réglage est
   conservé dans le navigateur, plein écran ou fenêtre, d'une
   visite à l'autre. Lentille − ne rallume jamais une correction
   éteinte. Un glisser manuel déplace la cible et prend la main
   sur les capteurs jusqu'à la sortie du masque.
![Vidéo plein écran pendant un flux de test généré](images/portail-flux-test-salon.jpg)

*Le direct plein écran, ici pendant un flux de test généré avec les personnages du projet. La barre du haut donne l'état de la carte et ON AIR pendant la diffusion ; les icônes du bas ouvrent le plein écran, le masque SBS, la transcription quand elle est autorisée et compatible, et la galerie.*

![Menu du masque SBS avec correction lentille](images/sbs-menu-lentille.jpg)

*Dans le masque, le menu est fixe dans chaque œil : plein écran, correction lentille, sortie du masque et vidéos enregistrées.*

5. Si le bouton ne bascule pas, tapez à la main l'adresse indiquée sur la
   page d'accueil : `http://192.168.4.1/` en mode point d'accès, ou
   `droneviewer.local`.
6. Tant que le drone ne diffuse pas, un village en traveling lent
   remplace l'écran noir. Dès que le flux réel arrive, il prend la
   place automatiquement ; si le flux se perd, l'attente revient.

La séquence complète, en captures, est dans
[Sur le terrain en mode point d'accès](Sur-le-terrain-en-mode-point-d-acces).
[Sur le terrain en mode point d'accès](Sur-le-terrain-en-mode-point-d-acces).

En mode client seulement (boîtier connecté au Wi-Fi de la maison,
jamais en point d'accès terrain), une icône TV apparaît en haut à
droite de la vidéo. Touchez-la : le boîtier cherche les écrans
Chromecast et Android TV du même réseau. S'il n'y en a qu'un,
le direct part tout de suite ; s'il y en a plusieurs, la liste
des écrans s'affiche et c'est vous qui choisissez, jamais le
premier par défaut. Chaque écran de la liste montre son état,
et son bouton Arrêter ne coupe que cet écran-là, les autres
continuent. Aucune adresse à recopier. Si aucune TV n'apparaît, vérifiez
qu'elle est allumée et sur le même Wi-Fi ; un lien de secours
replié reste disponible dans le panneau. L'image TV passe en
HLS, donc avec plus de retard que sur le téléphone. Sur une TV Philips Titan OS, l'application « Casting by AirServer » ne suffit pas : vérifié en réel, cette TV n'accepte en Cast que certaines applications de services connus et refuse le récepteur vidéo générique, même AirServer ouverte. Le panneau le dit alors clairement et propose l'adresse du portail à ouvrir dans le navigateur de la TV. La galerie
DLNA reste pour les vidéos enregistrées, hors vol. Les
enregistrements en MP4 fragmenté, qu'un lecteur comme VLC sur
Android TV peut afficher en écran noir, sont remuxés sans
transcodage en MP4 classique à la première lecture DLNA, puis mis
en cache sur la carte. La galerie admin est exactement la galerie publique, mêmes cartes, même lecteur, même largeur, avec seulement les boutons Supprimer et Supprimer l'IA en plus. Chaque vidéo affiche sa première image dès le premier segment d'environ une seconde et démarre en lecture progressive, sans attendre le téléchargement complet, avec ses sous-titres quand ils existent. Pour le Cast natif du lecteur, la page demande au navigateur de chercher un écran compatible pour chaque vidéo : quand il en trouve un, le bouton Cast apparaît dans le menu du lecteur, à côté du PiP. Le bouton « Envoyer à la TV » reste le repli : le boîtier envoie alors cette vidéo, sous-titres compris, vers l'écran choisi, ce qui couvre aussi les cas où le récepteur ne sait pas ouvrir l'adresse du navigateur, par exemple l'administration authentifiée ou le HTTPS auto-signé.

Quand l'organisateur l'autorise et que votre navigateur est
compatible, l'icône document et micro vous propose de
contribuer aux sous-titres en direct : la parole captée autour
du pilote est transcrite, de préférence localement sur votre
appareil, et vos phrases rejoignent le souvenir collectif de
la session. C'est encore expérimental, en best efforts :
des phrases peuvent manquer, sans conséquence pour le direct.
