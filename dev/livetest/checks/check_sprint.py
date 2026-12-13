"""Live-test check (dev/livetest/README.md). Usage: PYTHONPATH=tools python3 livetest/checks/check_sprint.py [FILE.prc] (default: newest recording)."""
import sys
import glob, os
from prc.container import PrcFile
from prc.records import decode_payload, TYPE_IDS as T
F = sys.argv[1] if len(sys.argv) > 1 else sorted(glob.glob(os.path.join(os.path.dirname(__file__), '../../../run/physicsrecorder/recordings/*.prc')), key=os.path.getmtime)[-1]
own = None; attacks = []; s1c = []; c0b = []; pre = {}
def varint(b, p):
    v = s = 0
    while True:
        x = b[p]; p += 1; v |= (x & 0x7F) << s; s += 7
        if x < 0x80: return v, p
with PrcFile.open(F) as fh:
    for fr in fh.frames():
        if fr.type_id == T["SELF_INFO"]: own = decode_payload(fr.type_id, fr.payload)["entityId"]
        elif fr.type_id in (T["NET_TX"], T["NET_RX"], T["PLAYER_PRE"]):
            d = decode_payload(fr.type_id, fr.payload)
            if fr.type_id == T["PLAYER_PRE"]: pre[fr.tick] = "sprinting" in d["flags"]; continue
            data = d["data"]; pid = d["packetId"]
            if fr.type_id == T["NET_TX"] and pid == 0x02:
                _, p = varint(data, 1)
                if data[p] == 1: attacks.append(fr.tick)
            elif fr.type_id == T["NET_TX"] and pid == 0x0B:
                _, p = varint(data, 1); a, _ = varint(data, p); c0b.append((fr.tick, a))
            elif fr.type_id == T["NET_RX"] and pid == 0x1C:
                eid, p = varint(data, 1)
                if eid == own and data[p] == 0x00:   # index 0, type byte: entity flags
                    s1c.append((fr.tick, data[p + 1]))
print("attacks:", len(attacks)); print("own S1C flag updates:", [(t, hex(f)) for t, f in s1c][:12])
sprint_hits = [t for t in attacks if pre.get(t - 1)]
print("attacks while client sprinting:", len(sprint_hits))
echo = [t for t in sprint_hits if any(t <= st <= t + 3 and not fl & 0x08 for st, fl in s1c)]
print("  followed within 3 ticks by own S1C with sprint bit cleared:", len(echo))
resumed = [t for t in echo if any(pre.get(u) for u in range(t + 1, t + 4))]
print("  client sprinting again within 3 ticks:", len(resumed))
c0b_after = [t for t in echo if any(t <= ct <= t + 3 for ct, a in c0b)]
print("  with a C0B sent within 3 ticks:", len(c0b_after), "| C0B actions overall:", sorted({a for _, a in c0b}))
# Per sprint hit: C0B in ticks t-1..t+3, sprint state per tick, sprint key flag per tick, S1C ticks
post = {}
with PrcFile.open(F) as fh:
    for fr in fh.frames():
        if fr.type_id == T["PLAYER_POST"]:
            d = decode_payload(fr.type_id, fr.payload); post[fr.tick] = ("sprinting" in d["flags"], "sprintKey" in d["inputFlags"], d["serverFlags"])
for t in sprint_hits:
    print("hit tick %d" % t, "C0B:", [(ct - t, a) for ct, a in c0b if t - 1 <= ct <= t + 3],
          "S1C:", [(st - t, hex(fl)) for st, fl in s1c if t <= st <= t + 3],
          "post(sprinting,sprintKey,serverFlags) t-1..t+2:", [post.get(u) for u in range(t - 1, t + 3)])
