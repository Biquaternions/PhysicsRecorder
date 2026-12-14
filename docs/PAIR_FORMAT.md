# `pair.json`, version 1

`tools/prcpair.py A.prc [B.prc] [--out pair.json]` writes one JSON document that pairs the
recordings of the two players of a fight (PLAN.md section 15), or analyses one recording alone
(single-file mode, PLAN.md 16.9). Its consumer is the regression (`analysis/hits.py`, PLAN.md
16.2): every row of the hit table comes from one entry of `hits`, and the residual-motion
reconstruction (16.3) replays `streams`.

The document is produced by `tools/analysis/pair.py`; the per-file clock by
`tools/analysis/clock.py`.

## 1. Conventions

| Quantity | Unit / form |
|---|---|
| `tick`, `server_tick`, `*_tick` | server tick on the scale of S03 `worldAge` (an integer unless the key says `float` or the value has a fraction). Both files of a pair use the same scale. |
| `t_ns` | client `System.nanoTime` of the record, ns since the start of **that file** (FORMAT.md 4.2). Never comparable across files. |
| `seq` | record sequence number in the file named by the enclosing object's `file` key (FORMAT.md 4.1). |
| positions | blocks, as the client sent them (`C04`/`C06`) or as the server described them (1/32 block, `precision_blocks`). |
| angles | degrees as sent: yaw is **not** wrapped and is the client's float. The server's own copy (`yaw % 360F` on 1.8.8, wrapped to [-180, 180) on modern servers) is formula-specific: apply `reference.<module>.server_yaw`. |
| `raw` (velocity) | the three shorts of `S12` exactly as received (1/8000 block per tick). `blocks_per_tick` is `raw / 8000`, derived. |
| `ms` | milliseconds. |
| missing value | `null` (never omitted for keys listed as always present). |

`file` is `"A"` or `"B"`: the position of the file on the command line (`files[0]`, `files[1]`).
In single-file mode the only file is `"A"`.

Raw against derived: values copied from a packet or record keep their name from the decoder
(`tools/prc`); everything computed by the pairing is marked below as *derived* and carries its
uncertainty where one exists.

## 2. Top level

| Key | Meaning |
|---|---|
| `format` | `"prc-pair"` |
| `version` | `1`. A reader must check it; later versions only add keys. |
| `tool` | `{"name": "prcpair", "version"}` |
| `units` | the conventions of section 1, as text |
| `mode` | `"paired"` (two files) or `"single"` |
| `files` | per file, section 3 |
| `session` | same-session check, section 4 (`null` in single mode) |
| `alignment` | clock quality and shared events, section 5 |
| `directions` | per attacker→victim direction, section 6 |
| `hits` | the hit list, section 7, sorted by `server_tick`; `id` is the index |
| `summary` | `{"labels": {label: count}, "unmatched_causes": {cause: count}}`, or `{"error": text}` when the session check failed (then `hits` is empty; `--force` pairs anyway) |
| `streams` | per file key, section 8 (left out with `--no-streams`) |

## 3. `files[]`

