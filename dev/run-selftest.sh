#!/bin/bash
# Launches the dev client with the self-test enabled, waits for its result line (or a failure),
# then kills the game. Usage: run-selftest.sh <log file>
LOG="$1"
PROJECT=$(cd "$(dirname "$0")/.." && pwd)
GAME_PATTERN="fabric.dli.config=$PROJECT"
cd "$PROJECT" || exit 2
./gradlew runClient -PprcSelfTest --console=plain > "$LOG" 2>&1 &
GP=$!
result=TIMEOUT
deadline=$((SECONDS + 300))
while [ $SECONDS -lt $deadline ]; do
  if grep -qE "self-test (finished|FAILED)" "$LOG"; then result=FOUND; break; fi
  if grep -qE "BUILD FAILED|BUILD SUCCESSFUL|Game crashed!|Crash report saved to" "$LOG"; then result=ENDED; break; fi
  if ! kill -0 $GP 2>/dev/null; then result=GRADLE_EXITED; break; fi
  sleep 1
done
echo "result=$result after ${SECONDS}s"
[ "$result" = FOUND ] && sleep 2
pkill -TERM -f "$GAME_PATTERN"
for i in $(seq 1 15); do pgrep -f "$GAME_PATTERN" > /dev/null || break; sleep 1; done
pkill -KILL -f "$GAME_PATTERN"
for i in $(seq 1 30); do kill -0 $GP 2>/dev/null || break; sleep 1; done
kill -0 $GP 2>/dev/null && { echo "gradle still running, killing"; kill -TERM $GP; }
echo "remaining game processes:"; pgrep -af "$GAME_PATTERN" | cut -c1-150 || echo "(none)"
