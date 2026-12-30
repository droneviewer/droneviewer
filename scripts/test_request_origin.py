#!/usr/bin/env python3
"""Liens cohérents avec l'URL appelée, Host validé."""
import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), "..",
                    "roles", "app", "files"))
import request_origin as ro

# Cas observé : arrivée par le autre nom, aucun retour au
# nom déduit du réseau local.
base = ro.called_base("http", "droneviewer.example.net",
                      80, "droneviewer.local", via_portal=True)
links = ro.links(base)
assert links["portal"] == "http://droneviewer.example.net/"
assert links["admin"] == (
    "http://droneviewer.example.net/admin")
assert links["recovery"] == (
    "http://droneviewer.example.net/recovery")
assert links["https_mask"] == (
    "https://droneviewer.example.net/")
assert links["https_admin"] == (
    "https://droneviewer.example.net/admin")

# HTTPS appelé : protocole et port conservés.
base = ro.called_base("https", "droneviewer.local", 443,
                      "192.168.4.1", via_portal=True)
links = ro.links(base)
assert links["portal"] == "https://droneviewer.local/"
assert links["admin"] == "https://droneviewer.local/admin"

# Administration directe : même nom, portail sans le port admin.
base = ro.called_base("http", "192.168.1.23:8080", 8080,
                      "droneviewer.local")
links = ro.links(base)
assert links["portal"] == "http://192.168.1.23/"
assert links["admin"] == "http://192.168.1.23:8080/"
assert links["recovery_change"] == (
    "http://192.168.1.23:8080/recovery/change")

# Point d'accès : l'adresse fixe reste l'adresse appelée.
base = ro.called_base("http", "192.168.4.1", 80, "192.168.4.1",
                      via_portal=True)
assert ro.links(base)["portal"] == "http://192.168.4.1/"

# IPv6 entre crochets, port explicite conservé.
base = ro.called_base("http", "[fd7a:115c:a1e0::1]:8080", 8080,
                      "droneviewer.local")
assert ro.links(base)["admin"] == "http://[fd7a:115c:a1e0::1]:8080/"

# Host piégé : jamais repris, repli local seulement.
for hostile in (
        'evil.example"><script>alert(1)</script>',
        "evil.example/path", "user@evil.example",
        "evil.example:99999", "evil.example:abc",
        "-evil.example", "evil..example", "evil_example",
        "evil.example\r\nLocation: https://evil.example"):
    base = ro.called_base("http", hostile, 80,
                          "droneviewer.local", via_portal=True)
    assert base["hostname"] == "droneviewer.local", hostile
    assert "evil" not in base["origin"], hostile

# Double pile : clients IPv4 présentés en IPv4-mappé.
assert ro.normalize_client_ip("::ffff:192.168.50.27") == "192.168.50.27"
assert ro.normalize_client_ip("::ffff:127.0.0.1") == "127.0.0.1"
assert ro.is_loopback("::ffff:127.0.0.1")
assert ro.is_loopback("::1")
assert not ro.is_loopback("::ffff:192.168.50.27")
base = ro.called_base("https", "192.168.50.27", 443,
                      "192.168.4.1", via_portal=True)
assert base["origin"] == "https://192.168.50.27"

print("Liens selon URL appelée : OK")
