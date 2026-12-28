#!/usr/bin/env python3
"""Vue operateur distraction free : structure, QR, bascules."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import admin  # noqa: E402

html = admin.OPERATOR_HTML
# Plein ecran 2/3 operateur, 1/3 QR ; portrait empile.
assert "grid-template-columns:minmax(0,var(--op-split,66.7%)) 3rem" in html
assert "grid-template-rows:minmax(0,var(--op-split,58%)) 3rem" in html
assert 'id="operatorSplit"' in html
assert "touch-action:none" in html
assert "dvOperatorSplit" in html
assert "setPointerCapture" in html
assert 'id="operatorQrImg"' in html
# Boutons icones avec texte court visible sous chaque icone.
for label in ("Enregistrer le flux", "Portail spectateurs",
              "Galerie vidéos", "Mode Wi-Fi",
              "Administration complète",
              "Quitter la vue opérateur"):
    assert 'aria-label="%s"' % label in html, label
for label in ("Enregistrer", "Portail", "Galerie", "Wi-Fi",
              "Admin", "Quitter"):
    assert ("<span>%s</span>" % label in html or
            '>%s</span>' % label in html), label
assert 'opRecordLabel").textContent=recording?"Arrêter":"Enregistrer"' in html
# Demarrage auto au flux, plein ecran demande, sortie sans
# reouverture avant fin du flux.
assert 'dvOperatorStream=function(live' in html
assert "requestFullscreen" in html
assert "dismissed=true" in html and "if(!live)dismissed=false" in html
# Bouton flottant retour admin detaillee, meme emplacement pilule.
assert 'id="btnAdminDetail"' in html
assert "Retour à l'administration détaillée" in html
# Barre de statut conservee : overlay sous elle (z 46 < 60),
# pilules Portail/Haut masquees pendant la vue.
assert "z-index:46" in html
assert "body.dv-operator-on #btnsAdminFlottants" in html
# Admin detaillee : Portail retourne a la partie publique, le
# un seul bouton flottant offre les deux choix.
assert 'id="btnChoixVue"' in admin.PAGE
assert ">Portail / Opérateur</button>" in admin.PAGE
assert 'id="menuChoixVue" role="menu" hidden' in admin.PAGE
assert 'id="btnPortail" role="menuitem" href="/?portail"' in admin.PAGE
assert ">Portail</a>" in admin.PAGE
assert 'id="btnOperateur" role="menuitem"' in admin.PAGE
assert ">Opérateur</button>" in admin.PAGE
assert "#btnsAdminFlottants{{position:fixed;z-index:47;" in admin.PAGE
assert "flex:none;white-space:nowrap" in admin.PAGE
assert 'getElementById("btnOperateur").addEventListener' in admin.PAGE
assert "dvOperatorOpen" in admin.PAGE
assert "{operator_html}" in admin.PAGE
# QR : toujours le SSID Wi-Fi ouvert, jamais un lien URL.
for mode in ("ap", "ap_client", "client"):
    assert admin.operator_qr_payload({"mode": mode}) == \
        "WIFI:T:nopass;S:%s;;" % admin.CONF["DV_AP_SSID"], mode
svg = admin.operator_qr_svg({"mode": "client"})
assert "<svg" in svg
# Paquet QR installe par Ansible et install.sh.
root = os.path.join(os.path.dirname(__file__), "..")
assert "qrencode" in open(os.path.join(
    root, "roles/base/tasks/main.yml")).read()
assert "qrencode" in open(os.path.join(
    root, "scripts/install.sh")).read()
print("operator view ok")
