#!/usr/bin/env python3
"""Tests recuperation : scoring MAC et mot de passe temporaire.
Donnees simulees seulement, aucun materiel, aucun secret reel."""
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import admin  # noqa: E402

# Aucun matériel dans les tests : purge simulée par défaut,
# la vraie fonction est testée plus bas avec des doubles.
_orig_purge = admin._bt_purge_paired
admin._bt_purge_paired = lambda candidates, visible=None: []

NOW = int(time.time())
ADMIN_MAC = "AA:BB:CC:DD:EE:10"
BT_MAC = "AA:BB:CC:DD:EE:11"       # voisine, meme telephone
STRANGER = "11:22:33:44:55:66"

history = {
    ADMIN_MAC: {"seen": 120, "admin": 8, "last": NOW - 600,
                "last_admin": NOW - 600, "sources": {"admin": 8}},
    BT_MAC: {"seen": 40, "admin": 0, "last": NOW - 600,
             "last_admin": 0, "sources": {"bt_connected": 40}},
    STRANGER: {"seen": 2, "admin": 0, "last": NOW - 80000,
               "last_admin": 0, "sources": {"wifi_station": 2}},
}

# L'appareil operateur, Bluetooth connecte et page publique :
# score nettement au-dessus du seuil prudent de 50.
score, reasons = admin.score_mac_candidate(
    BT_MAC, history, {"bt_connected", "wifi_station"}, BT_MAC, NOW)
assert score >= 50, (score, reasons)
assert "mac-proche-admin" in reasons, reasons

# Un spectateur inconnu, present mais sans historique ni
# proximite : sous le seuil, meme en ouvrant la page publique.
score, reasons = admin.score_mac_candidate(
    STRANGER, history, {"wifi_station", "neighbor"}, STRANGER, NOW)
assert score < 50, (score, reasons)

# La MAC admin exacte, vue souvent : meilleur score.
exact, _ = admin.score_mac_candidate(
    ADMIN_MAC, history, {"wifi_station"}, ADMIN_MAC, NOW)
assert exact > 80, exact

# Mot de passe temporaire : robuste, alphabet sur, groupes de 4,
# aucun caractere ambigu ni penible au clavier telephone.
for _ in range(200):
    temp = admin.generate_temp_password()
    assert re.fullmatch(r"[A-Za-z2-9]{4}(?:-[A-Za-z2-9]{4}){4}", temp), temp
    assert not set(temp) & set("0O1lI"), temp
    assert set(temp.replace("-", "")) <= set(admin.TEMP_ALPHABET), temp
assert admin._temp_normalize(" abcd-efgh ") == "ABCDEFGH"

# Test Bluetooth : le candidat Bluetooth proche de l'admin gagne,
# un inconnu visible ne le dépasse pas.
best, scored, tie = admin.select_bt_test_candidate(
    {BT_MAC: {"bt_discovered"}, STRANGER: {"bt_discovered"}},
    history, "", {BT_MAC: -55, STRANGER: -80}, NOW)
assert best and best[1] == BT_MAC and not tie, (best, scored)
assert "signal Bluetooth fort" in admin.reason_labels(best[2])

# Égalité en tête : pas de blocage, le parcours sollicite les
# candidats et le premier qui répond obtient le fichier.
best, scored, tie = admin.select_bt_test_candidate(
    {STRANGER: {"bt_discovered"},
     "22:33:44:55:66:77": {"bt_discovered"}},
    {}, "", {}, NOW)
assert best is None and tie, (best, scored)

# Écran terrain : aucun score, aucune MAC, aucune raison
# technique. Même un ancien état stocké est nettoyé à l'affichage.
assert admin._operator_recovery_message(
    "Égalité de score (8) entre ..AA:BB et ..CC:DD",
    "test", "err") == (
        "Réessayez : acceptez l'association puis le "
        "fichier sur votre téléphone.")

# Déjà associé par le passé : gros bonus, devant une inconnue
# pourtant visible avec un meilleur signal, même désappairé
# depuis. Aucun score ni MAC à l'écran, journal seulement.
PAST = "33:44:55:66:77:88"
past_history = {
    PAST: {"seen": 3, "admin": 0, "last": NOW - 86400,
           "last_admin": 0, "sources": {"bt_paired": 3},
           "bt_pair_count": 2,
           "bt_paired_first": NOW - 30 * 86400,
           "bt_paired_last": NOW - 86400,
           "bt_currently_paired": False,
           "bt_unpaired_at": NOW - 3600},
    STRANGER: {"seen": 2, "admin": 0, "last": NOW - 60,
               "last_admin": 0, "sources": {}},
}
best, scored, tie = admin.select_bt_test_candidate(
    {PAST: {"bt_discovered"}, STRANGER: {"bt_discovered"}},
    past_history, "", {PAST: -85, STRANGER: -50}, NOW)
assert best and best[1] == PAST and not tie, (best, scored)
assert best[0] >= scored[1][0] + 40, scored
assert "bt-deja-associe" in best[2], best
# Encore appairé : bonus supplémentaire, toujours devant.
past_history[PAST]["bt_currently_paired"] = True
best, scored, tie = admin.select_bt_test_candidate(
    {PAST: {"bt_discovered", "bt_paired"},
     STRANGER: {"bt_discovered"}},
    past_history, "", {}, NOW)
assert best and best[1] == PAST, (best, scored)
assert "bt-encore-appaire" in best[2], best
# Historique d'association : amorçage sur l'état constaté,
# compteur non gonflé par les observations, désappairage noté,
# réassociation comptée, dates première et dernière gardées.
hist = {}
admin.update_bt_pairing_history(hist, {PAST}, NOW - 1000)
admin.update_bt_pairing_history(hist, {PAST}, NOW - 900)
rec = hist[PAST]
assert rec["bt_pair_count"] == 1, rec
assert rec["bt_paired_first"] == NOW - 1000, rec
assert rec["bt_paired_last"] == NOW - 1000, rec
assert rec["bt_currently_paired"], rec
admin.update_bt_pairing_history(hist, set(), NOW - 800)
rec = hist[PAST]
assert not rec["bt_currently_paired"], rec
assert rec["bt_unpaired_at"] == NOW - 800, rec
admin.update_bt_pairing_history(hist, {PAST}, NOW - 100)
rec = hist[PAST]
assert rec["bt_pair_count"] == 2, rec
assert rec["bt_paired_first"] == NOW - 1000, rec
assert rec["bt_paired_last"] == NOW - 100, rec
assert rec["bt_currently_paired"] and not rec["bt_unpaired_at"], rec

