#!/bin/bash
# Waits until the IDE's Gradle daemons (cwd = project) use < 5% CPU for 8 consecutive 2 s samples.
# Starts with a 10 s grace period so that an IDE auto-sync can begin. Gives up after 180 s.
PROJECT=$(cd "$(dirname "$0")/.." && pwd)
sleep 10
calm=0
while [ $SECONDS -lt 180 ]; do
  busy=0
  for p in $(pgrep -f 'org.gradle.launcher.daemon.bootstrap.[G]radleDaemon'); do
    [ "$(readlink /proc/$p/cwd)" = "$PROJECT" ] || continue
    cpu=$(top -b -n 2 -d 1 -p $p | awk -v p=$p '$1==p {c=$9} END {print int(c)}')
    [ "${cpu:-0}" -ge 5 ] && busy=1
  done
  if [ $busy -eq 0 ]; then calm=$((calm + 1)); else calm=0; fi
  [ $calm -ge 8 ] && { echo "IDE daemons idle after ${SECONDS}s"; exit 0; }
  sleep 1
done
echo "gave up after ${SECONDS}s"; exit 1
