#!/usr/bin/env bash
# Linux smoke check. Requires Android SDK 36 and an installed JDK.
set -euo pipefail
cd "$(dirname "$0")/../android"
: "${ANDROID_HOME:?Set ANDROID_HOME to the Android SDK directory}"
if [[ ! -f "$ANDROID_HOME/platforms/android-36/android.jar" ]]; then
  echo 'Install Android SDK Platform 36 with SDK Manager.' >&2
  exit 1
fi
if [[ ! -d "$ANDROID_HOME/build-tools" ]]; then
  echo 'Install Android SDK Build-Tools with SDK Manager.' >&2
  exit 1
fi
signer=$(find "$ANDROID_HOME/build-tools" -name apksigner -type f | sort -V | tail -1)
if [[ ! -x "$signer" ]]; then
  echo 'Install Android SDK Build-Tools with SDK Manager.' >&2
  exit 1
fi
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
curl --proto '=https' --proto-redir '=https' -fsSL \
  https://downloads.gradle.org/distributions/gradle-9.6.0-bin.zip -o "$tmp/gradle.zip"
(cd "$tmp" && echo 'bbaeb2fef8710818cf0e261201dab964c572f92b942812df0c3620d62a529a01  gradle.zip' | sha256sum -c -)
unzip -q "$tmp/gradle.zip" -d "$tmp"
gradle="$tmp/gradle-9.6.0/bin/gradle"
apk=app/build/outputs/apk/debug/app-debug.apk
if [[ ${1:-} == --upgrade ]]; then
  python3 ../scripts/upgrade_fixture.py "$gradle"
  python3 ../scripts/check_trial_privacy.py --merged
  exit 0
fi
identity=-PstudyosPreview=true
if [[ ${1:-} == --privacy ]]; then
  identity=-PstudyosPublicTrial=true
fi
if [[ ${1:-} == --trial ]]; then
  identity=-PstudyosPublicTrial=true
  proxy="${RUNNER_TEMP:?}/proxy.apk"
  if [[ ! -s "$proxy" ]]; then
    echo 'Building a proxy from the public preview source'
    "$gradle" --no-daemon -PstudyosPreview=true :app:assembleDebug
    cp "$apk" "$proxy"
  fi
  "$signer" verify "$proxy"
  aapt="$(dirname "$signer")/aapt"
  check_id() {
    local info
    info=$("$aapt" dump badging "$1")
    grep -Fq "package: name='$2'" <<< "$info"
    echo "Verified application ID: $2"
  }
  check_id "$proxy" com.studyos.android.minimal.preview02r1
fi
"$gradle" --no-daemon "$identity" :app:testDebugUnitTest :app:assembleDebug
if [[ ${1:-} == --trial ]]; then
  check_id "$apk" com.studyos.android.minimal.publictrial
  info=$("$aapt" dump badging "$apk")
  grep -Fq "application-label:'StudyOS 公开试用'" <<< "$info"
  grep -Fq 'application-debuggable' <<< "$info"
fi
if [[ ${1:-} == --privacy || ${1:-} == --trial ]]; then
  python3 ../scripts/check_trial_privacy.py --merged
fi
python3 - <<'PY'
from pathlib import Path
from xml.etree import ElementTree

reports = Path("app/build/test-results/testDebugUnitTest").glob("TEST-*.xml")
cases = [case for path in reports for case in ElementTree.parse(path).iter("testcase")]
passed = sum(case.find("skipped") is None for case in cases)
if not passed or any(case.find("failure") is not None or case.find("error") is not None for case in cases):
    raise SystemExit("Expected passing Android JVM tests")
print(f"Android JVM tests passed: {passed}")
PY
sha256sum "$apk"
"$signer" verify --print-certs "$apk" | grep 'certificate SHA-256 digest:'
