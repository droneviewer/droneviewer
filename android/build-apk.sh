#!/bin/sh
# Build APK sans Gradle : aapt2, javac, d8, zipalign, apksigner.
# Variables : JAVA_HOME, ANDROID_SDK (platforms/android-34,
# build-tools/34.0.0). minSdk 29 = Android 10 (OnePlus 5 officiel).
set -eu
cd "$(dirname "$0")"
SDK="${ANDROID_SDK:?definir ANDROID_SDK}"
BT="$SDK/build-tools/34.0.0"
JAR="$SDK/platforms/android-34/android.jar"
OUT=build
rm -rf "$OUT"
mkdir -p "$OUT/classes" "$OUT/dex"
"$BT/aapt2" link -o "$OUT/app-unsigned.apk" -I "$JAR" \
  --manifest app/src/main/AndroidManifest.xml \
  --min-sdk-version 29 --target-sdk-version 34
"$JAVA_HOME/bin/javac" -encoding UTF-8 -source 8 -target 8 -bootclasspath "$JAR" \
  -d "$OUT/classes" \
  app/src/main/java/org/droneviewer/app/MainActivity.java
find "$OUT/classes" -name "*.class" > "$OUT/classes.txt"
"$BT/d8" --lib "$JAR" --min-api 29 --output "$OUT/dex" \
  @"$OUT/classes.txt"
cd "$OUT"
zip -q app-unsigned.apk dex/classes.dex
mkdir -p lib/arm64-v8a
cp ../app/src/main/jniLibs/arm64-v8a/libgo2rtc.so lib/arm64-v8a/
zip -q app-unsigned.apk lib/arm64-v8a/libgo2rtc.so
"$BT/zipalign" -f 4 app-unsigned.apk app-aligned.apk
if [ ! -f debug.keystore ]; then
  "$JAVA_HOME/bin/keytool" -genkeypair -keystore debug.keystore \
    -storepass android -keypass android -alias droneviewer \
    -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=droneviewer,O=droneviewer,C=FR"
fi
"$BT/apksigner" sign --ks debug.keystore --ks-pass pass:android \
  --out droneviewer.apk app-aligned.apk
"$BT/apksigner" verify droneviewer.apk
ls -lh droneviewer.apk
