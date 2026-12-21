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

# Test BT MAC : le candidat Bluetooth proche de l'admin gagne,
# un inconnu visible ne le dépasse pas.
best, scored, tie = admin.select_bt_test_candidate(
    {BT_MAC: {"bt_discovered"}, STRANGER: {"bt_discovered"}},
    history, "", {BT_MAC: -55, STRANGER: -80}, NOW)
assert best and best[1] == BT_MAC and not tie, (best, scored)
assert "signal Bluetooth fort" in admin.reason_labels(best[2])

# Égalité en tête : rien n'est envoyé, l'opérateur doit trancher
# par la connexion ou l'appairage.
best, scored, tie = admin.select_bt_test_candidate(
    {STRANGER: {"bt_discovered"},
     "22:33:44:55:66:77": {"bt_discovered"}},
    {}, "", {}, NOW)
assert best is None and tie, (best, scored)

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
text = admin.recovery_temp_file_text(temp, 10)
assert temp in text and "usage unique" in text
assert "Genere par la carte" in text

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
