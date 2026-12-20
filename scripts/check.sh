#!/bin/sh
# Contrôles locaux et CI : syntaxe Python/shell, YAML Ansible si
# disponible, recherche de secrets évidents. Aucun test matériel ici :
# la validation se fait sur la vraie carte (voir processus de release).
set -eu
cd "$(dirname "$0")/.."

echo "== Python =="
python3 -W error::SyntaxWarning -m py_compile \
    roles/app/files/*.py tools/serve_docs.py \
    server/server.py server/test_server.py

echo "== JavaScript admin =="
python3 scripts/check-js.py

echo "== Shell =="
for f in scripts/*.sh roles/app/files/video.sh; do
    sh -n "$f"
done

echo "== YAML =="
python3 - <<'PY'
import glob, sys
try:
    import yaml
except ImportError:
    print("pyyaml absent, YAML non vérifié")
    sys.exit(0)
for path in sorted(glob.glob("**/*.yml", recursive=True)):
    with open(path) as f:
        yaml.safe_load(f)
print("YAML OK")
PY

echo "== Secrets évidents =="
if grep -rniE "BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}" \
        --exclude-dir=.git . ; then
    echo "Secret potentiel trouvé, publication refusée." >&2
    exit 1
fi
echo "Aucun secret évident."
echo "Contrôles OK."