| Key | Source | Meaning |
|---|---|---|
| `key` | | `"A"` / `"B"` |
| `path`, `recordingId`, `createdUnixMs`, `serverAddress` | header | |
| `self` | `SELF_INFO` / `S01` | `{"entityId", "uuid", "name"}` of the recording player |
| `clean_end`, `truncated` | container | file ended with `END` / was cut |
| `clock` | derived (clock.py) | `absolute` (false: no S03, ticks are relative and were shifted onto the other file through shared events, see `shift_ticks`), `anchors` (count per kind: `S03`, `S32`, `S00`, `none`), `anchors_rejected` (S03 that did not fit the line: world change), `ns_per_tick` (client ns per server tick), `residual_jitter_ticks` (1.4826·MAD of the anchors around the smoothed curve: the one-sigma tick error of a single received packet), `bursts`, `bursts_ambiguous` (bursts more than 0.4 tick from an integer), `shift_ticks`, `first_anchor_tick`, `ping` |
| `clock.ping` | derived | `rtt_ms` (round trip used for serverbound packets), `source` (`s38`: the server's own keep-alive measurement in `S38` for this player's UUID; `c02_s1a`: from attack → target hurt round trips, an upper bound; `given`: `--rtt-a/--rtt-b`; `assumed`: 50 ms), `samples`, `jitter_ms`, `s38_median_ms`, `c02_s1a_median_ms`, `c02_s1a_samples`, `keepalive_turnaround_ms` (S00 receive → C00 send on the client: not a round trip), `downstream_jitter_ms` (spread of `receive time − keep-alive id`), `keepalive_ids_are_server_ms` |
| `rtt_calibrated_ms` | derived | in paired mode, the round trip that puts most matched attacks of this file into the tick in which the victim's velocity was sent, when it explains clearly more of them than `ping.rtt_ms` (else `null`). Used for every serverbound tick of the file after calibration. |

### How ticks are derived
- A clientbound packet received at `t` gets `tick_float(t)`: a piecewise-linear curve through the
  anchors (S03 `worldAge`, per-tick `S32` runs, keep-alive ids as a relative fallback), smoothed
  with a running median. Packets are grouped into bursts (gaps under 0.3 tick) and each burst is
  snapped to the nearest integer tick, non-decreasing; bursts containing an anchor take its exact
  tick. This is the server **send** tick.
- A serverbound packet sent at `t` arrives at fractional tick `arrival_tick = tick_float(t + RTT)`
  (the curve already holds the downstream delay) and is handled in `processing_tick =
  ceil(arrival_tick)`: the 1.8 server runs received packets at the start of a tick.

## 4. `session`

| Key | Meaning |
|---|---|
| `server_address`, `same_server_address` | header `serverAddress` of both; compared with `localhost` = `127.0.0.1` |
| `wall_clock_ranges_ms`, `wall_clock_overlap_s`, `wall_clock_overlap` | file ranges in Unix ms from the `CLOCK` records (header `createdUnixMs` as fallback) |
| `a_self_seen_in_b`, `b_self_seen_in_a` | the player of one file (UUID or entity id) is a tracked player (`S0C`/`ENTITY_JOIN`) in the other |
| `distinct_players` | the two files are from different players |
| `same_session` | no check failed and at least one player is seen in the other file |
| `reasons` | the failed checks, as text |

## 5. `alignment`

| Key | Meaning |
|---|---|
| `anchors`, `residual_jitter_ticks`, `pings_ms`, `ping_jitter_ms` | per file, as in `files[].clock` |
| `sigma_ticks` | √(σA² + σB²): uncertainty of comparing a tick of one file with a tick of the other (paired mode) |
| `rtt_calibrated_ms` | per file, see section 3 |
| `shared_events` | packets sent to both clients in one server tick, matched by content (`S1A` entity+status, `S0B` entity+animation, `S13` id list, `S0C`, `S04` entity+slot+item): `count`, `by_kind`, `same_tick_fraction` (snapped ticks equal), `median_offset_ticks` (A − B, fractional), `mad_ticks`, `median_snapped_offset`, `shifted_file` (when a file without S03 was moved onto the other). A good pairing has `same_tick_fraction` near 1 and an offset near 0. |

## 6. `directions[]`

Paired mode: one entry per direction.

| Key | Meaning |
|---|---|
| `attacker`, `victim` | file keys |
| `attacks` | `C02 ATTACK` packets of the attacker on the victim's entity id |
| `victim_events` | victim hurt events: own `S12` with own `S1A(2)` before it (within a tick), or `S1A(2)` alone |
| `matched`, `no_damage`, `unmatched_velocity` | counts of the hit labels of this direction |
| `lag_mode_ticks` | typical extra server delay (median of matched `lag_ticks`, at least 0) used by the matcher |
| `lag_window` | allowed `[min, max]` of `lag_ticks`: `[-max(1, ceil(2σ)), window + ceil((pingA + pingB) / 50 ms)]`, window 10 by default |
| `rtt_calibrated_ms` | of the attacker file |

