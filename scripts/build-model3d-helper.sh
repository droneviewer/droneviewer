#!/bin/sh
# Compile le frontal photogrammétrique C pour la cible choisie.
# Usage : scripts/build-model3d-helper.sh [sortie]
# Variables : CC, CFLAGS. Par défaut, binaire ARMv7 NEON de la
# carte de référence ; le code reste du C générique sans dépendance.
set -eu
cd "$(dirname "$0")/.."
out=${1:-roles/app/files/model3d-helper-armhf}
cc=${CC:-arm-linux-gnueabihf-gcc}
flags=${CFLAGS:--O3 -mcpu=cortex-a7 -mfpu=neon-vfpv4 -mfloat-abi=hard -ffast-math}
# shellcheck disable=SC2086
"$cc" $flags -s -o "$out" roles/app/files/model3d-helper.c -lm
chmod 0755 "$out"
