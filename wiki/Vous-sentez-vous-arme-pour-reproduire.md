# Vous sentez-vous armé pour reproduire ?

Reproduire droneviewer, ce n'est pas seulement recopier un programme :
c'est assembler une petite carte Linux, un réseau Wi-Fi qui change de
rôle selon le terrain, un flux vidéo en direct, une interface pour des
spectateurs qui n'installeront rien, et les garde-fous qui permettent
de s'en sortir quand quelque chose se passe mal loin de chez soi.

Cette page donne un profil de référence, avec des jauges indicatives,
pour aider chacun à se situer avant de se lancer : profil avoisinant,
hors scope pour l'instant, ou au contraire sur-compétant par rapport
au besoin. Ce n'est ni un examen ni un prérequis officiel : on peut
très bien reproduire la solution en étant plus faible sur un axe et
plus fort sur un autre, à condition de savoir où l'on mettra plus de
temps, et où il faudra apprendre ou se faire aider.

## Profil métier probable

- Chef de projet technique — ████████░░ 80 %
- Administrateur systèmes et réseaux — ████████░░ 80 %
- Ingénieur intégration / systèmes embarqués — ███████░░░ 70 %
- Responsable informatique PME — ██████░░░░ 60 %
- Développeur d'intégration — ██████░░░░ 60 %
- Formateur technique — ████░░░░░░ 40 %

## Compétences

- Architecture et conception de systèmes — ████████░░ 80 %
- Administration Linux et services — █████████░ 90 %
- Réseaux, Wi-Fi, VPN, DNS — ████████░░ 80 %
- Sécurité, gestion des accès et des secrets — ████████░░ 80 %
- Développement Python et web — ██████░░░░ 60 %
- Systèmes embarqués et prototypage matériel — ███████░░░ 70 %
- Vidéo réseau et temps réel — ███████░░░ 70 %
- Gestion de projet, priorisation, arbitrages — ████████░░ 80 %
- Tests, diagnostic, résolution d'incidents — █████████░ 90 %
- Documentation technique — ████████░░ 80 %
- Relation utilisateur et ergonomie — ████████░░ 80 %
- Gestion budgétaire et achats techniques — █████████░ 90 %
- Veille technologique — █████████░ 90 %
- Conformité, licences, protection des données — ██████░░░░ 60 %
- Travail en autonomie — █████████░ 90 %
- Pédagogie et transmission — ███████░░░ 70 %

## Comment se situer

**Profil avoisinant.** Vous êtes à l'aise sous Linux, vous savez lire
un journal système, configurer un réseau Wi-Fi et un DNS local, et
vous avez déjà mené un petit projet technique de bout en bout, tests
et documentation compris. La reproduction est à votre portée ; les
pages [Architecture technique](Architecture-technique),
[Matrice matérielle](Matrice-materielle) et les trois pages de
reproduction — [vibe coding](Reproduction-vibe-coding),
[Ansible](Reproduction-Ansible),
[scripting système](Reproduction-scripting-systeme) — donnent le
chemin, chacune à son niveau d'automatisation.

**Hors scope pour l'instant.** Si l'administration Linux, les réseaux
ou le diagnostic d'incident sont des terrains inconnus, la reproduction
complète risque de devenir un long parcours d'apprentissage avant même
le premier vol partagé. Ce n'est pas une impasse : commencer par
utiliser la solution telle quelle, puis descendre progressivement dans
les couches — d'abord l'usage, ensuite la configuration, enfin le
code — reste une voie raisonnable. Les axes à renforcer en priorité
sont l'administration Linux et services, les réseaux et le diagnostic.

**Sur-compétant.** Si vos jauges dépassent nettement ce profil, par
exemple en vidéo temps réel, en embarqué ou en développement, la
reproduction ne devrait pas vous poser de difficulté particulière.
Votre apport le plus utile sera alors ailleurs : éprouver la solution
sur le terrain, signaler ce qui casse dans des conditions que nous
n'avons pas rencontrées, et garder à l'esprit la contrainte centrale
du projet — une petite carte, une seule radio, des spectateurs qui ne
doivent rien installer, et un opérateur qui a mieux à faire que de
lire des écrans pendant un vol.

## Le point qui compte le plus

Au-delà des jauges, la qualité qui fait la différence sur ce projet
est le diagnostic en conditions réelles : observer ce que disent les
journaux, confronter l'observation au ressenti terrain, et mettre en
place des garde-fous avant de chercher la perfection. C'est elle qui
transforme un prototype qui marche à la maison en une solution que
l'on ose emporter devant des spectateurs.
