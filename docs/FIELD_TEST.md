# Field test: collecting data for a knockback fit

This guide describes how to record controlled two-player sessions and turn them into a fitted
knockback formula. It follows PLAN §16.10, adapted to what is built:
- only `/prc scenario` labels exist; there is no "next scenario" keybind and no checklist HUD (D37);
- the fit handles melee hits only for now;
- a hit's scenario label is taken from the attacker's recording first, then from the victim's.

Roles in this guide: **A** is the attacker and **B** the victim.

## Part A: setup (once)

1. **Server.** Start with your own local Paper 1.8.8. Its formula is known, so you can verify the
   whole pipeline before trusting it on an unknown server. Copy the settings from
   `dev/livetest/server-template/server.properties`:
   - `level-type=FLAT`, `pvp=true`, `spawn-protection=0`, `difficulty=1`;
   - `online-mode=false` if you use offline names.

   Make both players op.

2. **Two clients.** Two Gradle runs at once are not allowed, so don't start two dev clients from
   Gradle. Use two launcher instances (for example Prism or MultiMC) instead:
   - each one is Forge 1.8.9 (11.15.1.2318) with `build/libs/physicsrecorder-1.0-SNAPSHOT.jar` in
     `mods/`;
   - give them two different accounts, or two offline names on the offline local server.

   This also tests the production jar.

3. **Press F3+P in both clients** to turn off pause-on-lost-focus. Otherwise the unfocused window
   opens the pause menu, and any open screen stops an automated run. With this set, one person can
   do everything: the automated attacker runs in the background while you play the victim in the
   focused window.

4. **Check that recording works.** The HUD should show `REC 00:00:xx ...` on both clients.
   Recording starts on its own when you join. **Don't disconnect during a session**: every
   reconnect starts a new file, and only files from the same connection period can be paired.

5. **Prepare the arena** (from the server console or as op):
   - clear a flat area of at least 30x30 with no walls, mobs or other players within 16 blocks
     (`aim=lock` targets the nearest player);
   - both players in survival, with an empty hand (fist) and no armour;
   - keep both alive and fed (sprinting needs food above 6):
     ```
     /effect A saturation 1000000 0 true
     /effect B saturation 1000000 0 true
     /effect B regeneration 1000000 4 true
     ```
     Don't use Resistance; it could change the results on some servers.
   - pick two fixed spots, for example A at `0 4 0` facing +Z and B at `0 4 2`. You will `/tp`
     back to them often.

6. **Optional automated attacker.** Only on your own server or where the operator allows it.
   Run `/prc auto enable` once on the attacker client. See README "Automated attacker inputs".

## Part B: rules for every scenario

- **Label first.** Type `/prc scenario <name>` on the attacker client before the first hit, with
  a name without spaces (for example `s01_still`). Every hit until the next label belongs to it.
  Labelling both clients does no harm.
- **About 25 counted hits per scenario.** Hits must be more than 10 ticks (0.5 s) apart, or the
  victim is still invulnerable and gets no knockback. Without automation, about one click per
  second is safe.
- **Stop moving before the hit.** Whoever moves back into position (usually the victim, after
  being knocked away) stands still for **at least 1 second** before the next hit, so the leftover
  motion has died out. `/tp B 0 4 2` between hits is the cleanest way.
- **Throw away bad hits.** If a hit went wrong (wrong sprint state, someone moved), type
  `/prc scenario junk`, redo the hit, then put the real label back. `junk` is left out when
  fitting.
- **Swap roles.** After the whole set, repeat every scenario with A and B swapped, labelled with
  `_swap` (for example `s01_still_swap`).
- **Automated runs** click on the crosshair only, so the victim must be in reach and in view. Keep
  runs short (3 to 6 clicks): knockback pushes the victim out of the 3-block reach, and with
  `sprint=reset` the attacker drifts about half a block forward per click.

## Part C: scenarios

### Core set (do first; enough to fit the vanilla family)

