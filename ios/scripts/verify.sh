#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p Review
xcodebuild -version
for f in Grader/Info.plist Grader/PrivacyInfo.xcprivacy PropGrader.xcodeproj/project.pbxproj; do plutil -lint "$f"; done
xcrun swiftc Grader/Research.swift Tests/Checks.swift -o "$RUNNER_TEMP/checks"
"$RUNNER_TEMP/checks"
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
test ! -e "$real/BoardContract.json"
file "$real/PropGrader"
test ! -e "$real/Examples.json"
test ! -e "$real/BoardContract.json"
test "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleVersion' "$real/Info.plist")" = 2
if strings "$real/PropGrader" | grep -q '127.0.0.1:8764'; then echo "Simulator mode in release"; exit 1; fi
test -e "$real/PrivacyInfo.xcprivacy"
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
xcrun simctl io "$device" screenshot Review/lab.png
if [[ -f scripts/site-smoke.sh ]]; then bash scripts/site-smoke.sh "$device"; fi
xcrun simctl shutdown "$device"
sips -g pixelWidth -g pixelHeight Review/*.png