# Nom associé à la MAC : déjà associé, nom connu et cohérent,
# gros bonus devant un inconnu au nom humain, et devant un
# appareil au nom réduit à une adresse. Cas réel 2026-12-21 :
# le téléphone désassocié, invisible au balayage, absent des
# candidats, la carte sollicitait deux inconnus à égalité.
PHONE = "44:55:66:77:88:99"
name_history = {
    PHONE: {"seen": 50, "admin": 0, "last": NOW - 3600,
            "last_admin": 0, "sources": {"bt_paired": 50},
            "bt_pair_count": 2, "bt_currently_paired": False,
            "bt_name": "Pixel de test"},
    STRANGER: {"seen": 2, "admin": 0, "last": NOW - 60,
               "last_admin": 0, "sources": {}},
}
candidates, names = admin.merge_bt_known_candidates(
    {STRANGER: {"bt_discovered"},
     "C7:DC:23:CA:71:62": {"bt_discovered"}},
    {STRANGER: "PC voisin",
     "C7:DC:23:CA:71:62": "C7-DC-23-CA-71-62"},
    name_history)
assert PHONE in candidates, candidates
assert names[PHONE] == "Pixel de test", names
best, scored, tie = admin.select_bt_test_candidate(
    candidates, name_history, "", {}, NOW, names=names)
assert best and best[1] == PHONE and not tie, (best, scored)
assert "nom-connu-coherent" in best[2], best
assert "bt-deja-associe" in best[2], best
assert best[0] >= scored[1][0] + 40, scored
# Même nom sous une autre MAC : signal moyen, devant un inconnu
# au nom humain sans passé.
best, scored, tie = admin.select_bt_test_candidate(
    {"55:66:77:88:99:AA": {"bt_discovered"},
     STRANGER: {"bt_discovered"}},
    name_history, "", {}, NOW,
    names={"55:66:77:88:99:AA": "Pixel de test",
           STRANGER: "PC voisin"})
assert best and best[1] == "55:66:77:88:99:AA", (best, scored)
assert "nom-deja-associe" in best[2], best
# Nom réduit à une adresse : malus, derrière un nom humain.
best, scored, tie = admin.select_bt_test_candidate(
    {"C7:DC:23:CA:71:62": {"bt_discovered"},
     STRANGER: {"bt_discovered"}},
    {}, "", {}, NOW,
    names={"C7:DC:23:CA:71:62": "C7-DC-23-CA-71-62",
           STRANGER: "PC voisin"})
assert best and best[1] == STRANGER, (best, scored)

# Aucun candidat Bluetooth : sélection vide, pas d'envoi.
best, scored, tie = admin.select_bt_test_candidate({}, {}, "", {}, NOW)
assert best is None and not scored and not tie

# IP réelle derrière le proxy du portail : crue seulement depuis
# loopback, ignorée en accès direct (non falsifiable).
assert admin.effective_client_ip("127.0.0.1", "192.168.1.84") \
    == "192.168.1.84"
assert admin.effective_client_ip("192.168.1.50", "192.168.1.84") \
    == "192.168.1.50"
assert admin.effective_client_ip("127.0.0.1", "pas une ip") \
    == "127.0.0.1"

print("Recuperation : scoring MAC et mot de passe temporaire OK.")

# Refonte : la carte génère et pousse, activation seulement après
# transfert confirmé. Fichier lisible, temporaire robuste, aucune
# préparation par l'opérateur.
temp = admin.generate_temp_password()
text = admin.recovery_temp_file_html(
    temp, 10, mode="ap",
    bt_share={"gateway_ip": "192.168.44.1",
              "card_ip": "192.168.44.10", "iface": "bnep0"})
assert temp in text and "usage unique" in text
assert "généré par la carte" in text
assert text.index(temp) < text.index("Changez le mot de passe")
assert "dans l'admin" in text
assert "désappairer l'appareil ensuite" in text
assert "Mode en cours" in text and "AP (point d&#x27;accès)" in text
assert '<a href="http://192.168.4.1/admin">' in text
assert "Adresse IP de la carte" in text and "192.168.4.1" in text
assert "IP du téléphone, partage" in text
assert "192.168.44.1" in text and "192.168.44.10" in text
assert '<a href="http://192.168.44.10/admin">' in text
assert '<p class="selectable">rtmp://192.168.4.1:1935/DrVr</p>' in text
assert '<a href="http://192.168.4.1:8080/">' in text
assert '<a href="http://192.168.44.10:8080/">' in text
assert "Copier le mot de passe" not in text
assert "navigator.clipboard" not in text and "<script" not in text
# HTML unique all in one : aucune ressource externe a charger.
assert "<link" not in text and "src=" not in text
assert "@import" not in text and "url(" not in text
text = admin.recovery_temp_file_html(
    temp, 10, mode="client", ip="192.168.1.50", bt_share={})
assert "Client" in text
assert '<a href="http://droneviewer.local/admin">' in text
assert "Adresse IP de la carte" in text and "192.168.1.50" in text
assert '<a href="http://192.168.1.50/admin">' in text
assert '<a href="http://droneviewer.local:8080/">' in text
assert '<a href="http://192.168.1.50:8080/">' in text
assert '<p class="selectable">rtmp://droneviewer.local:1935/DrVr</p>' in text
assert "partage" not in text.split("Adresses")[1].split("Flux")[0]

text = admin.recovery_temp_file_html(
    temp, 10, mode="client", ip="192.168.1.50", bt_share={},
    expose_port=False)
assert ":8080" not in text

# Expiration et essais : fonction pure.
assert admin.temp_attempt_allowed(
    {"until": NOW + 60, "attempts_left": 5, "temp_crypt": "x"}, NOW)
assert not admin.temp_attempt_allowed(
    {"until": NOW - 1, "attempts_left": 5, "temp_crypt": "x"}, NOW)
assert not admin.temp_attempt_allowed(
    {"until": NOW + 60, "attempts_left": 0, "temp_crypt": "x"}, NOW)
assert not admin.temp_attempt_allowed({"until": NOW + 60}, NOW)

