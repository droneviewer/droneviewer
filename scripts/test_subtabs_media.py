#!/usr/bin/env python3
"""Sous-onglets admin et styles galerie/media/analytics."""
import os
import string
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "roles", "app", "files"))
import admin  # noqa: E402
import gallery  # noqa: E402


def test_subtabs():
    fields = {name for _lit, name, _spec, _conv
              in string.Formatter().parse(admin.PAGE) if name}
    assert "gallery_html" in fields
    rendered = admin.PAGE.format(**{name: "x" for name in fields})
    for needle in (
            'id="subbtn-direct-galerie"',
            'id="sub-direct-galerie"',
            'id="subbtn-systeme-analytics"',
            'id="sub-systeme-analytics"',
            'id="subbtn-systeme-debug"',
            'id="sub-systeme-debug"',
            'systeme:["main","analytics","debug"]',
            'id="analytics-frame"',
            'data-src="/analytics"',
            "function showSub(parent,name,keepScroll)",
            'window.dvSub={direct:"main",systeme:"main"}',
            'sub=q.get("sub")',
            'pending.sub',
            'class="subtabs"',
            'class="subtabs subtabs-systeme"',
            '.subtabs-systeme{flex-wrap:nowrap}',
            'aria-label="Système" title="Système"',
            'class="chip-icon"',
            '<rect x="4" y="4" width="16" height="16" rx="2" fill="#4caf50"/>',
            '<rect x="7" y="7" width="10" height="10" rx="1.6" fill="#263746"/>',
            '<g fill="#c7d0d8">',
            # Boutons Portail et Operateur en haut a droite, sous
            # la barre de statut quand elle est affichee.
            '#btnsAdminFlottants{position:fixed;z-index:47;',
            'top:max(.6rem,env(safe-area-inset-top))',
            'right:max(.6rem,env(safe-area-inset-right))',
            'body.dv-statusbar-on #btnsAdminFlottants{',
            'top:calc(3.2rem + env(safe-area-inset-top))',
            'id="btnChoixVue"',
            '>Portail / Opérateur</button>',
            'id="menuChoixVue" role="menu" hidden',
            'id="btnPortail" role="menuitem" href="/?portail"',
            '>Portail</a>',
            'id="btnOperateur" role="menuitem"',
            '>Opérateur</button>',
            # Bouton flottant pour remonter, en bas a droite,
            # visible seulement apres defilement.
            '#btnHaut{position:fixed;z-index:47;',
            'bottom:calc(1rem + env(safe-area-inset-bottom))',
            'id="btnHaut" type="button" hidden',
            'b.hidden=window.scrollY<400',
            'window.scrollTo({top:0,behavior:doux?"smooth":"auto"})',
):
        assert needle in rendered, needle
    # Le bloc debug vit dans son sous-onglet, pas dans Système
    # principal : son emplacement suit le panneau Analytics.
    assert admin.PAGE.index('id="sub-systeme-debug"') < \
        admin.PAGE.index("{debug_info}")
    main_panel = admin.PAGE[
        admin.PAGE.index('id="sub-systeme-main"'):
        admin.PAGE.index('id="sub-systeme-analytics"')]
    assert "{debug_info}" not in main_panel
    debug_html = admin.debug_info_html()
    assert '<h2 id="debug">Debug <a class="wiki-link"' in debug_html
    assert "<details" not in debug_html
    assert debug_html.count('name="_sub" value="debug"') == 2
    assert 'href="/media">🎞️ Galerie' not in rendered
    assert 'href="/analytics">📊 Analytics' not in rendered
    system_nav = rendered[
        rendered.index('aria-label="Sous-onglets Système"'):
        rendered.index('id="sub-systeme-main"')]
    assert '>Système</button>' not in system_nav
    assert system_nav.count('role="tab"') == 3
    assert '🧩' not in system_nav
    # Presentation normalisee sur tous les onglets : memes
    # panneaux, cartes fixes et blocs repliables, sans style
    # exceptionnel en ligne pour Now playing ou la deconnexion.
    for needle in (
            ":root{--dv-bg:#0b0f14;--dv-panel:#0e1620;",
            "details.card,.panel-card,.debug-card{",
            "details.card[open]>summary{margin-bottom:.65rem;",
            ".tabpanel{background:var(--dv-panel);",
            ".panel-state{background:var(--dv-inset);",
            'class="panel-card"',
            '<summary id="now-playing">Now playing',
            '<details class="card subcard"><summary>'
            "Se déconnecter de l'admin</summary>",
            'class="social-map"',
            'class="map-actions"'):
        assert needle in rendered, needle
    assert rendered.count('class="panel-card"') >= 4
    assert 'style="background:#0b0f14;color:#eef4f9;border:0' not in rendered
    assert "<details><summary>" not in rendered


