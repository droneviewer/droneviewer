#!/usr/bin/env python3
"""Modes Wi-Fi : client, point d'accès, point d'accès + client.

Fonctions et transitions simulées seulement ; le parcours réel
spectateur se prouve sur la carte. Le démarrage reste inchangé :
cliente si une box connue est vue, sinon point d'accès, et le
mode combiné n'est jamais imposé par défaut."""
import os
import string
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import admin  # noqa: E402
import button  # noqa: E402
import manager  # noqa: E402


def test_admin_choice_is_current_mode():
    fields = {name for _lit, name, _spec, _conv
              in string.Formatter().parse(admin.PAGE) if name}
    for name in ("wifi_client_checked", "wifi_ap_checked",
                 "wifi_ap_client_checked"):
        assert name in fields, name
    for value in ('value="client"', 'value="ap"',
                  'value="ap_client"'):
        assert value in admin.PAGE, value
    assert "Le choix coché est le mode en cours" in admin.PAGE
    assert "Démarrage inchangé" in admin.PAGE
    assert admin.wifi_mode_label("ap_client") == \
        "point d'accès + client"
    # Rendu complet simule : aucun {} JS non echappe ne doit
    # casser PAGE.format (admin connectee, 2026-12-24).
    rendered = admin.PAGE.format(**{name: "x" for name in fields})
    assert 'name="wifi_mode"' in rendered
    assert 'id="boxwarn"' in rendered
    assert "Mode combiné sans box connue" in rendered
    assert "Basculer en point d'accès seul" in rendered
    assert 'name="wifi_mode" value="ap"' in rendered
    assert "Rester en mode combiné" in rendered
    print("Admin : trois modes, coché = mode en cours : OK")


def test_button_cycles_modes():
    # Appui court : mode suivant, puis retour au premier
    # (Iztoo, 2026-12-24).
    assert button.target_for_mode("client") == "ap"
    assert button.target_for_mode("ap") == "ap_client"
    assert button.target_for_mode("ap_client") == "client"
    for mode in ("transition", None):
        assert button.target_for_mode(mode) == "ap", mode
    print("Bouton PWR : cycle client -> AP -> AP+client : OK")


def test_led_patterns():
    assert manager.led_for_mode("client") == "on"
    assert manager.led_for_mode("ap") == "blink"
    assert manager.led_for_mode("ap_client") == "ap_client"
    pattern = manager.LED_PATTERNS["ap_client"]
    lit = [seconds for value, seconds in pattern if value]
    assert len(lit) == 4 and lit[:3] == [0.15] * 3 \
        and lit[3] > lit[0], pattern
    print("LED : fixe / clignotante / 3 courts + 1 long : OK")


def test_scan_returns_channel():
    nets = {"Box": {"ssid": "Box", "priority": 0}}
    stdout = """BSS aa:bb:cc:dd:ee:02(on wlan0)
\tfreq: 2437
\tsignal: -50.00 dBm
\tSSID: Box
"""
    best = manager.parse_scan(stdout, nets, -70)
    assert best and best[2] == "Box" and best[3] == 6, best
    print("Scan AP+client : canal de la box : OK")


def test_combined_to_ap_keeps_spectators():
    old = {name: getattr(manager, name) for name in
           ("mode", "detach_uplink", "write_state",
            "apply_mode_services", "led_set")}
    calls = []
    try:
        manager.mode = "ap_client"
        manager.detach_uplink = lambda cause: calls.append(cause)
        manager.write_state = lambda extra=None: {}
        manager.apply_mode_services = lambda: calls.append("services")
        manager.led_set = lambda state: calls.append(state)
        assert manager.switch_to_ap("test")
        assert manager.mode == "ap"
        assert calls[0] == "operator chose plain AP", calls
    finally:
        for name, value in old.items():
            setattr(manager, name, value)
    print("AP+client -> AP : spectateurs conservés : OK")


