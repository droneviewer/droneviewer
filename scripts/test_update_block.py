#!/usr/bin/env python3
"""Cohérence du bloc Mise à jour : titre, News, point Système, bouton."""
import os
import string
import sys
import time

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "roles", "app", "files"))
import admin  # noqa: E402
import updater  # noqa: E402


def test_update_block():
    fields = {name for _lit, name, _spec, _conv
              in string.Formatter().parse(admin.PAGE) if name}
    rendered = admin.PAGE.format(**{name: "x" for name in fields})
    for needle in (
            'id="updpending">vérification…</span>',
            'id="upd-news" class="summary-action" hidden',
            'id="upd-check"',
            'id="upd-apply"',
            'p.textContent="mise à jour en cours…"',
            'p.textContent="0 commit en attente · code à jour"',
            "var pending=d.pending_commits>0;",
            "if(dot)dot.hidden=!pending;",
            "if(news)news.hidden=!pending;",
            "apply.disabled=busy||d.pending_commits===0;",
            "check.disabled=busy;",
            "window.dvPendingCommits=d.pending_commits;",
            "window.dvUpdateBusy=busy;",
            "var updateBusy=window.dvUpdateBusy",
            'el.id==="upd-apply"&&window.dvPendingCommits===0',
            '"/update.json"+(force?"?refresh=1":"")',
            "if(dvUpdateWasBusy&&!busy&&!force)pollUpd(true);",
            "pollUpd(true);setInterval(function(){pollUpd(false);},3000);"):
        assert needle in rendered, needle


def test_pending_cache_can_be_forced():
    old_cache = dict(admin._pending_cache)
    old_installed = admin.installed_commit
    old_repo = admin._update_repo
    old_internet = admin.internet_status
    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"ahead_by": 0}'

    old_urlopen = admin.urllib.request.urlopen
    try:
        admin.installed_commit = lambda: "a" * 40
        admin._update_repo = lambda: "owner/repo"
        admin.internet_status = lambda: True
        admin._pending_cache.update(
            ts=time.time(), value=2, base="a" * 40)
        assert admin.pending_commits("0.9.1") == 2

        def fake_urlopen(_req, timeout=0):
            calls.append(timeout)
            return Response()

        admin.urllib.request.urlopen = fake_urlopen
        assert admin.pending_commits("0.9.1", force=True) == 0
        assert calls == [10]
        assert admin._pending_cache["value"] == 0
    finally:
        admin._pending_cache.update(old_cache)
        admin.installed_commit = old_installed
        admin._update_repo = old_repo
        admin.internet_status = old_internet
        admin.urllib.request.urlopen = old_urlopen


def test_recheck_after_install_shows_zero():
    old_check = updater.check
    old_save = updater.save_state
    saved = []
    try:
        updater.check = lambda: {
            "status": "up-to-date",
            "current": "0.9.1",
            "latest": "0.9.1",
            "repo": "owner/repo",
            "pending_commits": 0,
            "head_commit": "b" * 40,
            "message": "Déjà à jour (0.9.1).",
        }
        updater.save_state = lambda state: saved.append(state) or state
        result = updater._recheck_after_install(
            "Mis à jour de 0.9.1 vers 0.9.1.", backup="/tmp/backup")
        assert result["status"] == "up-to-date"
        assert result["pending_commits"] == 0
        assert result["backup"] == "/tmp/backup"
        assert "Vérification relancée : déjà à jour, " \
            "0 commit en attente." in result["message"]
        assert saved == [result]
    finally:
        updater.check = old_check
        updater.save_state = old_save



def test_admin_render_does_not_check_updates():
    source = open(os.path.join(
        ROOT, "roles", "app", "files", "admin.py")).read()
    assert 'version=html.escape(current_version())' in source
    assert 'version=html.escape(update_status()["current"])' not in source

if __name__ == "__main__":
    test_update_block()
    test_pending_cache_can_be_forced()
    test_recheck_after_install_shows_zero()
    test_admin_render_does_not_check_updates()
    print("test_update_block: OK")