# Activation après transfert : hash seul, courte durée, 5 essais.
# RECOVERY_OPEN redirigé vers un fichier temporaire de test.
import json
import tempfile
with tempfile.TemporaryDirectory() as tmp:
    admin.RECOVERY_OPEN = os.path.join(tmp, "open.json")
    until = admin.activate_temp_password("$6$hash-simule", NOW)
    opened = json.load(open(admin.RECOVERY_OPEN))
    assert until > NOW and opened["until"] == until
    assert opened["temp_crypt"] == "$6$hash-simule"
    assert opened["attempts_left"] == 5 and opened["must_change"]
    assert temp not in json.dumps(opened)
    # Échec d'envoi = pas d'activation : sans appel à
    # activate_temp_password, aucun temporaire n'existe.
    os.unlink(admin.RECOVERY_OPEN)
    assert not admin.temp_attempt_allowed(
        admin.load(admin.RECOVERY_OPEN, {}), NOW)
print("Recuperation refonte carte vers telephone OK.")

# Sans appui PWR : le bouton Test Bluetooth ouvre lui-même la
# fenêtre Bluetooth. Fenêtre déjà ouverte ni prolongée ni
# remise à zéro (limites d'essais préservées), fenêtre expirée
# rouverte. Aucun matériel : envoi et balayage simulés.
with tempfile.TemporaryDirectory() as tmp:
    admin.RECOVERY_WINDOW = os.path.join(tmp, "window.json")
    admin.RECOVERY_BT_TEST = os.path.join(tmp, "bt-test.json")
    admin.CONF = dict(admin.CONF, DV_RUN_DIR=tmp)
    until = admin.open_recovery_window(NOW)
    assert until == NOW + 300, until
    assert admin.open_recovery_window(NOW + 60) == until
    assert admin.open_recovery_window(until + 1) == until + 301
    # Test sans fenêtre préalable : il l'ouvre et aboutit.
    os.unlink(admin.RECOVERY_WINDOW)
    admin._bt_visible_candidates = lambda scan=True: (
        {BT_MAC: {"bt_discovered"}}, {BT_MAC: "Pixel"}, {BT_MAC: -50})
    admin._bt_is_paired = lambda mac: True
    admin._bt_prepare = lambda mac: None
    admin.operator_share_signals = lambda: {}
    admin._obex_push = lambda mac, text, filename="x": (True, "")
    ok, _msg = admin.recovery_bt_test("")
    assert ok
    for _ in range(50):
        state = admin.load(admin.RECOVERY_BT_TEST, {})
        if state.get("state") in ("ok", "err"):
            break
        time.sleep(0.1)
    assert state.get("state") == "ok", state
    assert state.get("confirmed_mac") == BT_MAC, state
    assert state.get("message") == (
        "Fichier reçu, transfert confirmé : "
        "droneviewer-test-transfert.html. Test de transfert "
        "seulement, aucun mot de passe dedans."), state
    assert "label" not in state and "reasons" not in state, state
    assert admin.load(admin.RECOVERY_WINDOW, {}).get("until", 0) \
        > time.time()
    # Égalité réelle du parcours : premier qui répond obtient
    # le fichier, message terrain seulement.
    os.unlink(admin.RECOVERY_WINDOW)
    os.unlink(admin.RECOVERY_BT_TEST)
    admin._bt_visible_candidates = lambda scan=True: (
        {STRANGER: {"bt_discovered"},
         "22:33:44:55:66:77": {"bt_discovered"}}, {}, {})
    admin._bt_is_paired = lambda mac: True
    admin._obex_push = lambda mac, text, filename="x": (
        mac == STRANGER, "" if mac == STRANGER else "attente")
    ok, _msg = admin.recovery_bt_test("")
    assert ok
    for _ in range(50):
        state = admin.load(admin.RECOVERY_BT_TEST, {})
        if state.get("state") in ("ok", "err"):
            break
        time.sleep(0.1)
    assert state.get("state") == "ok", state
    assert state.get("message") == (
        "Fichier reçu, transfert confirmé : "
        "droneviewer-test-transfert.html. Test de transfert "
        "seulement, aucun mot de passe dedans."), state
    assert state.get("confirmed_mac") == STRANGER, state
print("Recuperation sans appui PWR OK.")

# Association initiée par la carte puis envoi réessayé :
# téléphone désappairé, association acceptée, premier envoi
# manqué, deuxième réussi, sans réappuyer. Messages sobres.
orig_get_int = admin.dvconfig.get_int
admin.dvconfig.get_int = lambda key, default=0: (
    5 if key == "DV_RECOVERY_RETRY_SEC" else
    1 if key == "DV_RECOVERY_RETRY_INTERVAL_SEC" else
    orig_get_int(key, default))
admin._bt_has_file_service = lambda mac: True
admin._bt_prepare = lambda mac: None
admin._mac_history_load = lambda: {}
paired = {"ok": False}
pushes = {"n": 0}
messages = []
admin._bt_is_paired = lambda mac: paired["ok"]
def fake_pair(mac):
    paired["ok"] = True
    return True, False, "association reussie"
admin._bt_pair = fake_pair
def flaky_push(mac, text, filename="x"):
    pushes["n"] += 1
    return (pushes["n"] >= 2), "" if pushes["n"] >= 2 else "attente"
admin._obex_push = flaky_push
admin._recovery_cancel["test"].clear()
ok, message, winner = admin._push_with_pairing(
    BT_MAC, "test", "droneviewer-test.txt", "test",
    messages.append)
assert ok and pushes["n"] == 2, (ok, message, pushes)
assert winner == BT_MAC, winner
assert any("En attente de réponse" in m for m in messages), messages
assert not any("score" in m or ".." in m for m in messages), messages
# Refus clair d'association : arrêt immédiat, rien envoyé.
paired["ok"] = False
pushes["n"] = 0
admin._bt_pair = lambda mac: (False, True, "AuthenticationCanceled")
ok, message, winner = admin._push_with_pairing(
    BT_MAC, "test", "droneviewer-test.txt", "test",
    messages.append)
assert not ok and pushes["n"] == 0, (ok, message, pushes)
assert message.startswith("Association refusée"), message
# Annulation : arrêt avant toute tentative.
admin._recovery_cancel["test"].set()
ok, message, winner = admin._push_with_pairing(
    BT_MAC, "test", "droneviewer-test.txt", "test",
    messages.append)
