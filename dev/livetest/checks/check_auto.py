"""Live-test check of the automated inputs (dev/livetest/README.md, mode "auto").

Usage: PYTHONPATH=tools python3 dev/livetest/checks/check_auto.py [FILE.prc] (default: newest recording).

Checks the first automated run of the file:
  - RUN_START parameters, RUN_END "completed" with clicksDone == count;
  - exactly count KEY click records, cadenceTicks apart, the first startTicks after RUN_START;
  - exactly count left CLICK records in the run, each in the tick of its KEY click and after it,
    acted on, with leftClickCounter 0;
  - sprint=reset: forward+sprint released at click-2, pressed at click-1 and returned (action 3)
    at click+1 (KEY records), no forward/sprint KEY record outside these windows, and no forward
    input (PLAYER_POST inputForward) outside the pressed ticks (the fixture holds no keys); on the
    wire C0B START at click-1 before each attack C02, preceded by a C0B STOP after the previous
    C02 (not required before the first click, when the player is not running yet); the attacker
    sprinting (ATTACK flags) at every click;
  - aim=lock/offset: AIM records for the partner; each CLICK's yawHead and yaw equal the last AIM
    yaw and its pitch the last AIM pitch; no LOOK_DELTA during the run; for lock, every click hits
    the partner;
  - every key the run drove returned (action 3) before RUN_END;
  - the attacker at least 1 block (centres) from the target at every attack.
Per click it prints the C0B ticks, the C02 tick, the sprint flags at the attack and the attacker
and target x/z.
The AUTO_INPUT payload is decoded here from FORMAT.md section 7, not with prc.records.
Prints one line per click and "AUTO CHECK OK" or the list of failures.
"""
import glob
import os
import struct
import sys

from prc.container import PrcFile
from prc.records import TYPE_IDS as T, decode_payload

F = sys.argv[1] if len(sys.argv) > 1 else sorted(glob.glob(os.path.join(
    os.path.dirname(__file__), '../../../run/physicsrecorder/recordings/*.prc')), key=os.path.getmtime)[-1]
NAME = {v: k for k, v in T.items()}
C0B_START, C0B_STOP = 3, 4


def uvarint(b, p):
    v = s = 0
    while True:
        x = b[p]; p += 1; v |= (x & 0x7F) << s; s += 7
        if x < 0x80:
            return v, p


def svarint(b, p):
    z, p = uvarint(b, p)
    return (z >> 1) ^ -(z & 1), p


def f32(b, p):
    return struct.unpack_from('<f', b, p)[0], p + 4


def auto_input(b):
    """AUTO_INPUT (FORMAT.md section 7)."""
    d = {"version": b[0], "event": b[1]}
    d["runId"], p = uvarint(b, 2)
    if d["event"] == 0:
        d["count"], p = uvarint(b, p); d["cadence"], p = uvarint(b, p); d["start"], p = uvarint(b, p)
        d["aim"] = b[p]; d["offset"], p = f32(b, p + 1)
        d["sprint"] = b[p]; d["lead"], p = uvarint(b, p + 1); d["target"], p = svarint(b, p)
    elif d["event"] == 1:
        d["binding"], d["action"] = b[p], b[p + 1]; d["click"], p = uvarint(b, p + 2)
    elif d["event"] == 2:
        d["target"], p = svarint(b, p)
        d["yaw"], p = f32(b, p); d["pitch"], p = f32(b, p); d["fromYaw"], p = f32(b, p); d["fromPitch"], p = f32(b, p)
    elif d["event"] == 3:
        d["clicksDone"], p = uvarint(b, p); n, p = uvarint(b, p); d["reason"] = b[p:p + n].decode(); p += n
    d["rest"] = len(b) - p
    return d


recs = []   # (seq, tick, name, decoded)
with PrcFile.open(F) as fh:
    for fr in fh.frames():
        n = NAME.get(fr.type_id)
        if n == "AUTO_INPUT":
            d = auto_input(fr.payload)
        elif n in ("CLICK", "NET_TX", "LOOK_DELTA", "ATTACK", "PLAYER_POST"):
            d = decode_payload(fr.type_id, fr.payload)
        else:
            d = None
        recs.append((fr.seq, fr.tick, n, d))

fail = []
auto = [(s, t, d) for s, t, n, d in recs if n == "AUTO_INPUT"]
if not auto:
    sys.exit("no AUTO_INPUT records in " + F)
starts = [(s, t, d) for s, t, d in auto if d["event"] == 0]
s0, t0, rs = starts[0]
run = rs["runId"]
ends = [(s, t, d) for s, t, d in auto if d["event"] == 3 and d["runId"] == run]
if not ends:
    sys.exit("run %d has no RUN_END" % run)
