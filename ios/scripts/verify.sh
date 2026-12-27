#!/usr/bin/env bash
set -euo pipefail
trap 'echo "::error::iPhone verification failed on shell line $LINENO"' ERR
screen=${1:-large}
case "$screen" in large|small) ;; *) exit 64 ;; esac
echo "Starting $screen iPhone integration"
cd "$(dirname "$0")/.."
mkdir -p Review
# Apple takes the iOS 26 SDK until April 2027. The floor stays 27 unless the job names 26.
export PG_SDK_FLOOR=${PG_SDK_FLOOR:-27}
# ITMS-90725. Use a release Xcode with a full iPhone simulator set. A lower SDK
# must fail the build, even if this runner's default changes.
if [[ -d /Applications/Xcode_27.2.app/Contents/Developer ]]; then
  export DEVELOPER_DIR=/Applications/Xcode_27.2.app/Contents/Developer
fi
case "$(cd "$(xcode-select -p)" && pwd -P)" in
  *[Bb]eta*|*Release_Candidate*) echo "::error::Production Xcode required"; exit 1 ;;
esac
xcodebuild -version
sdk=$(xcrun --sdk iphoneos --show-sdk-version)
[[ "$sdk" =~ ^[0-9]+([.][0-9]+)*$ ]] && (( ${sdk%%.*} >= PG_SDK_FLOOR )) || { echo "::error::iOS $PG_SDK_FLOOR SDK or later required"; exit 1; }
echo "Distribution SDK $sdk"
for f in Grader/Info.plist Grader/Domains.entitlements Grader/PrivacyInfo.xcprivacy PropGrader.xcodeproj/project.pbxproj; do plutil -lint "$f"; done
xcrun swiftc Grader/Research.swift Grader/Purchase.swift Tests/Checks.swift -o "$RUNNER_TEMP/checks"
"$RUNNER_TEMP/checks"
if [[ "$screen" == large ]]; then
  xcrun swiftc Grader/Research.swift Grader/MemberLogin.swift Tests/LoginProbe.swift -o "$RUNNER_TEMP/login-probe"
  "$RUNNER_TEMP/login-probe"