assert not ok and message == "Annulé. Rien activé.", message
admin._recovery_cancel["test"].clear()
# Association résiduelle, cas réel 2026-12-21 23 h 58 :
# téléphone connu, déjà associé par le passé, désassocié côté
# Android, encore appairé côté carte, connexion fichier
# refusée avant transfert. La carte oublie l'ancien lien une
# fois, redemande l'association, puis l'envoi passe dans le
# même camembert, candidat verrouillé, aucun inconnu sollicité
# même si la réévaluation en propose un.
admin.dvconfig.get_int = lambda key, default=0: (
    5 if key == "DV_RECOVERY_RETRY_SEC" else
    1 if key == "DV_RECOVERY_RETRY_INTERVAL_SEC" else
    orig_get_int(key, default))
paired["ok"] = True
pushes["n"] = 0
forgets = {"n": 0}
admin._bt_is_paired = lambda mac: paired["ok"]
def fake_forget(mac):
    forgets["n"] += 1
    paired["ok"] = False
    return True
admin._bt_forget = fake_forget
pair_calls = {"n": 0}
def stale_pair(mac):
    pair_calls["n"] += 1
    assert mac == BT_MAC, mac
    paired["ok"] = True
    return True, False, "association reussie"
admin._bt_pair = stale_pair
admin._mac_history_load = lambda: {
    BT_MAC: {"bt_pair_count": 3, "bt_name": "Pixel"}}
pushed_macs = []
def stale_push(mac, text, filename="x"):
    pushes["n"] += 1
    pushed_macs.append(mac)
    if pushes["n"] == 1:
        return False, ("Connexion Bluetooth refusee avant "
                       "transfert. [ConnectionRefusedError]")
    return True, ""
admin._obex_push = stale_push
messages.clear()
ok, message, winner = admin._push_with_pairing(
    [BT_MAC, STRANGER], "test", "droneviewer-test.txt",
    "test", messages.append,
    refresh_candidates=lambda: [STRANGER, BT_MAC])
assert ok and winner == BT_MAC, (ok, message, winner)
assert forgets["n"] == 1 and pushes["n"] == 2, (forgets, pushes)
assert pair_calls["n"] == 1, pair_calls
assert pushed_macs == [BT_MAC, BT_MAC], pushed_macs
admin._mac_history_load = lambda: {}
assert any("Association à refaire" in m for m in messages), messages
assert not any("score" in m or ".." in m for m in messages), messages
admin.dvconfig.get_int = orig_get_int
print("Recuperation association initiee et reessais OK.")

# Score interne rapporte a la reference operateur etabli :
# cas reel Pixel 179 sur 185, proche de 100 %, journal
# seulement. Plafond 100, inconnu loin dessous, classement
# et premier qui repond inchanges.
assert admin.BT_SCORE_REFERENCE_MAX == 185
assert admin.bt_score_percent(179) == 97
assert admin.bt_score_percent(185) == 100
assert admin.bt_score_percent(300) == 100
assert admin.bt_score_percent(8) < 10
print("Recuperation score reference operateur OK.")

# Candidats sollicités à tour de rôle, jamais en parallèle :
# le premier classé d'abord, le suivant au même tour si le
# premier ne répond pas, premier qui accepte obtient le fichier.
admin.dvconfig.get_int = lambda key, default=0: (
    5 if key == "DV_RECOVERY_RETRY_SEC" else
    1 if key == "DV_RECOVERY_RETRY_INTERVAL_SEC" else
    orig_get_int(key, default))
paired["ok"] = True
admin._bt_is_paired = lambda mac: True
order = []
def ordered_push(mac, text, filename="x"):
    order.append(mac)
    return mac == STRANGER, "" if mac == STRANGER else "attente"
admin._obex_push = ordered_push
ok, message, winner = admin._push_with_pairing(
    [BT_MAC, STRANGER], "test", "droneviewer-test.txt", "test",
    messages.append)
assert ok and winner == STRANGER, (ok, message, winner)
assert order == [BT_MAC, STRANGER], order
admin.dvconfig.get_int = orig_get_int
print("Recuperation candidats a tour de role OK.")

# Réévaluation à chaque tour : le candidat du départ ne répond
# pas, un appareil qui vient de s'associer prend la main au
# tour suivant. Candidat sans service fichier écarté sans
# obstination.
admin.dvconfig.get_int = lambda key, default=0: (
    5 if key == "DV_RECOVERY_RETRY_SEC" else
    1 if key == "DV_RECOVERY_RETRY_INTERVAL_SEC" else
    orig_get_int(key, default))
admin._bt_is_paired = lambda mac: True
admin._bt_has_file_service = lambda mac: mac != BT_MAC
order = []
def refresh_push(mac, text, filename="x"):
    order.append(mac)
    return mac == STRANGER, "" if mac == STRANGER else "attente"
admin._obex_push = refresh_push
refreshes = {"n": 0}
def fake_refresh():
    refreshes["n"] += 1
    return [STRANGER, BT_MAC]
ok, message, winner = admin._push_with_pairing(
    [BT_MAC], "test", "droneviewer-test.txt", "test",
    messages.append, refresh_candidates=fake_refresh)
assert ok and winner == STRANGER, (ok, message, winner)
assert order == [STRANGER], order
assert refreshes["n"] >= 1, refreshes
admin._bt_has_file_service = lambda mac: True
admin.dvconfig.get_int = orig_get_int
print("Recuperation selection reevaluee OK.")

# Agent d'association : accepte tout, journal sans MAC complète.
import bt_agent
assert bt_agent.answer_for("[agent] Accept pairing (yes/no):") == "yes"
assert bt_agent.answer_for("Confirm passkey 123456 (yes/no):") == "yes"
assert bt_agent.answer_for("[agent] Enter PIN code:") == "0000"
assert bt_agent.answer_for("Device ..:.. found") is None
assert bt_agent.clean("paired AA:BB:CC:DD:EE:FF ok") \
    == "paired ..:EE:FF ok"
print("Agent association Bluetooth OK.")

