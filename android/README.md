# droneviewer Android (sans root)

Déclinaison Android du système droneviewer, pour un ancien
téléphone dédié (testé visé : OnePlus 5, Android 10 officiel =
API 29 minimum, compatible Android 10 et ultérieur).

Sans root, donc sans les fonctions qui l'exigent : pas de
portail captif système ni de DNS forcé, pas de point d'accès
ouvert sans mot de passe (Android impose un hotspot local avec
SSID et mot de passe générés), pas de bascule AP/client, pas de
LED, pas de bouton physique, pas d'Internet Gateway radio.

Ce qui reste, le cœur : hotspot local Android, serveur vidéo
go2rtc embarqué (RTMP 1935 en entrée DJI Fly™, WebRTC en sortie),
page spectateur servie en HTTP sur le hotspot, vidéo plein écran
et mode SBS Cardboard dans le navigateur des accompagnants.

Usage : ouvrir l'app, autoriser la localisation (exigée par
Android pour le hotspot local), démarrer, communiquer le SSID et
le mot de passe affichés aux accompagnants, connecter le
téléphone pilote au hotspot, pousser le flux DJI Fly en RTMP
720P vers l'URL affichée, les accompagnants ouvrent l'adresse du
portail affichée.

---

*DJI et DJI Fly sont des marques de SZ DJI Technology Co., Ltd. droneviewer est un projet indépendant, sans affiliation avec SZ DJI Technology Co., Ltd., et n'est ni approuvé ni parrainé par elle.*
