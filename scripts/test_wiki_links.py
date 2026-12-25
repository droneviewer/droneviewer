#!/usr/bin/env python3
"""Liens wiki discrets dans chaque bloc de l'administration."""

import os
import re
import string
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "roles", "app", "files"))

import admin  # noqa: E402


def rendered_page():
    fields = {name for _lit, name, _spec, _conv
              in string.Formatter().parse(admin.PAGE) if name}
    return admin.PAGE.format(**{name: "x" for name in fields})


def test_links():
    source = open(os.path.join(
        ROOT, "roles", "app", "files", "admin.py")).read()
    html = rendered_page() + source
    pages = re.findall(
        r'class="wiki-link"[^>]*openWikiPage\(&quot;([^&]+)&quot;\)',
        html)
    assert len(pages) >= 20, pages
    assert "Fonctionnalites-a-venir" in pages
    assert "Certificat-HTTPS" in pages
    assert "Depannage-et-FAQ" in pages
    for page in set(pages):
        path = os.path.join(ROOT, "wiki", page + ".md")
        assert os.path.isfile(path), page
    # Le clic ne doit ni replier le bloc ni quitter l'administration.
    assert "event.stopPropagation();openWikiPage" in html
    assert "function openWikiPage(page)" in html
    assert "wikiWanted=page;showTab" in html
    assert "loadWiki(wikiWanted||d.pages[0],!wikiWanted)" in html
    assert ".wiki-link{{float:right" in admin.PAGE
    assert "Fonctionnalites-a-venir" in admin.WIKI_ORDER


if __name__ == "__main__":
    test_links()
    print("test_wiki_links: OK")
