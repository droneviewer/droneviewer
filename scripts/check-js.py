#!/usr/bin/env python3
"""Verifie la syntaxe JavaScript de toutes les pages.

Admin (gabarit PAGE), page publique, page minimale et config.js :
chaque bloc <script> sans src passe par node --check.
Sans node : saute proprement en local, mais ECHEC en CI
(CI=true) ou Node est installe par le workflow.
"""
import ast
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

scripts = []  # (origine, code)

admin = pathlib.Path("roles/app/files/admin.py").read_text()
page = None
for node in ast.parse(admin).body:
    if isinstance(node, ast.Assign) and \
            getattr(node.targets[0], "id", "") == "PAGE":
        page = ast.literal_eval(node.value)
page = page.replace("{{", "\x00").replace("}}", "\x01")
page = re.sub(r"\{[a-zA-Z0-9_]+\}", "x", page)
page = page.replace("\x00", "{").replace("\x01", "}")
for i, code in enumerate(re.findall(r"<script>(.*?)</script>",
                                    page, re.S)):
    scripts.append(("admin %d" % i, code))

for rel in ("roles/app/files/portal/index.html",
            "roles/app/files/portal/index-minimal.html"):
    text = pathlib.Path(rel).read_text()
    for i, code in enumerate(re.findall(r"<script>(.*?)</script>",
                                        text, re.S)):
        scripts.append(("%s %d" % (rel, i), code))

config_js = pathlib.Path("roles/app/files/portal/config.js")
if config_js.exists():
    scripts.append(("config.js", config_js.read_text()))

if not shutil.which("node"):
    if os.environ.get("CI"):
        print("node absent en CI : JavaScript non verifie, echec",
              file=sys.stderr)
        sys.exit(1)
    print("node absent, JavaScript non verifie (strict en CI)")
    sys.exit(0)

for origin, code in scripts:
    with tempfile.NamedTemporaryFile(
            "w", suffix=".js", delete=False) as f:
        f.write(code)
        path = f.name
    result = subprocess.run(["node", "--check", path],
                            capture_output=True, text=True)
    if result.returncode:
        print("Script %s invalide :" % origin, file=sys.stderr)
        print(result.stderr, file=sys.stderr)
        sys.exit(1)
print("JavaScript OK (%d scripts : admin, publique, minimale, "
      "config)." % len(scripts))
