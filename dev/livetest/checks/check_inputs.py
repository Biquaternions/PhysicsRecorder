"""Live-test check (dev/livetest/README.md). Usage: PYTHONPATH=tools python3 livetest/checks/check_inputs.py [FILE.prc] (default: newest recording)."""
import collections, glob, os, struct, sys
import numpy as np
from prc.container import PrcFile
from prc.records import decode_payload, TYPE_IDS as T
F = sys.argv[1] if len(sys.argv) > 1 else sorted(glob.glob(os.path.join(os.path.dirname(__file__), '../../../run/physicsrecorder/recordings/*.prc')), key=os.path.getmtime)[-1]
f32 = lambda x: float(np.float32(x))
f1 = f32(f32(f32(0.5 * 0.6) + 0.2) ** 3 * 8)   # sensitivity 0.5
recs = []
with PrcFile.open(F) as fh:
    for fr in fh.frames():
        if fr.type_id in (T["KEY"], T["MOUSE_BUTTON"], T["LOOK_DELTA"], T["PLAYER_PRE"], T["PLAYER_POST"],
                          T["TICK_START"], T["NET_RX"], T["NET_TX"], T["SELF_INFO"]):
            d = decode_payload(fr.type_id, fr.payload); d["_t"] = fr.type_id; d["_seq"] = fr.seq; d["_tick"] = fr.tick
            recs.append(d)
name = {v: k for k, v in T.items()}
# 1. LOOK_DELTA: yaw/pitch after = setAngles(prev, dx*f1, dy*f1) with prev = last known rotation
ok = bad = 0; prev = None; badlist = []
for d in recs:
    t = name[d["_t"]]
    if t in ("PLAYER_PRE", "PLAYER_POST"):
        prev = (d["yaw"], d["pitch"])
    elif t == "LOOK_DELTA" and prev is not None:
        yaw = f32(prev[0] + f32(d["dx"] * f1) * 0.15)
        pitch = min(90.0, max(-90.0, f32(prev[1] - f32(d["dy"] * f1) * 0.15)))
        if (yaw, f32(pitch)) == (d["yaw"], d["pitch"]): ok += 1
        else: bad += 1; badlist.append((d["_seq"], prev, d["dx"], d["dy"], d["yaw"], d["pitch"], yaw, pitch))
        prev = (d["yaw"], d["pitch"])
print("LOOK_DELTA consistent with sensitivity 0.5: %d, not: %d" % (ok, bad)); [print("  ", b) for b in badlist[:5]]
# 2. key/button press/release pairing and bindings
for t in ("KEY", "MOUSE_BUTTON"):
    down = {}; unmatched_up = 0; by = collections.Counter(); wheel = 0
    for d in recs:
        if name[d["_t"]] != t: continue
        code = d.get("keyCode", d.get("button"))
        if t == "MOUSE_BUTTON" and code < 0: wheel += 1; continue
        if d.get("repeat"): continue
        by[d["binding"]] += d["pressed"]
        if d["pressed"]: down[code] = True
        elif not down.pop(code, False): unmatched_up += 1
    print(t, "presses by binding:", dict(by), "| release without press:", unmatched_up, "| still down:", list(down), "| wheel:", wheel)
# 3. PLAYER_POST input flags vs physical key state from KEY records
held = set(); agree = disagree = 0
for d in recs:
    t = name[d["_t"]]
    if t == "KEY" and not d["repeat"]:
        (held.add if d["pressed"] else held.discard)(d["binding"])
    elif t == "PLAYER_POST":
        fl = set(d["inputFlags"])
        a = ("jump" in held) == ("jump" in fl) and ("sneak" in held) == ("sneak" in fl) and ("sprint" in held) == ("sprintKey" in fl)
        agree += a; disagree += not a
print("PLAYER_POST jump/sneak/sprint key flags agree with KEY state: %d, disagree: %d" % (agree, disagree))
print("input flag names seen:", sorted({x for d in recs if name[d["_t"]] == "PLAYER_POST" for x in d["inputFlags"]}))
