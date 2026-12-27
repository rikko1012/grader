#!/usr/bin/env bash
# Run the current web client in the iOS app. Local-only test responses, no member cookies.
set -euo pipefail
trap 'echo "::error::Phone UI test failed at line $LINENO"; tail -n 12 "$log" || true' ERR
device=$1
stem=${2:-}
log="$RUNNER_TEMP/mobile-${stem}qa.log"
python3 -B -u scripts/preview.py >"$log" 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null || true; wait "$server" 2>/dev/null || true' EXIT
for _ in {1..240}; do
  if grep -q '^Ready ' "$log"; then break; fi
  kill -0 "$server" 2>/dev/null || { tail -n 12 "$log"; exit 1; }
  sleep .25
done
grep -q '^Ready ' "$log" || { tail -n 15 "$log"; echo "::error::Loopback test service missing"; exit 1; }
echo "Ready for iPhone UI checks"
scenarios=(board nfl card compact lab slips more options cs2 lines)
if [[ -n "$stem" ]]; then scenarios=(board compact slips more options); fi
for mode in "${scenarios[@]}"; do
  echo "Opening $stem$mode"
  xcrun simctl launch --terminate-running-process "$device" com.propsgrader.ios --fixture "--screen=$mode"
  passed=no
  for _ in {1..240}; do
    if grep -q "^PHONE $mode-ready$" "$log"; then passed=yes; break; fi
    if grep -q "^PHONE $mode-failed$" "$log"; then break; fi
    sleep .25
  done
  if [[ "$passed" != yes ]]; then
    xcrun simctl io "$device" screenshot "Review/$stem$mode-failed.png" || true
    tail -n 22 "$log"
    echo "::error::iPhone user path did not reach $mode"
    exit 1
  fi
  grep -q "^PHONE $mode-navigation$" "$log"
  if [[ "$mode" == slips ]]; then grep -q "^PHONE slips-auto$" "$log"; fi
  sleep 1
  xcrun simctl io "$device" screenshot "Review/$stem$mode.png"
  echo "iPhone user path OK $stem$mode"
done
