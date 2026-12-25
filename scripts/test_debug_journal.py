#!/usr/bin/env python3
"""Regression : enregistrement debug synchronise et borne.

Retours terrain des 2026-12-25 : les logs copies etaient presque
vides meme pendant la demo, puis l'operateur a demande un vrai
enregistrement demarre/arrete depuis l'admin, avec verbosite a
cote du bouton, envoi automatique depuis le portail, seulement un
indicateur cote spectateur, et toutes les sources reunies autour
d'un meme instant T : navigateurs, services, systeme et reseau.

Contraintes : aucune capture de paquets, aucun debordement SD,
impact minimal sur le metier. Ce test couvre donc aussi les
plafonds durs taille/nombre/debit/duree, la rotation, le format
standard NDJSON, les filtres et le nettoyage des identifiants.
"""
import json
import os
import stat
import sys
import tempfile
import time

sys.path.insert(0, "roles/app/files")
import debugjournal  # noqa: E402


def edit_state(path, **changes):
    with open(path) as f:
        state = json.load(f)
    state.update(changes)
    with open(path, "w") as f:
        json.dump(state, f)
    return state


with tempfile.TemporaryDirectory() as tmp:
    debug_dir = os.path.join(tmp, "debug")
    state_path = os.path.join(debug_dir, "session.json")
    db_path = os.path.join(debug_dir, "debug.sqlite3")
    debugjournal.CONF.update({
        "DV_DEBUG_DIR": debug_dir,
        "DV_DEBUG_STATE_FILE": state_path,
        "DV_DEBUG_DB_FILE": db_path,
        "DV_DEBUG_MAX_BYTES": "262144",
        "DV_DEBUG_MAX_EVENTS": "100",
        "DV_DEBUG_MAX_EVENTS_PER_MIN": "6000",
        "DV_DEBUG_CONTEXT_SEC": "60",
        "DV_DEBUG_MAX_DURATION_SEC": "1800",
        "DV_DEBUG_RETENTION_SEC": "3600",
        "DV_DEBUG_STOP_GRACE_SEC": "5",
        "DV_DEBUG_BATCH_MAX_EVENTS": "50",
        "DV_DEBUG_DEFAULT_VERBOSITY": "2",
    })

    # Depart : session active, base ephemere creee, bornes et vie
    # privee explicites, permissions fermees aux autres.
    started = debugjournal.start(2)
    assert started["active"] is True
    assert started["verbosity"] == 2
    assert started["session_id"]
    journal = debugjournal.read_journal(65536)
    assert "toutes sources synchronisées" in journal
    assert "aucune capture de paquets" in journal
    assert "plafonds durs" in journal
    assert stat.S_IMODE(os.stat(db_path).st_mode) == 0o660
    assert stat.S_IMODE(os.stat(state_path).st_mode) == 0o660
    assert debugjournal.admin_state()["journal_bytes"] <= 262144

    # Lot navigateur : niveau 3 filtre en verbosite 2, doublon de
    # sequence ignore, identifiants nettoyes cote serveur.
    code, result = debugjournal.append_batch(
        started["session_id"], "client-test", [
            {"seq": 1, "t_ms": 1200, "level": 1, "kind": "state",
             "message": "carte: source=démo démo=oui"},
            {"seq": 2, "t_ms": 1300, "level": 3, "kind": "webrtc",
             "message": "detail tres verbeux"},
            {"seq": 3, "t_ms": 1400, "level": 1, "kind": "error",
             "message": ("https://192.168.1.23/admin?token=secret "
                         "aa:bb:cc:dd:ee:ff test@example.com "
                         "ssid=BoxSecrete password=hunter2 "
                         + "A" * 40)},
            {"seq": 3, "t_ms": 1500, "level": 1, "kind": "error",
             "message": "doublon"},
        ])
    assert code == 200, result
    assert result["accepted"] == 2, result
    assert result["dropped"] == 1, result
    journal = debugjournal.read_journal(65536)
    assert "source=démo" in journal
    assert "detail tres verbeux" not in journal
    assert "doublon" not in journal
    for secret in ("192.168.1.23", "aa:bb:cc:dd:ee:ff",
                   "test@example.com", "token=secret", "A" * 40,
                   "BoxSecrete", "hunter2"):
        assert secret not in journal, secret
    assert "https://[hôte]/admin" in journal
    assert "ssid=[masqué]" in journal

    # Mauvaise session et mauvais client : rien n'entre.
    code, _ = debugjournal.append_batch(
        "mauvaise-session", "client-test", [])
    assert code == 409
    code, _ = debugjournal.append_batch(
        started["session_id"], "x", [])
    assert code == 400

    # Collecteur simule : services, systeme et reseau rejoignent
    # les navigateurs sur la meme horloge, sans doublon de curseur
    # impose ici, avec mesure du cout.
    now_ms = int(time.time() * 1000)
    fake_events = {
        "service": [debugjournal._event(
            now_ms - 300, "service", "info", 2, "journal",
            "demo loop [fichier] ssid=BoxSecrete",
            unit="droneviewer-demo")],
        "system": [debugjournal._event(
            now_ms - 200, "system", "warning", 1, "journal",
            "kernel: wlan reset aa:bb:cc:dd:ee:ff",
            unit="kernel")],
    }

    def fake_journal(kind, state, verbosity):
        return fake_events[kind], "curseur-" + kind, 3, ""

    def fake_snapshot(source, unit):
        def run(*args):
            return debugjournal._event(
                now_ms - 100, source, "info", 1, "snapshot",
                "instantané " + source, unit=unit,
                fields={"valeur": 1}), 2, ""
        return run

    original = (debugjournal._journal_events,
                debugjournal._system_snapshot,
                debugjournal._service_snapshot,
                debugjournal._network_snapshot,
                debugjournal._bluetooth_snapshot)
    debugjournal._journal_events = fake_journal
    debugjournal._system_snapshot = fake_snapshot("system", "carte")
    debugjournal._service_snapshot = fake_snapshot(
        "service", "droneviewer")
    debugjournal._network_snapshot = fake_snapshot("network", "wifi")
    debugjournal._bluetooth_snapshot = fake_snapshot(
        "network", "bluetooth")
    try:
        assert debugjournal.collect_once(force=True) is True
    finally:
        (debugjournal._journal_events,
         debugjournal._system_snapshot,
         debugjournal._service_snapshot,
         debugjournal._network_snapshot,
         debugjournal._bluetooth_snapshot) = original
    admin = debugjournal.admin_state()
    assert admin["counts_by_source"]["service"] == 2, admin
    assert admin["counts_by_source"]["system"] == 2, admin
    assert admin["counts_by_source"]["network"] == 2, admin
    assert admin["collector"]["snapshots"] == 1, admin
    assert admin["collector"]["subprocess_ms"] == 14, admin
    journal = debugjournal.read_journal(65536)
    assert "BoxSecrete" not in journal
    assert "aa:bb:cc:dd:ee:ff" not in journal

    bluetooth_outputs = [
        (0, "Controller AA:BB:CC:DD:EE:FF (public)\n"
            "\tName: droneviewer\n\tPowered: yes\n"
            "\tDiscoverable: yes\n\tPairable: yes\n", 1, ""),
        (0, "Device 11:22:33:44:55:66 Pixel secret\n", 1, ""),
        (0, "Device 11:22:33:44:55:66 Pixel secret\n"
            "Device 22:33:44:55:66:77 Casque secret\n", 1, ""),
    ]
    original_run = debugjournal._run_low
    debugjournal._run_low = lambda command, timeout=2: \
        bluetooth_outputs.pop(0)
    try:
        event, _, _ = debugjournal._bluetooth_snapshot(2)
    finally:
        debugjournal._run_low = original_run
    assert event["fields"] == {
        "adapter_present": True, "powered": True,
        "discoverable": True, "pairable": True,
        "connected_count": 1, "paired_count": 2}, event
    assert "AA:BB" not in event["message"]
    assert "Pixel" not in event["message"]

    # Instant T, filtres et format standard NDJSON.
    marker = debugjournal.mark()
    assert marker
    around = debugjournal.query_events(
        around_marker=True, window_sec=30, limit=100)
    assert around["marker_epoch_ms"] == marker
    assert any(e["category"] == "marker"
               for e in around["events"])
    only_network = debugjournal.query_events(source="network")
    assert only_network["total"] == 2
    assert all(e["source"] == "network"
               for e in only_network["events"])
    errors = debugjournal.query_events(level="error")
    assert errors["total"] == 1
    search = debugjournal.query_events(search="bluetooth")
    assert search["total"] == 1
    lines = [json.loads(line) for line in
             debugjournal.export_ndjson().splitlines()]
    assert lines and all(line["schema"] == 1 for line in lines)
    assert all("epoch_ms" in line and "elapsed_ms" in line
               and "source" in line and "level" in line
               for line in lines)
    assert [line["epoch_ms"] for line in lines] == sorted(
        line["epoch_ms"] for line in lines)

    # Verbosite modifiable pendant l'enregistrement.
    changed = debugjournal.set_verbosity(3)
    assert changed["verbosity"] == 3
    assert "verbosité Très détaillé" in debugjournal.read_journal(65536)

    # Plafond de debit global : au-dela, les evenements ordinaires
    # sont ecartes et comptes, jamais stockes en douce.
    edit_state(state_path, clients={}, rate_count=6000,
               rate_window_start=int(time.time()))
    code, result = debugjournal.append_batch(
        started["session_id"], "client-rafale", [
            {"seq": 1, "t_ms": 10, "level": 1, "kind": "event",
             "message": "rafale refusee"}])
    assert code == 200 and result["accepted"] == 0, result
    assert result["dropped"] == 1, result
    assert "rafale refusee" not in debugjournal.read_journal(65536)

    # Rotation nombre/taille : jamais plus que les plafonds, les
    # reperes de session et T survivent tant que possible.
    edit_state(state_path, clients={}, rate_count=0,
               rate_window_start=int(time.time()))
    events = [
        {"seq": i + 1, "t_ms": i, "level": 1, "kind": "event",
         "message": "ligne-%03d " % i + "mot " * 80}
        for i in range(50)
    ]
    for client in ("client-gros-1", "client-gros-2",
                   "client-gros-3"):
        code, result = debugjournal.append_batch(
            started["session_id"], client, events)
        assert code == 200, result
        edit_state(state_path, clients={})
    admin = debugjournal.admin_state()
    assert admin["journal_lines"] <= 100, admin
    assert admin["journal_bytes"] <= 262144, admin
    assert admin["truncated"] is True, admin
    journal = debugjournal.read_journal(262144)
    assert "instant T marqué" in journal

    # Arret operateur : derniers lots acceptes pendant la grace,
    # puis session fermee.
    stopped = debugjournal.stop()
    assert stopped["active"] is False
    assert stopped["session_id"] is None
    edit_state(state_path, clients={}, rate_count=0,
               rate_window_start=int(time.time()))
    code, result = debugjournal.append_batch(
        started["session_id"], "client-final", [
            {"seq": 1, "t_ms": 2000, "level": 1, "kind": "video",
             "message": "dernier lot"}])
    assert code == 200 and result["accepted"] == 1, result
    edit_state(state_path,
               accepting_until=int(time.time()) - 1, clients={})
    code, _ = debugjournal.append_batch(
        started["session_id"], "client-tard", [
            {"seq": 1, "t_ms": 2100, "level": 1, "kind": "video",
             "message": "trop tard"}])
    assert code == 409
    assert "trop tard" not in debugjournal.read_journal(65536)

    # Retention : journal arrete trop vieux, efface tout seul.
    edit_state(state_path,
               stopped_at=int(time.time()) - 7200)
    admin = debugjournal.admin_state()
    assert admin["journal_lines"] == 0
    assert debugjournal.read_journal(65536) == ""
    assert not os.path.exists(db_path)

    # Arret automatique a l'echeance, journal conserve.
    started = debugjournal.start(1)
    edit_state(state_path, expires_at=int(time.time()) - 1)
    public = debugjournal.public_state()
    assert public["active"] is False
    assert "arrêt automatique" in debugjournal.read_journal(65536)

    # Effacement explicite.
    debugjournal.clear()
    assert debugjournal.admin_state()["journal_lines"] == 0
    assert not os.path.exists(db_path)

