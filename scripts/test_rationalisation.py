#!/usr/bin/env python3
"""Tests cibles de la rationalisation : fonctions pures seulement,
aucun materiel, aucun reseau. Grandit par lot."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import admin  # noqa: E402
import manager  # noqa: E402
import recorder  # noqa: E402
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
    # Garde-fous disparitions 2026-12-29/30 : redemarrage etage,
    # reseau en dernier, systemctl qui pend = retour arriere.
    calls = []
    old_run = updater.subprocess.run
    old_health = updater._health_check
    old_prefix = updater.PREFIX
    old_sleep = updater.time.sleep
    try:
        updater.PREFIX = ""
        updater.time.sleep = lambda _s: None
        updater._health_check = lambda include_net=True: True
        updater.subprocess.run = lambda cmd, **kw: calls.append(cmd)
        assert updater._restart_and_check()
        assert calls[0][-1] != "droneviewer-net"
        assert "droneviewer-net" not in calls[0]
        assert calls[1][-1] == "droneviewer-net"
        def hang(cmd, **kw):
            raise updater.subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        updater.subprocess.run = hang
        assert not updater._restart_and_check()
    finally:
        updater.subprocess.run = old_run
        updater._health_check = old_health
        updater.PREFIX = old_prefix
        updater.time.sleep = old_sleep
    base = open(os.path.join(os.path.dirname(__file__), "..", "roles/base/tasks/main.yml")).read()
    install = open(os.path.join(os.path.dirname(__file__), "..", "scripts/install.sh")).read()
    for needle in ("RuntimeWatchdogSec=60s", "kernel.panic = 10",
                   "MaxRetentionSec=14day"):
        assert needle in base and needle in install, needle
    # Archive complete simulee, arborescence reelle du depot :
    # la racine se deduit de roles/app/files en trois niveaux,
    # le wiki et la config vivent a la racine. Regression du
    # 24 dec : un niveau de trop cherchait wiki/Home.md a cote
    # de l'archive, chaque mise a jour echouait et revenait en
    # arriere, le compteur restait bloque sur les commits.
    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "droneviewer-main")
        src = os.path.join(root, "roles", "app", "files")
        for name in updater.APP_FILES + updater.BINARY_FILES:
            path = os.path.join(src, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, "w").write("# test\n")
        for name in updater.PORTAL_FILES:
            path = os.path.join(src, "portal", name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, "wb").write(b"x")
        os.makedirs(os.path.join(src, "admin"), exist_ok=True)
        open(os.path.join(src, "admin", "analytics.html"),
             "w").write("<html></html>")
        open(os.path.join(src, "admin", "three.min.js"),
             "w").write("// three\n")
        open(os.path.join(src, "droneviewer-set-password"),
             "w").write("#!/bin/sh\n")
        os.makedirs(os.path.join(root, "wiki"), exist_ok=True)
        open(os.path.join(root, "wiki", "Home.md"),
             "w").write("# Accueil\n")
        os.makedirs(os.path.join(root, "config"), exist_ok=True)
        open(os.path.join(root, "config", "droneviewer.conf"),
             "w").write("# conf\n")
        assert updater._repo_root(src) == root
        found = updater._find_app_files(tmp)
        assert found == src, found
        repo_root, wiki_src = updater._require_archive(found)
        assert repo_root == root
        assert os.path.isfile(os.path.join(wiki_src, "Home.md"))
        # Installation complete dans un prefixe de test.
        saved = {name: getattr(updater, name) for name in (
            "APP_DIR", "PORTAL_DIR", "WIKI_DIR", "ADMIN_ASSETS",
            "SBIN", "VERSION_FILE", "COMMIT_FILE")}
        try:
            base = os.path.join(tmp, "install")
            updater.APP_DIR = os.path.join(base, "app")
            updater.PORTAL_DIR = os.path.join(base, "portal")
            updater.WIKI_DIR = os.path.join(base, "wiki")
            updater.ADMIN_ASSETS = os.path.join(base, "admin")
            updater.SBIN = os.path.join(base, "sbin")
            updater.VERSION_FILE = os.path.join(base, "version")
            updater.COMMIT_FILE = os.path.join(
                base, "installed-commit")
            updater._install(found, "0.9.1", commit="abc1234")
            assert open(updater.COMMIT_FILE).read().strip() \
                == "abc1234"
            assert os.path.isfile(os.path.join(
                updater.WIKI_DIR, "Home.md"))
            assert os.path.isfile(os.path.join(
                updater.APP_DIR, "droneviewer.conf"))
            assert os.path.isfile(os.path.join(
                updater.APP_DIR, "updater.py"))
            assert os.path.isfile(os.path.join(
                updater.APP_DIR, "model3d.py"))
            assert os.path.isfile(os.path.join(
                updater.APP_DIR, "model3d-helper-armhf"))
            assert os.path.isfile(os.path.join(
                updater.ADMIN_ASSETS, "three.min.js"))
        finally:
            for name, value in saved.items():
                setattr(updater, name, value)
    print("Updater HTTPS/hotes/extraction/archive complete : OK")


def test_scan():
    nets = {"Box": {"ssid": "Box", "priority": 0},
            "Faible": {"ssid": "Faible", "priority": 99}}
    stdout = """BSS aa:bb:cc:dd:ee:01(on wlan0)
