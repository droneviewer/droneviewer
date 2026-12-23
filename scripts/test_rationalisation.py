#!/usr/bin/env python3
"""Tests cibles de la rationalisation : fonctions pures seulement,
aucun materiel, aucun reseau. Grandit par lot."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import admin  # noqa: E402
import dlna  # noqa: E402
import portal  # noqa: E402


def test_range():
    for mod in (admin, portal, dlna):
        parse = mod.parse_range
        assert parse("", 100) == (0, 99, 200)
        assert parse("bytes=0-9", 100) == (0, 9, 206)
        assert parse("bytes=90-", 100) == (90, 99, 206)
        assert parse("bytes=-10", 100) == (90, 99, 206)
        assert parse("bytes=0-999", 100) == (0, 99, 206)
        assert parse("bytes=100-", 100) is None      # hors fichier
        assert parse("bytes=50-40", 100) is None     # fin avant debut
        assert parse("bytes=-0", 100) is None        # suffixe nul
        assert parse("bytes=abc", 100) is None       # syntaxe
        assert parse("bytes=0-9,20-29", 100) is None  # multi-range
        assert parse("items=0-9", 100) is None
    print("Range 206/416 : OK")


def test_csrf():
    ok = admin.csrf_origin_ok
    assert ok("http://192.168.4.1", "same-origin", "http://192.168.4.1")
    assert ok("https://droneviewer.local", "", "https://droneviewer.local")
    assert ok("http://192.168.1.23:8080", "", "http://192.168.1.23:8080")
    assert not ok("https://evil.example", "", "http://192.168.4.1")
    assert not ok("http://192.168.4.1.evil.example", "",
                  "http://192.168.4.1")
    assert not ok("null", "", "http://192.168.4.1")
    assert not ok("", "cross-site", "http://192.168.4.1")
    assert not ok("", "same-site", "http://192.168.4.1")
    assert ok("", "", "http://192.168.4.1")  # outil sans navigateur
    print("CSRF origine POST admin : OK")


if __name__ == "__main__":
    test_range()
    test_csrf()
    print("Rationalisation : tests OK.")
