# PhysicsRecorder

PhysicsRecorder is a client-side Forge mod for Minecraft 1.8.9 that records what is needed to
reconstruct a PvP exchange from the recording player's point of view. Per tick it stores the
inputs, the client physics state and the clicks and attacks. It also stores every relevant packet
in both directions, in exact causal order across threads. The data goes to compact `.prc` files,
written off the game thread, so frame times are not affected.

The repository also contains Python tools:

- `prcdump` decodes and filters a recording.
- `prcpair` pairs the recordings of both players of a fight (or analyses one alone).
- `prcfit` fits the server's knockback formula to the paired hits and reports how well it
  reproduces them.

File format: `docs/FORMAT.md`. Pairing output: `docs/PAIR_FORMAT.md`. Collecting data for a
knockback fit: `docs/FIELD_TEST.md`.

## Requirements

- Minecraft 1.8.9 with Forge 11.15.1.2318 (for playing).
- Java 8 for building and running the mod (Gradle uses a Java 8 toolchain).
- Python 3.10 or newer for the tools. `prcdump` runs on the standard library alone. `prcfit`, the
  pandas helpers and parquet output need extra packages (numpy, scipy, pandas, pyarrow). Create a venv:

  ```
  python3 -m venv tools/.venv
  tools/.venv/bin/pip install -r tools/requirements-analysis.txt   # numpy, scipy, pandas, pyarrow
  ```

  The commands below use `tools/.venv/bin/python`; without the venv use `python3` (the analysis tools then run with reduced functionality or refuse).

## Build and install

```
./gradlew build
```

The finished (remapped, Mixin included) mod jar is `build/libs/physicsrecorder-1.0-SNAPSHOT.jar`.
Copy it into the `mods` folder of a Forge 1.8.9 profile. Do not run two Gradle builds at once.
`./gradlew runClient` starts a development client (game directory `run/`).

The mod works on both clients of a fight; for pairing (below) both players need it.

## Using it in game

Recording is automatic. When a connection to a server reaches the play state, a recording starts
with the first packet (`S01 JoinGame`) and ends when the connection closes. There is one file per
connection. Singleplayer and LAN hosting are not recorded.

Recordings are written to `<game dir>/physicsrecorder/recordings/<yyyy-MM-dd_HH-mm-ss>_<host>.prc`.
When a file reaches `rotateMegabytes` (default 512, 0 = never) the recording continues in a new
file on the same connection. This happens at a tick boundary, so every file ends after a
complete tick. The new file's header carries `previousRecordingId`, which names the file before it.

### Commands

`/prc start`, `/prc stop`, `/prc status`:
start and stop a recording by hand. Stops take effect at the end of the current tick.

`/prc mark <text>`:
inserts a `MARKER` record.

`/prc scenario <name>`:
inserts a `SCENARIO` label. Every hit until the next label belongs to that scenario. Use it for the
test protocol below.

`/prc everything on|off`:
record packets that the policy would drop (debugging; large files; chat still follows `recordChat`).

`/prc auto enable|disable|run ...|stop`:
automated attacker inputs, see the next section.

Tab completion works for the subcommands.

### Keybinds and HUD

Two keybinds exist in the category "PhysicsRecorder": "Toggle recording" and "Insert marker".
Both are unbound by default; set them in the controls menu.

The HUD (a text overlay, drawn every frame, not only with F3) shows a line like `REC 00:12:31  q=12  drop=0  4.2 MB`.
The line reads `ERR` and is red when the recording stopped on an error. During an automated run
it shows `AUTO n/count`.

### Automated attacker inputs (off by default)

The mod can perform the attacker's clicks, aim and sprint at a fixed tick cadence so that test
hits are repeatable. This is meant for cooperative test sessions on your own server, or on
servers whose operator permits automated input. It can look like a click or aim bot to an anti-cheat
or to other players, so check the rules first (see "Server rules" below). It is disabled by
default.

- `autoInput=false` (default): nothing of it is registered and `/prc auto run` refuses. The first
  `/prc auto enable` prints a notice in chat. `enable`/`disable` write the config.