# Reconnexion auto : seulement appareil encore appaire, connu
# de l'historique, vu avec signal et service fichier, un seul
# essai, backoff borne, aucun fichier envoye.
known_history = {PHONE: {"bt_pair_count": 2,
                         "bt_currently_paired": True,
                         "bt_name": "Pixel de test"},
                 STRANGER: {"bt_pair_count": 1,
                            "bt_currently_paired": False}}
assert bt_agent.eligible_paired(
    {PHONE, STRANGER}, set(), known_history) == [PHONE]
assert bt_agent.eligible_paired(
    {PHONE}, {PHONE}, known_history) == []
assert [bt_agent.reconnect_delay(n) for n in (1, 2, 3, 9)] == \
    [300, 900, 1800, 3600]
class BtResult:
    def __init__(self, stdout="", returncode=0):
        self.stdout = stdout
        self.returncode = returncode
bt_calls = []
bt_connected = {"ok": False}
def fake_bt_runner(cmd, timeout=10):
    bt_calls.append(cmd)
    if cmd == ["bluetoothctl", "devices", "Paired"]:
        return BtResult("Device %s Pixel de test\n" % PHONE)
    if cmd == ["bluetoothctl", "devices", "Connected"]:
        return BtResult("Device %s Pixel de test\n" % PHONE
                        if bt_connected["ok"] else "")
    if cmd == ["bluetoothctl", "devices"]:
        return BtResult("Device %s Pixel de test\n" % PHONE)
    if cmd == ["bluetoothctl", "info", PHONE]:
        return BtResult("Name: Pixel de test\n"
                        "RSSI: 0xffffffc4 (-60)\n"
                        "UUID: OBEX Object Push "
                        "(00001105-0000-1000-8000-00805f9b34fb)\n")
    if cmd == ["bluetoothctl", "connect", PHONE]:
        bt_connected["ok"] = True
        return BtResult("Connection successful\n")
    return BtResult()
bt_agent._reconnect_failures.clear()
assert bt_agent.reconnect_once(
    runner=fake_bt_runner, history=known_history,
    busy=False) == 300
assert ["bluetoothctl", "connect", PHONE] in bt_calls, bt_calls
assert not any("send" in " ".join(cmd) for cmd in bt_calls)
bt_calls.clear()
assert bt_agent.reconnect_once(
    runner=fake_bt_runner, history=known_history,
    busy=True) == 60
assert bt_calls == [], bt_calls
# Telephone appaire invisible au balayage (cas Android reel) :
# un essai direct borne a son adresse connue reste permis, et
# profile-unavailable apres lien authentifie compte comme lien
# ouvert, pas comme echec a backoff.
bt_connected["ok"] = False
bt_calls.clear()
def fake_bt_runner_unseen(cmd, timeout=10):
    bt_calls.append(cmd)
    if cmd == ["bluetoothctl", "devices", "Paired"]:
        return BtResult("Device %s Pixel de test\n" % PHONE)
    if cmd == ["bluetoothctl", "devices", "Connected"]:
        return BtResult("")
    if cmd == ["bluetoothctl", "devices"]:
        return BtResult("Device %s Pixel de test\n" % PHONE)
    if cmd == ["bluetoothctl", "info", PHONE]:
        return BtResult("Name: Pixel de test\nPaired: yes\n"
                        "Bonded: yes\nUUID: OBEX Object Push "
                        "(00001105-0000-1000-8000-00805f9b34fb)\n")
    if cmd == ["bluetoothctl", "connect", PHONE]:
        return BtResult("Device Connected: yes\n"
                        "Device ServicesResolved: yes\n"
                        "Failed to connect: "
                        "br-connection-profile-unavailable\n", 1)
    return BtResult()
bt_agent._reconnect_failures.clear()
assert bt_agent.reconnect_once(
    runner=fake_bt_runner_unseen, history=known_history,
    busy=False) == 300
assert ["bluetoothctl", "connect", PHONE] in bt_calls, bt_calls
install_text = open("scripts/install.sh").read()
ansible_text = open("roles/base/tasks/main.yml").read()
assert "JustWorksRepairing = always" in install_text
assert "JustWorksRepairing = always" in ansible_text
print("Reconnexion Bluetooth connue bornee OK.")
# Profil de presence HID : descripteur manette standard
# (accepte par Android, contrairement a l'octet constant),
# classe manette pour l'icone generique, reponses bornees,
# aucun envoi spontane.
assert bt_agent.PRESENCE_DESCRIPTOR == \
    "05010905a101850109300931150026ff007508950281020939150025073500463b016514750495018142650005091901290815002501750195088102c0"
sdp = bt_agent.presence_sdp_record()
assert 'value="0x1124"' in sdp and bt_agent.PRESENCE_DESCRIPTOR in sdp
assert "Presence only, no input" in sdp
assert bt_agent.presence_reply("control", bytes([0x40])) == \
    bytes([0xA1, 0x01, 0x7F, 0x7F, 0x08, 0x00])
assert 'value="0x08"' in sdp  # sous-classe manette
assert bt_agent.presence_reply("control", bytes([0x70])) == b"\x00"
assert bt_agent.presence_reply("control", bytes([0x60])) == \
    bytes([0xA0, 0x01])
assert bt_agent.presence_reply("control", bytes([0x80])) == \
    bytes([0xA0, 0x00])
assert bt_agent.presence_reply("interrupt", bytes([0xA1, 1, 0])) is None
assert bt_agent.presence_reply("control", b"") is None
# Reconnexion par le lien de presence d'abord : pas de
# bluetoothctl connect, aucun fichier, delai normal.
bt_connected["ok"] = False
bt_calls.clear()
presence_calls = []
assert bt_agent.reconnect_once(
    runner=fake_bt_runner, history=known_history, busy=False,
    presence=lambda mac: presence_calls.append(mac) or True) == 300
assert presence_calls == [PHONE], presence_calls
assert ["bluetoothctl", "connect", PHONE] not in bt_calls, bt_calls
assert "python3-dbus" in install_text and "python3-gi" in install_text
assert "python3-dbus" in ansible_text and "python3-gi" in ansible_text
assert "Class = 0x000508" in install_text
assert "Class = 0x000508" in ansible_text
assert "--noplugin=sap,pbap,avrcp,a2dp,hfp,hsp,input" in install_text
assert "--noplugin=sap,pbap,avrcp,a2dp,hfp,hsp,input" in ansible_text
print("Profil de presence Bluetooth manette OK.")