fi
# The purchase screen in one state, then its picture. Prices come from the App Store.
plans() {
    local phone=$1 name=$2; shift 2
    xcrun simctl launch --terminate-running-process "$phone" com.propsgrader.ios --open-plans "$@"
    sleep 7
    xcrun simctl io "$phone" screenshot "Review/$name.png"
}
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
small=$(xcrun simctl list devices available -j | python3 scripts/phone.py small "$sdk")
echo "Booting smaller phone $small"
xcrun simctl boot "$small"
xcrun simctl bootstatus "$small" -b
echo "Installing debug build on smaller phone"
xcrun simctl install "$small" "$APP"
xcrun simctl status_bar "$small" override --time '9:41' --wifiMode active --wifiBars 3 --cellularMode active --cellularBars 4 --batteryState charged --batteryLevel 100 || true
echo "Starting smaller phone test"
xcrun simctl launch --terminate-running-process "$small" com.propsgrader.ios --open-lab
sleep 6
xcrun simctl launch --terminate-running-process "$small" com.propsgrader.ios --open-plans
sleep 6
xcrun simctl io "$small" screenshot Review/small-plans.png
bash scripts/site-smoke.sh "$small" small-
xcrun simctl shutdown "$small"
  # The shortest phone the app runs on: the button may never need a scroll there, also with large type.
  compact=$(xcrun simctl list -j | python3 scripts/phone.py smallest "$sdk")
  if [[ -n "$compact" ]]; then
    read -r kind runtime <<<"$compact"
    se=$(xcrun simctl create "Compact" "$kind" "$runtime")
    xcrun simctl boot "$se"
    xcrun simctl bootstatus "$se" -b
    xcrun simctl install "$se" "$APP"
    plans "$se" compact-first
    plans "$se" compact-plans
    plans "$se" compact-yearly --plans-state=yearly
    plans "$se" compact-unreachable --plans-state=unreachable
    plans "$se" compact-closed --plans-state=closed
    plans "$se" compact-pending --plans-state=pending
    plans "$se" compact-ended --plans-state=ended
    xcrun simctl ui "$se" content_size accessibility-extra-large
    plans "$se" compact-large-type --plans-state=yearly
    plans "$se" compact-large-billing --plans-state=billing
    xcrun simctl shutdown "$se"
  else echo "::warning::No small simulator in this Xcode"; fi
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
# The purchase tests and their stand-in for our server stay out of the release.
test ! -e "$real/Plans.storekit"
test ! -e "$real/PlugIns"
test "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleVersion' "$real/Info.plist")" = 13
test "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$real/Info.plist")" = 1.1
strings "$real/PropGrader" > "$RUNNER_TEMP/compiled-text"
if grep -Eq '127\.0\.0\.1:8764|--fixture|--open-plans|--plans-state|--direct-probe|--notice-probe|PROBE |--open-lab|--screen=|apple\.test-|Examples\.json' "$RUNNER_TEMP/compiled-text"; then echo "Simulator mode in release"; exit 1; fi
test -e "$real/PrivacyInfo.xcprivacy"
# The production review form accepts photos. Check the built bundle, not just the generator.
python3 - "$real" <<'PRIVACY'
from pathlib import Path
import os,plistlib,sys
floor=int(os.environ['PG_SDK_FLOOR'])
app=Path(sys.argv[1])
meta=plistlib.loads((app/'Info.plist').read_bytes())
for key in ('NSCameraUsageDescription','NSPhotoLibraryUsageDescription'):
    assert 'review' in meta[key].lower() and 'public' in meta[key].lower()
assert 'Save' in meta['NSPhotoLibraryAddUsageDescription']
assert meta['MinimumOSVersion'].startswith('17.4')
assert meta['DTSDKName'].startswith('iphoneos') and int(meta['DTSDKName'][8:].split('.')[0])>=floor
assert int(meta['DTXcode'])>=floor*100
print('Archived SDK',meta['DTSDKName'],'Xcode',meta['DTXcode'],'minimum iOS',meta['MinimumOSVersion'])
assert {it['UIApplicationShortcutItemType'].split('.')[-1] for it in meta['UIApplicationShortcutItems']}=={'slips','edge','picks','lab'}
rights=plistlib.loads(Path('Grader/Domains.entitlements').read_bytes())
assert set(rights)=={'aps-environment','com.apple.developer.associated-domains'} and rights['aps-environment']=='production'
assert 'UIBackgroundModes' not in meta
domains=rights['com.apple.developer.associated-domains']
assert set(domains)=={'applinks:propsgrader.com','applinks:cs2-scout.onrender.com','webcredentials:cs2-scout.onrender.com'}
privacy=plistlib.loads((app/'PrivacyInfo.xcprivacy').read_bytes())
assert any(x['NSPrivacyAccessedAPIType']=='NSPrivacyAccessedAPICategoryUserDefaults' and 'CA92.1' in x['NSPrivacyAccessedAPITypeReasons'] for x in privacy['NSPrivacyAccessedAPITypes'])
types={p["NSPrivacyCollectedDataType"]:p for p in privacy["NSPrivacyCollectedDataTypes"]}
phone=types['NSPrivacyCollectedDataTypeDeviceID']            # Apple's address for notifications, kept with the member
assert phone['NSPrivacyCollectedDataTypeLinked'] and not phone['NSPrivacyCollectedDataTypeTracking']
photo=types['NSPrivacyCollectedDataTypePhotosorVideos']
assert photo['NSPrivacyCollectedDataTypeLinked'] and not photo['NSPrivacyCollectedDataTypeTracking']
assert photo['NSPrivacyCollectedDataTypePurposes']==['NSPrivacyCollectedDataTypePurposeAppFunctionality']
print('Review form privacy and use descriptions checked in the archive')
PRIVACY
xcrun simctl list devices available | grep -E 'iPhone .*Pro Max|iPhone (16e|17e|SE)' |head -14
device=$(xcrun simctl list devices available -j | python3 scripts/phone.py large "$sdk")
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
xcrun simctl launch --terminate-running-process "$device" com.propsgrader.ios --open-plans
sleep 6
xcrun simctl io "$device" screenshot Review/plans.png
for state in yearly unreachable closed pending billing ended unloaded paid opening; do plans "$device" "plans-$state" "--plans-state=$state"; done
bash scripts/site-smoke.sh "$device"
# The direct purchase on the public page, without an account, up to Apple's own sheet. Nothing can be bought here.
xcrun simctl launch --console-pty --terminate-running-process "$device" com.propsgrader.ios --direct-probe >"$RUNNER_TEMP/direct.log" 2>&1 &
for n in {1..75}; do
  sleep 1
  if [[ "$n" == 30 || "$n" == 45 ]]; then xcrun simctl io "$device" screenshot "Review/direct-$n.png"; fi
  if grep -q 'PROBE end' "$RUNNER_TEMP/direct.log"; then break; fi
