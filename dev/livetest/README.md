# Live tests

`livetest.sh` runs the dev client (`./gradlew runClient`) against a real Paper 1.8.8 server in
Docker, with a scripted second player (`bot.py`), and removes the container (and, by default, the
`eclipse-temurin:8-jre` image it pulled) when it ends. Recordings land in
`run/physicsrecorder/recordings/`; logs in `build/livetest/` (`client.log`, `bot.log`,
`server/server.log`).

Requirements: Docker; the Paper 1.8.8 jar at `~/Downloads/paper-1.8.8-445.jar` (or `PAPER_JAR=...`);
Python 3.10 with numpy for the checks. Only one dev client at a time; no other Gradle run in
parallel (the script waits for the IDE's Gradle daemons to go idle first).

| Command | What happens | Then check with |
|---|---|---|
| `dev/livetest/livetest.sh interactive` | You play (window opens, you are at 0 4 0 with sword, bow, arrows, PrcBot 3 blocks east with Resistance V). `touch build/livetest/stop` ends it (or 15 min). | `check_inputs.py`, `check_sprint.py`, `check_combat.py` |
| `dev/livetest/livetest.sh bot-hits` | The bot hits you 2x standing, 3x sprinting (it sends `C0B START_SPRINTING` before each). | compare each own `S12` with `analysis/reference/spigot_1_8_8` (all 5 matched on 2026-12-12) |
| `dev/livetest/livetest.sh combat` | `selftest/CombatDriver` makes the dev client hit the bot: 3 standing, 3 sprint, a miss + cooldown-blocked click, right clicks. | `check_combat.py` |
| `dev/livetest/livetest.sh lifecycle` | `selftest/LifecycleDriver` runs `/prc status/mark/scenario/stop/start`, the toggle key twice, `/prc everything on/off`; logs `UNEXPECTED` on a wrong state. | `prcdump.py FILE --summary` on each file |
| `dev/livetest/livetest.sh auto` | `selftest/AutoDriver` runs `/prc auto enable`, `/prc auto run 6 12 aim=lock sprint=reset start=20` (or `AUTO_RUN=...`) against the bot, then `/prc auto disable`. The bot backs off to stay 3 blocks away (`BOT_KEEP_DISTANCE`): each sprint reset presses forward for two ticks, which carries the attacker about half a block forward. | `check_auto.py` (run by the script): N `CLICK`s C ticks apart, the `AUTO_INPUT` sequence, `C0B STOP`/`START` before each `C02`, lock aim |
| `HOLD=40 dev/livetest/livetest.sh lifecycle -PprcRotateBytes=30000` | as above, then stays 40 s connected with a 30 kB rotation limit (a new file every ~10 s). | each file: clean END "rotated", next starts with TICK_START, SESSION_INFO, SELF_INFO, WORLD, ENTITY_JOIN |

Checks: `PYTHONPATH=tools python3 dev/livetest/checks/<check>.py [FILE.prc]` (default: newest
recording).

Bot (`bot.py`, minimal protocol-47 client, offline mode): answers keep-alives and teleports, sends a
position packet every tick at a fixed spot (so knockback never moves it), respawns when killed, and
attacks only once `$BOT_GO_FILE` exists. The test server allows flight because the bot was kicked
for "floating" right after a teleport.

The dev drivers are inert unless their system property is set **and** the game runs deobfuscated
(`Launch.blackboard["fml.deobfuscatedEnvironment"]`). Gradle properties: `-PprcSelfTest` (main-menu
self-test, also `dev/run-selftest.sh LOG`), `-PprcCombatTarget=<name>`, `-PprcLifecycleTest`,
`-PprcRotateBytes=<n>`, `-PprcAutoTest="<run arguments>"`.