- `/prc auto run <count> <cadenceTicks> [aim=keep|lock|offset:<deg>] [sprint=off|hold|reset] [start=<ticks>]`
  starts one run: `count` left clicks, `cadenceTicks` client ticks apart, after `start` ticks
  (default 20).
  - Clicks go through the vanilla input path; the mod never builds or sends packets itself and
    never attacks anything the crosshair is not on.
  - `aim=lock` faces the nearest tracked player and ignores the mouse while the run lasts;
    `offset:<deg>` adds a fixed yaw offset; `keep` leaves the camera alone.
  - `sprint=reset` releases and presses forward and sprint again shortly before each click, so
    every hit is a fresh sprint hit (needs `cadenceTicks >= 4`; each click drifts the attacker about
    half a block toward the partner, so the partner has to back off or the run has to be short).
    `hold` holds the sprint key, `off` keeps sprint released.
- A run ends after `count` clicks, on `/prc auto stop`, when a GUI screen opens, when the partner
  is lost (lock), on death, a world change or a disconnect. Every key it held is released. A run
  never survives a restart. Every synthetic press, aim change and the start/end are written as
  `AUTO_INPUT` records.
- Only attacker inputs are automated: no movement toward a target, no strafing, no reactions.

### Configuration

`config/physicsrecorder.cfg` (Forge configuration; invalid values fall back to the default with a
warning).

| Key | Default | Meaning |
|---|---|---|
| `autoStart` | true | start recording when a connection reaches the play state |
| `compress` | true | zlib-compress the body of new recordings |
| `rotateMegabytes` | 512 | rotate to a new file at this size; 0 = never |
| `autoInput` | false | allow `/prc auto run` |
| `recordEverything` | false | keep packets the policy drops (also `/prc everything`) |
| `recordChat` | false | record the text of chat, tab-complete and sign packets |
| `recordMobs` | false | record mob spawns and track mobs like players |
| `perFrameLook` | true | one `LOOK_DELTA` per frame in which the mouse turned the player |
| `snapshotRadius` | 16.0 | blocks within which other players and projectiles are recorded every tick |
| `snapshotMaxPlayers` | 8 | most other players recorded per tick (nearest first) |
| `sounds` | hurt, die, bow sounds | sound names of `S29` packets that are kept (trailing `*` matches a prefix) |
| `maxPacketBytes` | 65536 | kept bytes of a packet without its own limit |
| `playerListBytes` | 1048576 | kept bytes of an `S38` packet |
| `customPayloadBytes` | 64 | kept bytes of custom payloads other than `MC|Brand`, `MC|ItemName` |
| `chatBytes` | 512 | kept bytes of chat with `recordChat` |

### Server rules

With default settings the mod never sends a packet or changes any input; it only observes. Some
servers still ban by mod list or client modification, so check the rules of a server before using it
there. The automated inputs must only be used where they are permitted.

## File format

`.prc` files hold a JSON header followed by length-prefixed records (ticks, frames, player state,
clicks, attacks, packets, apply markers, clocks, ...), optionally zlib-compressed. The complete
specification, which is the contract between the Java writer and the Python readers, is
`docs/FORMAT.md`. Files from a crash or a killed game are readable; the reader tolerates truncation.

## Tools

All tools live in `tools/` and are run from the repository root.

### prcdump: decode and filter

```
tools/.venv/bin/python tools/prcdump.py FILE.prc --summary          # what is in the file
tools/.venv/bin/python tools/prcdump.py FILE.prc --header           # header JSON
tools/.venv/bin/python tools/prcdump.py FILE.prc --schema           # field layout of every record and packet
```

Frames as NDJSON (default), `--format table` or `--format csv`. Filters:
`--types NAME,...` (record types, case-insensitive, or ids like `0x30`), `--seq A-B`,
`--tick A-B`, `--time A-B` (seconds), `--entity ID|self`, `--entity-name NAME`.