\tsignal: -80.00 dBm
\tSSID: Faible
BSS aa:bb:cc:dd:ee:02(on wlan0)
\tsignal: -50.00 dBm
\tSSID: Box
BSS aa:bb:cc:dd:ee:03(on wlan0)
\tsignal: -40.00 dBm
\tSSID: Inconnu
"""
    # Signal filtre avant score : Faible, malgre sa priorite,
    # est sous le seuil et ne doit jamais gagner.
    best = manager.parse_scan(stdout, nets, -70)
    assert best and best[2] == "Box" and best[1] == -50, best
    assert manager.parse_scan(stdout, nets, -30) is None
    print("Scan signal avant score : OK")


def test_recorder():
    import tempfile
    import time as time_mod
    with tempfile.TemporaryDirectory() as tmp:
        old_media = recorder.MEDIA
        recorder.MEDIA = tmp
        try:
            part = os.path.join(tmp, "drone-x.part.mp4")
            final = os.path.join(tmp, "drone-y.mp4")
            open(part, "wb").write(b"x" * 10)
            open(final, "wb").write(b"y" * 10)
            # Trop recent : conserve pendant un segment possible.
            assert recorder.cleanup_orphan_parts(3600) == 0
            assert os.path.exists(part)
            old = time_mod.time() - 7200
            os.utime(part, (old, old))
            assert recorder.cleanup_orphan_parts(3600) == 1
            assert not os.path.exists(part)
            assert os.path.exists(final)
            assert recorder.part_bytes() == 0
        finally:
            recorder.MEDIA = old_media
    print("Enregistreur .part orphelins : OK")


def test_cast_parsing():
    # Nom DNS compresse et message Cast minimal.
    packet = bytes([3]) + b"www" + bytes([7]) + b"example" + b"\x00"
    name, pos = portal._dns_name(packet, 0)
    assert name == "www.example" and pos == len(packet)
    assert portal._varint(0) == b"\x00"
    assert portal._varint(300) == b"\xac\x02"
    field = portal._cast_field(4, "ns")
    assert field == bytes([(4 << 3) | 2, 2]) + b"ns"
    print("Parsing Cast/DNS : OK")


def test_dlna():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        media = os.path.join(tmp, "media")
        os.makedirs(os.path.join(media, "vol"))
        open(os.path.join(media, "vol.mp4"), "wb").write(
            b"\x00\x00\x00\x18ftypisom" + b"moof" + b"x" * 32 + b"mdat")
        open(os.path.join(media, "vol", "capture.jpg"), "wb").write(b"jpg")
        old = dlna.MEDIA_DIR
        dlna.MEDIA_DIR = media
        try:
            # Captures de post-production hors liste DLNA.
            assert [item[0] for item in dlna.scan_media()] == ["vol.mp4"]
            assert dlna._is_fragmented_mp4(
                os.path.join(media, "vol.mp4"))
            item = dlna.didl_item("vol.mp4", 123, "192.0.2.1")
            assert "DLNA.ORG_OP=01" in item
        finally:
            dlna.MEDIA_DIR = old
    print("DLNA : OK")


if __name__ == "__main__":
    test_range()
    test_csrf()
    test_updater()
    test_scan()
    test_recorder()
    test_cast_parsing()
    test_dlna()
    print("Rationalisation : tests OK.")
