#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

SDK="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-}}"
if [ -z "$SDK" ] || [ ! -d "$SDK" ]; then
  echo "ANDROID_SDK_ROOT/ANDROID_HOME is not set or missing" >&2
  exit 1
fi

BUILD_TOOLS_DIR="$SDK/build-tools"
if [ -n "${BUILD_TOOLS_VERSION:-}" ] && [ -d "$SDK/build-tools/$BUILD_TOOLS_VERSION" ]; then
  BT="$SDK/build-tools/$BUILD_TOOLS_VERSION"
else
  BT="$SDK/build-tools/$(ls "$SDK/build-tools" | sort -V | tail -n 1)"
fi

PLATFORM_DIR="$SDK/platforms"
if [ -n "${PLATFORM_VERSION:-}" ] && [ -d "$SDK/platforms/android-$PLATFORM_VERSION" ]; then
  PLATFORM="$SDK/platforms/android-$PLATFORM_VERSION"
else
  PLATFORM="$SDK/platforms/$(ls "$SDK/platforms" | grep '^android-' | sort -V | tail -n 1)"
fi
ANDROID_JAR="$PLATFORM/android.jar"

rm -rf build dist
mkdir -p build/gen build/classes build/dex dist

"$BT/aapt2" compile --dir res -o build/res.zip
"$BT/aapt2" link \
  -o build/unsigned.apk \
  -I "$ANDROID_JAR" \
  --manifest AndroidManifest.xml \
  --java build/gen \
  --min-sdk-version 24 \
  --target-sdk-version "${TARGET_SDK_VERSION:-35}" \
  --version-code "${VERSION_CODE:-1}" \
  --version-name "${VERSION_NAME:-0.1.0}" \
  build/res.zip

find src build/gen -name '*.java' > build/sources.txt
javac -encoding UTF-8 -source 11 -target 11 \
  -classpath "$ANDROID_JAR" \
  -d build/classes \
  @build/sources.txt

"$BT/d8" \
  --lib "$ANDROID_JAR" \
  --min-api 24 \
  --output build/dex \
  $(find build/classes -name '*.class')

(cd build/dex && zip -q -u ../unsigned.apk classes.dex)
"$BT/zipalign" -f -p 4 build/unsigned.apk build/aligned.apk

if [ -n "${ANDROID_KEYSTORE_BASE64:-}" ]; then
  printf '%s' "$ANDROID_KEYSTORE_BASE64" | base64 -d > build/release.keystore
  KEYSTORE=build/release.keystore
  KEY_ALIAS="${ANDROID_KEY_ALIAS:?ANDROID_KEY_ALIAS is required with ANDROID_KEYSTORE_BASE64}"
  KEYSTORE_PASS="${ANDROID_KEYSTORE_PASSWORD:?ANDROID_KEYSTORE_PASSWORD is required}"
  KEY_PASS="${ANDROID_KEY_PASSWORD:-$KEYSTORE_PASS}"
  SIGN_ARGS=(
    --ks "$KEYSTORE"
    --ks-key-alias "$KEY_ALIAS"
    --ks-pass "pass:$KEYSTORE_PASS"
    --key-pass "pass:$KEY_PASS"
  )
else
  echo "WARNING: ANDROID_KEYSTORE_BASE64 is not set; falling back to an ephemeral debug keystore (not suitable for release)." >&2
  keytool -genkeypair \
    -keystore build/debug.keystore \
    -alias androiddebugkey \
    -storepass android \
    -keypass android \
    -keyalg RSA \
    -keysize 2048 \
    -validity 10000 \
    -dname "CN=Android Debug,O=Android,C=US" >/dev/null 2>&1
  SIGN_ARGS=(
    --ks build/debug.keystore
    --ks-key-alias androiddebugkey
    --ks-pass pass:android
    --key-pass pass:android
  )
fi

"$BT/apksigner" sign \
  "${SIGN_ARGS[@]}" \
  --out dist/astra-humanity-manager-lite.apk \
  build/aligned.apk

"$BT/apksigner" verify --verbose dist/astra-humanity-manager-lite.apk | tail -n 5
echo "Built: $(pwd)/dist/astra-humanity-manager-lite.apk"