s1, t1, re_ = ends[0]
print("file", os.path.basename(F))
print("RUN_START tick %d: %s" % (t0, {k: rs[k] for k in ("count", "cadence", "start", "aim", "offset", "sprint", "lead", "target")}))
print("RUN_END   tick %d: clicksDone=%d reason=%r" % (t1, re_["clicksDone"], re_["reason"]))
N, C, S = rs["count"], rs["cadence"], rs["start"]
if any(d["rest"] for _, _, d in auto):
    fail.append("AUTO_INPUT payload with trailing bytes")
if re_["reason"] != "completed" or re_["clicksDone"] != N:
    fail.append("run did not complete: %r %d/%d" % (re_["reason"], re_["clicksDone"], N))

inrun = [r for r in recs if s0 <= r[0] <= s1]
keys = [(s, t, d) for s, t, n, d in inrun if n == "AUTO_INPUT" and d["event"] == 1]
kclicks = [(s, t, d) for s, t, d in keys if d["action"] == 2]
ticks = [t for _, t, _ in kclicks]
if len(kclicks) != N:
    fail.append("%d KEY clicks, expected %d" % (len(kclicks), N))
# RUN_START is written in the run's first tick (0); click 1 is S ticks later.
if ticks and ticks[0] != t0 + S:
    fail.append("first click at tick %d, RUN_START at %d, start %d" % (ticks[0], t0, S))
if any(b - a != C for a, b in zip(ticks, ticks[1:])):
    fail.append("KEY click spacing %s, expected %d" % ([b - a for a, b in zip(ticks, ticks[1:])], C))
if [d["click"] for _, _, d in kclicks] != list(range(1, len(kclicks) + 1)):
    fail.append("KEY click indexes %s" % [d["click"] for _, _, d in kclicks])

clicks = [(s, t, d) for s, t, n, d in inrun if n == "CLICK" and d["button"] in (0, "left")]
if len(clicks) != N:
    fail.append("%d left CLICK records in the run, expected %d" % (len(clicks), N))
if [t for _, t, _ in clicks] != ticks:
    fail.append("CLICK ticks %s != KEY click ticks %s" % ([t for _, t, _ in clicks], ticks))
for (ks, kt, _), (cs, ct, cd) in zip(kclicks, clicks):
    if not ks < cs:
        fail.append("CLICK seq %d not after its KEY click seq %d" % (cs, ks))
    if cd["leftClickCounter"] != 0 or "actedOn" not in cd["flags"]:
        fail.append("CLICK tick %d not acted on (lcc=%d flags=%s)" % (ct, cd["leftClickCounter"], cd["flags"]))

# Wire order of C0B and C02 per click.
tx = [(s, t, d) for s, t, n, d in inrun if n == "NET_TX"]
def c0b_action(d):
    b = d["data"]; _, p = uvarint(b, 1); a, _ = uvarint(b, p); return a
def c02_attack(d):
    b = d["data"]; _, p = uvarint(b, 1); return b[p] == 1
