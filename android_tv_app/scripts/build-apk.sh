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

echo "[build-apk] Compiling Release APK via Gradle..."
docker run --rm \
  -e KEYSTORE_PASS="${KEYSTORE_PASS}" \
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
