# `.prc` recording format, version 1

A `.prc` file is one recording session of one client. It is written append-only and can be read
while it is still being written or after a crash: everything up to the last flush decodes.

This document is the single source for both the Java writer (`core/`) and the Python reader
(`tools/prc/`). Where the two disagree with this document, the document is right.

## 1. Primitive encodings

| Name | Encoding |
|---|---|
| `u8` | one byte, unsigned |
| `u16` | two bytes, unsigned, little-endian |
| `i32` | four bytes, signed, little-endian |
| `i64` | eight bytes, signed, little-endian |
| `f32` / `f64` | IEEE 754, little-endian |
| `bool` | `u8`, 0 or 1; any other value is invalid |
| `uvarint` | unsigned LEB128: 7 bits per byte, least significant group first, high bit set on every byte except the last. Values up to 2^64 − 1 (at most 10 bytes). Writers use the shortest form; readers also accept padded forms such as `80 00`. |
| `svarint` | zig-zag of a signed 64-bit value, `(v << 1) ^ (v >> 63)`, then `uvarint` |
| `bytes` | `uvarint` length, then that many raw bytes |
| `str` | `bytes` holding standard UTF-8 (not Java's modified UTF-8: code points above U+FFFF take four bytes). An unpaired UTF-16 surrogate is written as `?`. |

## 2. File layout

```
file    := magic formatVersion flags header body
magic   := "PRC1"                       4 bytes, ASCII
formatVersion := u16                    1
flags   := u16                          bit 0: body is compressed; other bits 0
header  := str                          a JSON object, see section 3
body    := frame*                       see section 4; wrapped in one zlib stream if flags bit 0 is set
```

`magic`, `formatVersion`, `flags` and `header` are never compressed.

**Compression.** If flags bit 0 is set, everything after the header is a single zlib stream
(RFC 1950, as produced by `java.util.zip.Deflater` with `nowrap = false`). The compressed bytes
depend on the zlib build and are not part of the format; only the inflated content is. The writer
performs a sync flush about once per second (every 1.0 to 1.1 s, and right after each `MARKER` and
`SCENARIO`), so a file that was cut off still inflates up to the last flush. A reader must accept
a zlib stream that ends without its final block and trailer. Bytes after the end of the zlib
stream mean the file is corrupt.

**Truncation.** A reader stops without error at the first frame that is incomplete (length prefix
cut, or fewer bytes than the length says). A file without an `END` record (section 6) was not
closed cleanly.

## 3. Header JSON

The header is a JSON object. The container only requires these keys; the game-side keys are
defined with the record types that depend on them (section 7 onward, added per phase).

| Key | Type | Meaning |
|---|---|---|
| `recordingId` | string | random UUID of this recording |
| `createdUnixMs` | number | `System.currentTimeMillis()` when the session started |
| `modVersion` | string | version of the mod that wrote the file |
| `recordSchema` | number | version of the record payload layouts, currently 1 |

Keys written by the mod in addition (all optional for a reader):

| Key | Type | Meaning |
|---|---|---|
| `mcVersion` | string | `"1.8.9"` |
| `protocol` | number | 47 |
| `serverAddress` | string | `host:port` of the connection's remote address, as the socket reports it |
| `startReason` | string | `"connect"` (started with the connection), `"command"` (started later by the user: `/prc start` or the toggle key) or `"rotated"` (continues the previous file of the same connection after it reached the size limit; tick, frame and time counters restart, so files are joined by `CLOCK` wall time) |
| `previousRecordingId` | string | only when `startReason` is `"rotated"`: the `recordingId` of the file this one continues. Following it backwards gives the chain of files of one connection; the first file of the chain has no such key |

Everything that needs the game's main thread (player name, settings, mod list) is not in the header
but in the `SESSION_INFO` record.

Readers must ignore keys they do not know, and must not fail when one of the keys above is missing.

## 4. Frames

```
frame := uvarint bodyLength, frameBody
frameBody := u8      type        record type id, section 5
             uvarint seq         global sequence number, see 4.1
             svarint dtNanos     time of this record minus time of the previous frame in the file
             uvarint tick        client tick counter, see 4.3
             uvarint frame       rendered frame counter, see 4.3
             ...     payload     type-specific, bodyLength minus the bytes above
```

`bodyLength` counts all bytes of `frameBody`. A reader that does not know a `type` skips the frame
using `bodyLength`. `bodyLength` is at least 5 (the type byte and four one-byte varints) and at
most 16 MiB (16 777 216); a value outside that range means the file is corrupt. The writer drops a
record whose payload is longer than 16 MiB − 31 bytes and counts it as dropped.

### 4.1 Sequence numbers
Every record submitted by the game gets the next `seq`, starting at 1, at the moment it is queued.
The assignment and the queueing happen in one critical section, so:

- frames of data records appear in the file in strictly increasing `seq` order;
- `seq` order is the real order in which the records were captured, across all threads;
- a gap in `seq` means records were dropped because the queue was full (the writer never blocks
  the game). A dropped record keeps the `seq` it was given, so each drop is one missing value.
  A gap only becomes visible when a later record is written: records dropped after the last
  written data record leave no gap and are known only from `droppedRecords` in `STATS` and `END`.
  A reported count above the number of gaps seen so far is therefore normal; a reported count
  below it is not.

Meta records (section 6) are produced by the writer thread itself. They do not consume a `seq`:
their `seq` field repeats the `seq` of the last data record written before them (0 if none).

### 4.2 Time
Each record has a timestamp `t` in nanoseconds: `System.nanoTime()` at the point of capture, minus
`System.nanoTime()` at session start. The file stores `dtNanos = t − t(previous frame in the
file)`; for the first frame the previous `t` is 0. `dtNanos` can be negative: timestamps are taken
just before the record is queued, so two threads can queue in the opposite order of their
timestamps by a few microseconds. Meta records take their timestamp when the writer creates them.

### 4.3 Tick and frame counters
- `tick`: number of `TICK_START` records produced so far in this session (0 before the first).
  A record produced inside client tick N or after it, before tick N+1 starts, carries N.
- `frame`: number of rendered frames completed so far in this session.

Both are unsigned 32-bit values. Meta records carry the values current when they were created.

Both are written by the client thread. Records produced on another thread (the network thread)
carry the value they read at that moment, which is approximate; the exact position of such a
record relative to ticks and frames is given by its `seq`.

## 5. Record type ids

Ids are stable. Payload layouts are added to this document by the phase that implements them; a
type without a layout here is not written yet.

| Id | Name | Thread | Payload |
|---|---|---|---|
| 0x01 | `STATS` | writer (meta) | section 6 |
| 0x02 | `END` | writer (meta) | section 6 |
| 0x10 | `SELF_INFO` | client | section 9 |
| 0x11 | `WORLD` | client | section 9 |
| 0x12 | `MARKER` | client | section 7 |
| 0x13 | `SCENARIO` | client | section 7 |
| 0x14 | `CLOCK` | client | section 7 |
| 0x15 | `AUTO_INPUT` | client | section 7 |
| 0x16 | `SESSION_INFO` | client | section 9 |
| 0x20 | `FRAME` | client | section 9 |
| 0x21 | `TICK_START` | client | section 9 |
| 0x22 | `TICK_END` | client | section 9 |
| 0x30 | `PLAYER_PRE` | client | section 9 |
| 0x31 | `PLAYER_POST` | client | section 9 |
| 0x32 | `OTHER_PLAYER` | client | section 9 |
| 0x33 | `PROJECTILE` | client | section 9 |
| 0x34 | `ENTITY_JOIN` | client | section 9 |
| 0x35 | retired | | never written; entity removal is read from the recorded `S13` packets |
| 0x40 | `KEY` | client | section 9 |
| 0x41 | `MOUSE_BUTTON` | client | section 9 |
| 0x42 | `LOOK_DELTA` | client | section 9 |
| 0x43 | `CLICK` | client | section 10 |
| 0x44 | `ATTACK` | client | section 10 |
| 0x45 | `ATTACK_RESULT` | client | section 10 |
| 0x50 | `NET_RX` | network | section 8 |
| 0x51 | `NET_TX` | the sending thread | section 8 |
| 0x52 | retired | | never written |
| 0x53 | `PKT_APPLY_BEGIN` | client | section 8 |
| 0x54 | `PKT_APPLY_END` | client | section 8 |

Ids 0x01–0x0F are reserved for meta records.

## 6. Meta records

### `STATS` (0x01)
Written by the writer thread about once per second while recording.

```
uvarint queueDepth        records waiting in the queue when the STATS was created (can be one too
                          high while a stopped session is being written out)
uvarint maxQueueDepth     highest queue depth observed since the previous STATS
uvarint droppedRecords    total records dropped since session start
uvarint droppedBytes      total payload bytes of those records
uvarint recordsWritten    total data records written since session start
uvarint bytesWritten      total uncompressed body bytes of all earlier frames, data and meta, including
                          their length prefixes
uvarint oldestAgeNanos    time of this STATS minus the timestamp of the oldest record in the queue,
                          0 if the queue is empty
```

### `END` (0x02)
The last frame of a cleanly closed file.

```
str     reason            "stopped" (command or key), "disconnect", "connection replaced",
                          "shutdown", "restarted", "rotated", or "error: <throwable>"
uvarint recordsWritten    total data records written
uvarint droppedRecords    total records dropped
```

If the writer itself fails (disk full, I/O error), the file ends without an `END` record.

## 7. Session records

### `MARKER` (0x12)
```
str text
```

### `SCENARIO` (0x13)
```
str name
```

### `CLOCK` (0x14)
```
i64 unixMs                System.currentTimeMillis() at the moment of the record's timestamp
```

### `AUTO_INPUT` (0x15)
Written only while the optional automated attacker inputs (PLAN.md section 16.11) are in use.
Each record is one event of a run. The records of a run share its `runId`; runs are numbered
from 1 in each file and never overlap. A run that is still active when a file is rotated ends in
the old file with reason `"recording stopped"`.

```
u8      version           1; readers skip unknown trailing fields
u8      event             0 RUN_START, 1 KEY, 2 AIM, 3 RUN_END
uvarint runId
        ...               event-specific fields, below
```

`RUN_START`: at the start of the first client tick after `/prc auto run` was accepted, with all
parameters. `startTicks` counts from this tick (tick 0 of the run).
```
uvarint count             clicks requested
uvarint cadenceTicks      client ticks between two clicks
uvarint startTicks        client ticks from this record to the first click
u8      aimMode           0 keep, 1 lock, 2 offset
f32     aimOffsetDeg      yaw offset in degrees, 0 unless aimMode is offset
u8      sprintMode        0 off, 1 hold, 2 reset
uvarint resetLeadTicks    sprint reset: forward and sprint are released this many ticks before
                          each click, pressed again one tick later and held through the click's
                          tick, then returned to the user's keys; 0 unless sprintMode is reset
svarint targetId          entity id of the partner the aim follows, -1 for aimMode keep
```

`KEY`: a synthetic key change made by the run, at the moment the run applies it.
```
u8      binding           as in KEY (section 9): 1 forward, 7 sprint, 8 attack
u8      action            0 released, 1 pressed and held, 2 click (one press the game consumes in
                          this tick; the key is not held), 3 returned (the run stops driving the
                          key; from this tick it follows the user's physical key again)
uvarint clickIndex        the click this belongs to, from 1: for a click its own number, for a
                          held-key change the number of the next click (count + 1 after the last)
```
The run re-asserts the keys it drives every tick; only changes are recorded. Outside the ticks a mode drives a key, the key stays with the user, so the run never moves the player toward the partner on its own. A click is followed in the
same tick by the game's own `CLICK` record (section 10), and by `ATTACK` if the crosshair was on
an entity.

`AIM`: the run set the camera, at the start of a client tick, before the tick's hit test. Only
written when the angles it sets differ from those it set last (the first `AIM` of a run is
always written).
```
svarint targetId          the entity aimed at, -1 for none
f32     yaw, pitch        the angles set (rotationYaw, rotationPitch; rotationYawHead and the
                          prev values are set to the same yaw and pitch)
f32     fromYaw, fromPitch  the angles before the change
```

`RUN_END`: the run stopped; every key it still drove is returned to the user before this record
(`KEY` action 3, also when the user does not hold the key: it is then up).
```
uvarint clicksDone        clicks performed
str     reason            "completed", "stopped" (command or key), "screen", "partner lost",
                          "death", "world change", "disconnect", "recording stopped", "disabled"
```

## 8. Packet records

Packets are stored as protocol frames: the varint packet id followed by the packet body, in the
Minecraft protocol's own encoding (big-endian, protocol 47), without the length prefix and after
decryption and decompression. All play-state packet ids are below 0x80, so the id is one byte.

### `NET_RX` (0x50)
A clientbound play packet, written on the network thread when the packet has been decoded and
before it is handed on. The timestamp is the moment decoding finished.

```
u8      flags             bit 0 (CUT): data was cut to a length limit
                          bit 1 (WITHHELD): content left out for privacy; data is the packet id only
uvarint originalLength    length of the whole frame as received, in bytes
bytes   data              the frame exactly as received, or its first bytes if CUT or WITHHELD
```

The other flag bits are 0. CUT and WITHHELD are independent. When neither is set,
`originalLength` equals the length of `data`.

Which packets are recorded, and with which limit, is decided by the packet policy (PLAN.md
section 6). A packet that the policy drops leaves no record at all.

### `NET_TX` (0x51)
A serverbound play packet, written on the thread that sends it, at the moment it is handed to the
connection. Packets appear in the order they are sent.

```
u8      flags             as in NET_RX
u8      thread            0 client (main) thread, 1 network thread, 2 any other thread
uvarint originalLength    length of the whole frame, in bytes
bytes   data              the frame as it will be written to the connection, or its first bytes
```

`tick` and `frame` of a record with `thread` other than 0 are approximate (section 4.3).

### `PKT_APPLY_BEGIN` (0x53) and `PKT_APPLY_END` (0x54)
Written on the client thread directly before and after the game applies a received packet.

```
uvarint rxSeq             seq of the packet's NET_RX record
```

Apply records do not nest: each BEGIN is followed by its END before the next BEGIN. Every
state change recorded between the two belongs to that packet. If the `NET_RX` record itself was
dropped because the queue was full, its apply records can still be present; their `rxSeq` then
names a seq that is missing from the file. Packets the game handles on
the network thread (`S00`, `S40`, `S46`, `S47`, `S48`) and packets consumed by Forge have no apply
records. A `NET_RX` whose apply records are missing at the end of a file was still waiting.

## 9. Tick, frame, player and input records

All of these are written on the client thread. Every record of sections 9 and 10 starts with a
`u8 version` (1) so that fields can be appended later; a reader that sees a higher version reads the fields it knows
and ignores the rest of the payload.

Conventions: positions and motion are `f64` in blocks and blocks per tick; angles are `f32` in
degrees as the game holds them (yaw is not wrapped); entity ids are `svarint`, -1 for none; flag
sets are `uvarint` bit sets, bit 0 first; block states are `uvarint` `id | meta << 12`
(`Block.getStateId`), 0 for air. A `uvarint` field that the game holds as a Java `int` is written
as the unsigned 32-bit value, so a value that is negative against expectation (-1) reads as
4294967295; readers reinterpret such fields as signed 32-bit. "dead" flags mean `isDead` or health
<= 0; an empty hand has item id -1 and damage 0.

### Counters
- Every `TICK_START` is followed by its `TICK_END` before the next `TICK_START`. A recording
  that starts in the middle of a tick begins with the next `TICK_START`; a recording stopped by
  the user (command or key) or rotated ends after a `TICK_END`. Only a file that ends because the
  connection closed, the game shut down or an error occurred can end between a `TICK_START` and
  its `TICK_END`.
- `TICK_START` of client tick N is written after the tick counter was set to N, so it carries
  `tick = N` itself (N starts at 1).
- `FRAME` is written at the end of rendered frame N after the frame counter was set to N. Records
  of the following game loop iteration (packet applies, ticks, look deltas) carry `frame = N`
  until the next `FRAME`.

### `SESSION_INFO` (0x16)
Once, at the start of the first client tick of a session.
```
u8      version
str     json
```
JSON object: `username`, `uuid`, `serverName` and `serverIp` as entered in the server list (if
any), `settings` (`mouseSensitivity`, `fov`, `invertMouse`, `smoothCamera`, `renderDistance`,
`limitFramerate`, `vsync`, `viewBobbing`, `keys`: binding name to LWJGL key code, mouse buttons as
`button - 100`), `display` (`width`, `height`, `refreshRate`), `mods` (list of `{id, version}`),
`forge` (`fullBoundingBoxLadders`), `config` (the recorder's configuration), `java`, `os`.
Readers ignore unknown keys.

### `SELF_INFO` (0x10)
At the start of a client tick in which the local player object is a different one than at the
previous tick (join, respawn, dimension change), and at the first tick of a session in which a
player exists.
```
u8      version
svarint entityId
i64     uuidMost
i64     uuidLeast
str     name
u8      gameType          0 survival, 1 creative, 2 adventure, 3 spectator, 255 not set
svarint dimension
u8      difficulty
```

### `WORLD` (0x11)
At the start of a client tick in which the world object changed (also to "no world").
```
u8      version
bool    present
svarint dimension         0 if not present
```

### `ENTITY_JOIN` (0x34)
At the first client tick of a session in which a world exists, one per other player already in it. Later players
are known from the recorded `S0C` and `S38` packets.
```
u8      version
svarint entityId
i64     uuidMost
i64     uuidLeast
str     name
```

### `TICK_START` (0x21) and `TICK_END` (0x22)
`ClientTickEvent` START and END.
```
u8      version
uvarint flags             0 paused, 1 a screen is open, 2 game has input focus, 3 world present,
                          4 player present, 5 window is active
uvarint elapsedTicks      ticks the game runs in this frame (timer.elapsedTicks)
f32     renderPartialTicks
f32     timerSpeed
```

### `FRAME` (0x20)
`RenderTickEvent` END (not fired while the world render is skipped).
```
u8      version
f32     renderPartialTicks
uvarint elapsedTicks
uvarint fps               the game's once-per-second counter
```

### `CLOCK` (0x14)
At the end of the first client tick of a session and then about once per second, at a tick
end (layout in section 7).

### Player state block
Used by `PLAYER_PRE` and `PLAYER_POST`.
```
svarint entityId
f64     posX, posY, posZ
f64     prevPosX, prevPosY, prevPosZ
f64     motionX, motionY, motionZ
f32     yaw, pitch, yawHead
f32     prevYaw, prevPitch
uvarint flags             0 onGround, 1 collidedHorizontally, 2 collidedVertically, 3 sprinting,
                          4 sneaking, 5 isAirBorne, 6 inWater, 7 onLadder, 8 inWeb, 9 usingItem,
                          10 blocking, 11 flying, 12 riding, 13 swingInProgress, 14 isJumping,
                          15 dead, 16 inLava, 17 sleeping, 18 allowFlying
f32     fallDistance
f32     health
uvarint hurtTime
uvarint maxHurtTime
uvarint hurtResistantTime
svarint jumpTicks
f32     moveForward       entity fields, as consumed by the last movement step
f32     moveStrafing
```

### `PLAYER_PRE` (0x30)
`PlayerTickEvent` START for the local player: state before this tick's update.
```
u8      version
        player state block
```

### `PLAYER_POST` (0x31)
`PlayerTickEvent` END for the local player: after the movement step, before this tick's position
packet is built.
```
u8      version
        player state block
f32     inputForward      movementInput, as read from the keys this tick
f32     inputStrafe
uvarint inputFlags        0 jump, 1 sneak, 2 sprint key down
svarint sprintToggleTimer
svarint sprintingTicksLeft
f32     jumpMovementFactor
f32     landMovementFactor  getAIMoveSpeed()
f64     movementSpeed     attribute value
f64     knockbackResistance attribute value
svarint foodLevel
f32     stepHeight
f64     bbMinY            feet height as sent in position packets
uvarint groundBlock       block state at (floor(posX), floor(bbMinY) - 1, floor(posZ)), the block whose
                          slipperiness the movement step uses
f32     groundSlipperiness  of groundBlock
uvarint feetBlock         block state at (floor(posX), floor(posY), floor(posZ))
uvarint headBlock         block state at (floor(posX), floor(posY + eyeHeight), floor(posZ))
u8      hotbarSlot
svarint heldItemId        -1 for an empty hand
svarint heldItemDamage
uvarint enchantCount, then per enchantment: svarint id, svarint level
uvarint potionCount, then per effect: u8 id, svarint amplifier, uvarint duration
svarint positionUpdateTicks
f64     lastReportedX, lastReportedY, lastReportedZ
f32     lastReportedYaw, lastReportedPitch
uvarint serverFlags       0 serverSprintState, 1 serverSneakState
svarint ridingEntityId
```

### `OTHER_PLAYER` (0x32)
At `ClientTickEvent` END, one per other player within the configured radius, nearest first, up to
the configured count.
```
u8      version
svarint entityId
f64     posX, posY, posZ
f64     prevPosX, prevPosY, prevPosZ
f32     yaw, pitch, yawHead
f64     targetX, targetY, targetZ      interpolation target (last position received)
f32     targetYaw, targetPitch
uvarint incrementsLeft                 interpolation steps remaining
svarint serverPosX, serverPosY, serverPosZ   1/32 block units
f64     motionX, motionY, motionZ      only changed by S12 for this entity
uvarint flags             0 onGround, 1 sprinting, 2 sneaking, 3 usingItem, 4 blocking,
                          5 swingInProgress, 6 invisible, 7 burning, 8 dead,
                          9 under the crosshair in this tick's hit test
uvarint hurtTime
f32     health
svarint heldItemId
f32     distance          to the local player's position
```

### `PROJECTILE` (0x33)
At `ClientTickEvent` END, one per projectile within the radius.
```
u8      version
svarint entityId
u8      kind              0 other, 1 arrow, 2 snowball, 3 egg, 4 ender pearl, 5 fishing hook,
                          6 potion, 7 fireball, 8 primed TNT
f64     posX, posY, posZ
f64     motionX, motionY, motionZ
svarint ownerId           -1 unknown
```

### `KEY` (0x40)
`InputEvent.KeyInputEvent` (not fired while a screen is open).
```
u8      version
svarint keyCode           LWJGL key code, or character + 256 when the code is 0
bool    pressed
bool    repeat
u16     character
i64     eventNanos        LWJGL's event timestamp (its own time base)
u8      binding           0 none, 1 forward, 2 back, 3 left, 4 right, 5 jump, 6 sneak, 7 sprint,
                          8 attack, 9 use, 10 pick block, 11 drop, 12 inventory, 13 to 21 hotbar 1 to 9
```

### `MOUSE_BUTTON` (0x41)
Forge `MouseEvent` with a button or wheel change (movement-only events are skipped; not fired
while a screen is open).
```
u8      version
svarint button            -1 for a wheel-only event
bool    pressed
svarint dwheel
i64     eventNanos
u8      binding           as in KEY
```

### `LOOK_DELTA` (0x42)
After each mouse-look application in the renderer, per frame; skipped when yaw and pitch did not
change.
```
u8      version
svarint dx                raw mouse counts of this frame
svarint dy
f32     yaw               after the change
f32     pitch
```

While an automated run with aim `lock` or `offset` is active (section 7, `AUTO_INPUT`), mouse
movement is not applied to the camera and no `LOOK_DELTA` is written: `LOOK_DELTA` records only
changes made by the mouse; the run's own changes are `AIM` records.

Input inside a screen (inventory, chat, pause menu) goes to the screen, not to these events, so
`KEY` and `MOUSE_BUTTON` presses and releases are not always paired: the key that opens a screen
has a press and no release, the one that closes it a release and no press, and a key or button
held while a screen opens or closes loses one of the two. `TICK_START` flag 1 shows when a screen
was open. Movement keys held across a screen are released by the game (`KeyBinding.unPressAllKeys`)
without an event; `PLAYER_POST` input fields show the state the tick actually used.

## 10. Combat records

### `CLICK` (0x43)
At the entry of the game's left or right click handling, once per click it processes.
```
u8      version
u8      button            0 left, 1 right
uvarint flags             0 acted on (left: no miss cooldown; right: not breaking a block),
                          1 usingItem, 2 extended reach (creative)
svarint leftClickCounter  at entry
svarint rightClickDelayTimer
u8      hitType           0 none, 1 miss, 2 block, 3 entity (this tick's hit test)
svarint hitEntityId
svarint blockX, blockY, blockZ   0 unless hitType is block
u8      blockSide         255 unless hitType is block
f64     hitX, hitY, hitZ  0 if no hit vector
f64     eyeX, eyeY, eyeZ
f32     yawHead           the yaw the hit test used (previous tick's yaw)
f32     yaw
f32     pitch
f32     reach             block reach distance
```
The hit fields are the tick-start raytrace (`objectMouseOver`). A miss carries the end point of the
look ray in `hitX/Y/Z` (for an entity farther than 3 blocks, the point where it would have been
hit). A block hit on an air block is recorded as a block hit (2), although the game handles that
click like a miss. `hitType` 0 means `objectMouseOver` was null.

### `ATTACK` (0x44)
At the entry of `PlayerControllerMP.attackEntity`: after the swing packet, before `C02`. All
state is before the attack's own effects.
```
u8      version
svarint targetId
u8      targetKind        0 other entity, 1 player, 2 other living entity
uvarint flags             0 sprinting, 1 onGround, 2 inWater, 3 onLadder, 4 riding, 5 blind,
                          6 critical conditions met, 7 serverSprintState
f64     motionX, motionY, motionZ
f32     fallDistance
f32     yaw, pitch
svarint heldItemId
svarint heldItemDamage
svarint knockbackLevel    enchantment only
svarint fireAspectLevel
f32     attackDamage      attribute value
f32     enchantDamage     enchantment damage modifier against the target
f64     targetX, targetY, targetZ
f64     targetPrevX, targetPrevY, targetPrevZ
f64     targetGoalX, targetGoalY, targetGoalZ   interpolation target, equal to the position for non-players
uvarint targetIncrementsLeft
uvarint targetHurtTime
uvarint targetHurtResistantTime
f32     targetHealth
f64     hitX, hitY, hitZ
f64     distance          eye to hit vector
```
`attackDamage` is the client's attribute value. A 1.8 client never applies held-item attribute
modifiers to its own player (that happens only on the server, and `generic.attackDamage` is not
synchronized), so it is the base value 1.0 whatever the weapon. `hitX/Y/Z` and `distance` are
taken from `objectMouseOver` when it is an entity hit on this target, and are all 0 otherwise
(an attack that did not come from this tick's crosshair). A Forge-vetoed attack still has an
`ATTACK_RESULT`; in spectator mode there is an `ATTACK` and no `ATTACK_RESULT`.

### `ATTACK_RESULT` (0x45)
At the return of the local player's `attackTargetEntityWithCurrentItem`: after the client-side
slowdown and sprint reset.
```
u8      version
svarint targetId
f64     motionX, motionY, motionZ
uvarint flags             0 sprinting
```
