#!/usr/bin/env bash
# Builds Cheddar's app for the iPhone on a Mac with Xcode, without a signature: whoever installs it signs it with their own Apple account.
# ios/build.sh OUTPUT.ipa       or, for the simulator:  ios/build.sh OUTPUT.app
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); out=$1; work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
case "$out" in *.app) sdk=iphonesimulator; target=arm64-apple-ios16.0-simulator ;; *) sdk=iphoneos; target=arm64-apple-ios16.0 ;; esac
version=$(sed -n 's/^APP = \([0-9]*\).*/\1/p' "$here/../cheddar/apk.py")
app="$work/Payload/Cheddar.app"; mkdir -p "$app"
xcrun -sdk $sdk swiftc -target $target -O -swift-version 5 -parse-as-library -module-name Cheddar -o "$app/Cheddar" "$here"/Sources/Cheddar/*.swift
cp "$here/Info.plist" "$app/Info.plist"
set_() { plutil -replace "$1" "-$2" "$3" "$app/Info.plist"; }
set_ CFBundleIdentifier string app.cheddar.phone
set_ CFBundleExecutable string Cheddar
set_ CFBundleName string Cheddar
set_ CFBundlePackageType string APPL
set_ CFBundleInfoDictionaryVersion string 6.0
set_ CFBundleVersion string "$version"
set_ CFBundleShortVersionString string "$version"
set_ MinimumOSVersion string 16.0
set_ LSRequiresIPhoneOS bool YES
set_ UIDeviceFamily json '[1]'
set_ CFBundleSupportedPlatforms json "[\"$([ $sdk = iphoneos ] && echo iPhoneOS || echo iPhoneSimulator)\"]"
set_ CFBundleIcons json '{"CFBundlePrimaryIcon": {"CFBundleIconFiles": ["Icon"]}}'
sips -z 120 120 "$here/icon.png" --out "$app/Icon@2x.png" > /dev/null
sips -z 180 180 "$here/icon.png" --out "$app/Icon@3x.png" > /dev/null
# The widgets are a small program of their own inside the app.
part="$app/PlugIns/Widgets.appex"; mkdir -p "$part"
xcrun -sdk $sdk swiftc -target $target -O -swift-version 5 -parse-as-library -application-extension -module-name Widgets -Xlinker -e -Xlinker _NSExtensionMain -o "$part/Widgets" "$here"/Sources/Widgets/*.swift
cp "$here/Widgets.plist" "$part/Info.plist"
for one in CFBundleVersion CFBundleShortVersionString; do plutil -replace $one -string "$version" "$part/Info.plist"; done
plutil -replace CFBundleSupportedPlatforms -json "$(plutil -extract CFBundleSupportedPlatforms json -o - "$app/Info.plist")" "$part/Info.plist"
rm -rf "$out"
if [ $sdk = iphonesimulator ]; then
  codesign -s - --force "$part"
  codesign -s - --force "$app"
  cp -R "$app" "$out"
else
  (cd "$work" && zip -qry app.ipa Payload)
  cp "$work/app.ipa" "$out"
fi
ls -ld "$out"
