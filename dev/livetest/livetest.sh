#!/bin/bash
# Live test against a real Paper 1.8.8 server in Docker. See dev/livetest/README.md.
#
# Usage: dev/livetest/livetest.sh MODE [extra Gradle args...]
#   interactive  you play; ends when "$WORK/stop" exists (touch it) or after 15 minutes
#   bot-hits     the bot hits the recorded player 2x standing, 3x sprinting (bot sends C0B)
#   combat       the dev client's CombatDriver hits the bot (-PprcCombatTarget=PrcBot)
#   lifecycle    the dev client's LifecycleDriver runs /prc commands and keys (-PprcLifecycleTest)
#                e.g. HOLD=40 livetest.sh lifecycle -PprcRotateBytes=30000  (tests rotation)
#   auto         the dev client's AutoDriver runs /prc auto enable, /prc auto run $AUTO_RUN against
#                the bot (via ClientCommandHandler), then /prc auto disable (-PprcAutoTest);
#                check with checks/check_auto.py
#
# Environment: PAPER_JAR (default ~/Downloads/paper-1.8.8-445.jar), WORK (default
# <project>/build/livetest), HOLD (seconds to stay connected after a driver finished, default 3),
# KEEP_IMAGE=1 to keep the eclipse-temurin:8-jre image (it is removed by default: we pulled it),
# AUTO_RUN (run arguments of mode auto, default "6 12 aim=lock sprint=reset start=20"),
# BOT_KEEP_DISTANCE (mode auto: the bot backs off to stay this far from the player, default 3.0).
# Client log: $WORK/client.log; server log: $WORK/server/server.log; bot log: $WORK/bot.log.
set -u
MODE="${1:?mode: interactive | bot-hits | combat | lifecycle | auto}"; shift
HERE=$(cd "$(dirname "$0")" && pwd)
PROJECT=$(cd "$HERE/../.." && pwd)
WORK="${WORK:-$PROJECT/build/livetest}"
S="$WORK/server"
LOG="$WORK/client.log"
PAPER_JAR="${PAPER_JAR:-$HOME/Downloads/paper-1.8.8-445.jar}"
IMAGE=eclipse-temurin:8-jre
CONTAINER=prc-test-server
PORT=25599
GAME_PATTERN="fabric.dli.config=$PROJECT"
export BOT_GO_FILE="$WORK/bot-go"

console() { echo "$*" > "$S/in"; echo "console: $*"; }
wait_for() { for _ in $(seq 1 "$3"); do grep -qE "$2" "$1" 2>/dev/null && return 0; sleep 1; done; return 1; }

case "$MODE" in
  interactive|bot-hits) GRADLE_EXTRA=() ;;
  combat) GRADLE_EXTRA=(-PprcCombatTarget=PrcBot) ;;
  lifecycle) GRADLE_EXTRA=(-PprcLifecycleTest) ;;
  auto) GRADLE_EXTRA=("-PprcAutoTest=${AUTO_RUN:-6 12 aim=lock sprint=reset start=20}") ;;
  *) echo "unknown mode $MODE"; exit 2 ;;
esac

cleanup() {
  pkill -f "$HERE/bot.py" 2>/dev/null
  pkill -TERM -f "$GAME_PATTERN"
  for _ in $(seq 1 15); do pgrep -f "$GAME_PATTERN" > /dev/null || break; sleep 1; done
  pkill -KILL -f "$GAME_PATTERN"
  [ -n "${GP:-}" ] && for _ in $(seq 1 30); do kill -0 "$GP" 2>/dev/null || break; sleep 1; done
  [ -n "${GP:-}" ] && kill -0 "$GP" 2>/dev/null && kill -TERM "$GP"
  docker rm -f "$CONTAINER" > /dev/null 2>&1
  if [ "${KEEP_IMAGE:-0}" != 1 ]; then docker rmi "$IMAGE" > /dev/null 2>&1 && echo "image removed"; fi
  echo "container removed; remaining game processes:"
  pgrep -af "$GAME_PATTERN" | cut -c1-120 || echo "(none)"
  echo "SESSION OVER"
}
trap cleanup EXIT

[ -f "$PAPER_JAR" ] || { echo "Paper 1.8.8 jar not found: $PAPER_JAR"; exit 2; }
# eula.txt is not in the repository: everyone running the server must agree to the Minecraft
# EULA (https://aka.ms/MinecraftEULA) themselves.
grep -qs '^eula=true' "$HERE/server-template/eula.txt" "$S/eula.txt" || {
  echo "Read the Minecraft EULA (https://aka.ms/MinecraftEULA). If you agree, run:"
  echo "  echo eula=true > $HERE/server-template/eula.txt"
  exit 2; }