# Partage Internet en mode AP : le téléphone qui partage sa
# connexion passe loin devant. Nom du partage égal au nom
# Bluetooth connu, passerelle voisine, ou partage actif et
# téléphone déjà associé. Inconnu sans corrélation : rien.
share = {"attached": True, "names": ["Pixel de test"],
         "gateway_mac": ""}
best, scored, tie = admin.select_bt_test_candidate(
    {PHONE: {"bt_discovered"}, STRANGER: {"bt_discovered"}},
    name_history, "", {}, NOW,
    names={PHONE: "Pixel de test", STRANGER: "PC voisin"},
    share=share)
assert best and best[1] == PHONE, (best, scored)
assert "ig-partage-nom" in best[2], best
assert best[0] >= scored[1][0] + 80, scored
share = {"attached": True, "names": ["Autre partage"],
         "gateway_mac": "44:55:66:77:88:9A"}
best, scored, tie = admin.select_bt_test_candidate(
    {PHONE: {"bt_discovered"}, STRANGER: {"bt_discovered"}},
    name_history, "", {}, NOW,
    names={PHONE: "Pixel de test", STRANGER: "PC voisin"},
    share=share)
assert "ig-partage-mac" in best[2], best
share = {"attached": True, "names": ["Autre partage"],
         "gateway_mac": ""}
best, scored, tie = admin.select_bt_test_candidate(
    {PHONE: {"bt_discovered"}, STRANGER: {"bt_discovered"}},
    name_history, "", {}, NOW,
    names={PHONE: "Pixel de test", STRANGER: "PC voisin"},
    share=share)
assert "ig-partage-connu" in best[2], best
stranger_score = [s for s, m, _r in scored if m == STRANGER][0]
best2, scored2, _t = admin.select_bt_test_candidate(
    {STRANGER: {"bt_discovered"}}, name_history, "", {}, NOW,
    names={STRANGER: "PC voisin"}, share=share)
assert scored2[0][0] == stranger_score, (scored, scored2)
# Course : meilleur clair seul, groupe à égalité sinon, la
# réévaluation n'élargit pas aux inconnus.
assert admin.race_candidates(
    [(142, PHONE, []), (76, STRANGER, [])], False) == [PHONE]
assert admin.race_candidates(
    [(8, PHONE, []), (8, STRANGER, []), (3, BT_MAC, [])],
    True) == [PHONE, STRANGER]
print("Recuperation partage Internet AP OK.")

# Partage Bluetooth actif : le téléphone passerelle passe loin
# devant, NAP annoncé aussi.
share = {"attached": True, "names": [], "gateway_mac": "",
         "bt_mac": PHONE}
best, scored, tie = admin.select_bt_test_candidate(
    {PHONE: {"bt_connected", "bt_nap"},
     STRANGER: {"bt_discovered"}},
    name_history, "", {}, NOW,
    names={PHONE: "Pixel de test", STRANGER: "PC voisin"},
    share=share)
assert best and best[1] == PHONE, (best, scored)
assert "bt-partage" in best[2] and "bt_nap" in best[2], best
print("Recuperation partage Bluetooth OK.")

# Purge des associations en début de séquence : appairés non
# connectés purgés, candidat compris, appareil connecté
# épargné (partage Bluetooth Internet en cours), historique
# synchronisé avant et après, donc conservé.
paired_now = {BT_MAC, STRANGER, PHONE}
removed = []
syncs = {"n": 0}
admin._bt_device_macs = lambda kind: (
    {PHONE} if kind == "Connected" else set(paired_now))
admin._bt_is_paired = lambda mac: mac in paired_now
admin.sync_bt_pairing_history = lambda: syncs.__setitem__(
    "n", syncs["n"] + 1)
_orig_run = admin.subprocess.run
def fake_remove(cmd, **kwargs):
    if cmd[:2] == ["bluetoothctl", "remove"]:
        removed.append(cmd[2])
        paired_now.discard(cmd[2])
    class R:
        stdout = ""
        stderr = ""
        returncode = 0
    return R()
admin.subprocess.run = fake_remove
try:
    purged = _orig_purge([BT_MAC])
finally:
    admin.subprocess.run = _orig_run
assert sorted(purged) == sorted([BT_MAC, STRANGER]), purged
assert PHONE not in removed and PHONE in paired_now, removed
assert syncs["n"] == 2, syncs
print("Recuperation purge associations OK.")

# Candidat appairé mais non visible au balayage : conservé,
# sinon introuvable ensuite (cas réel 2026-12-21 23 h 21).
paired_now = {BT_MAC, STRANGER, PHONE}
removed = []
admin.subprocess.run = fake_remove
try:
    purged = _orig_purge([BT_MAC], visible=set())
finally:
    admin.subprocess.run = _orig_run
assert purged == [STRANGER], purged
assert BT_MAC in paired_now and PHONE in paired_now, removed
print("Recuperation purge candidat non visible conserve OK.")

