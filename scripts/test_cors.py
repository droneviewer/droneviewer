#!/usr/bin/env python3
"""CORS permissif portail et administration."""
import io
import os
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "roles", "app", "files"))
import admin  # noqa: E402
import portal  # noqa: E402


def headers_for(handler_class, request_headers):
    handler = handler_class.__new__(handler_class)
    handler.headers = request_headers
    handler._headers_buffer = []
    handler.wfile = io.BytesIO()
    handler._cors_sent = False
    handler.request_version = "HTTP/1.1"
    handler.end_headers()
    return handler.wfile.getvalue().decode("iso-8859-1")


for handler_class in (portal.Handler, admin.Handler):
    out = headers_for(handler_class, {
        "Origin": "http://192.168.4.1",
        "Access-Control-Request-Headers": "range, authorization",
    })
    assert "Access-Control-Allow-Origin: http://192.168.4.1" in out
    assert "Access-Control-Allow-Credentials: true" in out
    assert "Access-Control-Allow-Methods: GET, HEAD, POST, OPTIONS" in out
    assert "Access-Control-Allow-Headers: range, authorization" in out
    assert "Access-Control-Expose-Headers: *" in out
    assert "Access-Control-Allow-Private-Network: true" in out

    out = headers_for(handler_class, {})
    assert "Access-Control-Allow-Origin: *" in out

for name in ("portal.py", "admin.py"):
    source = open(os.path.join(
        ROOT, "roles", "app", "files", name)).read()
    assert "def do_OPTIONS(self):" in source

print("test_cors OK")