pgrep -f "$GAME_PATTERN" > /dev/null && { echo "a dev client is already running"; exit 2; }
mkdir -p "$S"
cp -n "$HERE/server-template/"* "$S/"
cp -n "$PAPER_JAR" "$S/paper.jar"
rm -f "$S/in" "$S/server.log" "$BOT_GO_FILE" "$WORK/stop" "$WORK/bot.log"
mkfifo "$S/in"

docker pull -q "$IMAGE" > /dev/null
docker run -d --name "$CONTAINER" --user "$(id -u):$(id -g)" -e HOME=/data -w /data \
  -v "$S":/data -p 127.0.0.1:$PORT:25565 "$IMAGE" \
  sh -c 'tail -f /data/in | java -Xmx1G -jar paper.jar nogui > /data/server.log 2>&1' > /dev/null
wait_for "$S/server.log" 'Done \(' 120 || { echo "server did not start"; exit 1; }
echo "server ready"

cd "$PROJECT" || exit 2
"$PROJECT/dev/wait-ide-idle.sh" > /dev/null
./gradlew runClient --console=plain "${GRADLE_EXTRA[@]}" "$@" \
  --args="--server 127.0.0.1 --port $PORT" > "$LOG" 2>&1 &
GP=$!
wait_for "$LOG" "recording started" 240 && wait_for "$S/server.log" "logged in with entity id" 60 \
  || { echo "client did not connect (see $LOG)"; exit 1; }
NAME=$(grep -oE '[A-Za-z0-9_]+\[[^]]*\] logged in with entity id' "$S/server.log" | head -1 | cut -d"[" -f1)
echo "player: $NAME"
# Bring the player to the test spot first: a saved position from an earlier session can be far
# from the bot's spawn, and the bot only reports ready once it has seen the player.
console "tp $NAME 0 4 0"
sleep 4
# Mode auto: a sprint reset presses forward for two ticks per click, which carries the attacker
# about half a block toward the bot each time; the bot backs off to stay 3 blocks away.
[ "$MODE" = auto ] && export BOT_KEEP_DISTANCE="${BOT_KEEP_DISTANCE:-3.0}"
python3 "$HERE/bot.py" 127.0.0.1 $PORT PrcBot "$NAME" > "$WORK/bot.log" 2>&1 &
wait_for "$WORK/bot.log" "bot: ready" 30 || { echo "bot not ready"; cat "$WORK/bot.log"; exit 1; }
console "tp $NAME 0 4 0"
console "tp PrcBot 3 4 0"
console "give $NAME diamond_sword 1"
console "effect PrcBot 11 100000 4 true"
console "time set day"
[ "$MODE" = interactive ] && { console "give $NAME bow 1"; console "give $NAME arrow 16"; }
[ "$MODE" = bot-hits ] && { console "tp PrcBot 2 4 0"; sleep 3; touch "$BOT_GO_FILE"; }
echo "READY ($MODE)"

case "$MODE" in
  interactive)
    for _ in $(seq 1 900); do [ -e "$WORK/stop" ] && break; sleep 1; done ;;
  bot-hits)
    wait_for "$WORK/bot.log" "bot: script done" 60 || echo "BOT SCRIPT DID NOT FINISH"; sleep 2 ;;
  combat|lifecycle|auto)
    wait_for "$LOG" "$MODE self-test finished" 300 && grep -E "$MODE self-test finished" "$LOG" \
      || echo "DRIVER DID NOT FINISH"
    sleep "${HOLD:-3}" ;;
esac

if pgrep -f "$GAME_PATTERN" > /dev/null; then
  console "kick PrcBot done"
  console "kick $NAME session done"
  wait_for "$LOG" "recording stopped: .*\(disconnect\)" 30 && echo "recording stopped (disconnect)" \
    || echo "NO DISCONNECT STOP LINE"
fi
grep -E '\[PhysicsRecorder\] recording (started|stopped)' "$LOG" | sed 's/.*recording/recording/' | cut -c1-200
if [ "$MODE" = auto ]; then
  grep -E '\[PhysicsRecorder\] (auto:|automated run|Automated run)' "$LOG" | sed 's/.*\[PhysicsRecorder\] //' | cut -c1-240
  PYTHONPATH="$PROJECT/tools" python3 "$HERE/checks/check_auto.py" || echo "AUTO CHECK DID NOT PASS"
fi