| # | Label(s) | What to do | Automated alternative |
|---|---|---|---|
| 1 | `s01_still` | Both stand still 2 blocks apart, A not sprinting, fist. A clicks once, then B goes back to its spot (or is teleported) and stands still again. | `/prc auto run 3 40 aim=lock sprint=off`, then reposition and repeat |
| 2 | `s04_sprint` | B still. Before each hit A releases and re-presses W with sprint and hits while running in: every hit starts from a fresh sprint. | `/prc auto run 4 20 aim=lock sprint=reset`, B 3 blocks away, then reposition |
| 3 | `s05_resprint`, `s05_wtap` | `s05_resprint`: a sprint hit, then a second hit about 12 ticks later without re-sprinting. `s05_wtap`: the same, with a w-tap between the hits (release W, press it again). | |
| 4 | `s09_cadence_N` | A fixed click cadence of N = 2, 4, 6, 8, 10, 11, 12, 14 ticks, one label per N. Hits inside the invulnerability window are expected to do nothing; that is what this measures. A human can't keep these timings. | `/prc auto run 5 <N> aim=lock sprint=off` |
| 5 | `s07_jump` | B holds space and keeps jumping in place; A hits at varied moments, on the way up and on the way down. | |
| 6 | `s08_walk_to`, `s08_walk_away`, `s08_walk_side`, `s08_sprint_to`, `s08_sprint_away`, `s08_sprint_side`, `s08_sprintjump` | B walks toward A, away from A, sideways; the same while sprinting; then sprint-jumping. A doesn't sprint. | |
| 7 | `s15_free` | A free fight, 2 to 3 minutes. Validation only, never fitted. | |

### Second set (separates more terms; do after the first coverage report)

| # | Label(s) | What to do |
|---|---|---|
| 8 | `s02_dist_1`, `s02_dist_2`, `s02_dist_3`, `s02_above`, `s02_below` | Scenario 1 at 1, 2 and 3 blocks, and with A on a 1-block step above or below B. |
| 9 | `s03_off_P5`, `s03_off_M5`, `s03_off_P10`, `s03_off_M10` | Scenario 1 with A aiming off-centre on purpose: plus or minus 5 and 10 degrees at 2 blocks (larger offsets miss the hitbox; at 1 block about 20 degrees still works). Automated: `aim=offset:5`, `aim=offset:-10`, ... |
| 10 | `s06_kb1`, `s06_kb1_sprint`, `s06_kb2`, `s06_kb2_sprint` | Knockback I and II sword, with and without sprint: `/give A diamond_sword 1 0 {ench:[{id:19,lvl:1}]}` (`lvl:2` for II). |
| 11 | `s10_combo` | Hit B again while it is still in the air from the first hit. Automated: `/prc auto run 3 11 aim=lock`. |
| 12 | `s12_block`, `s12_sneak` | B holds right-click with a sword (blocking), or holds shift (sneaking). |

### Third set (recorded now, analysed later)

| # | Label(s) | What to do |
|---|---|---|
| 13 | `s11_rod`, `s11_snowball`, `s11_egg`, `s11_arrow` | A projectile hit alone, then a projectile followed by a melee hit after 1 to 10 ticks. **The fit handles melee only for now**; these are stored for later. |
| 14 | `s13_wall`, `s13_ice`, `s13_slime`, `s13_water`, `s13_web` | B stands against a wall, on ice, on slime, in water, in a web. |
| 15 | `s14_*` | Effects on either player (`/effect B speed 60 1`, slowness, jump_boost), and knockback-resistant armour: `/give B diamond_chestplate 1 0 {AttributeModifiers:[{AttributeName:"generic.knockbackResistance",Name:"kbr",Amount:0.5,Operation:0,UUIDLeast:1L,UUIDMost:1L}]}` |

**Then swap roles** and repeat the sets you did, with `_swap` labels.

Rough time: the core set plus swap takes about 1 to 1.5 hours; all sets about 3 to 4 hours. Do
the core set on local Paper first, then on the server you actually want to measure.

## Part D: collect the data

1. **Find the recordings.** They are in each instance's game folder, under
   `<instance>/.minecraft/physicsrecorder/recordings/` (`run/physicsrecorder/recordings/` for a
   dev client). Names look like `2026-12-14_15-30-02_localhost.prc`. Take the file from A and the
   file from B whose time ranges overlap: same server, same session.
