#!/usr/bin/env python3
"""Cohérence du bloc Mise à jour : titre, News, point Système, bouton."""
import os
import string
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "roles", "app", "files"))
import admin  # noqa: E402


def test_update_block():
    fields = {name for _lit, name, _spec, _conv
              in string.Formatter().parse(admin.PAGE) if name}
    rendered = admin.PAGE.format(**{name: "x" for name in fields})
    for needle in (
            'id="updpending">vérification…</span>',
            'id="upd-news" hidden',
            'id="upd-apply"',
            'p.textContent="code à jour"',
            "var pending=d.pending_commits>0;",
            "if(dot)dot.hidden=!pending;",
            "if(news)news.hidden=!pending;",
            "apply.disabled=d.pending_commits===0;",
            "window.dvPendingCommits=d.pending_commits;",
            'el.id==="upd-apply"&&window.dvPendingCommits===0'):
        assert needle in rendered, needle
    assert "0 commit en attente" not in rendered


if __name__ == "__main__":
    test_update_block()
    print("test_update_block: OK")
