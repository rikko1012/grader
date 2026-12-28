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
# Minutes at most, from the logs of 70 phones up to Dec 27. A phone of this machine stood after 4 at the latest, a downloaded iOS 18.6 after 10 to
# 21, also where every case passed. The warm-up took up to 11 on iOS 27 and 15 on 18.6 in good runs; one hung for 105.
boot_here=6 boot_loaded=25 warm_most=15 run_most=75
# The child command logs to a file. Keep a safe, separate live signal so that
# a lost Mac and a failed assertion can be told apart, even before upload.
exec 3>&1
stage=""
progress(){
  [[ "${ios:-}" == 27.0 ]] || return 0
  local counts=""
  if [[ "$stage" == cases && -f "$out/ios-$ios.log" ]]; then
    counts=$(awk '/^Test Case .* started\./{a++} /^Test Case .* (passed|failed|skipped) /{b++} END{print "started",a+0,"finished",b+0}' "$out/ios-$ios.log")
  fi
  echo "iOS $ios: $stage $1 $counts" >&3
}
# Runs a command for so many minutes at most and gives its result, or 124 if it was cut off. macOS has no `timeout`.
limit(){
  local end=$((SECONDS+$1*60)) job sign n since=$SECONDS tick=$((SECONDS+120))
  shift
  "$@" &
  job=$!
  while kill -0 "$job" 2>/dev/null; do
    if (( SECONDS>=tick )); then
      progress "$((SECONDS-since))s"
      tick=$((SECONDS+120))
    fi
    if (( SECONDS>=end )); then
      for sign in INT TERM KILL; do          # asked first: then xcodebuild may still write down what it has
        kill -"$sign" "$job" 2>/dev/null
        for n in {1..20}; do kill -0 "$job" 2>/dev/null || break 2; sleep 1; done
      done
      if kill -0 "$job" 2>/dev/null; then
        progress "child failed to stop after KILL"
        # Never wait indefinitely on an unresponsive simulator or run
        # another test over it. Fail this host with its partial evidence.
        exit 124
      fi
      wait "$job" 2>/dev/null
      return 124
    fi
    sleep 1
  done
  wait "$job"
}
boot(){
  stage=boot
  progress "starting"
  limit "$boot_most" xcrun simctl bootstatus "$id" -b >"$work/boot.log" 2>&1
  local ended=$?
  progress "exit $ended"
  tail -2 "$work/boot.log"
  return "$ended"
}
# Some runtimes offer more than one screen. Keep the primary image in
# those runs too. A missing capture is an explicit test failure.
capture(){
  if ! xcrun simctl io "$id" screenshot "$1"; then
    xcrun simctl io "$id" screenshot --display=1 "$1" || return 1
  fi
  [[ -s "$1" ]]
}
remove(){ limit 5 xcrun simctl shutdown "$id"; limit 5 xcrun simctl delete "$id"; }
unload(){
  local disk
  if [[ "$loaded" == no ]]; then return; fi
  disk=$(xcrun simctl runtime list -j | python3 -c 'import json,sys;print(next((k for k,v in json.load(sys.stdin).items() if v.get("build")==sys.argv[1]),""))' "$build")
  if [[ -n "$disk" ]]; then xcrun simctl runtime delete "$disk" || true; fi
}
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
  if [[ "$loaded" == yes ]]; then boot_most=$boot_loaded; else boot_most=$boot_here; fi
  # A sick phone is thrown away once. "Data Migration Failed" is no sign of one where the version was downloaded: most phones of iOS 18.6 say it.
  for turn in 1 2; do
    id=$(xcrun simctl create "Purchases $ios" "$kind" "$runtime")
    sick=
    boot
    if [[ $? == 124 ]]; then sick="not up after $boot_most min"
    elif grep -q "Data Migration Failed" "$work/boot.log"; then
      if [[ "$loaded" == yes ]]; then note "iOS $ios: the phone started with Data Migration Failed, kept"; else sick="Data Migration Failed"; fi
    fi
    if [[ -z "$sick" ]]; then break; fi
    if [[ "$turn" == 1 ]]; then note "iOS $ios: sick phone ($sick), deleted, a new one made"; remove
    else note "iOS $ios: the new phone as well ($sick)"; fi
  done
  if [[ "$sick" == "not up"* ]]; then
    echo "::endgroup::"
    bad=1
    note "iOS $ios ($build): NO PHONE STARTED, no cases ran"
    echo "::error::No phone with iOS $ios starts on this machine"
    remove
    unload
    continue
  fi
  # A phone started for the first time is slow: iOS 18.6 took 41 s for one web page, iOS 17.4 minutes until the app stood. Warm it up before anything is measured.
  xcrun simctl install "$id" "$app" && xcrun simctl launch "$id" com.propsgrader.ios --open-plans --plans-state=closed
  if [[ "$loaded" == yes ]]; then sleep 90; else sleep 20; fi
  xcrun simctl terminate "$id" com.propsgrader.ios || true
  # The first purchase of a new phone can stay without an answer from the test store. One goes ahead, uncounted; its log is kept.
  # Allow a cold iOS 27.0 host to finish Xcode's first launch and
  # teardown before asking simctl for a restart. The 128 measured cases
  # keep the same commands, checks, allowances and elapsed time limit.
  preflight=$warm_most
  if [[ "$ios" == 27.0 ]]; then preflight=24; fi
  stage=warm-up
  progress "starting"
  limit "$preflight" xcodebuild test-without-building -xctestrun "$plan" -destination "platform=iOS Simulator,id=$id" -only-testing:PropGraderTests/PurchaseTests/testBuyMonthlyFromThePage \
    -test-timeouts-enabled YES -maximum-test-execution-time-allowance 600 >"$out/ios-$ios-warm.log" 2>&1
  ended=$?
  echo "Warm-up purchase on iOS $ios ended with $ended"
  if [[ "$ended" == 124 ]]; then
    note "iOS $ios: the warm-up purchase was cut off after $preflight min, phone started anew"
    stage=restart
    progress "stopping first launch"
    limit 5 xcrun simctl shutdown "$id"
    stopped=$?
    progress "shutdown exit $stopped"
    boot
    rebooted=$?
    if [[ "$ios" == 27.0 && "$rebooted" != 0 ]]; then
      note "iOS $ios: no working simulator after warm-up. No measured cases ran."
      echo "::error::iOS $ios failed to restart. Check simulator setup before running purchases."
      exit 1
    fi
  fi
  ended=0 cut=no
  for try in 1 2; do
    stage=cases
    progress "launch $try"
    rm -rf "$work/$ios.xcresult"
    limit "$run_most" xcodebuild test-without-building -xctestrun "$plan" -destination "platform=iOS Simulator,id=$id" -resultBundlePath "$work/$ios.xcresult" \
      -test-timeouts-enabled YES -maximum-test-execution-time-allowance 600 >"$out/ios-$ios.log" 2>&1
    ended=$?
    progress "command exit $ended"
    # Cut off is red, and it is not run again by itself. The picture shows where it stood.
    if [[ "$ended" == 124 ]]; then
      cut=yes
      limit 2 xcrun simctl io "$id" screenshot "$out/cut-$ios.png"
      break
    fi
    # Again only if not one case started: then the runner failed, not a purchase.
    if grep -qE "^Test [Cc]ase .* started" "$out/ios-$ios.log"; then break; fi
    if [[ "$try" == 1 ]]; then
      echo "No case started on iOS $ios, once more"
      cp "$out/ios-$ios.log" "$out/ios-$ios-first.log"
      find ~/Library/Logs/DiagnosticReports -name 'PropGrader*' -mmin -20 -exec cp {} "$out/" \; 2>/dev/null || true
    fi
  done
  stage=evidence
  progress "reading Xcode results"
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
  # Not after a run that was cut off: nothing on that phone can be trusted to come back.
  if [[ "$cut" == no ]]; then
    # The app opened the way a person opens it: it still runs after half a minute, with a page on the screen.
    started=
    xcrun simctl install "$id" "$app" && started=$(xcrun simctl launch --terminate-running-process "$id" com.propsgrader.ios | awk '{print $NF}')
    if [[ "$loaded" == yes ]]; then sleep 60; else sleep 25; fi
    capture "$out/open-$ios.png" || { bad=1; note "iOS $ios: missing open checkout screenshot"; }
    if [[ "${started:-}" =~ ^[0-9]+$ ]] && kill -0 "$started" 2>/dev/null; then echo "iOS $ios: the app is still running"
    else ended=1; note "iOS $ios: THE APP STOPPED after a plain start"; echo "::error::The app stops on iOS $ios"; fi
    # The purchase screen after an attempt without a purchase, with the App Store's own prices.
    xcrun simctl install "$id" "$app" && xcrun simctl launch --terminate-running-process "$id" com.propsgrader.ios --open-plans --plans-state=closed
    if [[ "$loaded" == yes ]]; then sleep 30; else sleep 12; fi
    capture "$out/closed-$ios.png" || { bad=1; note "iOS $ios: missing closed checkout screenshot"; }
  fi
  stage=cleanup
  progress "captured test results"
  remove
  unload
  df -h / | tail -1
  echo "::endgroup::"
  if [[ "$cut" == yes ]]; then bad=1; note "iOS $ios ($build): CUT OFF after $run_most min, $passed of $cases purchase cases had passed"; echo "::error::The purchase cases on iOS $ios were cut off"
  elif [[ "$ended" == 0 && "$passed" == "$cases" ]]; then note "iOS $ios ($build): all $passed purchase cases passed"
  elif [[ "$ios" == 27.* && "$ended" == 0 && "$skipped" -le 6 && $((passed+skipped)) == "$cases" ]]; then note "iOS $ios ($build): $passed purchase cases passed, $skipped left out: Apple's test store cannot do them on this version"
  else bad=1; note "iOS $ios ($build): $passed of $cases purchase cases passed"; echo "::error::Purchase cases failed on iOS $ios"; fi
done
echo; cat "$out/summary.txt"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then sed 's/^/- /' "$out/summary.txt" >>"$GITHUB_STEP_SUMMARY"; fi
exit "$bad"
