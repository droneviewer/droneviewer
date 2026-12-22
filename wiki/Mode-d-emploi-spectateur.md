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
   En masque, une petite cible au centre de chaque œil sert à viser :
   bougez la tête, le menu vient sous la cible, visez un bouton environ
   une seconde pour le déclencher. Sans mouvement, l'interface
   disparaît pour libérer la vue ; un mouvement la fait revenir.
   Selon le navigateur, le gyroscope peut demander une autorisation
   ou rester indisponible en http local (Chrome Android refuse les
   capteurs hors contexte sécurisé) : un message le dit dans le
   masque, glissez alors le doigt pour amener un bouton sous la
   cible, ou touchez directement le bouton.
5. Si le bouton ne bascule pas, tapez à la main l'adresse indiquée sur la
   page d'accueil : `http://192.168.4.1/` en mode point d'accès, ou
   `droneviewer.local`.
6. Tant que le drone ne diffuse pas, un village en traveling lent
   remplace l'écran noir. Dès que le flux réel arrive, il prend la
   place automatiquement ; si le flux se perd, l'attente revient.

La séquence complète, en captures, est dans
[Sur le terrain en mode point d'accès](Sur-le-terrain-en-mode-point-d-acces).