# Indicateur de transfert : tant que le fichier n'est pas
# transféré (réponse de succès du téléphone), temporaire non
# activé et mot de passe en cours inchangé. Succès ensuite :
# activation seulement, mot de passe en cours toujours intact
# jusqu'au changement forcé.
with tempfile.TemporaryDirectory() as tmp:
    admin.CONF = dict(admin.CONF, DV_RUN_DIR=tmp)
    admin.RECOVERY_WINDOW = os.path.join(tmp, "window.json")
    admin.RECOVERY_BT_TEST = os.path.join(tmp, "bt-test.json")
    admin.RECOVERY_SEND = os.path.join(tmp, "send.json")
    admin.RECOVERY_CONFIRM = os.path.join(tmp, "confirm.json")
    admin.RECOVERY_OPEN = os.path.join(tmp, "open.json")
    admin.HASH_FILE = os.path.join(tmp, "admin.hash")
    with open(admin.HASH_FILE, "w") as f:
        f.write("hash-actuel-inchange\n")
    window_until = int(time.time()) + 300
    admin.save(admin.RECOVERY_WINDOW, {"until": window_until}, 0o644)
    admin.save(admin.RECOVERY_BT_TEST,
               {"state": "ok", "confirmed_mac": BT_MAC,
                "window_until": window_until, "score": 100,
                "at": int(time.time()) - 10}, 0o600)
    admin._mac_history_load = lambda: {}
    admin.recovery_temp_file_text = lambda temp, minutes: "test"
    push_calls = []
    def push_fail(*a, **k):
        push_calls.append(1)
        return False, "Envoi non confirmé.", ""
    admin._push_with_pairing = push_fail
    # Incident 2026-12-25 : le premier POST ne doit rien envoyer.
    ok, _msg = admin.recovery_send_temp()
    assert ok and not push_calls
    assert admin.recovery_status()["confirmation"]["pending"]
    assert "nonce" not in str(admin.recovery_status())
    nonce = admin.load(admin.RECOVERY_CONFIRM, {})["nonce"]
    ok, _msg = admin.recovery_confirm_send_temp(nonce, "")
    assert not ok and not push_calls
    ok, _msg = admin.recovery_confirm_send_temp(nonce, "1")
    assert ok
    for _ in range(50):
        state = admin.load(admin.RECOVERY_SEND, {})
        if state.get("state") in ("ok", "err"):
            break
        time.sleep(0.1)
    assert state.get("state") == "err", state
    assert not os.path.exists(admin.RECOVERY_OPEN), state
    assert open(admin.HASH_FILE).read() == "hash-actuel-inchange\n"
    # Nouveau test confirmé, transfert confirmé : activation.
    admin.save(admin.RECOVERY_BT_TEST,
               {"state": "ok", "confirmed_mac": BT_MAC,
                "window_until": window_until, "score": 100,
                "at": int(time.time()) - 10}, 0o600)
    admin.save(admin.RECOVERY_SEND, {}, 0o600)
    def push_ok(*a, **k):
        push_calls.append(1)
        return True, "", BT_MAC
    admin._push_with_pairing = push_ok
    ok, _msg = admin.recovery_request_send_temp()
    assert ok and len(push_calls) == 1
    nonce = admin.load(admin.RECOVERY_CONFIRM, {})["nonce"]
    ok, _msg = admin.recovery_confirm_send_temp("mauvais", "1")
    assert not ok and len(push_calls) == 1
    ok, _msg = admin.recovery_request_send_temp()
    assert ok and len(push_calls) == 1
    nonce = admin.load(admin.RECOVERY_CONFIRM, {})["nonce"]
    ok, _msg = admin.recovery_confirm_send_temp(nonce, "1")
    assert ok
    # Le même jeton ne peut pas servir une seconde fois.
    ok, _msg = admin.recovery_confirm_send_temp(nonce, "1")
    assert not ok
    for _ in range(50):
        state = admin.load(admin.RECOVERY_SEND, {})
        if state.get("state") in ("ok", "err"):
            break
        time.sleep(0.1)
    assert state.get("state") == "ok", state
    assert "transfert confirmé" in state.get("message", ""), state
    opened = admin.load(admin.RECOVERY_OPEN, {})
    assert opened.get("must_change") and opened.get("temp_crypt"), opened
    assert open(admin.HASH_FILE).read() == "hash-actuel-inchange\n"
print("Recuperation transfert confirme, mot de passe intact OK.")

# Bouton d'envoi grisé tant que le test n'a pas réussi :
# confirmé seulement après test ok dans la fenêtre ouverte,
# annulation et expiration désarment l'envoi.
with tempfile.TemporaryDirectory() as tmp:
    admin.CONF = dict(admin.CONF, DV_RUN_DIR=tmp)
    admin.RECOVERY_WINDOW = os.path.join(tmp, "window.json")
    admin.RECOVERY_BT_TEST = os.path.join(tmp, "bt-test.json")
    admin.RECOVERY_SEND = os.path.join(tmp, "send.json")
    admin.RECOVERY_CONFIRM = os.path.join(tmp, "confirm.json")
    admin.RECOVERY_OPEN = os.path.join(tmp, "open.json")
    assert not admin.recovery_status()["confirmed"]
    window_until = int(time.time()) + 300
    admin.save(admin.RECOVERY_WINDOW, {"until": window_until}, 0o644)
    admin.save(admin.RECOVERY_BT_TEST,
               {"state": "running", "window_until": window_until},
               0o600)
    assert not admin.recovery_status()["confirmed"]
    admin.save(admin.RECOVERY_BT_TEST,
               {"state": "ok", "confirmed_mac": BT_MAC,
                "window_until": window_until, "score": 100}, 0o600)
    assert admin.recovery_status()["confirmed"]
    ok, _msg = admin.cancel_recovery()
    assert ok
    assert not admin.recovery_status()["confirmed"]
    assert not admin.load(admin.RECOVERY_BT_TEST, {}).get(
        "confirmed_mac")
    # Expiration de la fenêtre : plus confirmé, bouton regrisé.
    admin.save(admin.RECOVERY_WINDOW,
               {"until": int(time.time()) - 1}, 0o644)
    admin.save(admin.RECOVERY_BT_TEST,
               {"state": "ok", "confirmed_mac": BT_MAC,
                "window_until": int(time.time()) - 1,
                "score": 100}, 0o600)
    assert not admin.recovery_status()["confirmed"]
print("Recuperation bouton envoi apres test seulement OK.")

# Composant partage publique/admin, retour POST et bouton grise.
src = open(os.path.join(os.path.dirname(__file__), "..",
                        "roles", "app", "files",
                        "admin.py")).read()
assert src.count("def recovery_block_html") == 1
assert "{recovery_block}" in src
assert "recovery_block_html(status)" in src
assert 'action=\"recovery/' not in src
assert "fetch('recovery/status.json')" not in src
assert "_recovery_redirect(ok, message)" in src
block = admin.recovery_block_html(
    {"send_enabled": False, "bt_test": {"message": "m1"},
     "send": {"message": "m2"}})
assert 'id="btsendbtn" disabled' in block
assert "partage de contacts" in block and "bttimer" in block
block = admin.recovery_block_html(
    {"send_enabled": True, "bt_test": {"message": ""},
     "send": {"message": ""}})
