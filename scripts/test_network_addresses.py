#!/usr/bin/env python3
"""Bloc Réseau : toutes les IP, un seul lien par adresse."""
import os
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "roles", "app", "files"))
import admin  # noqa: E402
import portal  # noqa: E402


def test_network_addresses():
    output = """1: lo    inet 127.0.0.1/8 scope host lo
2: wlan0    inet 192.168.1.27/24 scope global wlan0
3: wlan0ap    inet 192.168.4.1/24 scope global wlan0ap
4: bnep0    inet 192.168.44.10/24 scope global bnep0
5: usb0    inet 192.168.7.2/24 scope global usb0
6: eth0    inet 192.168.1.40/24 scope global eth0
7: tailscale0    inet 100.64.0.2/32 scope global tailscale0
8: wlan0    inet6 2a01:1234::27/64 scope global dynamic
"""
    state = {"mode": "ap_client",
             "ig": {"attached": False, "ip": None}}
    rendered = admin.network_addresses_html(state, output)
    for label, address in (
            ("Point d’accès", "192.168.4.1"),
            ("Cliente Wi-Fi", "192.168.1.27"),
            ("Bluetooth", "192.168.44.10"),
            ("USB", "192.168.7.2"),
            ("Ethernet", "192.168.1.40"),
            ("VPN", "100.64.0.2")):
        assert label in rendered, label
        assert rendered.count(address) == 2, address  # lien + texte
    assert 'href="http://[2a01:1234::27]/"' in rendered
    assert "127.0.0.1" not in rendered
    assert "https://" not in rendered
    assert "/admin" not in rendered
    assert rendered.count("<li>") == 7

    ig_state = {"mode": "ap",
                "ig": {"attached": True, "ip": "192.168.43.20"}}
    ig_output = """2: wlan0    inet 192.168.43.20/24 scope global wlan0
3: wlan0ap    inet 192.168.4.1/24 scope global wlan0ap
"""
    rendered = admin.network_addresses_html(ig_state, ig_output)
    assert "Internet Gateway" in rendered
    assert "Cliente Wi-Fi" not in rendered
    assert rendered.count("192.168.43.20") == 2
    # Chaque adresse proposée doit réellement répondre : portail
    # HTTP, HTTPS et administration exposée écoutent en double
    # pile IPv6 + IPv4, pas seulement sur 0.0.0.0.
    assert portal.DualStackHTTPServer.address_family.name == "AF_INET6"
    assert issubclass(portal.HttpsServer, portal.DualStackHTTPServer)
    assert admin.DualStackHTTPServer.address_family.name == "AF_INET6"
    portal_source = open(os.path.join(
        ROOT, "roles", "app", "files", "portal.py")).read()
    assert 'HttpsServer(\n                ("::", certmode.https_port())' in portal_source
    assert 'DualStackHTTPServer(("::", 80)' in portal_source
    assert 'id="reseau">Réseau' in admin.PAGE
    assert '<div class="panel-state" style="order:-2">' in admin.PAGE
    assert 'style="order:-1"><summary id="reseau"' in admin.PAGE
    assert "{network_addresses}" in admin.PAGE


if __name__ == "__main__":
    test_network_addresses()
    print("test_network_addresses OK")