Single mode: `{"mode": "victim_only", "matched"}` and `{"mode": "attacker_only", "attacks",
"registered"}`.

## 7. `hits[]`

### 7.1 Labels

| `label` | Mode | Meaning |
|---|---|---|
| `matched` | paired, single (victim) | an attack and the victim's velocity `S12` for it |
| `matched_no_velocity` | paired, single (victim) | an attack matched to a hurt `S1A(2)` without `S12` (knockback resistance roll, or a server that sends none) |
| `no_damage` | paired, single (attacker) | an attack with no hurt event for it: invulnerability window, reach, cancelled. Kept: when a hit does not register is itself modelled (PLAN 16.8) |
| `unmatched_velocity` | paired, single (victim) | a victim `S12` (with or without `S1A`) that no attack explains |
| `registered` | single (attacker) | an attack followed by the target's `S1A(2)` as seen by the attacker |

Common keys: `id`, `label`, `cause`, `server_tick` (the victim event's send tick when there is
one, else the attack's `processing_tick_est`), `alignment`, `ticks_since_previous_hit` (server
ticks since the previous registered hit of the same attacker on the same victim, derived).

`cause`: `melee` for attacks; for unmatched velocities, from what the victim's file shows:
`explosion` (`S27` within a tick, `cause_detail.player_motion` = its player motion),
`arrow`/`snowball`/`egg`/`ender_pearl`/`potion`/... (an `S0E` projectile spawned up to 200 ticks
before and destroyed by `S13` within 2 ticks of the hurt), `fishing_rod` (an `S0E` fishing hook
cast within 60 ticks), `melee_unmatched` (the paired attacker swung, `S0B` animation 0, in the
tick or the two before, but no attack matched), `melee_other` (another entity swung),
`unknown`. `cause_detail` and `melee_swing_by` (entity ids that swung) back the label.

### 7.2 Matching (derived)

