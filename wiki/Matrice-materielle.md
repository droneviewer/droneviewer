# Matrice matérielle

Les fonctionnalités de droneviewer sont **très dépendantes du matériel** :
processeur, mémoire, carte réseau Wi-Fi, versions et bandes Wi-Fi et
Bluetooth, antenne, stockage, thermique, LED, bouton et GPIO. Le logiciel
ne peut pas inventer une radio 5 GHz, une deuxième antenne, un encodeur
vidéo ou une batterie qui n'existent pas sur la carte.

Cette page situe le prototype de référence, une Banana Pi M2 Zero, par
rapport à d'autres classes de petites cartes Linux. Elle sert à choisir une
carte en connaissance de cause, pas à promettre qu'une fonction marchera
partout : seul le prototype Banana Pi M2 Zero a été testé en conditions
réelles dans ce projet. Pour les autres classes de cartes, les cases sont
des **estimations d'après les spécifications**, à valider sur le matériel,
avec le pilote et le firmware réellement installés.

Légende : ✅ possible ou validé · ◐ partiel, dégradé ou à valider ·
❌ non disponible sur la carte · ⚠ possible mais avec contrepartie notable.

## De quoi chaque fonctionnalité dépend

- **CPU et RAM** : réemballer un flux H.264 sans le réencoder coûte peu,
  mais portail, admin, analytics, enregistrement, relais et démo tournent
  en parallèle. Un monocœur ancien peut suffire au flux seul et peiner dès
  que tout tourne ensemble. La RAM conditionne les tampons vidéo, le cache
  d'images clés et le nombre de spectateurs simultanés.