assert 'id="btsendbtn" disabled' not in block
assert 'action="/recovery/send-temp-confirm"' in block
assert 'name="confirm" value="1" required' in block
assert "Aucun mot de passe temporaire n'a encore été envoyé" in block
with tempfile.TemporaryDirectory() as tmp:
    admin.RECOVERY_WINDOW = os.path.join(tmp, "window.json")
    admin.RECOVERY_BT_TEST = os.path.join(tmp, "bt-test.json")
    admin.RECOVERY_SEND = os.path.join(tmp, "send.json")
    admin.RECOVERY_CONFIRM = os.path.join(tmp, "confirm.json")
    admin.RECOVERY_OPEN = os.path.join(tmp, "open.json")
    until = int(time.time()) + 300
    admin.save(admin.RECOVERY_WINDOW, {"until": until}, 0o644)
    admin.save(admin.RECOVERY_BT_TEST,
               {"state": "running", "window_until": until}, 0o600)
    assert not admin.recovery_status()["send_enabled"]
    admin.save(admin.RECOVERY_BT_TEST,
               {"state": "ok", "confirmed_mac": BT_MAC,
                "window_until": until,
                "at": int(time.time())}, 0o600)
    # Anti double appui : pas d'envoi dans les secondes qui
    # suivent le test confirmé.
    assert not admin.recovery_status()["send_enabled"]
    ok, _msg = admin.recovery_request_send_temp()
    assert not ok
    admin.save(admin.RECOVERY_BT_TEST,
               {"state": "ok", "confirmed_mac": BT_MAC,
                "window_until": until,
                "at": int(time.time()) - 10}, 0o600)
    assert admin.recovery_status()["send_enabled"]
    admin.save(admin.RECOVERY_SEND, {"state": "running"}, 0o600)
    assert not admin.recovery_status()["send_enabled"]
print("Recuperation composant partage et retour OK.")

# Cas reel 2026-12-21 23 h 48 : temporaire recu, transfert
# confirme, mais navigateur deja authentifie avec l'ancien mot
# de passe, aucun prompt, temporaire refuse comme mot de passe
# actuel, ancien persiste. Parcours dedie sans Basic Auth,
# temporaire aussi accepte comme actuel, essais non brules par
# l'ancien mot de passe en cache.
with tempfile.TemporaryDirectory() as tmp:
    admin.RECOVERY_OPEN = os.path.join(tmp, "open.json")
    admin.RECOVERY_SEND = os.path.join(tmp, "send.json")
    admin.RECOVERY_CONFIRM = os.path.join(tmp, "confirm.json")
    admin.RECOVERY_REQUESTER = os.path.join(tmp, "req.json")
    admin.CONF = dict(admin.CONF, DV_ETC_DIR=tmp)
    temp = "AbCd-EfGh-JkMn-PqRs-TuVw"
    admin.activate_temp_password(
        admin._crypt_hash(admin._temp_normalize(temp)))
    # Ancien mot de passe en cache : pas au format temporaire,
    # aucun essai brule.
    for _ in range(6):
        assert not admin.check_temp_password(
            "droneviewer", "ancien-mot-de-passe")
    assert admin.load(admin.RECOVERY_OPEN, {})["attempts_left"] == 5
    # Variantes de saisie : casse, tirets, espaces.
    for variant in (temp, temp.lower(), temp.replace("-", ""),
                    temp.replace("-", " "), " " + temp + " "):
        assert admin.check_temp_password("droneviewer", variant)
    assert admin.load(admin.RECOVERY_OPEN, {})["attempts_left"] == 5
    # Nouveau invalide : temporaire non consomme, aucun essai brule.
    ok, _msg = admin.change_password_with_temp(temp, "court", "court")
    assert not ok and admin.temp_attempt_allowed(
        admin.load(admin.RECOVERY_OPEN, {}))
    # Changement dedie : pose simulee, temporaire consomme.
    posed = {}
    orig_set = admin.set_password
    admin.set_password = lambda new: (
        posed.update(new=new) or (True, "change"))
    try:
        ok, _msg = admin.change_password_with_temp(
            temp.lower(), "nouveau-mot-de-passe",
            "nouveau-mot-de-passe")
    finally:
        admin.set_password = orig_set
    assert ok and posed["new"] == "nouveau-mot-de-passe"
    assert not admin.check_temp_password("droneviewer", temp)
    # Cinq mauvais essais au format temporaire : invalide.
    admin.activate_temp_password(
        admin._crypt_hash(admin._temp_normalize(temp)))
    wrong = "ZZZZ-ZZZZ-ZZZZ-ZZZZ-ZZZZ"
    for _ in range(5):
        assert not admin.check_temp_password("droneviewer", wrong)
    assert not admin.check_temp_password("droneviewer", temp)
    # Temporaire accepte comme mot de passe actuel du formulaire
    # normal, consomme apres pose.
    admin.activate_temp_password(
        admin._crypt_hash(admin._temp_normalize(temp)))
    orig_check = admin.check_password
    admin.check_password = lambda user, pw: False
    admin.set_password = lambda new: (True, "change")
    try:
        ok, _msg = admin.change_password(
            temp, "autre-nouveau-mot-de-passe",
            "autre-nouveau-mot-de-passe")
    finally:
        admin.check_password = orig_check
        admin.set_password = orig_set
    assert ok
    assert not admin.check_temp_password("droneviewer", temp)
print("Recuperation temporaire accepte, cache Basic Auth OK.")

# Fichier de test : liens et IP, aucun mot de passe.
text = admin.recovery_test_file_html(
    mode="client", ip="192.168.1.50",
    bt_share={"gateway_ip": "192.168.44.1",
              "card_ip": "192.168.44.10", "iface": "bnep0"})
assert "Aucun mot de passe dans ce fichier" in text
assert '<a href="http://droneviewer.local/recovery/change">' in text
assert '<a href="http://192.168.1.50/recovery/change">' in text
assert '<a href="http://192.168.44.10/recovery/change">' in text
assert "Adresse IP de la carte" in text and "192.168.1.50" in text
assert "192.168.44.1" in text and "192.168.44.10" in text
assert '<a href="http://droneviewer.local/admin">' in text
assert "rtmp://droneviewer.local:1935/DrVr" in text
assert "<script" not in text and "<link" not in text and "src=" not in text
# Fichier temporaire : lien de changement en premier recours.
text = admin.recovery_temp_file_html(
    "ABCD-EFGH-JKMN-PQRS-TUVW", 10, mode="ap", bt_share={})
assert '<a href="http://192.168.4.1/recovery/change">' in text
assert '<a href="http://192.168.4.1:8080/recovery/change">' in text
assert "Changer le mot de passe" in text
print("Recuperation fichier de test liens et IP OK.")
