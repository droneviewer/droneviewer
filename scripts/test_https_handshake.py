#!/usr/bin/env python3
"""Une connexion TLS abandonnee ne bloque pas tout le HTTPS.

Regression du 25 decembre 2026 : le socket d'ecoute enrobe
faisait negocier TLS dans accept(), une connexion restee
ouverte sans terminer le handshake gelait le port 443
indefiniment pendant que le HTTP continuait.
"""
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.request

sys.path.insert(0, "roles/app/files")
import portal
from http.server import BaseHTTPRequestHandler


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


with tempfile.TemporaryDirectory() as tmp:
    cert = os.path.join(tmp, "cert.pem")
    key = os.path.join(tmp, "key.pem")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec",
         "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
         "-days", "1", "-keyout", key, "-out", cert,
         "-subj", "/CN=localhost",
         "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"],
        check=True, capture_output=True)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    server = portal.HttpsServer(("127.0.0.1", 0), Handler, ctx)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever,
                              daemon=True)
    thread.start()
    try:
        # Connexion qui ne termine jamais le handshake.
        stuck = socket.create_connection(("127.0.0.1", port),
                                         timeout=5)
        stuck.sendall(b"\x16\x03\x01\x00\x00")
        # Une vraie requete HTTPS passe quand meme, vite.
        client = ssl._create_unverified_context()
        with urllib.request.urlopen(
                "https://127.0.0.1:%d/" % port,
                context=client, timeout=5) as resp:
            assert resp.status == 200
            assert resp.read() == b"ok"
        stuck.close()
    finally:
        server.shutdown()
        server.server_close()

print("handshake HTTPS non bloquant : OK")