2. **Copy them into the repository**, one folder per session and server:
   ```
   mkdir -p field/paper_s1
   cp <A instance>/.minecraft/physicsrecorder/recordings/<file>.prc field/paper_s1/A.prc
   cp <B instance>/.minecraft/physicsrecorder/recordings/<file>.prc field/paper_s1/B.prc
   ```
   The files contain player names, UUIDs and the server address. `field/` is in `.gitignore`;
   keep it that way.
3. **Sanity check:**
   ```
   tools/.venv/bin/python tools/prcdump.py field/paper_s1/A.prc --summary
   tools/.venv/bin/python tools/prcdump.py field/paper_s1/A.prc --causal --format table | head -50
   ```
   The summary should show 0 decode errors, the `S12` knockback packets and the `SCENARIO`
   records. The causal view shows each attack and its result.

## Part E: analyse

1. **Pair each session:**
   ```
   tools/.venv/bin/python tools/prcpair.py field/paper_s1/A.prc field/paper_s1/B.prc \
       --out field/paper_s1/pair.json --report | tee field/paper_s1/pair_report.txt
   ```
   Check that the alignment is "ok", the jitter is small, and almost every attack is matched to
   an `S12`.
2. **Check coverage before fitting:**
   ```
   tools/.venv/bin/python tools/prcfit.py field/paper_*/pair.json --coverage
   ```
   It lists which regions of the input space have data, and which terms can't be told apart yet.
   Those tell you which second-set scenarios to record next.
3. **Fit.** Name the labels to use; leave out `junk` and keep `s15_free` as held-out validation.
   A held-out label must also be in the `--scenario` list.
   ```
   tools/.venv/bin/python tools/prcfit.py field/paper_*/pair.json --tier all \
       --scenario s01_still,s04_sprint,s05_resprint,s05_wtap,s07_jump,s08_walk_to,...,s15_free \
       --holdout s15_free --report field/paper_out/
   tools/.venv/bin/python tools/prcfit.py field/paper_*/pair.json --candidate spigot_1_8_8
   ```
   **On local Paper the expected result is `spigot_1_8_8`, reproduced exactly** (all three `S12`
   integers on almost every hit). If it isn't, stop and report before testing other servers: the
   problem is in the pipeline, not the server.
4. **Repeat Parts D and E for the target server**, in its own folder such as
   `field/<server>_s1/`. If no tier reproduces it, the report lists the residual patterns. Use them
   to write a candidate formula and score it with `--candidate my_formula.py` (a file with
   `apply(hit, params)` and `DEFAULTS`).

What to keep from each run for review: `pair_report.txt`, the coverage output, `report.txt` and
`result.json`.

## Part F: handing the analysis to an agent

Prompt to give an agent:

> In this repository, for each folder `field/*/` containing `A.prc` and `B.prc`:
> 1. Run `prcdump --summary` on both and report any decode errors.
> 2. Run `prcpair.py A.prc B.prc --out pair.json --report`, save the report, and flag poor
>    alignment or unmatched attacks.
> 3. Per server, run `prcfit.py <pairs> --coverage`, then `--tier all --scenario <all labels
>    except junk> --holdout s15_free --report <server>_out/`, then `--candidate spigot_1_8_8`.
> 4. Report:
>    - the exact-match rate on train and held-out hits;
>    - the fitted structure and constants;
>    - the scenarios coverage says are still missing;
>    - the residual patterns if nothing reproduces.
>
> Read README.md "Tools" and docs/PAIR_FORMAT.md first. Don't change code, and don't open
> `tools/analysis/reference/blind/`.

## Notes

- Real servers: read their rules on client mods and automated input first. Automated inputs stay
  off unless the operator permits them.
- Frame time: compare `FRAME` records with recording on and off (PLAN §11).
- Known limits: the attacker drifts about 0.5 blocks per click with `sprint=reset`; the smooth
  camera can jump once after a locked run; on local Paper melee hurts land on odd ticks; pairing
  accepts Selenium's follow-up `S12` from either recording.
