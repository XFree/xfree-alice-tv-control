#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE_NAME="bluehome/android-tv-builder:34"
KEYSTORE_PATH="${APP_DIR}/app/release.keystore"
KEYSTORE_PASS="${KEYSTORE_PASS:-bluehome123}"

if ! docker image inspect "${IMAGE_NAME}" >/dev/null 2>&1; then
  echo "[build-apk] Building Docker image ${IMAGE_NAME}..."
  docker build -t "${IMAGE_NAME}" -f "${APP_DIR}/Dockerfile.build" "${APP_DIR}"
fi

if [ ! -f "${KEYSTORE_PATH}" ]; then
  echo "[build-apk] Generating local release keystore (gitignored)..."
  docker run --rm -v "${APP_DIR}:/workspace" "${IMAGE_NAME}" \
    keytool -genkeypair -v \
      -keystore /workspace/app/release.keystore \
      -alias alicecameras \
      -keyalg RSA -keysize 2048 -validity 10000 \
      -storepass "${KEYSTORE_PASS}" -keypass "${KEYSTORE_PASS}" \
      -dname "CN=BlueHome, OU=SmartHome, O=BlueHome, L=Local, C=RU"
fi

MANIFEST_PATH="${APP_DIR}/../custom_components/alice_tv_control/manifest.json"
if [ -z "${APP_VERSION_NAME:-}" ] && [ -f "${MANIFEST_PATH}" ]; then
  APP_VERSION_NAME="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["version"])' "${MANIFEST_PATH}")"
fi
APP_VERSION_NAME="${APP_VERSION_NAME:-0.7.0}"
if [ -z "${APP_VERSION_CODE:-}" ]; then
  APP_VERSION_CODE="$(python3 -c '
import re, sys
v = sys.argv[1].split("-", 1)[0]
parts = [int(x) if x.isdigit() else 0 for x in v.split(".")]
while len(parts) < 3:
    parts.append(0)
print(parts[0] * 10000 + parts[1] * 100 + parts[2])
' "${APP_VERSION_NAME}")"
fi

echo "[build-apk] Compiling Release APK via Gradle (versionName=${APP_VERSION_NAME}, versionCode=${APP_VERSION_CODE})..."
docker run --rm \
  -e KEYSTORE_PASS="${KEYSTORE_PASS}" \
  -e APP_VERSION_CODE="${APP_VERSION_CODE}" \
  -e APP_VERSION_NAME="${APP_VERSION_NAME}" \
  -v "${APP_DIR}:/workspace" \
  -v "alice-tv-gradle-cache:/root/.gradle" \
  "${IMAGE_NAME}" \
  gradle assembleRelease --no-daemon

mkdir -p "${APP_DIR}/dist"
APK_SRC="${APP_DIR}/app/build/outputs/apk/release/app-release.apk"
APK_DST="${APP_DIR}/dist/alice-tv-cameras.apk"
cp -f "${APK_SRC}" "${APK_DST}"

echo "[build-apk] Built APK: ${APK_DST}"
ls -lh "${APK_DST}"