- **Radio Wi-Fi** : bandes (2,4 GHz seul ou 2,4 + 5 GHz), norme
  (802.11n, ac, ax), largeur de canal, nombre de flux spatiaux, et surtout
  les combinaisons d'interfaces annoncées par le pilote : point d'accès
  seul, client seul, ou **AP + client simultanés** (indispensable à
  l'Internet Gateway). Sur une seule radio, AP et client partagent le même
  canal ; l'attachement à un partage de connexion peut déplacer le canal de
  l'AP et provoquer une micro-coupure chez les spectateurs.
- **Antenne** : une antenne externe sur connecteur u.FL change la portée
  réelle bien plus qu'une ligne de spécification. Une antenne imprimée sur
  le circuit imprimé est compacte mais souvent moins bonne, et son
  orientation compte.
- **Bluetooth** : version (4.1, 4.2, 5.0…), BLE ou non, et partage de
  l'antenne et de la bande 2,4 GHz avec le Wi-Fi. Ici, le Bluetooth sert à
  annoncer le mode et l'adresse IP ; pendant un flux, il est arrêté pour
  libérer l'airtime.
- **Stockage** : la microSD conditionne l'enregistrement vidéo, la galerie
  et la tenue aux coupures d'alimentation. Un SSD NVMe ou eMMC change la
  donne, au prix d'un adaptateur, de la place et de la consommation.
- **Thermique et alimentation** : une carte plus puissante chauffe plus et
  demande une alimentation plus costaude, parfois un ventilateur ou un
  dissipateur. En plein soleil, le bridage thermique peut annuler le gain
  de performance.
- **LED, bouton, GPIO** : savoir le mode sans sortir un téléphone suppose
  une LED pilotable lisible ; basculer AP/client d'un appui suppose un
  bouton relié au système. Toutes les cartes n'exposent pas ces éléments
  de la même façon.

## La carte de référence et les autres classes de cartes

| | Banana Pi M2 Zero (référence, validée) | Petite carte comparable, 2,4 GHz seul | Carte plus puissante, double bande |
|---|---|---|---|
| Processeur | Allwinner H2+, 4× Cortex-A7 | monocœur ou quadricœur ancien | quadricœur 64 bits récent |
| RAM | 512 Mio | 512 Mio ou moins | 1 Gio et plus |
| Wi-Fi | AP6212 / BCM43438, 2,4 GHz 802.11b/g/n, HT20 mono-flux | 2,4 GHz 802.11n le plus souvent | 2,4 + 5 GHz 802.11ac/ax |
| Bluetooth | 4.1 / BLE | 4.x / BLE selon module | 5.0 / BLE le plus souvent |
| Antenne | externe u.FL (selon montage) | imprimée ou externe selon carte | imprimée ou externe selon carte |
| Ethernet | ❌ | selon carte | souvent présent |
| Stockage | microSD | microSD | microSD, parfois eMMC/NVMe |
| Bouton / LED | bouton PWR GPIO, 1 LED pilotable | variable, souvent à câbler | variable |
| Taille / consommation | très petite, frugale | très petite, frugale | plus grande, alimentation et chauffe supérieures |

## Matrice des fonctionnalités

| Fonctionnalité | Banana Pi M2 Zero | Petite carte comparable | Carte plus puissante |
|---|---|---|---|
| AP ouvert + portail captif | ✅ validé | ◐ selon radio et CPU, à valider | ✅ attendu |
| Vidéo WebRTC 720p, 1–2 spectateurs | ✅ validé | ◐ réemballage léger, marge CPU à valider | ✅ attendu, plus de marge |
| Vue SBS Cardboard | ✅ côté téléphone, carte peu sollicitée | ✅ côté téléphone | ✅ |
| Bascule client/AP par bouton physique | ✅ bouton PWR GPIO | ◐ si bouton ou GPIO câblé | ◐ si bouton ou GPIO câblé |
| LED de mode fixe/clignotante | ✅ 1 LED pilotable | ◐ si LED pilotable exposée | ◐ si LED pilotable exposée |
| Annonce Bluetooth mode + IP | ✅ BT 4.1/BLE | ◐ si Bluetooth/BLE présent | ✅ attendu |
| Internet Gateway AP + client simultanés | ✅ validé, même canal, micro-coupure à l'attache | ◐ combinaison AP+STA selon firmware/pilote | ◐ double bande utile, AP+STA selon firmware/pilote |
| Partage de connexion 5 GHz en Internet Gateway | ❌ radio 2,4 GHz seulement | ❌ si radio 2,4 GHz seul | ✅ si AP+STA validé |
| Enregistrement SD sans transcodage | ✅ validé | ◐ débit et écriture SD à valider | ✅ attendu |
| Galerie web + DLNA hors vol | ✅ validé | ◐ service léger, transferts selon carte | ✅ |
| Relais RTMP sortant + audio silencieux | ✅ validé localement | ◐ copie de flux, marge CPU à valider | ✅ |
| Analytics + admin pendant le flux | ✅ validé | ◐ à alléger si CPU/RAM justes | ✅ |
| Mode démo depuis la galerie | ✅ validé | ◐ pacing logiciel à valider | ✅ |
| Nombre de spectateurs simultanés | ◐ pensé pour ~2, airtime 2,4 GHz HT20 | ◐ idem | ◐ mieux en 5 GHz si AP+STA le permet |
| Portée AP terrain | ✅ antenne externe décisive | ◐ dépend surtout de l'antenne | ◐ dépend surtout de l'antenne |
| Autonomie sur batterie USB | ✅ frugale | ✅ frugale | ⚠ consommation supérieure |
| Tenue thermique sans dissipateur | ◐ validé en intérieur, soleil d'été à surveiller | ◐ selon dissipation | ⚠ dissipateur/ventilation souvent nécessaires sous charge |

Deux avertissements de lecture :

- **AP + client simultanés** n'est pas qu'une question de puce : le pilote
  (`brcmfmac` pour la radio Broadcom/Cypress de référence), le firmware de la puce et
  le fichier de calibration décident des combinaisons d'interfaces et des
  canaux autorisés. Sur la Banana Pi de référence, `iw list` annonce
  AP + client sur un seul canal, et l'Internet Gateway a été validée en
  réel. Sur les autres cartes, vérifiez `iw list` avant de promettre la
  fonction.
- **Le CPU ne fait pas tout** : la fluidité perçue dépend autant de
  l'encodage source, de l'airtime Wi-Fi partagé et du tampon du navigateur
  que de la puissance de calcul. Voir le
  [Retour d'expérience](Retour-d-experience).

## Ce que nous n'avons pas mis en œuvre, faute de matériel embarqué

Sur la Banana Pi M2 Zero de référence, plusieurs idées ont été écartées ou
différées parce que la carte ne les embarque pas :

- **Wi-Fi 5 GHz et 802.11ac/ax** : la radio AP6212 est 2,4 GHz 802.11n
  HT20 mono-flux. Pas de bande moins encombrée, pas de canal large, débit
  radio plafonné, et le partage de connexion du téléphone doit émettre en
  2,4 GHz pour l'Internet Gateway.
- **Double radio / canaux séparés** : une seule radio, donc AP et client
  sur le même canal, scans hors-canal qui perturbent l'airtime, et
  micro-coupure quand l'Internet Gateway s'attache. Une seconde radio
  (clé USB Wi-Fi, carte double bande simultanée) débloquerait des canaux
  indépendants, au prix de la taille, de la consommation et de la
  complexité des pilotes.
- **Transcodage et 1080p confortable** : pas d'encodeur vidéo exploitable
  simplement dans cette pile logicielle, CPU Cortex-A7 et 512 Mio de RAM.
  droneviewer réemballe le H.264 reçu, il ne le réencode pas, ne
  redimensionne pas et n'ajoute pas de piste audio réelle. Une carte avec
  encodeur matériel et plus de RAM permettrait des profils par spectateur,
  du 1080p ou de l'adaptation de débit, avec chaleur et consommation en
  plus.
- **Ethernet de secours** : aucun port filaire. À domicile comme sur le
  terrain, tout passe par le Wi-Fi, y compris l'administration et SSH. Un
  port Ethernet simplifierait le débogage et offrirait un uplink stable,
  mais agrandit la carte.
- **Vraie stéréoscopie** : une seule caméra de drone, donc le SBS duplique
  la même image pour les deux yeux. Deux flux synchrones demanderaient une
  seconde source vidéo et la bande passante pour la transporter.
- **GPS, capteurs, batterie/UPS intégrés** : pas de position, pas de
  jauge de batterie, pas d'arrêt propre garanti en cas de coupure. La
  carte suppose une alimentation externe et un arrêt par bouton ou par
  l'admin.
- **Écran et caméra propres** : pas d'affichage d'état embarqué au-delà de
  la LED, pas de caméra locale. Un petit écran aiderait sur le terrain,
  au prix de la consommation et de l'encombrement.
- **Stockage rapide et durable** : microSD seulement, écritures à ménager,
  quota et rotation des enregistrements nécessaires. eMMC ou NVMe
  amélioreraient débit, endurance et temps de démarrage.
- **Bluetooth longue portée / BLE 5** : Bluetooth 4.1, antenne partagée
  avec le Wi-Fi 2,4 GHz. L'annonce d'IP reste un secours de proximité,
  pas un canal de contrôle à distance.
- **Wi-Fi 6/6E, MU-MIMO, nombreux spectateurs** : la radio mono-flux
  borne le nombre de spectateurs et le débit par spectateur. Servir une
  petite foule demanderait une radio moderne multi-flux, donc une autre
  classe de carte ou un point d'accès dédié.

## Choisir une carte, en résumé

- **Banana Pi M2 Zero** : le prototype validé, très petite, frugale,
  antenne externe possible, bouton et LED exploitables ; radio 2,4 GHz
  seulement et support logiciel communautaire.
- **Petite carte comparable** : envisageable si la radio annonce AP+client
  simultanés et si CPU/RAM suffisent à tout faire tourner ensemble ;
  bouton, LED, antenne et portée sont à vérifier carte par carte.
- **Carte plus puissante double bande** : la marge partout, CPU, RAM,
  parfois Ethernet et stockage rapide ; contreparties réelles sur le
  terrain : taille, alimentation, chaleur. Surdimensionnée pour
  2 spectateurs, pertinente si l'on vise transcodage, nombreux spectateurs
  ou enregistrement intensif.

Dans tous les cas, validez sur la carte réelle : `iw list` pour les
combinaisons AP/client, température sous flux, débit AP mesuré, tenue de
l'alimentation, et comportement du téléphone pilote. Une ligne de
spécification ne remplace pas un essai sur le terrain.