done
xcrun simctl io "$device" screenshot Review/direct-end.png
grep PROBE "$RUNNER_TEMP/direct.log" || { tail -n 20 "$RUNNER_TEMP/direct.log"; exit 1; }
grep -q 'PROBE flag 1 ' "$RUNNER_TEMP/direct.log"
grep -q 'PROBE said \[{.*cancelled' "$RUNNER_TEMP/direct.log"
grep -q 'PROBE said .*checking' "$RUNNER_TEMP/direct.log"
# Notifications: the member page's questions, a tapped notification's page, and the system's own question after a tap. Nothing is sent.
# On a freshly started phone: Apple's own sign-in from the purchase above stays on the screen and would stand in front of the question.
xcrun simctl terminate "$device" com.propsgrader.ios || true
xcrun simctl shutdown "$device"
xcrun simctl boot "$device"
xcrun simctl bootstatus "$device" -b
xcrun simctl launch --console-pty --terminate-running-process "$device" com.propsgrader.ios --notice-probe >"$RUNNER_TEMP/notice.log" 2>&1 &
for n in {1..120}; do
  sleep 1
  if grep -q 'PROBE end' "$RUNNER_TEMP/notice.log"; then break; fi
done
xcrun simctl io "$device" screenshot Review/notice-question.png
grep PROBE "$RUNNER_TEMP/notice.log" || { tail -n 20 "$RUNNER_TEMP/notice.log"; exit 1; }
odd() { echo "::warning::Notifications on the live page: $1 not seen"; }      # the live page, the App Store or a slow machine can cause these
grep -q 'PROBE flag 1 https://cs2-scout.onrender.com' "$RUNNER_TEMP/notice.log"
for word in state 'without a tap' off; do grep -q "PROBE $word \[{.*\"state\":\"off\"" "$RUNNER_TEMP/notice.log"; done
test "$(grep -c 'PROBE page https://cs2-scout.onrender.com/#/picks' "$RUNNER_TEMP/notice.log")" = 2 || odd 'the page of a notification'
grep -q 'PROBE page https://cs2-scout.onrender.com/#scout/board?sport=nba&open=nba%7Cprizepicks%7C1' "$RUNNER_TEMP/notice.log" || odd 'the card of a notification'
grep -q 'PROBE with a tap \[\]' "$RUNNER_TEMP/notice.log" || odd 'the waiting question'      # the question is on the screen and waits for a person
xcrun simctl terminate "$device" com.propsgrader.ios || true
xcrun simctl shutdown "$device"
sips -g pixelWidth -g pixelHeight Review/*.png
