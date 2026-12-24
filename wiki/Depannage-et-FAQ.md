# Dépannage et FAQ

**Je ne sais pas dans quel mode est la carte.** LED fixe = cliente
connectée ; LED clignotante = point d'accès actif ; trois éclats
courts puis un long en boucle = point d'accès + client. Un appui
court sur PWR passe au mode suivant du cycle client → point
d'accès → point d'accès + client → client. L'annonce Bluetooth en
début de session donne aussi le mode et l'adresse.

**L'administration recommande le point d'accès seul.** Vous êtes en
mode point d'accès + client sans box connue attachée. Les recherches
répétées de la box peuvent perturber les spectateurs ; basculez en
point d'accès seul depuis la popup, ou fermez-la si vous voulez rester
en mode combiné pour cet épisode.

**La vidéo saccade.** Presque toujours l'encodage source : B-frames,
images clés énormes en rafale, débit non lissé. Un flux temps réel sans
B-frames se comporte bien. Réglage de référence dans le
[Retour d'expérience](Retour-d-experience).

**Image noire dans le navigateur.** Vérifiez qu'un vrai flux arrive
(« Now playing » dans l'admin), rechargez le portail, et méfiez-vous des
encodages sans vraie image clé complète (intra-refresh) : un spectateur qui
arrive en cours de flux ne peut pas démarrer.

**La page s'affiche via un tunnel/proxy public mais pas la vidéo.**
WebRTC passe en UDP direct entre navigateur et carte ; un reverse proxy
HTTP ne transporte pas la vidéo. Exposer la page ne
suffit pas, et exposer l'admin publiquement est déconseillé.

**Le téléphone du pilote perd Internet sur l'AP.** C'est attendu : l'AP de
terrain est local. L'Internet Gateway donne Internet à la carte seule,
pas aux spectateurs ni au pilote.

**`droneviewer.local` ne répond pas.** Selon le réseau, le mDNS peut être
bloqué ; utilisez l'adresse IP annoncée en Bluetooth, 192.168.4.1 en mode
point d'accès.

**Mise à jour système bloquée / reboot refusé.** Un gestionnaire de
paquets attend peut-être une réponse à une question de configuration dans
un terminal fermé. Terminez la configuration proprement avant de
redémarrer, ne forcez pas.