```
# own velocity packets and when each was applied
prcdump.py FILE.prc --packets S12 --with-apply
# attacks sent, and the server corrections, plus the player state per tick
prcdump.py FILE.prc --packets C02,S08 --types PLAYER_PRE,PLAYER_POST --format table
# whole categories: movement, velocity, combat, state, clock, lifecycle, misc
prcdump.py FILE.prc --packets combat,velocity --no-payload
# everything that concerns one player
prcdump.py FILE.prc --entity-name Steve --time 10-20 --format table
# one flat table of one record type, for a spreadsheet
prcdump.py FILE.prc --types PLAYER_PRE --format csv --out pre.csv
# one parquet file per record type (needs pandas and pyarrow)
prcdump.py FILE.prc --parquet out_dir/
# causal chains
prcdump.py FILE.prc --causal --format table
prcdump.py FILE.prc --causal --attack 3        # just attack chain 3
prcdump.py FILE.prc --causal --hit 1           # just own-S12 chain 1
```

`--causal` prints, per attack, CLICK -> C0A -> ATTACK -> C02 -> ATTACK_RESULT -> the target's hurt
and movement -> your own sprint-reset echo. Per own `S12` it prints the receive, apply, next
`PLAYER_PRE` motion (equal to the S12 value / 8000) and the following corrections. `--raw-hex`
adds the raw bytes. A packet that cannot be decoded shows `_error` inside `data`.

### prcpair: pair two recordings

```
tools/.venv/bin/python tools/prcpair.py A.prc B.prc --out pair.json --report
tools/.venv/bin/python tools/prcpair.py A.prc --out pair_single.json --report   # single-file mode
```

Both files must come from the same server session. The tool aligns the two clocks on shared
events (`S03` world time, `S32`, hurt events, burst boundaries), matches each attack to the
victim's `S12` and writes `pair.json` (format: `docs/PAIR_FORMAT.md`). `--report` prints the
alignment quality and the match table. Other options: `--window` (matching window in server ticks,
default 10), `--rtt-a/--rtt-b MS` to give a ping, `--force` to pair even if the session check
fails, `--no-streams` to leave out the movement tables. The round trip is taken from `S38` pings
and calibrated from the matches, because the client cannot time keep-alives.

### prcfit: fit the knockback formula

```
# check the toolkit itself (levels 1 and 2 of the accuracy plan); --quick for small data sets
tools/.venv/bin/python tools/prcfit.py --selftest --quick
# what do the data cover, which terms cannot be separated?
tools/.venv/bin/python tools/prcfit.py pair.json --coverage
# fit all tiers (1 vanilla family, 2 regimes, 3 sparse term search); a later tier runs only if
# the earlier ones do not reproduce the held-out hits
tools/.venv/bin/python tools/prcfit.py pair.json --tier all --report out/
# the formula as symbolic text
tools/.venv/bin/python tools/prcfit.py pair.json --symbolic
# score a hand-written formula (a reference module name or FILE.py with apply(hit, params)/DEFAULTS)
tools/.venv/bin/python tools/prcfit.py pair.json --candidate spigot_1_8_8
tools/.venv/bin/python tools/prcfit.py pair.json --candidate my_formula.py
```

Other options: `--tier 1,2`, `--scenario NAME,...` / `--holdout NAME,...` (fit per scenario, hold
scenarios out), `--source` (melee only for now), `--hits-out hits.csv|parquet` (the hit table),
`--include-degraded` (also fit single-file rows), `--bootstrap`, `--cv`, `--seed`, `--grid`
(degradation grid, slow), `--reference NAME,... --levels 1,2` (accuracy rows for reference
modules). `--report DIR` writes `report.txt`, `result.json` and `hits_predicted.csv`.

"Exact" means all three `S12` integers (1/8000 block per tick) are reproduced. The report
shows train, held-out and prior rates, the fitted structure with constants and intervals, and the
patterns left in the residuals when no tier succeeds.

### pandas helpers

```python
import sys; sys.path.insert(0, "tools")
from analysis import frames
t = frames.ticks("a.prc")                      # one row per client tick
p = frames.packets("a.prc", ids=["S12", "C02"])  # decoded NET_RX / NET_TX
o = frames.other_players("a.prc")
r = frames.records("a.prc", "CLICK")           # any record type
f = frames.frames("a.prc")                     # render frames
```