c02 = [(s, t) for s, t, d in tx if d["packetId"] == 0x02 and c02_attack(d)]
c0b = [(s, t, c0b_action(d)) for s, t, d in tx if d["packetId"] == 0x0B]
aims = [(s, t, d) for s, t, n, d in inrun if n == "AUTO_INPUT" and d["event"] == 2]
looks = [s for s, t, n, d in inrun if n == "LOOK_DELTA"]
prev_c02 = s0
prev_ct = t0 - 1
pressed_ticks, window_ticks = set(), set()
for k, (cs, ct, cd) in enumerate(clicks, 1):
    attack = next((s for s, t in c02 if t == ct and s > cs), None)
    hit = cd["hitType"] in (3, "entity")
    line = "click %d tick %d hit=%s entity=%s yaw=%.2f yawHead=%.2f pitch=%.2f" % (
        k, ct, cd["hitType"], cd["hitEntityId"], cd["yaw"], cd["yawHead"], cd["pitch"])
    atk = next((d for s, t, n, d in inrun if n == "ATTACK" and t == ct and s > cs), None)
    post = [d for s, t, n, d in inrun if n == "PLAYER_POST" and t == ct - 1]
    if post:
        line += " pos(c-1)=(%.3f,%.3f)" % (post[-1]["posX"], post[-1]["posZ"])
    if atk and post:
        # Geometry: the attacker must not have walked into the target (sprint=reset moves it
        # about half a block per click; the live test's bot backs off).
        gap = ((atk["targetX"] - post[-1]["posX"]) ** 2 + (atk["targetZ"] - post[-1]["posZ"]) ** 2) ** 0.5
        line += " gap=%.3f" % gap
        if gap < 1.0:
            fail.append("click %d: attacker %.3f blocks from the target (centres), walked into it" % (k, gap))
    if atk:
        line += " sprinting=%s serverSprint=%s target=(%.3f,%.3f) dist=%.3f" % (
            "sprinting" in atk["flags"], "serverSprintState" in atk["flags"],
            atk["targetX"], atk["targetZ"], atk["distance"])
    if rs["sprint"] == 2:
        between = [(t, a) for s, t, a in c0b if prev_c02 < s < (attack or cs)]
        line += " C02=%s C0B=%s" % (ct if attack else None, between)
        acts = [a for _, a in between]
        if attack is None:
            fail.append("click %d: no attack C02" % k)
        elif acts[-1:] != [C0B_START] or (k > 1 and C0B_STOP not in acts):
            fail.append("click %d: C0B before the C02 %s, expected STOP then START" % (k, between))
        else:
            if between[-1][0] != ct - 1:
                fail.append("click %d: C0B START at tick %d, expected %d" % (k, between[-1][0], ct - 1))
            stops = [t for t, a in between if a == C0B_STOP]
            # The STOP comes at the return after the previous click (keys not held) or at the
            # release, click-2 (keys held by the user).
            if stops and not (prev_ct + 1 <= stops[-1] <= ct - 2):
                fail.append("click %d: C0B STOP at tick %d, expected %d..%d" % (k, stops[-1], prev_ct + 1, ct - 2))
        if atk is None or "sprinting" not in atk["flags"] or "serverSprintState" not in atk["flags"]:
            fail.append("click %d: not sprinting at the attack (%s)" % (k, atk and atk["flags"]))
        # (tick - click tick, binding 1 forward / 7 sprint, action 0 released / 1 pressed /
        # 3 returned) of the held-key changes around this click.
        held = sorted((t - ct, d["binding"], d["action"]) for s, t, d in keys
                      if d["action"] != 2 and ct - 2 <= t <= ct + 1
                      and d["click"] == (k if t < ct else k + 1))
        want_keys = [(-2, 1, 0), (-2, 7, 0), (-1, 1, 1), (-1, 7, 1), (1, 1, 3), (1, 7, 3)]
        if held != want_keys:
            fail.append("click %d: KEY changes (tick-click, binding, action) %s, expected %s" % (k, held, want_keys))
        pressed_ticks.update((ct - 1, ct))
        window_ticks.update(range(ct - 2, ct + 2))
    if rs["aim"] in (1, 2):
        last = [d for s, t, d in aims if s < cs]
        if not last:
            fail.append("click %d: no AIM before it" % k)
        else:
            a = last[-1]
            line += " aim=(%.2f,%.2f)" % (a["yaw"], a["pitch"])
            if not (cd["yaw"] == a["yaw"] == cd["yawHead"] and cd["pitch"] == a["pitch"]):
                fail.append("click %d: angles (%r,%r,%r) != last AIM (%r,%r)" % (
                    k, cd["yaw"], cd["yawHead"], cd["pitch"], a["yaw"], a["pitch"]))
            if a["target"] != rs["target"]:
                fail.append("click %d: AIM target %d != run target %d" % (k, a["target"], rs["target"]))
        if rs["aim"] == 1 and not (hit and cd["hitEntityId"] == rs["target"]):
            fail.append("click %d: lock aim did not hit the partner" % k)
    print(line)
    if attack:
        prev_c02 = attack
    prev_ct = ct
if rs["aim"] in (1, 2) and looks:
    fail.append("%d LOOK_DELTA records during a locked run" % len(looks))
if rs["sprint"] == 2:
    outside = [(t, d["binding"], d["action"]) for s, t, d in keys if d["action"] != 2 and t not in window_ticks]
    if outside:
        fail.append("forward/sprint KEY records outside the click windows: %s" % outside)
    walking = sorted({t for s, t, n, d in inrun if n == "PLAYER_POST" and d["inputForward"] != 0
                      and t not in pressed_ticks})
    if walking:
        fail.append("forward input outside the pressed ticks, at ticks %s" % walking)
    xs = [d["posX"] for s, t, n, d in inrun if n == "PLAYER_POST"]
    if xs:
        print("attacker x during the run: %.3f .. %.3f (start %.3f, end %.3f)" % (min(xs), max(xs), xs[0], xs[-1]))
# Every key the run drove is returned (action 3) before RUN_END.
state = {}
for s, t, d in keys:
    if d["action"] != 2:
        state[d["binding"]] = d["action"]
if any(v != 3 for v in state.values()):
    fail.append("keys not returned at RUN_END: %s" % state)
print("AIM records: %d, LOOK_DELTA in run: %d, attack C02: %d, C0B: %s" % (
    len(aims), len(looks), len([1 for s, t in c02 if s0 < s < s1]), [(t, a) for s, t, a in c0b]))
print("AUTO CHECK OK" if not fail else "AUTO CHECK FAILED:\n  " + "\n  ".join(fail))
sys.exit(1 if fail else 0)
