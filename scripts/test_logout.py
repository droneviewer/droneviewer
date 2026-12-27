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
import portal  # noqa: E402

admin.sync_admin_hash_from_system = lambda: True
admin.check_password = lambda u, p: (u, p) == ("droneviewer", "test")
admin.check_temp_password = lambda u, p: False
admin.record_admin_mac = lambda ip: None
# Rendu admin complet sans les dossiers propres a la carte.
admin.cert_info_html = lambda links: ""
admin.debug_info_html = lambda: ""

# Sous-section repliee, libelles exacts demandes.
assert "<details class=\"card subcard\"><summary>Se déconnecter de l'admin</summary>" \
    in admin.PAGE
assert admin.PAGE.count("<button>Déconnecter de l'admin</button>") == 2
assert admin.PAGE.count('action="/logout"') == 2
# Copie du bouton dans le bloc redemarrage / arret.
power = admin.PAGE.split('id="systeme"', 1)[1].split("</details>", 1)[0]
assert 'action="/logout"' in power
assert "<button>Déconnecter de l'admin</button>" in power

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

# --- Parcours navigateur reel, a travers le relais du portail ---
# Le navigateur garde le mot de passe Basic Auth en memoire et
# un pot de cookies. Deconnexion depuis /admin/logout, retour
# portail public, puis retour /admin : le mot de passe doit
# etre redemande (401) malgre celui memorise, et la ressaisie
# reconnecte. Le relais doit transmettre le cookie temoin,
# sinon la redemande n'a jamais lieu.
_orig_get_int = portal.dvconfig.get_int
portal.dvconfig.get_int = (
    lambda key, default=0: port if key == "DV_ADMIN_PORT"
    else _orig_get_int(key, default))
portal.ROOT = os.path.join(
    os.path.dirname(__file__), "..", "roles", "app", "files",
    "portal")
portal_server = portal.ThreadingHTTPServer(
    ("127.0.0.1", 0), portal.Handler)
threading.Thread(target=portal_server.serve_forever,
                 daemon=True).start()
portal_port = portal_server.server_address[1]
cookies = {}


def browser(method, path, auth=True):
    headers = dict(AUTH) if auth else {}
    if cookies:
        headers["Cookie"] = "; ".join(
            "%s=%s" % kv for kv in cookies.items())
    conn = http.client.HTTPConnection(
        "127.0.0.1", portal_port, timeout=10)
    conn.request(method, path, headers=headers)
    resp = conn.getresponse()
    body = resp.read().decode("utf-8", "replace")
    hdrs = dict(resp.getheaders())
    conn.close()
    # Pot de cookies du navigateur : pose et effacement.
    set_cookie = hdrs.get("Set-Cookie", "")
    if "=" in set_cookie:
        name, _, value = set_cookie.split(";", 1)[0].partition("=")
        if value:
            cookies[name.strip()] = value.strip()
        else:
            cookies.pop(name.strip(), None)
    return resp.status, hdrs, body


# Bouton de deconnexion, mot de passe memorise par le navigateur.
status, headers, _ = browser("POST", "/admin/logout")
assert status == 303, status
assert headers["Location"].endswith("/"), headers
assert cookies.get("dv-logout") == "1", cookies

# Retour portail public, sans authentification demandee.
# Le navigateur suit la redirection eventuelle du portail.
status, headers, _ = browser("GET", "/", auth=False)
if status in (301, 302, 303, 307, 308):
    import urllib.parse
    status, headers, _ = browser(
        "GET", urllib.parse.urlparse(headers["Location"]).path,
        auth=False)
assert status == 200, status

# Retour admin : mot de passe memorise envoye d'office, mais
# redemande quand meme, temoin efface dans la reponse.
status, headers, _ = browser("GET", "/admin")
assert status == 401, status
assert "WWW-Authenticate" in headers, headers
assert "dv-logout" not in cookies, cookies

# Mot de passe ressaisi a la demande : admin rouverte.
status, headers, body = browser("GET", "/admin")
assert status == 200, status
assert "Se déconnecter de l'admin" in body

portal_server.shutdown()
server.shutdown()
print("Déconnexion admin OK")
