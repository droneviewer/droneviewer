#!/usr/bin/env python3
"""Tests cibles de la rationalisation : fonctions pures seulement,
aucun materiel, aucun reseau. Grandit par lot."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import admin  # noqa: E402
import updater  # noqa: E402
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


def test_updater():
    import io
    import tarfile
    import tempfile
    # HTTPS + hotes autorises seulement.
    assert updater.validate_url(
        "https://github.com/droneviewer/droneviewer")
    assert updater.validate_url(
        "https://example.org/manifest.json",
        extra_hosts=["example.org"])
    for bad in ("http://github.com/x", "https://evil.example/x",
                "https://github.com.evil.example/x", ""):
        try:
            updater.validate_url(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)
    # Extraction : lien symbolique refuse, fichier normal accepte.
    with tempfile.TemporaryDirectory() as tmp:
        archive = os.path.join(tmp, "a.tar.gz")
        with tarfile.open(archive, "w:gz") as tf:
            data = b"ok"
            info = tarfile.TarInfo("dir/file.txt")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
            link = tarfile.TarInfo("dir/link")
            link.type = tarfile.SYMTYPE
            link.linkname = "/etc/passwd"
            tf.addfile(link)
        dest = os.path.join(tmp, "out")
        os.makedirs(dest)
        try:
            with tarfile.open(archive) as tf:
                updater._safe_extract(tf, dest)
        except ValueError:
            pass
        else:
            raise AssertionError("lien symbolique accepte")
        archive2 = os.path.join(tmp, "b.tar.gz")
        with tarfile.open(archive2, "w:gz") as tf:
            info = tarfile.TarInfo("dir/file.txt")
            info.size = 2
            tf.addfile(info, io.BytesIO(b"ok"))
        with tarfile.open(archive2) as tf:
            updater._safe_extract(tf, dest)
        assert open(os.path.join(dest, "dir", "file.txt")).read() == "ok"
        # Fichier manquant : echec explicite, pas de demi-install.
        try:
            updater._require_file(os.path.join(tmp, "absent.py"))
        except FileNotFoundError:
            pass
        else:
            raise AssertionError("fichier manquant accepte")
    assert "bt_agent.py" in updater.APP_FILES
    print("Updater HTTPS/hotes/extraction/fichier manquant : OK")


if __name__ == "__main__":
    test_range()
    test_csrf()
    test_updater()
    print("Rationalisation : tests OK.")
