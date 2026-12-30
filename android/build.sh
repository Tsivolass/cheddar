#!/usr/bin/env bash
# Builds Cheddar's app for Android, without a signature: every Cheddar signs it with a key of its own (cheddar/apk.py).
# Needs the Android SDK in $ANDROID_HOME and a JDK. android/build.sh OUTPUT.apk
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); out=$(realpath -m "$1"); work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
tools="$ANDROID_HOME/build-tools/$(ls "$ANDROID_HOME/build-tools" | grep -E '^[0-9.]+$' | sort -V | tail -1)"
platform="$ANDROID_HOME/platforms/android-34/android.jar"
version=$(sed -n 's/^APP = \([0-9]*\).*/\1/p' "$here/../cheddar/apk.py")
mkdir -p "$work/java" "$work/classes" "$work/dex"
"$tools/aapt2" compile --dir "$here/res" -o "$work/res.zip"
"$tools/aapt2" link -o "$work/app.apk" -I "$platform" --manifest "$here/AndroidManifest.xml" --java "$work/java" \
  --min-sdk-version 26 --target-sdk-version 34 --version-code "$version" --version-name "$version" "$work/res.zip"
javac -Xlint:-options -source 11 -target 11 -cp "$platform" -d "$work/classes" $(find "$here/src" "$work/java" -name '*.java')
"$tools/d8" --release --min-api 26 --lib "$platform" --output "$work/dex" $(find "$work/classes" -name '*.class')
(cd "$work/dex" && zip -q -X "$work/app.apk" classes.dex)
"$tools/zipalign" -f -p 4 "$work/app.apk" "$out"
ls -l "$out"
