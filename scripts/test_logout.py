#!/usr/bin/env python3
"""Test deconnexion admin : HTTP simule, aucun secret reel.

Basic Auth : le bouton pose un cookie temoin, la page de
deconnexion repond 401 malgre le mot de passe memorise par le
navigateur, qui le redemande et oublie l'ancien si la demande
est annulee. Ressaisir reconnecte."""
import base64
import http.client
import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import admin  # noqa: E402

admin.sync_admin_hash_from_system = lambda: True
admin.check_password = lambda u, p: (u, p) == ("droneviewer", "test")
admin.check_temp_password = lambda u, p: False
admin.record_admin_mac = lambda ip: None

# Sous-section repliee, libelles exacts demandes.
assert "<details class=\"card subcard\"><summary>Se déconnecter de l'admin</summary>" \
    in admin.PAGE
assert "<button>Déconnecter de l'admin</button>" in admin.PAGE
assert 'action="/logout"' in admin.PAGE

server = admin.ThreadingHTTPServer(("127.0.0.1", 0), admin.Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
port = server.server_address[1]
AUTH = {"Authorization": "Basic " + base64.b64encode(
    b"droneviewer:test").decode()}


def req(method, path, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path, headers=headers or {})
    resp = conn.getresponse()
    body = resp.read().decode()
    out = resp.status, dict(resp.getheaders()), body
    conn.close()
    return out


# Sans mot de passe : pas de deconnexion possible, demande normale.
status, headers, _ = req("POST", "/logout")
assert status == 401 and "WWW-Authenticate" in headers, status

# Bouton : cookie temoin pose, retour portail public.
status, headers, _ = req("POST", "/logout", AUTH)
assert status == 303 and headers["Location"].startswith("http") and headers["Location"].endswith("/"), headers
assert "dv-logout=1" in headers["Set-Cookie"], headers

# Retour admin avec mot de passe memorise et temoin : redemande.
status, headers, _ = req(
    "GET", "/", {**AUTH, "Cookie": "dv-logout=1"})
assert status == 401 and "WWW-Authenticate" in headers, status
assert "dv-logout=;" in headers["Set-Cookie"], headers

# Page de deconnexion : 401 malgre le mot de passe memorise,
# cookie temoin efface, corps visible apres annulation.
status, headers, body = req(
    "GET", "/logout", {**AUTH, "Cookie": "dv-logout=1"})
assert status == 401, status
assert headers["WWW-Authenticate"] == 'Basic realm="droneviewer"'
assert "dv-logout=;" in headers["Set-Cookie"], headers
assert "Déconnecté de l'admin." in body, body

# Mot de passe ressaisi a la demande : reconnecte, retour admin.
status, headers, _ = req("GET", "/logout", AUTH)
assert status == 303 and headers["Location"] == "/", headers

# Sans mot de passe ni temoin : demande normale.
status, headers, _ = req("GET", "/logout")
assert status == 401 and "WWW-Authenticate" in headers, status

server.shutdown()
print("Déconnexion admin OK")