Per direction, attacks are matched to victim events by a monotone (order-preserving) one-to-one
alignment that maximises the number of pairs, then minimises the cost per pair. For an event in
tick T and an attack arriving at `arrival_tick` a, with `d = a − (T − lag_mode)`: inside
(−1, 0] the cost is `0.2·(d+1)` (the first attack of a tick lands), later than that
`0.2 + 0.5·(d/σ)²` (only clock noise explains it), earlier `0.2 + (−1 − d)` (extra server delay).
Events with evidence of another cause carry a penalty (10, i.e. excluded; 7, or 4 for a fishing hook, when the
`S12` came right after the `S1A` as a melee hit's does), so only a near-perfect lag can claim
them; `other_cause_evidence` of a matched hit names such evidence. The round trip of the
attacker file may be recalibrated from the matches (section 3) and the matching repeated.

Selenium's needsSync velocity (a second `S12` at the tracker pass after a hit) is never matched
as a hit: an own `S12` without `S1A` up to 3 ticks after a hurt velocity is attached to it as a
follow-up (`velocity.follow_ups`, `observer: "victim"`), and an `S12` for the victim's id in the
attacker's file within 3 ticks after the hit is attached too (`observer: "attacker"`).

### 7.3 `alignment` (per hit)
`sigma_ticks` (√ of both files' squared tick uncertainties), and for matched hits `lag_ticks`
(= hit `lag_ticks`: victim event tick − attack `processing_tick_est`), `ok` (|lag − lag_mode| ≤ 1),
`arrival_in_tick` (the attack's arrival falls in (T − 1, T]). Rows with `ok: false` should be
treated as uncertain.

### 7.4 `attacker` (paired mode and single attacker mode: exact, from the attacker's file)

| Key | Source | Meaning |
|---|---|---|
| `file`, `entity_id`, `name` | | |
| `c02_seq`, `t_ns`, `client_tick` | `NET_TX` C02 | the attack packet |
| `send_tick` (float), `arrival_tick` (float), `processing_tick_est` | derived | server tick at sending, at arrival, and of handling (section 3) |
| `position` | last `C04`/`C06` before the C02 | `{"x","y","z","seq","packet","move_index","source":"attacker_tx"}`: what the server had when it handled the attack (same TCP stream, in order) |
| `rotation` | last `C05`/`C06` before the C02 | `{"yaw","pitch","seq","packet","source"}`, client floats |
| `on_ground_sent` | last `C03`–`C06` | |
| `sprint` | derived | server-side sprint flag at the attack (PLAN 2.6): `server` (the value to use), `source` (`s1c_echo`: the last own `S1C` sprint bit sent before the attack's processing tick, then the `C0B` and registered knockback hits processed after it; `c0b_history`: no echo seen), `c0b_history` (`C0B` START/STOP up to the C02, cleared by each earlier registered hit of this attacker with knockback level > 0), `echo` (`{"tick","sprinting","seq"}`), `agree`, `client_sprinting` and `client_server_sprint_state` (`ATTACK` flags 0 and 7), `ticks_since_sprint_start` (client ticks since the last `C0B START`), `server_ticks_since_sprint_start` |
| `knockback_level` | `ATTACK` | Knockback enchantment level of the held item |
| `held_item` | `ATTACK` | `{"id","damage","fire_aspect","source":"attack_record"}` |
| `attack_record` | `ATTACK` | `seq`, `flags` (names), `motion`, `fall_distance`, `yaw`, `pitch`, `reach_distance`, `hit`, `target_client_pos`, `target_hurt_resistant_time`, `critical_conditions` |
| `attack_result` | `ATTACK_RESULT` | `seq`, `motion` (after the client-side ×0.6), `sprinting` |
| `client_state` | last `PLAYER_POST` | `post_seq`, `onGround`, `sprinting`, `enchantments`, `heldItemId` |

`knockback_level`, `held_item`, `attack_record` are `null` when the file has no `ATTACK` record
(recordings made before the combat records).

Single victim mode (fallback, `source: "victim_tracked"`): `entity_id` (the entity that swung in
the hit tick), `name`, `uuid`, `position` (`raw` in 1/32 block, `precision_blocks`),
`rotation` (`yaw_raw`, `head_yaw_raw` in 1/256 turn, `precision_degrees`), `on_ground_sent`,
`sprint` (`{"server", "source": "victim_metadata", "delayed": true}`: the attacker's metadata
flag as last received; the server's reset after the previous hit arrives one tracker pass
later), `knockback_level` and `held_item` from the attacker's `S04` (`source: "victim_s04"`).
Exact reproduction is not expected from these (PLAN 16.9).

### 7.5 `velocity` (from the victim's file)

| Key | Source | Meaning |
|---|---|---|
| `file`, `entity_id`, `name` | | the victim |
| `tick`, `tick_float` | derived | send tick of the hurt event (the `S1A`, or the `S12` alone) |
| `source` | | `victim_s12`, `victim_s1a_only` |
| `hurt_seq`, `hurt_t_ns` | `S1A(2)` own id | |
| `seq`, `t_ns`, `client_tick`, `s12_tick` | `S12` own id | |
| `raw` | `S12` | `[vx, vy, vz]` shorts, exact integers; `null` without S12 |
| `blocks_per_tick` | derived | `raw / 8000` |
| `applied` | `PKT_APPLY_BEGIN` | `apply_seq`, `t_ns`, `client_tick`, `next_pre_seq`, `next_pre_motion` (motion of the first `PLAYER_PRE` after the apply: equals `raw/8000` unless something changed it) |
| `follow_ups` | `S12` | `[{"seq","t_ns","tick","observer","raw"}]`, section 7.2; `seq` is in the observer's file |
| `attacker_hurt_seq` | `S1A(2)` in the attacker's file | the same hurt as seen by the attacker (shared event), paired mode |
| `victim_state` | last `PLAYER_POST` before the S12 | `post_seq`, `client_tick`, `pos`, `motion`, `onGround`, `sprinting`, `sneaking`, `blocking`, `collidedHorizontally`, `collidedVertically`, `knockbackResistance`, `groundSlipperiness`, `hurtResistantTime`, `potionEffects`, `inputForward`, `inputStrafe`, `inputFlags` |

Single attacker mode (fallback): `{"source": "attacker_observed_displacement", "available",
"precision_blocks", "track": [{"seq","tick","dx","dy","dz"}]}`: the victim's tracked position
relative to the one before the attack, over the next 6 ticks (coarse; formula recovery is not
possible from this). The victim's position is then `victim.position` (`source:
"attacker_tracked"`, 1/32 block).

### 7.6 `victim_position` (derived, PLAN 15.3)

Which of the victim's movement packets the server had processed last when it handled the attack.

| Key | Meaning |
|---|---|
| `k` | `move_index` (into `streams.<victim>.movement`) of the most likely last processed packet; `null` if none had been processed |
| `best_offset` | 0 (the candidates are given relative to `k`) |
| `c02_arrival_tick` | the attack's arrival, clamped into (T − 1, T] (it was handled in T) |
| `sigma_ticks` | uncertainty used for `prob` |
| `causal_upper_move_index` | last movement packet sent before the victim received the `S12`: later ones cannot have been processed before the hit |
| `candidates` | `k − 3 … k + 2` (capped by the causal bound), each: `move_index`, `seq`, `t_ns`, `client_tick`, `packet`, `x`, `y`, `z`, `yaw`, `pitch` (carried forward: the last values sent, as the server holds them), `onGround`, `arrival_tick`, `processing_tick`, `offset`, `prob` (Gaussian probability, in `sigma_ticks`, that this is the last packet processed before the attack) |

A candidate with `kind` (absent on movement packets) is a position the server set itself:
`"s08"`, the last `S08` sent before the hit (relative flags applied to the last movement state;
`residual_move_index`: the movement packet whose shadow motion it carries), or `"spawn"`, the
client's position before its first movement packet when none had been processed (residual: a
player standing on the ground). Such a candidate has `move_index: null`, `offset: null` and the
probability that the server had not yet processed a movement packet sent after it; the
movement candidates it overrides get `prob` 0.

The regression treats the offset as a small discrete latent variable per hit (PLAN 16.7);
`prob` is a prior, not a decision.

In single attacker mode there are no candidates; `victim.position` is the tracked position.

## 8. `streams`

Per file key, what the residual-motion reconstruction (PLAN 16.3) replays:

- `movement`: a table in columns (every column a list of equal length), one row per `C03`–`C06`
  the player sent: `seq`, `t_ns`, `client_tick`, `packet`, `x`, `y`, `z`, `yaw`, `pitch` (carried
  forward), `onGround`, `has_pos`, `has_look`, `arrival_tick`, `processing_tick` (derived),
  and from the `PLAYER_POST` of the same client tick (`null` if none): `post_seq`,
  `collidedHorizontally`, `collidedVertically`, `groundSlipperiness`, `client_sprinting`,
  `jump_boost` (Jump Boost level, 0 without the effect). `move_index` in `hits` is the row number.
- `sprint_actions`: `[{"seq","t_ns","action","processing_tick"}]` for every `C0B`
  START/STOP_SPRINTING.
- `sprint_echo`: `[{"seq","tick","sprinting"}]` for every own `S1C` carrying the flag byte: the
  server-side sprint flag as the server last told this player.

Non-melee knockback that the server does not restore (rod, projectile, explosion) is in `hits`
as `unmatched_velocity` rows with their `velocity.raw` and `server_tick`.

## 9. Changes

| Version | Change |
|---|---|
| 1 | first version |