def test_gallery():
    old = admin.MEDIA
    with tempfile.TemporaryDirectory() as tmp:
        admin.MEDIA = tmp
        try:
            for name in ("drone-20261224-160606.mp4",
                         "drone-20261224-160606.part.mp4"):
                with open(os.path.join(tmp, name), "wb") as f:
                    f.write(b"x" * 2048)
            cards = admin.gallery_cards_html()
            public = gallery.cards_html(tmp)
            assert "dv-gallery-grid" in cards
            assert "drone-20261224-160606.mp4" in cards
            assert ".part.mp4" not in cards
            assert "Télécharger" in cards and "Supprimer" in cards
            assert "Supprimer" not in public
            assert "Post-production des sous-titres" in cards
            assert "class='dv-post-progress'" in cards
            assert "<progress max='100'" in cards
            assert "Post-production des sous-titres" not in public
            assert "name='_sub' value='galerie'" in cards
            # Exactement la galerie publique : meme lecteur, meme
            # premiere image, meme demarrage, sans activation
            # differee carte par carte.
            assert "preload='metadata'" in cards
            assert "preload='none'" not in cards
            assert " src='/media/file/" in cards
            assert "data-src='/media/file/" not in cards
            assert "IntersectionObserver" not in cards
            assert "watchAvailability" in cards
            assert "class='cast-gallery'" in cards
            assert "class='gallery-delete'" in cards
            assert "class='gallery-delete-ai'" in cards
            assert "aria-label='Supprimer les sous-titres IA'" in cards
            assert "Supprimer l'IA</button>" not in cards
            assert "delete-ai" not in public
            assert "action='/media/model3d-enabled'" in cards
            assert "Calculer le modèle 3D pour cette vidéo" in cards
            assert "name='enabled' value='1' checked" in cards
            assert "model3d-enabled" not in public
            # Hors suppression, case 3D et indicateur admin, les
            # cartes sont identiques.
            import re
            stripped = re.sub(
                r"<form method='post' action='/media/delete[^']*'.*?</form>",
                "", cards)
            stripped = re.sub(
                r"<form class='dv-model3d-toggle'.*?</form>",
                "", stripped)
            stripped = re.sub(
                r"<div class='dv-post-progress'>.*?</div>",
                "", stripped)
            assert stripped == public
            page = admin.gallery_page_html()
            assert "background:#0b0f14" in page
            assert "Admin · Direct · Galerie" in page
        finally:
            admin.MEDIA = old


def test_portal_and_analytics_styles():
    portal = open(os.path.join(
        ROOT, "roles", "app", "files", "portal.py")).read()
    for needle in ("Vidéos enregistrées", "background:#0b0f14",
                   "gallery.cards_html", "Retour au direct",
                   "data-src=\"/analytics"):
        assert needle in portal, needle
    analytics = open(os.path.join(
        ROOT, "roles", "app", "files", "admin",
        "analytics.html")).read()
    for needle in ("body.embedded", "class=\"toolbar\"",
                   "class=\"tablewrap\"",
                   "window.top!==window"):
        assert needle in analytics, needle


if __name__ == "__main__":
    test_subtabs()
    test_gallery()
    test_portal_and_analytics_styles()
    print("test_subtabs_media: OK")
