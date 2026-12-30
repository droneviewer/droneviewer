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

**La carte disparaît complètement du réseau.** Deux disparitions
complètes ont été observées les 29 et 30 décembre 2026, pendant un
prototype de transcription puis pendant un déploiement, sans
surchauffe relevée (maximum de soirée 53,8 °C). La cause n'est pas
tranchée entre alimentation qui s'effondre, gel complet du système
ou de la radio : la carte ne remonte ni tension ni courant, et un
gel ne laisse pas toujours de trace. Garde-fous en place : journal
persistant synchronisé toutes les 10 s et conservé 14 jours,
watchdog matériel systemd quand la carte en expose un, redémarrage
automatique 10 s après un panic noyau, mise à jour qui redémarre les
services applicatifs d'abord et le réseau en dernier avec des délais
bornés déclenchant le retour arrière. Au retour de la carte, avant
tout redéploiement : relever le marqueur installé, les services en
échec et les journaux du démarrage précédent (erreurs MMC, ext4,
OOM, panic), puis tester une alimentation et un câble différents,
car un bloc ou un câble qui tient mal la tension sous charge reste
le suspect le plus simple à éliminer.
