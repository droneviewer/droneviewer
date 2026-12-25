#!/usr/bin/env python3
"""Wiki embarque : ordre operationnel, navigation, rendu markdown.

Les modes d'emploi viennent en premier, un clic sur un bouton fait
defiler jusqu'au contenu, un bouton permanent en bas d'ecran ramene
au menu, et tableaux, images, listes et italiques sont interpretes.
"""
import os
import string
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import admin  # noqa: E402


def test_order_and_rendering():
    with tempfile.TemporaryDirectory() as tmp:
        admin.WIKI_DIR = tmp
        for name in ("Runbook", "Home", "Mode-d-emploi-spectateur",
                     "Mode-d-emploi-organisateur", "Depannage-et-FAQ",
                     "_Sidebar"):
            with open(os.path.join(tmp, name + ".md"), "w") as f:
                f.write("# %s\n" % name)
        pages = admin.wiki_pages()
        assert pages[:3] == ["Mode-d-emploi-organisateur",
                             "Mode-d-emploi-spectateur",
                             "Depannage-et-FAQ"], pages
        assert "_Sidebar" not in pages
        with open(os.path.join(tmp, "Home.md"), "w") as f:
            f.write(
                "# Titre\n\n"
                "Un paragraphe **gras**, *italique* et `code *brut*`\n"
                "replie sur deux lignes.\n\n"
                "| Colonne | Valeur |\n|---|---:|\n"
                "| a | 1 |\n| b | 2 |\n\n"
                "![Capture](images/portail.png)\n\n"
                "1. premier\n2. deuxieme\n\n"
                "- puce\n- [ ] a faire\n\n"
                "> citation\n\n"
                "[Organisateur](Mode-d-emploi-organisateur)\n")
        html = admin.wiki_html("Home")
        assert "<h2>Titre</h2>" in html
        assert "<b>gras</b>" in html and "<i>italique</i>" in html
        assert "<code>code *brut*</code>" in html
        assert "replie sur deux lignes.</p>" in html
        assert '<div class="wiki-table"><table>' in html
        assert "<th>Colonne</th>" in html
        assert '<td style="text-align:right">1</td>' in html
        assert "| a |" not in html
        assert '<img src="/wiki-images/portail.png"' in html
        assert "<ol>" in html and "<li>premier</li>" in html
        assert "<li>☐ a faire</li>" in html
        assert "<blockquote>citation</blockquote>" in html
        assert 'loadWiki(&quot;Mode-d-emploi-organisateur&quot;)' in html
        assert admin.wiki_html("Inconnue") is None


def test_navigation():
    fields = {name for _lit, name, _spec, _conv
              in string.Formatter().parse(admin.PAGE) if name}
    rendered = admin.PAGE.format(**{name: "x" for name in fields})
    # Clic sur un bouton : defilement jusqu'au contenu, sous les boutons.
    assert "body.scrollIntoView" in rendered
    # Bouton permanent en bas d'ecran, retour au menu des boutons.
    assert 'id="wiki-top"' in rendered
    assert "position:fixed" in rendered
    assert 'document.getElementById("wiki-list").scrollIntoView' \
        in rendered
    assert 'getElementById("wiki-top").hidden=name!=="wiki"' in rendered
    # Premiere page = premier mode d'emploi, sans defilement initial.
    assert "loadWiki(wikiWanted||d.pages[0],!wikiWanted)" in rendered
    assert "Mode d'emploi organisateur" in rendered
    assert '<button data-page="' in rendered
    assert "r'<a href=" not in rendered


if __name__ == "__main__":
    test_order_and_rendering()
    test_navigation()
    print("test_wiki: OK")