Raw integers stay integers; flag fields get one boolean column per bit; nested fields are
flattened with `_`. Needs pandas (venv).

## Test protocol (how to collect data for a fit)

A formula cannot be recovered from a free fight. Use controlled sessions (PLAN section 16.10):
two cooperating players (two clients), flat ground, one input changed at a time, labelled with
`/prc scenario <name>`. Each scenario needs about 20 to 30 hits. Repeat each scenario once with
attacker and victim swapped. Suggested scenarios:

1. standing, no sprint, fist, 2 blocks apart (base constants);
2. several distances and heights;
3. attacker looking away by fixed offsets;
4. fresh sprint hit, victim still;
5. sprint hit followed by a second hit without re-sprinting, and with a w-tap;
6. Knockback I and II, with and without sprint;
7. victim jumping in place;
8. victim walking toward, away from and sideways;
9. hit intervals of 2 to 14 ticks;
10. repeated hits on an airborne victim;
11. rod, snowball, egg, arrow followed by a melee hit;
12. blocking and sneaking victim;
13. wall, ice, slime, water, web;
14. speed, slowness, jump boost, knockback-resistant armour;
15. a free fight, for validation only.

Step-by-step instructions (setup, every scenario, collecting and analysing the files): `docs/FIELD_TEST.md`.

Run `prcfit.py --coverage` before fitting. Automated attacker inputs (`/prc auto run`) make
click timing, aim and sprint repeatable to the tick where that is allowed. Do not rely on a
partner that stays still after being hit; the automated run drifts toward it.

## What accuracy to expect

Measured against reference formulas with known answers (all on synthetic
and oracle data, not yet on a real two-client capture):

- Vanilla family (Spigot 1.8.8, Selenium legacy and detailed with changed constants): recovered
  exactly or to equivalence at both test levels, tier 1.
- `selenium_modern`: recovered at level 1 (tier 2); at level 2 98.5% of held-out hits, the misses
  being ground hits for which the data has about one example.
- Eight blind formulas that the fit code had never seen: 4 recovered exactly or to equivalence
  (two easy, two medium), 1 more at level 2 only, 3 not recovered (a renormalised direction
  blend, radial clamps, a tanh saturation with cross-axis coupling). Failures are reported as not
  recovered, with no false positives. For such servers write a candidate formula by hand and score
  it with `--candidate`. One arithmetic flavour (`exact`, double maths) was added after seeing the
  blind set, so three of those scores are slightly optimistic.
- Single-file mode: with only the victim's file the attacker is known coarsely (position to 1/32
  block, yaw to 256 steps, a delayed sprint flag), so even the true 1.8.8 constants reproduce 0%
  exactly and about 23% within 50 units. It is good for a coarse comparison only. With only the
  attacker's file the target is the victim's displacement, which cannot recover a formula.

## Development

```
./gradlew cleanTest test build                                # Java unit tests (204) and the jar
python3 -m unittest discover -s tools/tests -t tools          # decoder tests (352)
tools/.venv/bin/python -m unittest discover -s tools/analysis/tests -t tools   # analysis tests (189)
dev/run-selftest.sh /tmp/selftest.log                         # dev client, main-menu self-test
```

Some Python tests skip without pandas or scipy, hence the venv for the analysis suite.

Live tests (`dev/livetest/`) run the dev client against a Paper 1.8.8 server in Docker with a
scripted second player: `interactive`, `bot-hits`, `combat`, `lifecycle`, `auto`. See
`dev/livetest/README.md` for the commands, the required Paper jar and the checks. The dev drivers in
`selftest/` are inert unless their system property is set and the game runs deobfuscated.

Layout: `src/main/java/.../{core,capture,config,ui,mixin,auto,selftest}`, `tools/prc/` (decoder),
`tools/analysis/` (pairing, fitting, reference formulas), `docs/` (format, validation notes).