# Interface : toggle, verbosite, marqueur et filtres cote admin ;
# indicateur seul cote portail ; aucune capture de paquets.
admin = open("roles/app/files/admin.py").read()
portal = open("roles/app/files/portal.py").read()
index = open("roles/app/files/portal/index.html").read()
module = open("roles/app/files/debugjournal.py").read()
assert 'action="/debug-recording"' in admin
assert 'name="verbosity"' in admin
assert "Démarrer l'enregistrement" in admin
assert "Arrêter l'enregistrement" in admin
assert "Marquer l’instant T" in admin
assert 'id="debug-source"' in admin
assert 'id="debug-around"' in admin
assert 'type="checkbox" name="debug"' not in admin
assert '"/debug-journal.json"' in admin
assert '"/debug-journal.ndjson"' in admin
assert '"/debug-journal.txt"' in admin
assert "debugjournal.start_collector()" in admin
# Jamais par defaut : le seul demarrage de session est l'action
# explicite de l'administrateur, le collecteur reste inactif sinon.
assert admin.count("debugjournal.start(") == 1
assert 'if action == "start":' in admin
assert "Jamais démarré par défaut" in admin
assert '"/api/debug/state"' in portal
assert '"/api/debug/logs"' in portal
assert '"demo_active": demo_active()' in portal
assert 'id="debugIndicator"' in index
assert "Debug en cours" in index
assert "btnDebugLogs" not in index
assert "Copier les logs" not in index
assert "copyDebugLogs" not in index
assert '"journalctl"' in module
assert '"ss", "-s"' in module
assert '"bluetoothctl", "show"' in module
assert '"tcpdump"' not in module
assert '"netcat"' not in module
assert '"nc"' not in module

print("enregistrement debug synchronise, borne, admin et portail : OK")
