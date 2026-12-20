#!/bin/sh
# Construit l'archive de release et son checksum, à joindre à la
# release GitHub du tag correspondant. À lancer après fusion dans
# main, incrément de VERSION et entrée CHANGELOG, et seulement après
# la période de test sur la vraie carte (processus de release, wiki).
set -eu
cd "$(dirname "$0")/.."
VERSION=$(cat VERSION)
TAG="v$VERSION"
OUT="dist/droneviewer-$TAG.tar.gz"
mkdir -p dist
if git rev-parse --git-dir >/dev/null 2>&1; then
    git archive --format=tar.gz --prefix="droneviewer-$TAG/" \
        -o "$OUT" HEAD
else
    # Jamais les fichiers locaux de l'utilisateur (secrets possibles).
    tar --exclude=.git --exclude=dist --exclude=__pycache__ \
        --exclude=inventory.ini --exclude=group_vars/all.yml \
        --exclude=group_vars/vault.yml --exclude=.vault_pass \
        -czf "$OUT" .
fi
(cd dist && sha256sum "droneviewer-$TAG.tar.gz" \
    > "droneviewer-$TAG.tar.gz.sha256")
echo "Release $TAG : $OUT"
echo "Checksum    : $OUT.sha256"
echo "Tag à créer : git tag $TAG && git push origin main $TAG"
