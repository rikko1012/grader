#!/usr/bin/env bash
set -euo pipefail
trap 'echo "::error::iPhone verification failed on shell line $LINENO"' ERR
screen=${1:-large}
case "$screen" in large|small) ;; *) exit 64 ;; esac
echo "Starting $screen iPhone integration"
cd "$(dirname "$0")/.."
mkdir -p Review
xcodebuild -version
for f in Grader/Info.plist Grader/Domains.entitlements Grader/PrivacyInfo.xcprivacy PropGrader.xcodeproj/project.pbxproj; do plutil -lint "$f"; done
xcrun swiftc Grader/Research.swift Tests/Checks.swift -o "$RUNNER_TEMP/checks"
"$RUNNER_TEMP/checks"
if [[ "$screen" == large ]]; then
  xcrun swiftc Grader/Research.swift Grader/MemberLogin.swift Tests/LoginProbe.swift -o "$RUNNER_TEMP/login-probe"
  "$RUNNER_TEMP/login-probe"
fi
build() {
    local name=$1
    local dest=$2
    xcodebuild -project PropGrader.xcodeproj -scheme PropGrader -configuration "$name" -destination "$dest" -derivedDataPath "$RUNNER_TEMP/Derived" CODE_SIGNING_ALLOWED=NO build >"$RUNNER_TEMP/log-$name" 2>&1 || {
        grep -Ei -C 2 'error:|unexpected|failed' "$RUNNER_TEMP/log-$name" | tail -100
        exit 1
    }
    grep -E 'warning:|BUILD SUCCEEDED' "$RUNNER_TEMP/log-$name" | tail -35 || true
}
build Debug 'generic/platform=iOS Simulator'
APP="$RUNNER_TEMP/Derived/Build/Products/Debug-iphonesimulator/PropGrader.app"
if [[ "$screen" == small ]]; then
  echo "Choosing the compact phone"
small=$(xcrun simctl list devices available -j | python3 -c 'import json,sys; devs=[d for k,g in json.load(sys.stdin)["devices"].items() if "iOS-26" in k for d in g if d["name"] in ("iPhone SE (3rd generation)","iPhone 16e","iPhone 17e","iPhone 16","iPhone 17")];print(sorted(devs,key=lambda d:0 if "SE " in d["name"] else 1 if d["name"].endswith("e") else 2)[0]["udid"])')
echo "Booting smaller phone $small"
xcrun simctl boot "$small"
xcrun simctl bootstatus "$small" -b
echo "Installing debug build on smaller phone"
xcrun simctl install "$small" "$APP"
xcrun simctl status_bar "$small" override --time '9:41' --wifiMode active --wifiBars 3 --cellularMode active --cellularBars 4 --batteryState charged --batteryLevel 100 || true
echo "Starting smaller phone test"
xcrun simctl launch --terminate-running-process "$small" com.propsgrader.ios --open-lab
sleep 6
bash scripts/site-smoke.sh "$small" small-
xcrun simctl shutdown "$small"
  sips -g pixelWidth -g pixelHeight Review/*.png
  exit 0
fi
xcodebuild -project PropGrader.xcodeproj -scheme PropGrader -configuration Release -destination 'generic/platform=iOS' -derivedDataPath "$RUNNER_TEMP/Derived" -archivePath "$RUNNER_TEMP/PropGrader.xcarchive" CODE_SIGNING_ALLOWED=NO archive >"$RUNNER_TEMP/log-Release" 2>&1 || {
    grep -Ei -C 2 'error:|unexpected|failed' "$RUNNER_TEMP/log-Release" | tail -100
    exit 1
}
grep -E 'warning:|ARCHIVE SUCCEEDED' "$RUNNER_TEMP/log-Release" | tail -35 || true
ditto -c -k --keepParent "$RUNNER_TEMP/PropGrader.xcarchive" "$RUNNER_TEMP/PropGrader-unsigned.zip"
APP="$RUNNER_TEMP/Derived/Build/Products/Debug-iphonesimulator/PropGrader.app"
real="$RUNNER_TEMP/PropGrader.xcarchive/Products/Applications/PropGrader.app"
test "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$real/Info.plist")" = 'com.propsgrader.ios'
test -e "$real/Assets.car"
file "$real/PropGrader"
test ! -e "$real/Examples.json"
test ! -e "$real/BoardContract.json"
test "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleVersion' "$real/Info.plist")" = 2
strings "$real/PropGrader" > "$RUNNER_TEMP/compiled-text"
if grep -Eq '127\.0\.0\.1:8764|--fixture|--open-lab|--screen=|Examples\.json' "$RUNNER_TEMP/compiled-text"; then echo "Simulator mode in release"; exit 1; fi
test -e "$real/PrivacyInfo.xcprivacy"
# The production review form accepts photos. Check the built bundle, not just the generator.
python3 - "$real" <<'PRIVACY'
from pathlib import Path
import plistlib,sys
app=Path(sys.argv[1])
meta=plistlib.loads((app/'Info.plist').read_bytes())
for key in ('NSCameraUsageDescription','NSPhotoLibraryUsageDescription'):
    assert 'review' in meta[key].lower() and 'public' in meta[key].lower()
assert 'Save' in meta['NSPhotoLibraryAddUsageDescription']
assert meta['MinimumOSVersion'].startswith('17.4')
assert {it['UIApplicationShortcutItemType'].split('.')[-1] for it in meta['UIApplicationShortcutItems']}=={'slips','edge','picks','lab'}
domains=plistlib.loads(Path('Grader/Domains.entitlements').read_bytes())['com.apple.developer.associated-domains']
assert set(domains)=={'applinks:propsgrader.com','applinks:cs2-scout.onrender.com','webcredentials:cs2-scout.onrender.com'}
privacy=plistlib.loads((app/'PrivacyInfo.xcprivacy').read_bytes())
types={p["NSPrivacyCollectedDataType"]:p for p in privacy["NSPrivacyCollectedDataTypes"]}
photo=types['NSPrivacyCollectedDataTypePhotosorVideos']
assert photo['NSPrivacyCollectedDataTypeLinked'] and not photo['NSPrivacyCollectedDataTypeTracking']
assert photo['NSPrivacyCollectedDataTypePurposes']==['NSPrivacyCollectedDataTypePurposeAppFunctionality']
print('Review form privacy and use descriptions checked in the archive')
PRIVACY
xcrun simctl list devices available | grep -E 'iPhone .*Pro Max|iPhone (16e|17e|SE)' |head -14
device=$(xcrun simctl list devices available -j | python3 -c 'import json,sys; devs=[d for k,g in json.load(sys.stdin)["devices"].items() if "iOS-26" in k for d in g if d["name"] in ("iPhone 17 Pro Max","iPhone 16 Pro Max")];print(devs[-1]["udid"])')
xcrun simctl boot "$device"
xcrun simctl bootstatus "$device" -b
xcrun simctl install "$device" "$APP"
xcrun simctl status_bar "$device" override --time '9:41' --wifiMode active --wifiBars 3 --cellularMode active --cellularBars 4 --batteryState charged --batteryLevel 100 || true
# First launch checks the actual production host. No cookies or customer credentials are used.
xcrun simctl launch --terminate-running-process "$device" com.propsgrader.ios
sleep 9
xcrun simctl io "$device" screenshot Review/public.png
xcrun simctl launch --terminate-running-process "$device" com.propsgrader.ios --open-lab
sleep 3
xcrun simctl io "$device" screenshot Review/offline.png
bash scripts/site-smoke.sh "$device"
xcrun simctl shutdown "$device"
sips -g pixelWidth -g pixelHeight Review/*.png
