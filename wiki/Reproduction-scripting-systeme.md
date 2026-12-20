# Reproduction par scripting système

Installer directement sur la carte, sans Ansible, avec le script shell du
dépôt principal : `scripts/install.sh`. Il est lisible et modifiable, les
variables sont en tête ; lisez-le avant de l'exécuter, comme tout script
lancé en root.

Principes : paquets apt, utilisateur dédié, code applicatif et configs
rendues depuis les templates du dépôt, go2rtc selon l'architecture, unités
systemd. Aucun secret dans le script ; réseaux connus et hash admin
existants ne sont jamais écrasés. La désactivation de NetworkManager /
systemd-networkd ne se fait qu'avec `DV_DISABLE_NETWORK_MANAGERS=1`, en
connaissance de cause, car droneviewer pilote hostapd, wpa_supplicant et
dhcpcd lui-même.

Limites : le script n'installe que go2rtc (MediaMTX reste du ressort
Ansible/manuel) et n'a pas été exécuté sur une seconde carte de référence.
Voir aussi [Reproduction Ansible](Reproduction-Ansible).
