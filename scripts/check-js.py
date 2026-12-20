#!/usr/bin/env python3
"""Verifie la syntaxe JavaScript des scripts embarques dans l'admin.

Le PAGE de admin.py est un gabarit Python : on l'evalue, on neutralise
les placeholders, puis node --check valide chaque bloc <script>.
Sans node, le controle est saute proprement.
"""
import ast
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

admin = pathlib.Path("roles/app/files/admin.py").read_text()
page = None
for node in ast.parse(admin).body:
    if isinstance(node, ast.Assign) and node.targets[0].id == "PAGE":
        page = ast.literal_eval(node.value)
page = page.replace("{{", "\x00").replace("}}", "\x01")
page = re.sub(r"\{[a-zA-Z0-9_]+\}", "x", page)
page = page.replace("\x00", "{").replace("\x01", "}")
scripts = re.findall(r"<script>(.*?)</script>", page, re.S)
if not shutil.which("node"):
    print("node absent, JavaScript non verifie")
    sys.exit(0)
for i, script in enumerate(scripts):
    with tempfile.NamedTemporaryFile(
            "w", suffix=".js", delete=False) as f:
        f.write(script)
        path = f.name
    result = subprocess.run(["node", "--check", path],
                            capture_output=True, text=True)
    if result.returncode:
        print("Script admin %d invalide :" % i, file=sys.stderr)
        print(result.stderr, file=sys.stderr)
        sys.exit(1)
print("JavaScript admin OK (%d scripts)." % len(scripts))
