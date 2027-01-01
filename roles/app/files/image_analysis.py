#!/usr/bin/env python3
"""Post-production locale des vidéos : image et bande-son.

La post-production traite toutes les vidéos de la galerie avec tous
les modèles et toutes leurs déclinaisons, par cycles complets,
uniquement quand la carte n'a aucune activité, en priorité basse.
Ce temps d'inactivité remplace la veille : il sert à enrichir les
sous-titres au lieu de rester inutilisé. Chaque nouveau cycle échantillonne les
images à un autre instant. Après quatre cycles complets consécutifs
sans changement des sous-titres, la vidéo est considérée comme
traitée et sort définitivement des cycles suivants. Elle se suspend
dès qu'une activité apparaît : administration, portail, flux,
enregistrement, relais, démo, spectateur ou charge externe ; elle
reprendra plus tard, elle n'est pas urgente. Pendant un vol,
l'analyse live utilise seulement le modèle léger rapide, en
priorité moindre que les spectateurs, et dépose ses mentions dans
la même file que la transcription spectateur. Elle complète la
post-production, elle ne la remplace pas.

Modèles PP-PicoDet officiels PaddlePaddle/PaddleDetection (Apache-2.0)
pour les objets COCO, plus Places365 ResNet18 (poids CSAILVision sous
CC BY, conversion ONNX documentée et épinglée par empreinte) pour les
scènes : maison, château, immeuble, village, forêt, champ. Chaque
modèle est téléchargé une fois, empreinte SHA-256 vérifiée, puis
utilisé hors ligne. Aucune personne n'est identifiée : la classe dit
seulement « personne ».
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.request

import audio_transcription
import dvconfig
import model3d
import subtitles
import transcription

CONF = dvconfig.CONF
MEDIA = CONF["DV_MEDIA_DIR"]
CONFIG = CONF["DV_ETC_DIR"] + "/recording.json"
STATE = os.path.join(os.path.dirname(MEDIA.rstrip("/")),
                     "image-analysis-state.json")
MODEL_DIR = os.path.join(os.path.dirname(MEDIA.rstrip("/")), "models")
DETECTOR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "image-detector-armhf")
GO2RTC = ("127.0.0.1", dvconfig.get_int("DV_GO2RTC_PORT", 1984))
MAX_TEMP_C = float(CONF.get("DV_IMAGE_ANALYSIS_MAX_TEMP_C", "70"))
MAX_LOAD = float(CONF.get("DV_IMAGE_ANALYSIS_MAX_LOAD", "0.35"))
ADMIN_ACTIVITY = CONF["DV_RUN_DIR"] + "/admin-activity"
PORTAL_ACTIVITY = CONF["DV_RUN_DIR"] + "/portal-activity"
ADMIN_QUIET_SECONDS = 20
THRESHOLD = 0.55
STRONG = 0.85
# Une mention image est un clin d'œil, pas un bandeau permanent :
# quatre secondes au plus, trois étiquettes au plus, une seule à
# la fois et deux secondes de silence avant la suivante. Sans ces
# bornes, les cycles décalés empilaient des mentions identiques
# qui couvraient l'image.
MAX_IMAGE_CUE_SECONDS = 4.0
IMAGE_CUE_GAP_SECONDS = 2.0
MAX_IMAGE_LABELS = 3
# Au-delà, l'instant réel d'une ancienne mention chaînée est perdu.
COLLAPSED_IMAGE_CUE_SECONDS = 16.0
MAX_CAPTURES_PER_TASK = 240
MAX_CAPTURES_PER_INSTANT = 3
# Captures v2 : registre de detections par video, selection globale.
CAPTURE_ALGORITHM_VERSION = 2
MAX_CAPTURES_PER_VIDEO = 180
CAPTURE_BUCKET_SECONDS = 10.0
MAX_CAPTURES_PER_BUCKET = 2
MAX_CAPTURE_CANDIDATES = 4000
# En vue aérienne, ces classes sont confondues avec des toits, des
# routes ou le drone lui-même : seuil haut et voisin obligatoire.
STRICT_CLASS_THRESHOLDS = {4: 0.75, 5: 0.70, 6: 0.75, 8: 0.75}
UNCHANGED_CYCLES_TO_TREAT = 4

MODELS = {
    "picodet-xs-320": {
        "label": "PP-PicoDet-XS 320 — direct rapide, objets nets",
        "usage": ("live", "postproduction"),
        "side": 320, "interval": 4,
        "file": "picodet_xs_320_lcnet_postprocessed.onnx",
        "size": 2871062,
        "sha256": "3b8e7687122d70b1615734827b19f28e24cde83cb59b4d27845a3566da4b8510",
    },
    "picodet-s-320": {
        "label": "PP-PicoDet-S 320 — live équilibré, post-production",
        "usage": ("live", "postproduction"),
        "side": 320, "interval": 4,
        "file": "picodet_s_320_lcnet_postprocessed.onnx",
        "size": 4792914,
        "sha256": "09fc88131be8ad224f13739a5cf8fc838600d76a77539af7f0400fa90506c5f3",
    },
    "picodet-xs-416": {
        "label": "PP-PicoDet-XS 416 — live petits sujets, post-production",
        "usage": ("live", "postproduction"),
        "side": 416, "interval": 6,
        "file": "picodet_xs_416_lcnet_postprocessed.onnx",
        "size": 2888740,
        "sha256": "4fcf5f88f1d72a3b07f9b365c359c4b9624aa57f4e68b789110bcdf9ff29f408",
    },
    "picodet-s-416": {
        "label": "PP-PicoDet-S 416 — post-production précise, plus lente",
        "usage": ("postproduction",),
        "side": 416, "interval": 8,
        "file": "picodet_s_416_lcnet_postprocessed.onnx",
        "size": 4810592,
        "sha256": "4b717e3f68f170fafd922c3c7978e52b6ad2ab3615d26b407e7d9aba44eb790f",
    },
    "places365-resnet18": {
        "label": "Places365 ResNet18 — post-production, scènes "
                 "maison château village forêt",
        "usage": ("postproduction",),
        "kind": "places365",
        "width": 224, "height": 224, "interval": 8,
        "threshold": 0.18, "strong": 0.45,
        "file": "places_fp16.onnx",
        "size": 45500025,
        "sha256": "c076eeab9d1cc9679ffa08f93c2e3cb5c74734577b2c7221a60f53c57567042a",
        "url_key": "DV_PLACES365_MODEL_BASE_URL",
    },
}
# PP-PicoDet : objets COCO en BGR lettreboxé, seuil et score fort
# historiques. Les autres modèles déclarent les leurs dans MODELS.
for _model in MODELS.values():
    _model.setdefault("kind", "picodet")
    if "side" in _model:
        _model.setdefault("width", _model["side"])
        _model.setdefault("height", _model["side"])
    _model.setdefault("threshold", THRESHOLD)
    _model.setdefault("strong", STRONG)
MODEL_BASE = CONF["DV_IMAGE_MODEL_BASE_URL"]
DEFAULT_LIVE_MODEL = "picodet-xs-320"
DEFAULT_POSTPRODUCTION_MODEL = "picodet-s-320"
DEFAULT_MODEL = DEFAULT_POSTPRODUCTION_MODEL
LIVE_MODELS = {key: value for key, value in MODELS.items()
               if "live" in value["usage"]}
POSTPRODUCTION_MODELS = {key: value for key, value in MODELS.items()
                         if "postproduction" in value["usage"]}


def selected_postproduction_models(cfg=None):
    """Modèles cochés pour les cycles, dans l'ordre du catalogue.

    Sans choix enregistré, ou avec un choix vide ou inconnu, tous
    les modèles passent : c'est le comportement historique.
    """
    wanted = (cfg or {}).get("image_postproduction_models")
    if not isinstance(wanted, (list, tuple, set)):
        return list(POSTPRODUCTION_MODELS)
    selected = [model_id for model_id in POSTPRODUCTION_MODELS
                if model_id in wanted]
    return selected or list(POSTPRODUCTION_MODELS)

# Toutes les classes COCO du modèle, en français : tout ce que
# le modèle remarque peut enrichir les sous-titres, sans liste
# de mots clés restrictive. Les seuils et la confirmation sur
# échantillons voisins restent les garde-fous contre le bruit.
CLASSES = {
    0: "une personne",
    1: "un vélo",
    2: "une voiture",
    3: "une moto",
    4: "un avion",
    5: "un bus",
    6: "un train",
    7: "un camion",
    8: "un bateau",
    9: "un feu de circulation",
    10: "une bouche d'incendie",
    11: "un panneau stop",
    12: "un parcmètre",
    13: "un banc",
    14: "un oiseau",
    15: "un chat",
    16: "un chien",
    17: "un cheval",
    18: "un mouton",
    19: "une vache",
    20: "un éléphant",
    21: "un ours",
    22: "un zèbre",
    23: "une girafe",
    24: "un sac à dos",
    25: "un parapluie",
    26: "un sac à main",
    27: "une cravate",
    28: "une valise",
    29: "un frisbee",
    30: "des skis",
    31: "un snowboard",
    32: "un ballon de sport",
    33: "un cerf-volant",
    34: "une batte de baseball",
    35: "un gant de baseball",
    36: "un skateboard",
    37: "une planche de surf",
    38: "une raquette de tennis",
    39: "une bouteille",
    40: "un verre à vin",
    41: "une tasse",
    42: "une fourchette",
    43: "un couteau",
    44: "une cuillère",
    45: "un bol",
    46: "une banane",
    47: "une pomme",
    48: "un sandwich",
    49: "une orange",
    50: "un brocoli",
    51: "une carotte",
    52: "un hot-dog",
    53: "une pizza",
    54: "un beignet",
    55: "un gâteau",
    56: "une chaise",
    57: "un canapé",
    58: "une plante en pot",
    59: "un lit",
    60: "une table à manger",
    61: "des toilettes",
    62: "un téléviseur",
    63: "un ordinateur portable",
    64: "une souris d'ordinateur",
    65: "une télécommande",
    66: "un clavier d'ordinateur",
    67: "un téléphone portable",
    68: "un micro-ondes",
    69: "un four",
    70: "un grille-pain",
    71: "un évier",
    72: "un réfrigérateur",
    73: "un livre",
    74: "une horloge",
    75: "un vase",
    76: "des ciseaux",
    77: "un ours en peluche",
    78: "un sèche-cheveux",
    79: "une brosse à dents",
}

# Toutes les classes de scène Places365, en français, dans
# l’ordre officiel categories_places365.txt : tout ce que le
# modèle remarque peut enrichir les sous-titres.
SCENE_CLASSES = {
    0: "un terrain d'aviation",
    1: "une cabine d'avion",
    2: "un terminal d'aéroport",
    3: "une alcôve",
    4: "une ruelle",
    5: "un amphithéâtre",
    6: "une salle de jeux d'arcade",
    7: "un parc d'attractions",
    8: "un immeuble",
    9: "un aquarium",
    10: "un aqueduc",
    11: "une arcade",
    12: "une arche",
    13: "des fouilles archéologiques",
    14: "des archives",
    15: "une patinoire de hockey",
    16: "une salle de spectacle",
    17: "une arène de rodéo",
    18: "une base militaire",
    19: "une galerie d'art",
    20: "une école d'art",
    21: "un atelier d'art",
    22: "un loft d'artiste",
    23: "une chaîne de montage",
    24: "un terrain d'athlétisme",
    25: "un atrium",
    26: "un grenier",
    27: "un auditorium",
    28: "une usine automobile",
    29: "un showroom automobile",
    30: "des badlands",
    31: "une boulangerie",
    32: "un balcon extérieur",
    33: "un balcon intérieur",
    34: "une piscine à balles",
    35: "une salle de bal",
    36: "une forêt de bambous",
    37: "un coffre-fort de banque",
    38: "une salle de banquet",
    39: "un bar",
    40: "une grange",
    41: "une porte de grange",
    42: "un terrain de baseball",
    43: "un sous-sol",
    44: "un terrain de basket intérieur",
    45: "une salle de bain",
    46: "un bazar intérieur",
    47: "un bazar extérieur",
    48: "une plage",
    49: "une maison de plage",
    50: "un salon de beauté",
    51: "une chambre à coucher",
    52: "une chambre",
    53: "un jardin de brasserie",
    54: "une brasserie",
    55: "une couchette",
    56: "un laboratoire de biologie",
    57: "une promenade en bois",
    58: "un pont de bateau",
    59: "un hangar à bateaux",
    60: "une librairie",
    61: "un stand intérieur",
    62: "un jardin botanique",
    63: "une fenêtre en baie",
    64: "un bowling",
    65: "un ring de boxe",
    66: "un pont",
    67: "une façade de bâtiment",
    68: "des arènes de corrida",
    69: "une chambre funéraire",
    70: "un intérieur de bus",
    71: "une gare routière",
    72: "une boucherie",
    73: "une butte",
    74: "une cabane",
    75: "une cafétéria",
    76: "un camping",
    77: "un campus",
    78: "un canal naturel",
    79: "un canal urbain",
    80: "un magasin de bonbons",
    81: "un canyon",
    82: "un intérieur de voiture",
    83: "un manège",
    84: "un château",
    85: "une catacombe",
    86: "un cimetière",
    87: "un chalet",
    88: "un laboratoire de chimie",
    89: "une chambre d'enfant",
    90: "un intérieur d'église",
    91: "une église",
    92: "une salle de classe",
    93: "une salle blanche",
    94: "une falaise",
    95: "un placard",
    96: "un magasin de vêtements",
    97: "la côte",
    98: "un cockpit",
    99: "un café",
    100: "une salle informatique",
    101: "un centre de conférences",
    102: "une salle de conférence",
    103: "un chantier de construction",
    104: "un champ de maïs",
    105: "un corral",
    106: "un couloir",
    107: "un cottage",
    108: "un palais de justice",
    109: "une cour intérieure",
    110: "un ruisseau",
    111: "une crevasse",
    112: "un passage piéton",
    113: "un barrage",
    114: "une épicerie fine",
    115: "un grand magasin",
    116: "un désert de sable",
    117: "un désert végétal",
    118: "une route de désert",
    119: "un restaurant en plein air",
    120: "un réfectoire",
    121: "une salle à manger",
    122: "une discothèque",
    123: "un seuil de porte",
    124: "une chambre d'étudiant",
    125: "un centre-ville",
    126: "un dressing",
    127: "une allée de garage",
    128: "une pharmacie",
    129: "une porte d'ascenseur",
    130: "un hall d'ascenseur",
    131: "une cage d'ascenseur",
    132: "une ambassade",
    133: "une salle des machines",
    134: "un hall d'entrée",
    135: "un escalier mécanique intérieur",
    136: "une excavation",
    137: "un magasin de tissus",
    138: "une ferme",
    139: "un fast-food",
    140: "un champ",
    141: "un champ sauvage",
    142: "un chemin de champ",
    143: "un escalier de secours",
    144: "une caserne de pompiers",
    145: "un étang à poissons",
    146: "un marché aux puces intérieur",
    147: "un fleuriste intérieur",
    148: "une aire de restauration",
    149: "un terrain de football américain",
    150: "une forêt",
    151: "un chemin forestier",
    152: "une route forestière",
    153: "un jardin à la française",
    154: "une fontaine",
    155: "une cuisine de bateau",
    156: "un garage intérieur",
    157: "un garage extérieur",
    158: "une station-service",
    159: "un kiosque de jardin",
    160: "un magasin général intérieur",
    161: "un magasin général extérieur",
    162: "une boutique de cadeaux",
    163: "un glacier",
    164: "un golf",
    165: "une serre intérieure",
    166: "une serre",
    167: "une grotte",
    168: "un gymnase intérieur",
    169: "un hangar intérieur",
    170: "un hangar",
    171: "un port",
    172: "une quincaillerie",
    173: "un champ de foin",
    174: "un héliport",
    175: "une autoroute",
    176: "un bureau à domicile",
    177: "un home cinéma",
    178: "un hôpital",
    179: "une chambre d'hôpital",
    180: "une source chaude",
    181: "un hôtel",
    182: "une chambre d'hôtel",
    183: "une maison",
    184: "un pavillon de chasse",
    185: "un glacier artisanal",
    186: "une banquise",
    187: "une barrière de glace",
    188: "une patinoire intérieure",
    189: "une patinoire extérieure",
    190: "un iceberg",
    191: "un igloo",
    192: "une zone industrielle",
    193: "une auberge",
    194: "un îlot",
    195: "un jacuzzi intérieur",
    196: "une cellule de prison",
    197: "un jardin japonais",
    198: "une bijouterie",
    199: "une casse automobile",
    200: "une casbah",
    201: "un chenil extérieur",
    202: "une classe de maternelle",
    203: "une cuisine",
    204: "un lagon",
    205: "un lac",
    206: "une décharge",
    207: "un pont d'atterrissage",
    208: "une laverie",
    209: "une pelouse",
    210: "une salle de cours",
    211: "une chambre législative",
    212: "une bibliothèque intérieure",
    213: "une bibliothèque extérieure",
    214: "un phare",
    215: "un salon",
    216: "un quai de chargement",
    217: "un hall d'accueil",
    218: "une écluse",
    219: "un vestiaire",
    220: "une grande maison",
    221: "une maison préfabriquée",
    222: "un marché intérieur",
    223: "un marché extérieur",
    224: "un marais",
    225: "un dojo d'arts martiaux",
    226: "un mausolée",
    227: "une médina",
    228: "une mezzanine",
    229: "des douves",
    230: "une mosquée",
    231: "un motel",
    232: "une montagne",
    233: "un sentier de montagne",
    234: "une montagne enneigée",
    235: "un cinéma intérieur",
    236: "un musée intérieur",
    237: "un musée extérieur",
    238: "un studio de musique",
    239: "un musée d'histoire naturelle",
    240: "une crèche",
    241: "une maison de retraite",
    242: "une maison de séchage du houblon",
    243: "l'océan",
    244: "un bureau",
    245: "un immeuble de bureaux",
    246: "des box de bureau",
    247: "une plateforme pétrolière",
    248: "une salle d'opération",
    249: "un verger",
    250: "une fosse d'orchestre",
    251: "une pagode",
    252: "un palais",
    253: "un garde-manger",
    254: "un parc",
    255: "un parking intérieur",
    256: "un parking extérieur",
    257: "un parking",
    258: "un pré",
    259: "un patio",
    260: "un pavillon",
    261: "une animalerie",
    262: "une pharmacie",
    263: "une cabine téléphonique",
    264: "un laboratoire de physique",
    265: "une aire de pique-nique",
    266: "une jetée",
    267: "une pizzeria",
    268: "une aire de jeux",
    269: "une salle de jeux",
    270: "une place publique",
    271: "un étang",
    272: "un porche",
    273: "une promenade",
    274: "un pub intérieur",
    275: "un champ de courses hippiques",
    276: "un circuit automobile",
    277: "un radeau",
    278: "une voie ferrée",
    279: "une forêt tropicale",
    280: "une réception",
    281: "une salle de loisirs",
    282: "un atelier de réparation",
    283: "un quartier résidentiel",
    284: "un restaurant",
    285: "une cuisine de restaurant",
    286: "une terrasse de restaurant",
    287: "une rizière",
    288: "une rivière",
    289: "une arche rocheuse",
    290: "un jardin sur le toit",
    291: "un pont de corde",
    292: "des ruines",
    293: "une piste d'atterrissage",
    294: "un bac à sable",
    295: "un sauna",
    296: "une école",
    297: "un musée des sciences",
    298: "une salle de serveurs",
    299: "une cabane",
    300: "un magasin de chaussures",
    301: "une devanture de magasin",
    302: "un centre commercial intérieur",
    303: "une douche",
    304: "une station de ski",
    305: "une piste de ski",
    306: "le ciel",
    307: "un gratte-ciel",
    308: "un bidonville",
    309: "un champ de neige",
    310: "un terrain de football",
    311: "une écurie",
    312: "un stade de baseball",
    313: "un stade de football américain",
    314: "un stade de football",
    315: "une scène intérieure",
    316: "une scène extérieure",
    317: "un escalier",
    318: "un débarras",
    319: "une rue",
    320: "un quai de métro",
    321: "un supermarché",
    322: "un bar à sushis",
    323: "un marécage",
    324: "un trou d'eau de baignade",
    325: "une piscine intérieure",
    326: "une piscine extérieure",
    327: "une synagogue",
    328: "une salle de télévision",
    329: "un studio de télévision",
    330: "un temple d'Asie",
    331: "une salle du trône",
    332: "un guichet de billets",
    333: "un jardin de topiaires",
    334: "une tour",
    335: "un magasin de jouets",
    336: "un intérieur de train",
    337: "un quai de gare",
    338: "des arbres",
    339: "une cabane dans les arbres",
    340: "une tranchée",
    341: "une toundra",
    342: "les fonds océaniques",
    343: "une buanderie",
    344: "une vallée",
    345: "un potager",
    346: "un cabinet vétérinaire",
    347: "un viaduc",
    348: "un village",
    349: "un vignoble",
    350: "un volcan",
    351: "un terrain de volley extérieur",
    352: "une salle d'attente",
    353: "un parc aquatique",
    354: "un château d'eau",
    355: "une cascade",
    356: "un point d'eau",
    357: "une vague",
    358: "un bar intérieur",
    359: "un champ de blé",
    360: "des éoliennes",
    361: "un moulin",
    362: "un jardin",
    363: "une auberge de jeunesse",
    364: "un jardin zen",
}
for _model_id, _model in MODELS.items():
    _model["classes"] = (SCENE_CLASSES
                         if _model["kind"] == "places365" else CLASSES)


def log(*a):
    print("droneviewer-image-analysis:", *a, flush=True)


def load_config():
    cfg = {}
    try:
        with open(CONFIG) as f:
            cfg = json.load(f)
    except Exception:
        pass
    # Migration : l'ancien réglage des segments fermés devient la
    # post-production de toute la galerie.
    if "image_postproduction" not in cfg:
        cfg["image_postproduction"] = bool(cfg.get("image_analysis"))
    if cfg.get("image_live_model") not in LIVE_MODELS:
        cfg["image_live_model"] = DEFAULT_LIVE_MODEL
    if cfg.get("image_postproduction_model") not in POSTPRODUCTION_MODELS:
        old = cfg.get("image_model")
        cfg["image_postproduction_model"] = (
            old if old in POSTPRODUCTION_MODELS
            else DEFAULT_POSTPRODUCTION_MODEL)
    cfg["image_model"] = cfg["image_postproduction_model"]
    cfg["image_analysis"] = bool(cfg["image_postproduction"])
    cfg["image_postproduction_models"] = \
        selected_postproduction_models(cfg)
    # Réglages du bloc Post-production, bornés ici pour qu'une
    # valeur aberrante ne puisse ni monopoliser la carte ni
    # empêcher définitivement le travail de fond.
    def bounded(name, default, low, high, cast=float):
        try:
            value = cast(cfg.get(name, default))
        except (TypeError, ValueError):
            value = default
        return max(low, min(high, value))
    cfg["image_unchanged_cycles"] = bounded(
        "image_unchanged_cycles", UNCHANGED_CYCLES_TO_TREAT, 1, 12, int)
    cfg["image_admin_quiet_sec"] = bounded(
        "image_admin_quiet_sec", ADMIN_QUIET_SECONDS, 5, 300, int)
    cfg["image_max_temp_c"] = bounded(
        "image_max_temp_c", MAX_TEMP_C, 50, 80, int)
    cfg["image_max_load"] = bounded(
        "image_max_load", MAX_LOAD, 0.1, 0.75, float)
    cfg["image_sample_scale"] = bounded(
        "image_sample_scale", 1.0, 0.5, 3.0, float)
    # Aucune activité n'est pas négociable : l'ancien réglage qui
    # permettait de continuer malgré un spectateur est ignoré.
    cfg["image_pause_on_spectator"] = True
    cfg["image_live_enabled"] = bool(cfg.get("image_live_enabled", True))
    # Bande-son d'origine transcrite sur la carte, en
    # post-production seulement : activée par défaut.
    cfg["audio_transcription"] = bool(
        cfg.get("audio_transcription", True))
    # Modèle 3D après les sous-titres, en veille utile seulement.
    cfg["model3d_postproduction"] = bool(
        cfg.get("model3d_postproduction", True))
    cfg["recording_enabled"] = bool(cfg.get("enabled"))
    cfg["recording_subtitles"] = bool(cfg.get("subtitles", True))
    return cfg


def load_state():
    """État persistant des cycles, migré depuis l'ancienne file.

    L'ancien état ne savait qu'un modèle par vidéo : il est conservé
    comme trace, mais ne vaut pas cycle complet. Les cycles repartent
    donc proprement avec tous les modèles.
    """
    try:
        with open(STATE) as f:
            state = json.load(f)
        if isinstance(state, dict):
            if "videos" not in state:
                state["legacy_done"] = state.pop("done", {})
                state.pop("attempts", None)
                state["videos"] = {}
            state.setdefault("videos", {})
            state["version"] = 2
            _migrate_model_set(state)
            return state
    except Exception:
        pass
    return {"version": 2, "videos": {}, "status": "en attente"}


def _migrate_model_set(state):
    """Nouveau modèle au catalogue : les vidéos traitées repassent.

    Une vidéo déjà traitée rouvre un cycle où seuls les modèles
    nouveaux restent à passer ; les anciens sont marqués faits, les
    sous-titres accumulés sont conservés en union. Une vidéo en
    plein cycle garde son cycle : la file y ajoute le nouveau
    modèle. Sans trace d'ancien catalogue, rien ne bouge.
    """
    current = sorted(POSTPRODUCTION_MODELS)
    previous = state.get("model_ids")
    if not previous and state.get("videos"):
        # État écrit avant l'arrivée de Places365 : le catalogue
        # d'alors ne contenait que les quatre PP-PicoDet.
        previous = ["picodet-s-320", "picodet-s-416",
                    "picodet-xs-320", "picodet-xs-416"]
    state["model_ids"] = current
    if not previous or previous == current:
        return
    added = [m for m in current if m not in previous]
    if not added:
        return
    for entry in state.get("videos", {}).values():
        if not isinstance(entry, dict) or entry.get("current"):
            continue
        if not entry.get("treated"):
            continue
        cycle = int(entry.get("cycles_completed", 0)) + 1
        entry["treated"] = False
        entry["unchanged_cycles"] = 0
        entry["current"] = {
            "cycle": cycle,
            "phase": sampling_phase(cycle),
            "baseline_hash": subtitle_hash(
                read_subtitles(entry.get("name", ""))),
            "models_done": [m for m in previous if m in current],
            "failed": {},
            "attempts": {},
            "started_at": int(time.time()),
        }


def save_state(state):
    tmp = STATE + ".tmp"
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, STATE)
    except OSError:
        pass


def temperature():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return int(f.read().strip()) / 1000.0
    except Exception:
        return None


def admin_activity_age(now=None):
    """Secondes depuis la dernière requête d'administration.

    Le portail touche ce marqueur avant de relayer /admin et
    l'administration le touche à chaque requête directe. C'est le
    signal explicite qui rend l'administration toujours prioritaire,
    sans attendre que la moyenne de charge bouge.
    """
    try:
        stamp = os.stat(ADMIN_ACTIVITY).st_mtime
    except OSError:
        return None
    return max(0.0, (time.time() if now is None else now) - stamp)


def admin_recent(cfg):
    age = admin_activity_age()
    return age is not None and age < cfg["image_admin_quiet_sec"]


def stream_activity():
    """Activité du flux, ou None si l'API locale ne répond pas.

    Producteur, spectateurs, enregistreur, relais et démo sont tous
    une activité. API muette = incertain = on n'analyse pas.
    """
    try:
        conn = http.client.HTTPConnection(*GO2RTC, timeout=2)
        conn.request("GET", "/api/streams")
        data = json.loads(conn.getresponse().read() or b"{}")
        conn.close()
    except Exception:
        return None
    stream = data.get(CONF["DV_STREAM_NAME"]) or {}
    producers = stream.get("producers") or []
    consumers = stream.get("consumers") or []
    if producers:
        return "flux en cours"
    if consumers:
        return "%d consommateur(s) du flux" % len(consumers)
    return ""


def spectators():
    """Compatibilité : nombre de consommateurs, ou None si incertain."""
    activity = stream_activity()
    if activity is None:
        return None
    match = re.match(r"(\d+)", activity)
    return int(match.group(1)) if match else (1 if activity else 0)


def _activity_age(path, now=None):
    try:
        stamp = os.stat(path).st_mtime
    except OSError:
        return None
    return max(0.0, (time.time() if now is None else now) - stamp)


def recent_activity(cfg):
    """Administration ou portail utilisés récemment."""
    if admin_recent(cfg):
        return "administration prioritaire"
    age = _activity_age(PORTAL_ACTIVITY)
    if age is not None and age < cfg["image_admin_quiet_sec"]:
        return "portail en cours d'utilisation"
    return ""


_IDLE_SINCE = None


def idle_reason(for_start=True):
    """Chaîne vide seulement si la carte n'a aucune activité.

    Au démarrage, l'inactivité doit durer le délai de silence réglé.
    Pendant l'analyse, toute activité suspend immédiatement le
    travail ; la charge admise tient compte de notre propre quota,
    sans jamais autoriser une charge externe constante.
    """
    global _IDLE_SINCE
    cfg = load_config()
    if not cfg.get("image_postproduction"):
        _IDLE_SINCE = None
        return "post-production désactivée"
    temp = temperature()
    if temp is not None and temp >= cfg["image_max_temp_c"]:
        _IDLE_SINCE = None
        return "carte chaude (%.0f °C)" % temp
    reason = recent_activity(cfg)
    if reason:
        _IDLE_SINCE = None
        return reason
    activity = stream_activity()
    if activity is None:
        _IDLE_SINCE = None
        return "état du direct incertain"
    if activity:
        _IDLE_SINCE = None
        return activity
    try:
        load = os.getloadavg()[0]
    except OSError:
        load = 0.0
    # Notre quota vaut au plus un demi-cœur. Au démarrage, aucun
    # travail externe ne doit déjà occuper la carte.
    limit = cfg["image_max_load"] if for_start else cfg["image_max_load"] + 0.65
    if load >= limit:
        _IDLE_SINCE = None
        return "carte occupée"
    if not for_start:
        return ""
    now = time.monotonic()
    if _IDLE_SINCE is None:
        _IDLE_SINCE = now
    remaining = cfg["image_admin_quiet_sec"] - (now - _IDLE_SINCE)
    if remaining > 0:
        return "en attente d'inactivité complète"
    return ""

def ensure_model(model_id):
    """Modèle présent et vérifié, téléchargé une fois si besoin."""
    model = MODELS[model_id]
    path = os.path.join(MODEL_DIR, model["file"])
    if os.path.isfile(path) and os.path.getsize(path) == model["size"]:
        digest = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(262144), b""):
                digest.update(chunk)
        if digest.hexdigest() == model["sha256"]:
            return path
    os.makedirs(MODEL_DIR, exist_ok=True)
    tmp = path + ".tmp"
    digest = hashlib.sha256()
    total = 0
    base = CONF.get(model.get("url_key", ""), MODEL_BASE)
    request = urllib.request.Request(
        base + model["file"],
        headers={"User-Agent": CONF.get("DV_USER_AGENT", "droneviewer")})
    with urllib.request.urlopen(request, timeout=60) as resp, \
            open(tmp, "wb") as f:
        while True:
            chunk = resp.read(262144)
            if not chunk:
                break
            total += len(chunk)
            if total > model["size"]:
                raise ValueError("modèle plus gros qu'annoncé")
            digest.update(chunk)
            f.write(chunk)
        f.flush()
        os.fsync(f.fileno())
    if total != model["size"] or digest.hexdigest() != model["sha256"]:
        os.unlink(tmp)
        raise ValueError("empreinte du modèle différente, refusé")
    os.replace(tmp, path)
    log("modèle téléchargé et vérifié", model["file"])
    return path


def sampling_phase(cycle):
    """Phase d'échantillonnage du cycle, entre 0 inclus et 1 exclu.

    Suite de van der Corput en base 2 : cycle 1 à 0, cycle 2 à 1/2,
    cycle 3 à 1/4, cycle 4 à 3/4, cycle 5 à 1/8, et ainsi de suite.
    Chaque cycle regarde donc entre les instants des cycles passés,
    sans jamais retomber sur la même phase.
    """
    value = max(0, int(cycle) - 1)
    phase = 0.0
    denominator = 2.0
    while value:
        if value & 1:
            phase += 1.0 / denominator
        value >>= 1
        denominator *= 2.0
    return phase


def video_identity(name, stat):
    return "%s|%d|%d" % (name, int(stat.st_mtime), stat.st_size)


def _video_state(state, identity, name, stat):
    videos = state.setdefault("videos", {})
    entry = videos.get(identity)
    if not isinstance(entry, dict):
        entry = {
            "name": name,
            "mtime": int(stat.st_mtime),
            "size": stat.st_size,
            "cycles_completed": 0,
            "unchanged_cycles": 0,
            "treated": False,
            "current": None,
        }
        videos[identity] = entry
    return entry


def gallery_videos(state=None):
    """Vidéos fermées de la galerie, plus anciennes d'abord.

    Les fichiers très récents attendent une minute, le temps qu'un
    enregistrement ou un import soit bien fermé. Si un état est
    fourni, les vidéos disparues ou remplacées en sont retirées :
    une vidéo remplacée sous le même nom repart à zéro.
    """
    out = []
    try:
        names = os.listdir(MEDIA)
    except OSError:
        return out
    now = time.time()
    seen = set()
    for name in sorted(names):
        if not name.endswith(".mp4") or name.endswith(".part.mp4") \
                or name.startswith("demo-"):
            continue
        path = os.path.join(MEDIA, name)
        try:
            stat = os.stat(path)
        except OSError:
            continue
        identity = video_identity(name, stat)
        seen.add(identity)
        if now - stat.st_mtime < 60:
            continue
        out.append((stat.st_mtime, name, identity, stat))
    if state is not None:
        videos = state.setdefault("videos", {})
        for identity in list(videos):
            if identity not in seen:
                del videos[identity]
    return sorted(out)


def postproduction_progress(name, stat, cfg=None, state=None):
    """Complétude d'une vidéo vers l'état « traitée ».

    Le pourcentage avance avec les cycles complets sans changement
    et, dans le cycle en cours, avec les modèles cochés déjà
    terminés. Un cycle qui enrichit encore les sous-titres remet
    le compteur sans changement à zéro : le pourcentage peut donc
    reculer, c'est le signe que l'enrichissement progresse encore.
    Seule une vidéo traitée affiche 100 %.
    """
    cfg = cfg or {}
    try:
        target = int(cfg.get("image_unchanged_cycles",
                             UNCHANGED_CYCLES_TO_TREAT))
    except (TypeError, ValueError):
        target = UNCHANGED_CYCLES_TO_TREAT
    target = max(1, min(12, target))
    selected = selected_postproduction_models(cfg)
    entry = {}
    if isinstance(state, dict):
        candidate = (state.get("videos") or {}).get(
            video_identity(name, stat))
        if isinstance(candidate, dict):
            entry = candidate
    unchanged = max(0, int(entry.get("unchanged_cycles", 0) or 0))
    completed = max(0, int(entry.get("cycles_completed", 0) or 0))
    audio_pending = bool(cfg.get("audio_transcription", True)) \
        and (entry.get("audio") or {}).get("status") != "done"
    if entry.get("treated") and not audio_pending:
        return {
            "percent": 100,
            "label": ("Post-production des sous-titres : traitée "
                      "· 100 %% · %d/%d cycles sans changement"
                      % (min(unchanged, target), target)),
        }
    cycle = completed + 1
    current = entry.get("current") or {}
    settled = set()
    if isinstance(current, dict) and int(current.get("cycle", 0) or 0) == cycle:
        settled.update(current.get("models_done") or [])
        settled.update((current.get("failed") or {}).keys())
    done = len([model_id for model_id in selected
                if model_id in settled])
    fraction = (min(unchanged, target) +
                (done / len(selected) if selected else 0)) / target
    percent = min(99, int(round(100 * fraction)))
    label = ("Post-production des sous-titres : %d %% · "
             "cycle %d · %d/%d modèles · %d/%d cycles "
             "sans changement"
             % (percent, cycle, done, len(selected),
                min(unchanged, target), target))
    if audio_pending:
        label += " · bande-son à transcrire"
    return {"percent": percent, "label": label}


def pending_tasks(cfg, state):
    """Tâches de post-production : toutes les vidéos, modèles cochés.

    Un cycle complet, pour une vidéo, c'est le passage de chaque
    modèle coché dans le bloc Post-production. Les tâches sont
    ordonnées par cycle croissant, puis par ancienneté de la vidéo,
    puis par modèle : une nouvelle vidéo entre au cycle 1 pendant
    qu'une ancienne peut déjà être au cycle 3. Une vidéo traitée,
    après quatre cycles complets sans changement, ne revient plus.
    """
    tasks = []
    model_ids = selected_postproduction_models(cfg)
    for mtime, name, identity, stat in gallery_videos(state):
        entry = _video_state(state, identity, name, stat)
        if entry.get("treated"):
            # Traitee avant l'algorithme de captures v2 et sans
            # manifeste : un cycle de rattrapage unique, sinon
            # seules les videos forcees a la main ont des popups.
            manifest = os.path.join(capture_directory(name),
                                    "manifest.json")
            if entry.get("capture_v2_done") or \
                    os.path.isfile(manifest):
                continue
            entry["treated"] = False
            entry["capture_backfill"] = True
            entry["current"] = None
        cycle = int(entry.get("cycles_completed", 0)) + 1
        current = entry.get("current") or {}
        done = set(current.get("models_done") or []) \
            if int(current.get("cycle", cycle)) == cycle else set()
        failed = set((current.get("failed") or {}).keys()) \
            if int(current.get("cycle", cycle)) == cycle else set()
        for index, model_id in enumerate(model_ids):
            if model_id in done or model_id in failed:
                continue
            tasks.append({
                "cycle": cycle,
                "mtime": mtime,
                "name": name,
                "identity": identity,
                "model_id": model_id,
                "model_index": index,
                "phase": sampling_phase(cycle),
            })
    # Equite entre videos : a cycle egal, chaque video recoit le
    # premier modele avant qu'une seule enchaine tous les siens,
    # donc chaque video a des vignettes des le premier passage.
    tasks.sort(key=lambda task: (task["cycle"],
                                 task["model_index"],
                                 task["mtime"], task["name"]))
    return tasks


def pending_videos(cfg, state):
    """Compatibilité : tâches sous forme (date, nom, clé de tâche)."""
    return [(task["mtime"], task["name"],
             "%s|%s|cycle-%d" % (task["identity"], task["model_id"],
                                  task["cycle"]))
            for task in pending_tasks(cfg, state)]


def pending_audio_tasks(cfg, state):
    """Vidéos dont la bande-son d'origine reste à transcrire.

    Un seul passage par vidéo, pas de cycle : la bande-son ne
    change pas d'un échantillonnage à l'autre. Une vidéo déjà
    traitée par les cycles image repasse ici si sa bande-son
    n'a jamais été transcrite, sans rouvrir ses cycles. Après
    trois échecs, on n'insiste plus jusqu'à la purge ou au
    relancement complet.
    """
    if not cfg.get("audio_transcription", True):
        return []
    tasks = []
    for mtime, name, identity, stat in gallery_videos(state):
        entry = _video_state(state, identity, name, stat)
        audio = entry.get("audio") or {}
        if audio.get("status") == "done":
            continue
        if int(audio.get("attempts", 0) or 0) >= 3:
            continue
        tasks.append({"mtime": mtime, "name": name,
                      "identity": identity})
    tasks.sort(key=lambda task: (task["mtime"], task["name"]))
    return tasks


def pending_model3d_task(cfg, state):
    """Plus ancienne vidéo candidate au modèle 3D, ou None.

    Seulement quand ses sous-titres sont totalement traités,
    bande-son comprise, et qu'aucune tâche de sous-titres ne
    reste dans la file globale : la 3D est la veille utile
    d'après les sous-titres, jamais avant. Validé et invalidé
    ne reviennent pas ; échec définitif non plus, jusqu'à une
    suppression manuelle pour recalculer. Une vidéo dont la
    case modèle 3D est décochée dans la galerie admin est
    sautée, sans perdre modèle ni chantier ; le choix est relu
    à chaque tour, donc effectif dès la passe suivante.
    """
    if not cfg.get("model3d_postproduction", True):
        return None
    if pending_audio_tasks(cfg, state) or pending_tasks(cfg, state):
        return None
    disabled = model3d.load_disabled()
    for mtime, name, identity, stat in gallery_videos(state):
        if model3d.is_disabled(name, identity, disabled):
            continue
        entry = _video_state(state, identity, name, stat)
        if not entry.get("treated"):
            continue
        if cfg.get("audio_transcription", True) and \
                (entry.get("audio") or {}).get("status") != "done":
            continue
        status = ((entry.get("model3d") or {}).get("status")
                  or "waiting")
        if status in ("validated", "invalidated", "failed",
                      "ready"):
            continue
        return {"mtime": mtime, "name": name,
                "identity": identity}
    return None


def analyse_audio_video(name, cfg, force=False):
    """Transcrit la bande-son d'origine et fusionne ses phrases.

    Même garde-fous que les cycles image : silence complet,
    administration prioritaire par suspension du processus
    fils, rien d'écrit si le réglage est désactivé en cours de
    route. Rend le nombre de phrases retenues.
    """
    video = os.path.join(MEDIA, name)
    vtt_path = video[:-4] + ".vtt"
    watchdog = None if force else _PriorityWatchdog(cfg, ())
    if watchdog is not None:
        watchdog.start()
    try:
        cues = audio_transcription.transcribe_video(
            video, watchdog=watchdog)
    finally:
        if watchdog is not None:
            watchdog.close()
    if not force and not load_config().get("audio_transcription",
                                           True):
        raise InterruptedError("transcription bande-son désactivée")
    existing = read_subtitles(name)
    merged = merge_audio_cues(existing, cues)
    if merged != existing:
        tmp = vtt_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(merged)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, vtt_path)
    log(name, "bande-son transcrite sur la carte :",
        len(cues), "phrase(s)")
    return len(cues)


def ensure_current_cycle(state, task, baseline_hash):
    """Ouvre le cycle de la vidéo si besoin et rend son état courant.

    L'empreinte des sous-titres au début du cycle est figée ici, de
    façon persistante : un arrêt brutal au milieu du cycle ne fausse
    donc pas la comparaison de fin de cycle.
    """
    entry = state["videos"][task["identity"]]
    current = entry.get("current")
    if not isinstance(current, dict) \
            or int(current.get("cycle", 0)) != task["cycle"]:
        current = {
            "cycle": task["cycle"],
            "phase": task["phase"],
            "baseline_hash": baseline_hash,
            "models_done": [],
            "failed": {},
            "attempts": {},
            "started_at": int(time.time()),
        }
        entry["current"] = current
    return entry, current


def _finish_cycle_if_complete(entry, current, current_hash,
                              unchanged_cycles=UNCHANGED_CYCLES_TO_TREAT,
                              selected_models=None):
    """Clôt le cycle si les modèles cochés sont passés ou en échec net.

    Rend None si le cycle continue, sinon un résumé. Le compteur de
    cycles sans changement ne monte que si les sous-titres sont
    identiques à ceux du début du cycle et si aucun modèle n'a
    échoué : un échec ne prouve pas que les sous-titres sont figés.
    Tout changement remet le compteur à zéro.
    """
    settled = set(current.get("models_done") or []) \
        | set((current.get("failed") or {}).keys())
    selected = set(selected_models or POSTPRODUCTION_MODELS)
    if not selected.issubset(settled):
        return None
    changed = current_hash != current.get("baseline_hash")
    failed = bool(current.get("failed"))
    if changed:
        entry["unchanged_cycles"] = 0
    elif not failed:
        entry["unchanged_cycles"] = \
            int(entry.get("unchanged_cycles", 0)) + 1
    entry["cycles_completed"] = int(current["cycle"])
    # Plafond de cycles : échantillonner toujours plus fin finit
    # par trouver une nouveauté, vraie ou fausse. Après trois fois
    # le nombre de cycles sans changement demandé, la vidéo sort
    # des cycles au lieu de rester en file indéfiniment.
    entry["treated"] = (
        int(entry.get("unchanged_cycles", 0)) >= unchanged_cycles
        or int(current["cycle"]) >= unchanged_cycles * 3)
    if entry.pop("capture_backfill", None):
        entry["capture_v2_done"] = True
        entry["treated"] = True
    entry["last_cycle_hash"] = current_hash
    entry["last_cycle_changed"] = changed
    entry["last_cycle_failed"] = failed
    entry["updated_at"] = int(time.time())
    entry["current"] = None
    return {
        "cycle": entry["cycles_completed"],
        "changed": changed,
        "failed": failed,
        "unchanged_cycles": entry["unchanged_cycles"],
        "treated": entry["treated"],
    }


def record_task_success(state, task, current_hash,
                        unchanged_cycles=UNCHANGED_CYCLES_TO_TREAT,
                        selected_models=None):
    entry, current = ensure_current_cycle(state, task, current_hash)
    if task["model_id"] not in current["models_done"]:
        current["models_done"].append(task["model_id"])
    current["attempts"].pop(task["model_id"], None)
    return _finish_cycle_if_complete(
        entry, current, current_hash, unchanged_cycles,
        selected_models)


def record_task_failure(state, task, error_name, current_hash,
                        unchanged_cycles=UNCHANGED_CYCLES_TO_TREAT,
                        selected_models=None):
    """Trois essais par modèle et par cycle, puis échec du cycle.

    Le modèle en échec ne bloque pas les autres : le cycle se clôt,
    mais il ne compte pas comme cycle sans changement, et le modèle
    sera retenté au cycle suivant.
    """
    entry, current = ensure_current_cycle(state, task, current_hash)
    attempts = int(current["attempts"].get(task["model_id"], 0)) + 1
    current["attempts"][task["model_id"]] = attempts
    summary = None
    if attempts >= 3:
        current["failed"][task["model_id"]] = error_name
        summary = _finish_cycle_if_complete(
            entry, current, current_hash, unchanged_cycles,
            selected_models)
    return attempts, summary

def _detection_score(value):
    if isinstance(value, dict):
        return float(value.get("score", 0.0))
    return float(value)


def confirmed_detections(samples, class_labels=None, strong=STRONG):
    """Détections retenues par la même règle que les mentions.

    Chaque échantillon est (instant, {classe: score}) et peut
    porter un troisième élément : la liste des détections brutes
    {class, score, box}, qui permet de capturer chaque zone. Sans
    ce détail, une détection synthétique sans boîte est rendue.
    """
    table = class_labels or CLASSES
    kept = []
    for index, sample in enumerate(samples):
        instant, found = sample[0], sample[1]
        raw = sample[2] if len(sample) > 2 else None
        for class_id, value in found.items():
            score = _detection_score(value)
            strict = (STRICT_CLASS_THRESHOLDS.get(class_id)
                      if table is CLASSES else None)
            if strict is not None and score < strict:
                continue
            neighbour = False
            for other in (index - 1, index + 1):
                if 0 <= other < len(samples) and \
                        class_id in samples[other][1]:
                    neighbour = True
            # Un score fort isolé ne suffit plus pour les classes
            # trompeuses ; les autres gardent cette voie rapide.
            if not (neighbour or (strict is None and score >= strong)):
                continue
            boxes = []
            if raw:
                for item in raw:
                    if int(item.get("class", -1)) != class_id:
                        continue
                    item_score = float(item.get("score", 0.0))
                    if strict is not None and item_score < strict:
                        continue
                    boxes.append({"class": class_id,
                                  "score": item_score,
                                  "box": item.get("box")})
            if not boxes:
                boxes = [{"class": class_id, "score": score,
                          "box": value.get("box")
                          if isinstance(value, dict) else None}]
            # Doublons du détecteur : boîtes presque confondues
            # pour le même sujet, on garde le meilleur score.
            selected = []
            for item in sorted(boxes, key=lambda b: -b["score"]):
                duplicate = False
                for other in selected:
                    if not item.get("box") or not other.get("box"):
                        duplicate = item.get("box") == other.get("box")
                    else:
                        ax1, ay1, ax2, ay2 = item["box"]
                        bx1, by1, bx2, by2 = other["box"]
                        inter = (max(0.0, min(ax2, bx2) - max(ax1, bx1)) *
                                 max(0.0, min(ay2, by2) - max(ay1, by1)))
                        union = ((ax2 - ax1) * (ay2 - ay1) +
                                 (bx2 - bx1) * (by2 - by1) - inter)
                        duplicate = union > 0 and inter / union > 0.45
                    if duplicate:
                        break
                if not duplicate:
                    selected.append(item)
            for item in selected:
                kept.append({"instant": float(instant),
                             "class": class_id,
                             "score": item["score"],
                             "box": item.get("box")})
    return kept


def fuse(samples, interval, class_labels=None, strong=STRONG):
    """Échantillons (instant, {classe: score}) -> mentions datées.

    Une classe est retenue si elle apparaît sur deux échantillons
    voisins ou avec un score fort ; les apparitions proches fusionnent
    en une seule mention de quelques secondes.
    """
    table = class_labels or CLASSES
    kept = [(item["instant"], item["class"])
            for item in confirmed_detections(samples, table, strong)]
    mentions = []
    for instant, class_id in sorted(set(kept)):
        # Bornée : sans plafond, des mentions voisines se chaînaient
        # en un seul sous-titre de toute la vidéo, et une étiquette
        # vue à la fin s'affichait dès le début.
        if mentions and instant - mentions[-1][3] <= interval * 1.5 \
                and instant - mentions[-1][0] < MAX_IMAGE_CUE_SECONDS:
            mentions[-1][1] = min(
                mentions[-1][0] + MAX_IMAGE_CUE_SECONDS,
                instant + interval)
            mentions[-1][2].add(class_id)
            mentions[-1][3] = instant
        else:
            mentions.append([instant,
                             min(instant + interval,
                                 instant + MAX_IMAGE_CUE_SECONDS),
                             {class_id}, instant])
    cues = []
    for begin, finish, classes, _last in mentions:
        labels = [table[c] for c in sorted(classes) if c in table]
        labels = labels[:MAX_IMAGE_LABELS]
        if labels:
            cues.append((begin, finish,
                         "[image : %s]" % ", ".join(labels)))
    return cues


VTT_CUE_SETTINGS = "line:-1 position:50% align:center"


def _vtt_seconds(text):
    parts = text.strip().split(":")
    try:
        if len(parts) == 3:
            return (int(parts[0]) * 3600 + int(parts[1]) * 60
                    + float(parts[2]))
        return int(parts[0]) * 60 + float(parts[1])
    except ValueError:
        return None


def _vtt_time(seconds):
    seconds = max(0.0, float(seconds))
    whole = int(seconds)
    return "%02d:%02d:%02d.%03d" % (
        whole // 3600, (whole // 60) % 60, whole % 60,
        int(round((seconds - whole) * 1000)) % 1000)


def _image_labels(text):
    match = re.match(r"\[image : (.+)\]$", text.strip())
    if not match:
        return []
    return [label.strip() for label in match.group(1).split(",")
            if label.strip()]


def _union_image_cues(existing, new):
    """Forme canonique courte des mentions de tous les cycles.

    Les cycles échantillonnent à des instants décalés : la même
    scène revenait donc en dizaines de mentions presque identiques
    et superposées. Ici, une seule mention s'affiche à la fois,
    quatre secondes au plus, trois étiquettes au plus, puis deux
    secondes de silence. Les doublons voisins sont absorbés ; une
    étiquette nouvelle qui arrive pendant le silence attend son
    tour au lieu de se superposer.
    """
    merged = []
    for begin, finish, text in sorted(existing + new):
        labels = []
        for label in _image_labels(text):
            if label not in labels:
                labels.append(label)
        if not labels or finish <= begin:
            continue
        finish = min(finish, begin + MAX_IMAGE_CUE_SECONDS)
        if merged and begin < merged[-1][1]:
            # Recouvrement : fusion, sans prolonger au-delà du
            # plafond compté depuis le début de la mention gardée.
            merged[-1][1] = min(
                merged[-1][0] + MAX_IMAGE_CUE_SECONDS,
                max(merged[-1][1], finish))
            for label in labels:
                if label not in merged[-1][2] \
                        and len(merged[-1][2]) < MAX_IMAGE_LABELS:
                    merged[-1][2].append(label)
            continue
        if merged and begin < merged[-1][1] + IMAGE_CUE_GAP_SECONDS:
            if set(labels) <= set(merged[-1][2]):
                continue  # doublon pendant le silence : absorbé
            begin = merged[-1][1] + IMAGE_CUE_GAP_SECONDS
            finish = min(max(finish, begin + 2.0),
                         begin + MAX_IMAGE_CUE_SECONDS)
        merged.append([begin, finish, labels[:MAX_IMAGE_LABELS]])
    return [[begin, finish, "[image : %s]" % ", ".join(labels)]
            for begin, finish, labels in merged]


def merge_image_cues(vtt_text, cues):
    """Fusionne les mentions image dans le WebVTT existant.

    Les mentions image déjà présentes sont conservées et unies aux
    nouvelles, donc les modèles et les cycles s'accumulent sans se
    dupliquer. Les priorités des enrichissements s'appliquent
    ensuite : bande-son d'origine, commentaires spectateurs,
    métadonnées ponctuelles, puis mentions image ; le contexte
    télétexte en boucle reste le fond et s'efface devant tout.
    """
    existing_image = []
    kept = []
    for cue in subtitles.parse_vtt(vtt_text):
        if cue["kind"] == "image":
            # Mention effondrée d'avant le plafond : son instant
            # réel est perdu, elle est retirée et régénérée par
            # les cycles plutôt qu'affichée sur toute la vidéo.
            if cue["finish"] - cue["begin"] <= \
                    COLLAPSED_IMAGE_CUE_SECONDS:
                existing_image.append(
                    [cue["begin"], cue["finish"], cue["text"]])
            continue
        kept.append(cue)
    fresh = [[float(cue[0]), float(cue[1]), cue[2]] for cue in cues]
    image_cues = [
        subtitles.make_cue(begin, finish, text, kind="image")
        for begin, finish, text in _union_image_cues(
            existing_image, fresh)]
    return subtitles.render_vtt(
        subtitles.apply_priorities(kept + image_cues))


def merge_audio_cues(vtt_text, cues):
    """Fusionne les phrases de la bande-son d'origine.

    Priorité la plus forte : elles découpent commentaires
    spectateurs, métadonnées, mentions image et contexte sur
    leur intervalle. Les anciennes phrases de bande-son sont
    remplacées, jamais dupliquées.
    """
    return subtitles.merge_cues(
        vtt_text, cues, replace_kinds=("audio",))


def subtitle_hash(vtt_text):
    """Empreinte des sous-titres sous forme canonique.

    La forme canonique est la fusion sans nouvelle mention : deux
    fichiers qui disent la même chose avec une présentation différente
    ont la même empreinte, et seul un vrai changement de contenu
    fait bouger l'empreinte d'un cycle à l'autre.
    """
    canonical = merge_image_cues(vtt_text, [])
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def read_subtitles(name):
    path = os.path.join(MEDIA, name[:-4] + ".vtt")
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return "WEBVTT\n\n"

def purge_ai_subtitles(name):
    """Supprime tout ce que les modèles locaux ont généré.

    Mentions [image : ...] et phrases de la bande-son d'origine
    retirées des sous-titres, captures supprimées, état de la
    vidéo effacé : la prochaine post-production repart de zéro,
    bande-son comprise. Commentaires spectateurs, métadonnées
    et contexte sont conservés. Rend le nombre de mentions
    retirées.
    """
    name = os.path.basename(name)
    if not name.endswith(".mp4"):
        raise ValueError("vidéo inconnue")
    video = os.path.join(MEDIA, name)
    if not os.path.isfile(video):
        raise ValueError("vidéo inconnue")
    existing = read_subtitles(name)
    kept = []
    removed = 0
    for block in re.split(r"\n\s*\n", existing.strip()):
        lines = [line for line in block.splitlines() if line.strip()]
        if not lines or lines[0].startswith("WEBVTT"):
            continue
        timing = next((i for i, line in enumerate(lines)
                       if "-->" in line), None)
        if timing is None:
            continue
        text = "\n".join(lines[timing + 1:])
        identifier = lines[timing - 1].strip() if timing else ""
        if subtitles.classify(text, identifier) in ("image",
                                                    "audio"):
            removed += 1
            continue
        kept.append("\n".join(lines))
    cleaned = "WEBVTT\n\n" + ("\n\n".join(kept) + "\n" if kept else "")
    vtt_path = video[:-4] + ".vtt"
    tmp = vtt_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(cleaned)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, vtt_path)
    shutil.rmtree(capture_directory(name), ignore_errors=True)
    state = load_state()
    stat = os.stat(video)
    old = state.get("videos", {}).pop(
        video_identity(name, stat), None)
    # Une décision 3D explicite survit à la purge des
    # sous-titres : validé reste validé, invalidé ne recalcule
    # pas. Un modèle non décidé repart avec la post-production.
    decision = ((old or {}).get("model3d") or {}).get("status")
    if decision in ("validated", "invalidated"):
        entry = _video_state(
            state, video_identity(name, stat), name, stat)
        entry["model3d"] = old["model3d"]
    elif decision:
        try:
            model3d.apply_action(name, {}, "delete")
        except Exception:
            pass
    save_state(state)
    log(name, "sous-titres IA supprimés :", removed,
        "mention(s), captures et cycles effacés")
    return removed


class _PriorityWatchdog(threading.Thread):
    """Suspend ffmpeg et le détecteur dès que l'admin a besoin.

    SIGSTOP fige les deux processus sans perdre les images déjà
    échantillonnées ni recommencer la tâche. La reprise exige une
    administration silencieuse depuis le délai réglé, une carte
    refroidie et une charge retombée. Le contrôle est fréquent,
    mais ne lit que le marqueur d'activité, la température et la
    charge ; l'état des spectateurs est vérifié moins souvent.
    """

    def __init__(self, cfg, processes, live=False):
        super().__init__(daemon=True, name="image-priority")
        self.cfg = cfg
        self.processes = list(processes)
        self.stop_event = threading.Event()
        self.paused = False
        self.reason = ""
        self._spectator_reason = ""
        self._spectator_checked = 0.0
        self.live = live

    def _pause_reason(self):
        if admin_recent(self.cfg):
            return "administration prioritaire"
        temp = temperature()
        if temp is not None and temp >= self.cfg["image_max_temp_c"]:
            return "carte chaude (%.0f °C)" % temp
        try:
            load = os.getloadavg()[0]
        except OSError:
            load = 0.0
        if load >= self.cfg["image_max_load"] + 0.65:
            return "carte occupée"
        now = time.monotonic()
        if now - self._spectator_checked >= 1.0:
            self._spectator_checked = now
            self._spectator_reason = ("" if self.live else idle_reason(for_start=False))
        return self._spectator_reason

    def add(self, proc):
        self.processes.append(proc)
        if self.paused:
            try:
                os.kill(proc.pid, signal.SIGSTOP)
            except OSError:
                pass

    def remove(self, proc):
        if proc in self.processes:
            self.processes.remove(proc)

    def _signal(self, sig):
        for proc in self.processes:
            try:
                if proc.poll() is None:
                    os.kill(proc.pid, sig)
            except OSError:
                pass

    def run(self):
        while not self.stop_event.wait(0.2):
            reason = self._pause_reason()
            if reason and not self.paused:
                self._signal(signal.SIGSTOP)
                self.paused = True
                self.reason = reason
                log("en pause :", reason)
            elif not reason and self.paused:
                self._signal(signal.SIGCONT)
                self.paused = False
                self.reason = ""
                log("reprise après pause prioritaire")

    def close(self):
        self.stop_event.set()
        if self.paused:
            self._signal(signal.SIGCONT)
            self.paused = False
        self.join(timeout=2)



def _demo_active():
    try:
        result = subprocess.run(
            ["systemctl", "is-active", "droneviewer-demo.service"],
            capture_output=True, text=True, timeout=3)
        return result.stdout.strip() == "active"
    except Exception:
        return True


def live_allowed(cfg):
    return bool(cfg.get("image_live_enabled")
                and cfg.get("recording_enabled")
                and cfg.get("recording_subtitles")
                and stream_activity() == "flux en cours"
                and not _demo_active()
                and not admin_recent(cfg)
                and (temperature() or 0) < cfg["image_max_temp_c"])


def _live_once(cfg):
    """Une session live bornée, modèle léger, priorité moindre.

    Échantillonne le flux local RTSP sans transcodage, une image
    toutes les quatre secondes. Les mentions confirmées rejoignent
    la file de transcription spectateur et donc le WebVTT du
    segment fermé par l'enregistreur. Toute administration, chaleur
    ou charge élevée suspend les processus ; la post-production
    repassera ensuite avec tous les modèles.
    """
    model_id = cfg["image_live_model"]
    model = MODELS[model_id]
    width, height = model["width"], model["height"]
    interval = max(4.0, float(model["interval"]))
    model_path = ensure_model(model_id)
    url = "rtsp://127.0.0.1:%d/%s" % (
        dvconfig.get_int("DV_RTSP_PORT", 8554), CONF["DV_STREAM_NAME"])
    filters = ("fps=1/%.3f,scale=%d:%d:force_original_aspect_ratio=decrease,"
               "pad=%d:%d:(ow-iw)/2:(oh-ih)/2,format=bgr24"
               % (interval, width, height, width, height))
    extract = subprocess.Popen(
        ["ffmpeg", "-nostdin", "-v", "error", "-threads", "1",
         "-filter_threads", "1", "-rtsp_transport", "tcp",
         "-skip_frame", "nokey", "-i", url, "-vf", filters,
         "-f", "rawvideo", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    detector = subprocess.Popen(
        [DETECTOR, model_path, str(width), str(height),
         str(model["threshold"]), model["kind"]],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True)
    watchdog = _PriorityWatchdog(cfg, (extract, detector), live=True)
    watchdog.start()
    samples = []
    started = time.time()
    try:
        while live_allowed(load_config()):
            frame = extract.stdout.read(width * height * 3)
            if len(frame) < width * height * 3:
                break
            detector.stdin.buffer.write(frame)
            detector.stdin.buffer.flush()
            line = detector.stdout.readline()
            if not line:
                break
            found = {}
            for item in json.loads(line):
                class_id = int(item.get("class", -1))
                if class_id in model["classes"]:
                    found[class_id] = max(found.get(class_id, 0.0),
                                          float(item.get("score", 0.0)))
            now = time.time()
            samples.append((now - started, found))
            # Confirmation comme en post-production, mais émission
            # immédiate dans la file commune avec la parole.
            for begin, finish, text in fuse(
                    samples[-3:], interval, model["classes"],
                    model["strong"]):
                if finish >= now - started - interval:
                    transcription.append_image_cue(
                        started + begin, started + finish, text)
            samples = samples[-4:]
    finally:
        watchdog.close()
        for proc in (extract, detector):
            try:
                proc.kill(); proc.wait(timeout=5)
            except Exception:
                pass


def _live_loop():
    while True:
        try:
            cfg = load_config()
            if live_allowed(cfg):
                log("analyse live", cfg["image_live_model"],
                    "priorité moindre que les spectateurs")
                _live_once(cfg)
            else:
                time.sleep(5)
        except Exception as exc:
            log("analyse live en pause", type(exc).__name__)
            time.sleep(15)



def _capture_slug(label):
    text = unicodedata.normalize("NFKD", label)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return text or "sujet"


def capture_directory(name):
    """Répertoire des captures : même nom que le fichier sous-titres.

    Pour drone-….mp4 et drone-….vtt, les images vont dans le
    répertoire drone-…, à côté de la vidéo et des sous-titres :
    même nom que le fichier sous-titres, sans son extension, les
    deux ne pouvant pas porter exactement le même nom au même
    endroit.
    """
    return os.path.join(MEDIA, name[:-4])


def _run_capture_command(command, watchdog=None):
    proc = subprocess.Popen(command, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)
    if watchdog is not None:
        watchdog.add(proc)
    try:
        out, _ = proc.communicate(timeout=180)
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
        return -1, b""
    finally:
        if watchdog is not None:
            watchdog.remove(proc)


def _video_dimensions(video, watchdog=None):
    if not shutil.which("ffprobe"):
        return None
    code, out = _run_capture_command(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0",
         video], watchdog)
    if code != 0:
        return None
    try:
        width, height = out.decode().strip().split(",")[:2]
        return int(width), int(height)
    except (ValueError, UnicodeDecodeError):
        return None


def _capture_crop(model, detection, dimensions):
    """Zone à capturer, en pixels de la vidéo d'origine.

    PP-PicoDet voit une image lettreboxée : sa boîte est ramenée
    dans l'image d'origine, puis élargie pour garder du contexte
    autour du sujet. Places365 juge la scène entière : la capture
    est le recadrage carré central que le modèle a vu.
    """
    video_w, video_h = dimensions
    if model["kind"] == "places365" or not detection.get("box"):
        side = min(video_w, video_h)
        return side, side, (video_w - side) // 2, (video_h - side) // 2
    scale = min(model["width"] / video_w, model["height"] / video_h)
    pad_x = (model["width"] - video_w * scale) / 2
    pad_y = (model["height"] - video_h * scale) / 2
    x1, y1, x2, y2 = [float(v) for v in detection["box"]]
    left = (x1 - pad_x) / scale / video_w
    right = (x2 - pad_x) / scale / video_w
    top = (y1 - pad_y) / scale / video_h
    bottom = (y2 - pad_y) / scale / video_h
    left, right = sorted((max(0.0, min(1.0, left)),
                          max(0.0, min(1.0, right))))
    top, bottom = sorted((max(0.0, min(1.0, top)),
                          max(0.0, min(1.0, bottom))))
    # Contexte : au moins le double du sujet, et jamais une
    # vignette illisible pour un petit sujet lointain.
    width = max((right - left) * 2, 0.18)
    height = max((bottom - top) * 2, 0.18)
    centre_x = (left + right) / 2
    centre_y = (top + bottom) / 2
    left = max(0.0, min(1.0 - width, centre_x - width / 2))
    top = max(0.0, min(1.0 - height, centre_y - height / 2))
    crop_w = max(16, min(video_w, int(round(width * video_w))))
    crop_h = max(16, min(video_h, int(round(height * video_h))))
    crop_x = max(0, min(video_w - crop_w, int(round(left * video_w))))
    crop_y = max(0, min(video_h - crop_h, int(round(top * video_h))))
    return crop_w, crop_h, crop_x, crop_y



def _capture_candidate_id(candidate):
    raw = json.dumps(candidate, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]


def _load_capture_ledger(directory):
    try:
        with open(os.path.join(directory, "candidates.json"),
                  encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(
                data.get("candidates"), list):
            return [c for c in data["candidates"]
                    if isinstance(c, dict) and "instant" in c]
    except Exception:
        pass
    return []


def _save_json_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def select_capture_candidates(candidates, duration=None):
    """Selection globale des vignettes d'une video.

    Ancien algorithme : chaque tache modele/cycle capturait ses
    detections jusqu'a son plafond, donc doublons entre modeles,
    debut de video sature, et videos deja traitees avant l'arrivee
    des captures jamais revisitees. Ici toutes les detections
    confirmees alimentent un registre, puis une selection unique
    par video arbitre : couverture par tranches de dix secondes
    d'abord, diversite des etiquettes et des modeles ensuite,
    score en departage, budget global borne. Une etiquette deja
    montree recemment est penalisee, une nouvelle est bonifiee.
    """
    # Dedoublonnage : meme etiquette a moins de deux secondes,
    # on garde le meilleur score, tous modeles confondus.
    deduped = []
    for cand in sorted(candidates,
                       key=lambda c: -float(c.get("score", 0))):
        duplicate = False
        for other in deduped:
            if other.get("label") == cand.get("label") and abs(
                    float(other["instant"]) -
                    float(cand["instant"])) < 2.0:
                duplicate = True
                break
        if not duplicate:
            deduped.append(cand)
    if not deduped:
        return []
    last = max(float(c["instant"]) for c in deduped)
    span = max(float(duration or 0), last + 1)
    budget = max(24, min(MAX_CAPTURES_PER_VIDEO,
                         int(span // 4) + 1))
    selected = []
    buckets = {}
    labels_seen = {}
    models_seen = {}
    instants = {}
    pool = list(deduped)
    while pool and len(selected) < budget:
        best = None
        best_value = None
        for cand in pool:
            instant = float(cand["instant"])
            bucket = int(instant // CAPTURE_BUCKET_SECONDS)
            if buckets.get(bucket, 0) >= MAX_CAPTURES_PER_BUCKET:
                continue
            if instants.get(round(instant, 3), 0) >= \
                    MAX_CAPTURES_PER_INSTANT:
                continue
            value = float(cand.get("score", 0))
            # Couverture temporelle : tranche vierge bonifiee.
            if buckets.get(bucket, 0) == 0:
                value += 0.60
            # Diversite : etiquette et modele nouveaux bonifies,
            # repetitions penalisees.
            if cand.get("label") not in labels_seen:
                value += 0.35
            else:
                value -= 0.08 * labels_seen[cand.get("label")]
            if cand.get("model_id") not in models_seen:
                value += 0.10
            # Meme etiquette montree il y a moins de vingt
            # secondes : forte penalite, le popup se repeterait.
            for other in selected:
                if other.get("label") == cand.get("label") and abs(
                        float(other["instant"]) - instant) < 20:
                    value -= 0.45
                    break
            if best_value is None or value > best_value:
                best, best_value = cand, value
        if best is None:
            break
        pool.remove(best)
        selected.append(best)
        bucket = int(float(best["instant"]) //
                     CAPTURE_BUCKET_SECONDS)
        buckets[bucket] = buckets.get(bucket, 0) + 1
        labels_seen[best.get("label")] = \
            labels_seen.get(best.get("label"), 0) + 1
        models_seen[best.get("model_id")] = \
            models_seen.get(best.get("model_id"), 0) + 1
        key = round(float(best["instant"]), 3)
        instants[key] = instants.get(key, 0) + 1
    return sorted(selected, key=lambda c: float(c["instant"]))


def _video_duration(video, watchdog=None):
    if not shutil.which("ffprobe"):
        return None
    # Durée du flux vidéo, pas du conteneur : une bande-son
    # plus longue que l'image ferait échantillonner au-delà de
    # la fin du flux. Repli sur le conteneur si besoin.
    for entries in (["-select_streams", "v:0", "-show_entries",
                     "stream=duration"],
                    ["-show_entries", "format=duration"]):
        code, out = _run_capture_command(
            ["ffprobe", "-v", "error"] + entries
            + ["-of", "csv=p=0", video], watchdog)
        if code != 0:
            continue
        try:
            value = float(out.decode().strip())
        except (ValueError, UnicodeDecodeError):
            continue
        if value > 0:
            return value
    return None


def save_detection_captures(name, model_id, samples, interval,
                            watchdog=None, force=False):
    """Registre, selection globale, extraction synchronisee.

    Chaque tache ajoute ses detections confirmees au registre de
    la video, puis la selection globale est recalculee et le
    repertoire synchronise : extraction des nouvelles choisies,
    retrait des vignettes sorties de la selection, manifeste
    manifest.json decrivant couverture et vignettes presentes.
    Un echec d'extraction ne perd rien : le candidat reste au
    registre et sera retente a la tache suivante.
    """
    model = MODELS[model_id]
    detections = confirmed_detections(
        samples, model["classes"], model["strong"])
    directory = capture_directory(name)
    os.makedirs(directory, exist_ok=True)
    candidates = _load_capture_ledger(directory)
    known = {_capture_candidate_id(c) for c in candidates}
    for detection in detections:
        candidate = {
            "instant": round(float(detection["instant"]), 3),
            "class": detection["class"],
            "label": model["classes"].get(detection["class"],
                                         "sujet"),
            "model_id": model_id,
            "score": round(float(detection["score"]), 4),
            "box": detection.get("box"),
        }
        cid = _capture_candidate_id(candidate)
        if cid not in known:
            candidate["id"] = cid
            candidates.append(candidate)
            known.add(cid)
    if len(candidates) > MAX_CAPTURE_CANDIDATES:
        candidates = sorted(
            candidates, key=lambda c: -float(c.get("score", 0))
        )[:MAX_CAPTURE_CANDIDATES]
    _save_json_atomic(os.path.join(directory, "candidates.json"), {
        "version": CAPTURE_ALGORITHM_VERSION,
        "candidates": candidates})
    if not candidates:
        _save_json_atomic(os.path.join(directory, "manifest.json"), {
            "version": CAPTURE_ALGORITHM_VERSION, "captures": [],
            "candidates": 0, "buckets_covered": 0})
        return 0, 0
    video = os.path.join(MEDIA, name)
    dimensions = _video_dimensions(video, watchdog)
    if not dimensions:
        log(name, "captures impossibles : dimensions inconnues")
        return 0, len(candidates)
    duration = _video_duration(video, watchdog)
    selected = select_capture_candidates(candidates, duration)
    wanted = {}
    for candidate in selected:
        filename = "%010.3fs-%s-%s-%s.jpg" % (
            float(candidate["instant"]), candidate["model_id"],
            _capture_slug(candidate["label"]),
            candidate.get("id") or _capture_candidate_id(candidate))
        wanted[filename] = candidate
    created = failed = 0
    jobs = []
    for filename, candidate in wanted.items():
        target = os.path.join(directory, filename)
        if os.path.isfile(target) and os.path.getsize(target) > 0:
            continue
        jobs.append((candidate, target))
    instants = {}
    for candidate, target in jobs:
        instants.setdefault(round(float(candidate["instant"]), 3),
                            []).append((candidate, target))
    for instant, group in sorted(instants.items()):
        if not force and not load_config().get("image_postproduction"):
            raise InterruptedError("post-production désactivée")
        frame_path = None
        source = video
        seek = ["-ss", "%.3f" % instant]
        if len(group) > 1:
            frame_path = os.path.join(
                directory, ".frame-%010.3fs.jpg" % instant)
            code, _ = _run_capture_command(
                ["ffmpeg", "-nostdin", "-v", "error", "-threads", "2",
                 "-filter_threads", "1"] + seek +
                ["-i", video, "-frames:v", "1", "-q:v", "3",
                 "-y", frame_path], watchdog)
            if code != 0 or not os.path.isfile(frame_path) or \
                    os.path.getsize(frame_path) == 0:
                failed += len(group)
                try:
                    os.unlink(frame_path)
                except OSError:
                    pass
                continue
            source = frame_path
            seek = []
        try:
            for candidate, target in group:
                crop_model = MODELS.get(candidate["model_id"], model)
                crop_w, crop_h, crop_x, crop_y = _capture_crop(
                    crop_model, candidate, dimensions)
                filters = ("crop=%d:%d:%d:%d,"
                           "scale=min(iw\\,960):min(ih\\,960):"
                           "force_original_aspect_ratio=decrease"
                           % (crop_w, crop_h, crop_x, crop_y))
                tmp = target + ".tmp.jpg"
                code, _ = _run_capture_command(
                    ["ffmpeg", "-nostdin", "-v", "error",
                     "-threads", "2", "-filter_threads", "1"] + seek +
                    ["-i", source, "-frames:v", "1", "-vf", filters,
                     "-q:v", "3", "-y", tmp], watchdog)
                try:
                    if code == 0 and os.path.getsize(tmp) > 0:
                        os.replace(tmp, target)
                        created += 1
                    else:
                        failed += 1
                        os.unlink(tmp)
                except OSError:
                    failed += 1
        finally:
            if frame_path:
                try:
                    os.unlink(frame_path)
                except OSError:
                    pass
    # Synchronisation : les vignettes sorties de la selection
    # globale sont retirees, le repertoire reflete le manifeste.
    present = []
    for filename in sorted(os.listdir(directory)):
        if filename.endswith(".jpg") and \
                not filename.startswith(".frame-"):
            if filename in wanted:
                present.append(filename)
            else:
                try:
                    os.unlink(os.path.join(directory, filename))
                except OSError:
                    pass
    buckets = {int(float(wanted[f]["instant"]) //
                   CAPTURE_BUCKET_SECONDS) for f in present}
    _save_json_atomic(os.path.join(directory, "manifest.json"), {
        "version": CAPTURE_ALGORITHM_VERSION,
        "candidates": len(candidates),
        "selected": len(selected),
        "buckets_covered": len(buckets),
        "duration": duration,
        "captures": [{
            "file": f, "t": float(wanted[f]["instant"]),
            "label": wanted[f]["label"],
            "model_id": wanted[f]["model_id"],
            "score": wanted[f]["score"]} for f in present]})
    return created, failed


def analyse_video_detailed(name, cfg, force=False, model_id=None,
                           phase=0.0):
    """Analyse une vidéo avec un modèle, à la phase du cycle.

    Rend un résumé : images échantillonnées, mentions nouvelles,
    changement réel des sous-titres et leur empreinte après fusion.
    Lève InterruptedError si un spectateur arrive ou si la carte
    chauffe : la tâche reste en file, rien n'est écrit.
    """
    if model_id is None:
        model_id = (cfg.get("image_postproduction_model")
                    or cfg["image_model"])
    model = MODELS[model_id]
    width = model["width"]
    height = model["height"]
    interval = model["interval"] * cfg.get("image_sample_scale", 1.0)
    offset = interval * float(phase)
    video = os.path.join(MEDIA, name)
    vtt_path = video[:-4] + ".vtt"
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg absent sur la carte")
    if not os.path.isfile(DETECTOR):
        raise RuntimeError("détecteur absent sur la carte")
    model_path = ensure_model(model_id)
    frame_bytes = width * height * 3
    # Images clés seulement : le flux DJI en émet chaque seconde, donc
    # échantillonner ne décode pas toute la vidéo. Le décalage de
    # phase fait regarder chaque cycle entre les instants du cycle
    # précédent ; les instants annoncés suivent le même décalage.
    filters = ""
    if offset > 0:
        filters += "trim=start=%.3f,setpts=PTS-STARTPTS," % offset
    if model["kind"] == "picodet":
        filters += ("fps=1/%.3f,scale=%d:%d:"
                    "force_original_aspect_ratio=decrease,"
                    "pad=%d:%d:(ow-iw)/2:(oh-ih)/2,format=bgr24"
                    % (interval, width, height, width, height))
    elif model["kind"] == "places365":
        # Recadrage carré central, comme le prétraitement du modèle.
        filters += ("fps=1/%.3f,crop=min(iw\\,ih):min(iw\\,ih),"
                    "scale=%d:%d,format=rgb24"
                    % (interval, width, height))
    else:
        filters += ("fps=1/%.3f,scale=%d:%d,format=rgb24"
                    % (interval, width, height))
    extract = subprocess.Popen(
        ["ffmpeg", "-nostdin", "-v", "error", "-threads", "1",
         "-filter_threads", "1", "-skip_frame", "nokey",
         "-i", video, "-vf", filters, "-f", "rawvideo", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    detector = subprocess.Popen(
        [DETECTOR, model_path, str(width), str(height),
         str(model["threshold"]), model["kind"]],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True)
    samples = []
    watchdog = None if force else _PriorityWatchdog(
        cfg, (extract, detector))
    if watchdog is not None:
        watchdog.start()
    try:
        index = 0
        while True:
            if not force:
                # L'administration, la chaleur, la charge et les
                # spectateurs suspendent les processus via le
                # watchdog, sans jeter les échantillons déjà pris.
                # Seule la désactivation du réglage interrompt.
                if not load_config().get("image_postproduction"):
                    raise InterruptedError("post-production désactivée")
            frame = extract.stdout.read(frame_bytes)
            if len(frame) < frame_bytes:
                break
            detector.stdin.buffer.write(frame)
            detector.stdin.buffer.flush()
            line = detector.stdout.readline()
            if not line:
                raise RuntimeError("détecteur arrêté")
            found = {}
            raw = []
            for item in json.loads(line):
                class_id = int(item.get("class", -1))
                if class_id in model["classes"]:
                    score = float(item.get("score", 0.0))
                    found[class_id] = max(found.get(class_id, 0.0), score)
                    raw.append({"class": class_id, "score": score,
                                "box": item.get("box")})
            samples.append((offset + index * interval, found, raw))
            index += 1
    except BaseException:
        if watchdog is not None:
            watchdog.close()
        raise
    finally:
        for proc in (extract, detector):
            if watchdog is not None:
                watchdog.remove(proc)
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
    try:
        if not samples:
            raise RuntimeError("aucune image échantillonnée")
        cues = fuse(samples, interval, model["classes"],
                    model["strong"])
        captures, capture_failures = save_detection_captures(
            name, model_id, samples, interval, watchdog, force)
    finally:
        if watchdog is not None:
            watchdog.close()
    existing = read_subtitles(name)
    before_hash = subtitle_hash(existing)
    merged = merge_image_cues(existing, cues)
    after_hash = subtitle_hash(merged)
    if merged != existing:
        tmp = vtt_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(merged)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, vtt_path)
    log(name, model_id, "phase %.3f" % phase, len(samples),
        "images,", len(cues), "mention(s),", captures,
        "capture(s),",
        "sous-titres modifiés" if after_hash != before_hash
        else "sous-titres inchangés")
    return {
        "samples": len(samples),
        "cues": len(cues),
        "captures": captures,
        "capture_failures": capture_failures,
        "changed": after_hash != before_hash,
        "hash": after_hash,
        "model_id": model_id,
        "phase": float(phase),
    }


def analyse_video(name, cfg, force=False, model_id=None, phase=0.0):
    """Analyse une vidéo ; rend le nombre de mentions nouvelles."""
    return analyse_video_detailed(
        name, cfg, force=force, model_id=model_id,
        phase=phase)["cues"]


def repair_image_cues(state):
    """Canonise les mentions image existantes, rouvre si effondrées.

    Avant le plafond de durée, les mentions se chaînaient en un
    seul sous-titre couvrant parfois toute la vidéo : une
    étiquette fausse vue à un instant s'affichait dès le début.
    Ces mentions sont retirées, la vidéo repart en cycle pour les
    régénérer bornées, parole et contexte sont conservés. Les
    mentions seulement verbeuses, doublons superposés des cycles
    décalés, sont fusionnées en mentions courtes sans rouvrir la
    vidéo : le contenu ne change pas, seulement l'affichage.
    """
    repaired = []
    try:
        names = sorted(os.listdir(MEDIA))
    except OSError:
        return repaired
    for name in names:
        if not name.endswith(".vtt"):
            continue
        path = os.path.join(MEDIA, name)
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        collapsed = False
        for block in re.split(r"\n\s*\n", text.strip()):
            lines = [line for line in block.splitlines() if line.strip()]
            timing = next((i for i, line in enumerate(lines)
                           if "-->" in line), None)
            if timing is None:
                continue
            begin_text, finish_text = lines[timing].split("-->", 1)
            begin = _vtt_seconds(begin_text)
            finish = _vtt_seconds(finish_text.split()[0])
            body = "\n".join(lines[timing + 1:])
            if begin is not None and finish is not None \
                    and body.startswith("[image :") \
                    and finish - begin > COLLAPSED_IMAGE_CUE_SECONDS:
                collapsed = True
        merged = merge_image_cues(text, [])
        if merged == text:
            continue
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(merged)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except OSError:
            continue
        video = name[:-4] + ".mp4"
        if collapsed:
            for entry in state.get("videos", {}).values():
                if isinstance(entry, dict) \
                        and entry.get("name") == video:
                    entry["treated"] = False
                    entry["unchanged_cycles"] = 0
                    entry["current"] = None
            log("mention image effondrée retirée, vidéo rouverte",
                video)
        else:
            log("mentions image fusionnées, affichage allégé", video)
        repaired.append(video)
    return repaired


# Ancien nom, conservé pour les appels existants.
repair_collapsed_image_cues = repair_image_cues


def _status_for_tasks(tasks, state, cfg=None, audio_tasks=()):
    if audio_tasks:
        return ("post-production bande-son : %s · %s "
                "(%d tâche(s) en file)"
                % (audio_tasks[0]["name"],
                   audio_transcription.MODEL_LABEL.split(" — ")[0],
                   len(audio_tasks) + len(tasks)))
    if not tasks:
        treated = sum(1 for entry in state.get("videos", {}).values()
                      if entry.get("treated"))
        if treated:
            return ("à jour : %d vidéo(s) traitée(s) après %d cycles "
                    "sans changement"
                    % (treated, (cfg or {}).get(
                        "image_unchanged_cycles",
                        UNCHANGED_CYCLES_TO_TREAT)))
        return "à jour"
    task = tasks[0]
    return ("post-production cycle %d : %s · %s (%d tâche(s) en file)"
            % (task["cycle"], task["name"],
               MODELS[task["model_id"]]["label"].split(" — ")[0],
               len(tasks)))


def main(argv):
    if len(argv) >= 3 and argv[1] == "--audio-video":
        cfg = load_config()
        cfg["image_postproduction"] = True
        cfg["audio_transcription"] = True
        print(analyse_audio_video(
            os.path.basename(argv[2]), cfg, force=True))
        return 0
    if len(argv) >= 3 and argv[1] == "--video":
        cfg = load_config()
        cfg["image_analysis"] = True
        cfg["image_postproduction"] = True
        model_id = None
        cycle = 1
        rest = argv[3:]
        while rest:
            if rest[0] == "--model" and len(rest) > 1:
                model_id = rest[1]
                rest = rest[2:]
            elif rest[0] == "--cycle" and len(rest) > 1:
                cycle = max(1, int(rest[1]))
                rest = rest[2:]
            else:
                raise SystemExit("usage : --video NOM [--model ID] "
                                 "[--cycle N]")
        if model_id is not None and model_id not in MODELS:
            raise SystemExit("modèle inconnu : %s" % model_id)
        print(analyse_video(os.path.basename(argv[2]), cfg, force=True,
                            model_id=model_id,
                            phase=sampling_phase(cycle)))
        return 0
    # Cœurs 0-1 seulement : les cœurs 2-3 restent à l'administration
    # et au portail. Les processus fils héritent de cette affinité.
    try:
        os.sched_setaffinity(0, {0, 1})
    except (AttributeError, OSError):
        pass
    state = load_state()
    if repair_image_cues(state):
        save_state(state)
    threading.Thread(target=_live_loop, daemon=True,
                     name="image-live").start()
    log("started, media", MEDIA)
    while True:
        cfg = load_config()
        reset_request = cfg.get("image_reset_request")
        if reset_request and reset_request != state.get("reset_applied"):
            state["videos"] = {}
            state["reset_applied"] = reset_request
            state["status"] = "cycles relancés depuis l'administration"
            save_state(state)
            log("cycles relancés depuis l'administration")
        reason = idle_reason()
        if reason:
            if state.get("status") != reason:
                state["status"] = reason
                save_state(state)
            time.sleep(15)
            continue
        audio_tasks = pending_audio_tasks(cfg, state)
        tasks = pending_tasks(cfg, state)
        state["queue"] = len(audio_tasks) + len(tasks)
        if audio_tasks:
            audio_task = audio_tasks[0]
            state["status"] = _status_for_tasks(
                tasks, state, cfg, audio_tasks)
            save_state(state)
            entry = state["videos"][audio_task["identity"]]
            try:
                count = analyse_audio_video(audio_task["name"], cfg)
            except InterruptedError as e:
                state["status"] = "en pause : %s" % e
                save_state(state)
                time.sleep(15)
                continue
            except Exception as e:
                audio = entry.setdefault("audio", {})
                audio["attempts"] = int(
                    audio.get("attempts", 0) or 0) + 1
                audio["error"] = type(e).__name__
                log("échec bande-son", audio_task["name"],
                    type(e).__name__, e,
                    "essai %d/3" % audio["attempts"])
                state["status"] = (
                    "échec bande-son sur %s, essai %d/3"
                    % (audio_task["name"], audio["attempts"]))
                save_state(state)
                time.sleep(60)
                continue
            entry["audio"] = {
                "status": "done",
                "model": audio_transcription.MODEL_ID,
                "cues": count,
                "at": int(time.time()),
            }
            state["status"] = _status_for_tasks(
                pending_tasks(cfg, state), state, cfg,
                pending_audio_tasks(cfg, state))
            state["queue"] = len(pending_audio_tasks(cfg, state)) \
                + len(pending_tasks(cfg, state))
            save_state(state)
            continue
        if not tasks:
            task3d = pending_model3d_task(cfg, state)
            if task3d is None:
                status = _status_for_tasks(tasks, state, cfg)
                if state.get("status") != status:
                    state["status"] = status
                    save_state(state)
                time.sleep(15)
                continue
            entry = state["videos"][task3d["identity"]]
            state["status"] = (
                "post-production 3D : %s" % task3d["name"])
            state["queue"] = 1
            save_state(state)
            try:
                result, reason = model3d.run_one_pass(
                    task3d["name"], entry,
                    lambda: idle_reason(for_start=False))
            except Exception as e:
                entry["model3d"] = {
                    "status": "failed", "percent": 0,
                    "error": str(e)[:160],
                    "failed_at": int(time.time())}
                log("échec modèle 3D", task3d["name"], e)
                state["status"] = (
                    "modèle 3D en échec : %s" % task3d["name"])
                save_state(state)
                time.sleep(60)
                continue
            if result == "paused":
                state["status"] = "en pause : %s" % reason
            elif result == "blocked":
                state["status"] = "modèle 3D en pause : %s" % reason
            elif result == "ready":
                state["status"] = (
                    "modèle 3D prêt à valider : %s"
                    % task3d["name"])
            else:
                model = entry.get("model3d") or {}
                state["status"] = (
                    "post-production 3D : %s · %d %% · %s"
                    % (task3d["name"], model.get("percent", 0),
                       model3d.STAGE_LABELS.get(
                           model.get("stage"), "calcul")))
            save_state(state)
            # Une sous-étape par tour : la boucle revérifie le
            # silence complet et les sous-titres prioritaires.
            time.sleep(1)
            continue
        task = tasks[0]
        # Ouvrir le cycle et figer l'empreinte de départ avant de
        # toucher aux sous-titres, de façon persistante.
        baseline = subtitle_hash(read_subtitles(task["name"]))
        ensure_current_cycle(state, task, baseline)
        state["status"] = _status_for_tasks(tasks, state, cfg)
        save_state(state)
        try:
            result = analyse_video_detailed(
                task["name"], cfg, model_id=task["model_id"],
                phase=task["phase"])
        except InterruptedError as e:
            state["status"] = "en pause : %s" % e
            save_state(state)
            time.sleep(15)
            continue
        except Exception as e:
            log("échec", task["name"], task["model_id"],
                "cycle", task["cycle"], type(e).__name__, e)
            current_hash = subtitle_hash(read_subtitles(task["name"]))
            attempts, summary = record_task_failure(
                state, task, type(e).__name__, current_hash,
                cfg["image_unchanged_cycles"],
                cfg["image_postproduction_models"])
            if summary:
                log(task["name"], "cycle", summary["cycle"],
                    "clôt avec échec, compteur sans changement",
                    summary["unchanged_cycles"])
            state["status"] = ("échec sur %s · %s, essai %d/3"
                               % (task["name"], task["model_id"],
                                  attempts))
            save_state(state)
            time.sleep(60)
            continue
        summary = record_task_success(
            state, task, result["hash"], cfg["image_unchanged_cycles"],
            cfg["image_postproduction_models"])
        if summary:
            log(task["name"], "cycle", summary["cycle"], "complet,",
                "sous-titres modifiés" if summary["changed"]
                else "sous-titres inchangés",
                "(%d/%d cycles sans changement)"
                % (summary["unchanged_cycles"],
                   UNCHANGED_CYCLES_TO_TREAT),
                "traitée, hors cycles" if summary["treated"] else "")
        state["status"] = _status_for_tasks(
            pending_tasks(cfg, state), state, cfg)
        state["queue"] = len(pending_tasks(cfg, state))
        save_state(state)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
