#!/usr/bin/env bash
# Explicit local opt-in. apksigner prompts directly, outside Gradle.
set -euo pipefail
umask 077
[[ $# == 3 ]] || { echo 'Usage: sign_local_trial.sh KEYSTORE VERSION_CODE NEW_OUTPUT.apk' >&2; exit 2; }
root=$(realpath "$(dirname "$0")/..")
key=$(realpath -e -- "$1")
out=$(realpath -m -- "$3")
[[ -f "$key" && "$key" != "$root"/* && "$out" != "$root"/* && "$out" == *.apk &&
   ! -e "$out" && ! -L "$3" && "$2" =~ ^[1-9][0-9]*$ ]] || { echo 'Use an external key and a new external APK path.' >&2; exit 2; }
signer=$(find "${ANDROID_HOME:?}/build-tools" -name apksigner -type f | sort -V | tail -1)
apk="$root/android/app/build/outputs/apk/debug/app-debug.apk"
info=$("$(dirname "$signer")/aapt" dump badging "$apk")
grep -Fq "package: name='com.studyos.android.minimal.publictrial' versionCode='$2'" <<< "$info"
grep -Fq 'application-debuggable' <<< "$info"
tmp=$(mktemp -d -- "$(dirname "$out")/.trial.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
"$signer" sign --ks "$key" --ks-key-alias trial --v4-signing-enabled false --out "$tmp/local.apk" "$apk"
"$signer" verify --print-certs "$tmp/local.apk" | grep 'certificate SHA-256 digest:'
ln -T "$tmp/local.apk" "$out"