def test_combined_to_client_keeps_uplink():
    names = ("mode", "uplink_kind", "uplink_ssid", "uplink_ip",
             "uplink_lost_since", "current_ssid", "ap_channel",
             "_stop_spectator_ap", "write_state",
             "apply_mode_services", "led_set", "ble_announce",
             "current_ip", "associated_ssid")
    old = {name: getattr(manager, name) for name in names}
    calls = []
    try:
        manager.mode = "ap_client"
        manager.uplink_kind = "client"
        manager.uplink_ssid = "Box"
        manager.uplink_ip = "192.168.1.23"
        manager.uplink_lost_since = None
        manager._stop_spectator_ap = lambda: calls.append("stop-ap")
        manager.write_state = lambda extra=None: {}
        manager.apply_mode_services = lambda: calls.append("services")
        manager.led_set = lambda state: calls.append(state)
        manager.ble_announce = lambda ip, label: calls.append(label)
        manager.current_ip = lambda: "192.168.1.23"
        manager.associated_ssid = lambda iface: "Box"
        assert manager.switch_to_client("test")
        assert manager.mode == "client"
        assert manager.current_ssid == "Box"
        assert calls[0] == "stop-ap", calls
    finally:
        for name, value in old.items():
            setattr(manager, name, value)
    print("AP+client -> client : liaison box conservée : OK")


def test_combined_without_box_warning():
    # Pas d'alerte au premier scan, alerte après le délai, jamais
    # si la box est attachée ni dans un autre mode.
    assert not manager.box_warning_due(
        "ap_client", False, 1000, now=1044)
    assert manager.box_warning_due(
        "ap_client", False, 1000, now=1045)
    assert not manager.box_warning_due(
        "ap_client", True, 1000, now=2000)
    assert not manager.box_warning_due(
        "ap", False, 1000, now=2000)
    state = {"mode": "ap_client", "since": 900,
             "uplink": {"attached": False,
                        "box_missing_since": 1000,
                        "box_warning": True}}
    assert admin.combined_box_warning(state, now=1045)
    state["uplink"]["attached"] = True
    assert not admin.combined_box_warning(state, now=2000)
    print("AP+client sans box : popup recommandation AP : OK")


def test_bluetooth_complete_name():
    # Nom complet en type 0x09, jamais le nom court de dix
    # caracteres de l'annonce globale du noyau (2026-12-25).
    data = bytes.fromhex(manager._bt_adv_data())
    assert data == bytes([12, 0x09]) + b"droneviewer", data
    calls = []
    class Result:
        def __init__(self, stdout="", returncode=0):
            self.stdout = stdout
            self.returncode = returncode
    def fake_run(cmd, timeout=20):
        calls.append(cmd)
        if cmd == ["bluetoothctl", "show"]:
            return Result("Powered: yes\nDiscoverable: yes\n")
        if cmd == ["btmgmt", "advinfo"]:
            return Result("Instances list with 1 item\n")
        return Result()
    old_run, old_stream = manager.run, manager.stream_active
    try:
        manager.run = fake_run
        manager.stream_active = lambda: False
        manager._ble_announce_worker("droneviewer client Box")
    finally:
        manager.run, manager.stream_active = old_run, old_stream
    assert ["btmgmt", "add-adv", "-c", "-g", "-m", "-d",
            manager._bt_adv_data(), "1"] in calls, calls
    assert ["btmgmt", "advertising", "off"] in calls, calls
    assert ["btmgmt", "advertising", "on"] not in calls, calls
    print("Bluetooth : nom complet annonce, pas de nom court : OK")


if __name__ == "__main__":
    test_admin_choice_is_current_mode()
    test_button_cycles_modes()
    test_led_patterns()
    test_scan_returns_channel()
    test_combined_to_ap_keeps_spectators()
    test_combined_to_client_keeps_uplink()
    test_combined_without_box_warning()
    test_bluetooth_complete_name()
    print("Modes Wi-Fi : tests OK.")
