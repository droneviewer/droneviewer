#!/bin/sh
# Compile le détecteur ONNX (analyse image, XFeat, MiDaS) pour la
# cible choisie. Usage : scripts/build-image-detector.sh [sortie]
# Variables : CC, CFLAGS, ONNXRUNTIME_INCLUDE, ONNXRUNTIME_LIBDIR.
# Par défaut, binaire ARMv7 NEON de la carte de référence, lié à
# la libonnxruntime du système cible.
set -eu
cd "$(dirname "$0")/.."
out=${1:-roles/app/files/image-detector-armhf}
cc=${CC:-arm-linux-gnueabihf-gcc}
flags=${CFLAGS:--O3 -mcpu=cortex-a7 -mfpu=neon-vfpv4 -mfloat-abi=hard -ffast-math}
include=${ONNXRUNTIME_INCLUDE:-$HOME/scene-model-build/include}
libdir=${ONNXRUNTIME_LIBDIR:-$HOME/scene-model-build}
# shellcheck disable=SC2086
"$cc" $flags -I"$include" -o "$out"     roles/app/files/image_detector.c     -L"$libdir" -lonnxruntime -lm     -Wl,--allow-shlib-undefined -s
chmod 0755 "$out"
