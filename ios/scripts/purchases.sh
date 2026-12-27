#!/usr/bin/env bash
# Buys with the app's own code on one simulator per iOS version, against Apple's local test store (Tests/PurchaseTests.swift).
# What this cannot show: Apple's sign-in, its payment sheet and a purchase on a real phone.
set -uo pipefail
cd "$(dirname "$0")/.."
# Not 26.5: developers report that the local test store does not answer in that simulator (developer.apple.com/forums/thread/826971).
wanted=${*:-27.2 27.1 27.0 26.2 18.6 17.4}
out=Review/purchases
work=${RUNNER_TEMP:-/tmp}
mkdir -p "$out"
if [[ -d /Applications/Xcode_27.2.app/Contents/Developer ]]; then
  export DEVELOPER_DIR=/Applications/Xcode_27.2.app/Contents/Developer
fi
xcodebuild -version
df -h / | tail -1
xcrun simctl list runtimes | grep iOS

# Compile first: a mistake in the Swift must not wait for a download.
xcodebuild build-for-testing -project PropGrader.xcodeproj -scheme PropGrader -configuration Debug -destination 'generic/platform=iOS Simulator' \
  -derivedDataPath "$work/Purchases" ARCHS=arm64 ENABLE_DEBUG_DYLIB=NO >"$out/build.log" 2>&1 || {
    grep -E 'error:|FAILED' "$out/build.log" | sort -u | head -60
    echo "::error::The purchase tests do not compile"
    exit 1
}
plan=$(ls "$work"/Purchases/Build/Products/*.xctestrun | head -1)
app="$work/Purchases/Build/Products/Debug-iphonesimulator/PropGrader.app"
cases=$(grep -c 'func test' Tests/PurchaseTests.swift)
echo "$cases cases, $plan"

bad=0
note(){ echo "$1" | tee -a "$out/summary.txt"; }
for ios in $wanted; do
  echo "::group::iOS $ios"
  loaded=no
  phone=$(xcrun simctl list -j | python3 scripts/phone.py version "$ios")
  if [[ -z "$phone" ]]; then
    echo "iOS $ios is not on this machine: downloading"
    xcodebuild -downloadPlatform iOS -buildVersion "$ios" 2>&1 | tr '\r' '\n' | grep -v '%' | tail -15
    loaded=yes
    phone=$(xcrun simctl list -j | python3 scripts/phone.py version "$ios")
  fi
  if [[ -z "$phone" ]]; then
    echo "::endgroup::"
    bad=1
    note "iOS $ios: NOT AVAILABLE on this runner"
    echo "::error::The required iOS $ios simulator is unavailable. No cases ran on this runtime."
    continue
  fi
  read -r kind runtime build <<<"$phone"
  id=$(xcrun simctl create "Purchases $ios" "$kind" "$runtime")
  xcrun simctl boot "$id" && xcrun simctl bootstatus "$id" -b | tail -2
  # A phone started for the first time is slow: iOS 18.6 took 41 s for one web page, iOS 17.4 minutes until the app stood. Warm it up before anything is measured.
  xcrun simctl install "$id" "$app" && xcrun simctl launch "$id" com.propsgrader.ios --open-plans --plans-state=closed
  if [[ "$loaded" == yes ]]; then sleep 90; else sleep 20; fi
  xcrun simctl terminate "$id" com.propsgrader.ios || true
  # The first purchase of a new phone can stay without an answer from the test store. One goes ahead, uncounted; its log is kept.
  xcodebuild test-without-building -xctestrun "$plan" -destination "platform=iOS Simulator,id=$id" -only-testing:PropGraderTests/PurchaseTests/testBuyMonthlyFromThePage \
    -test-timeouts-enabled YES -maximum-test-execution-time-allowance 300 >"$out/ios-$ios-warm.log" 2>&1
  echo "Warm-up purchase on iOS $ios ended with $?"
  ended=0
  for try in 1 2; do
    rm -rf "$work/$ios.xcresult"
    xcodebuild test-without-building -xctestrun "$plan" -destination "platform=iOS Simulator,id=$id" -resultBundlePath "$work/$ios.xcresult" \
      -test-timeouts-enabled YES -maximum-test-execution-time-allowance 600 >"$out/ios-$ios.log" 2>&1
    ended=$?
    # Again only if not one case started: then the runner failed, not a purchase.
    if grep -qE "^Test [Cc]ase .* started" "$out/ios-$ios.log"; then break; fi
    if [[ "$try" == 1 ]]; then
      echo "No case started on iOS $ios, once more"
      cp "$out/ios-$ios.log" "$out/ios-$ios-first.log"
      find ~/Library/Logs/DiagnosticReports -name 'PropGrader*' -mmin -20 -exec cp {} "$out/" \; 2>/dev/null || true
    fi
  done
  xcrun xcresulttool get test-results tests --path "$work/$ios.xcresult" >"$out/ios-$ios.json" 2>/dev/null || true
  grep -E "PURCHASE iOS|error:|^Test Case.*(passed|failed)|Restarting after|TEST EXECUTE" "$out/ios-$ios.log" | cut -c1-600 | tail -70
  # Counted from the result file. In the log a line of the app can run into the same line, and the case behind it is not seen: run 52066101952 said 66 of 78 where all 78 had passed.
  passed= skipped=
  read -r passed skipped <<<"$(python3 scripts/count_cases.py "$out/ios-$ios.json")" || true
  if [[ -z "$passed" ]]; then
    passed=$(grep -cE "^Test [Cc]ase .* passed" "$out/ios-$ios.log")
    skipped=$(grep -cE "^Test [Cc]ase .* skipped" "$out/ios-$ios.log")
  fi
  grep -E "PURCHASE STORE" "$out/ios-$ios.log" | sort | uniq -c
  # The app opened the way a person opens it: it still runs after half a minute, with a page on the screen.
  started=
  xcrun simctl install "$id" "$app" && started=$(xcrun simctl launch --terminate-running-process "$id" com.propsgrader.ios | awk '{print $NF}')
  if [[ "$loaded" == yes ]]; then sleep 60; else sleep 25; fi
  xcrun simctl io "$id" screenshot "$out/open-$ios.png"
  if [[ "${started:-}" =~ ^[0-9]+$ ]] && kill -0 "$started" 2>/dev/null; then echo "iOS $ios: the app is still running"
  else ended=1; note "iOS $ios: THE APP STOPPED after a plain start"; echo "::error::The app stops on iOS $ios"; fi
  # The purchase screen after an attempt without a purchase, with the App Store's own prices.
  xcrun simctl install "$id" "$app" && xcrun simctl launch --terminate-running-process "$id" com.propsgrader.ios --open-plans --plans-state=closed
  if [[ "$loaded" == yes ]]; then sleep 30; else sleep 12; fi
  xcrun simctl io "$id" screenshot "$out/closed-$ios.png"
  xcrun simctl shutdown "$id"; xcrun simctl delete "$id"
  if [[ "$loaded" == yes ]]; then
    disk=$(xcrun simctl runtime list -j | python3 -c 'import json,sys;print(next((k for k,v in json.load(sys.stdin).items() if v.get("build")==sys.argv[1]),""))' "$build")
    if [[ -n "$disk" ]]; then xcrun simctl runtime delete "$disk" || true; fi
  fi
  df -h / | tail -1
  echo "::endgroup::"
  if [[ "$ended" == 0 && "$passed" == "$cases" ]]; then note "iOS $ios ($build): all $passed purchase cases passed"
  elif [[ "$ios" == 27.* && "$ended" == 0 && "$skipped" -le 6 && $((passed+skipped)) == "$cases" ]]; then note "iOS $ios ($build): $passed purchase cases passed, $skipped left out: Apple's test store cannot do them on this version"
  else bad=1; note "iOS $ios ($build): $passed of $cases purchase cases passed"; echo "::error::Purchase cases failed on iOS $ios"; fi
done
echo; cat "$out/summary.txt"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then sed 's/^/- /' "$out/summary.txt" >>"$GITHUB_STEP_SUMMARY"; fi
exit "$bad"
