"""Live-test check (dev/livetest/README.md). Usage: PYTHONPATH=tools python3 livetest/checks/check_combat.py [FILE.prc] (default: newest recording)."""
import sys
import glob, os
from prc.container import PrcFile
from prc.records import decode_payload, TYPE_IDS as T
F = sys.argv[1] if len(sys.argv) > 1 else sorted(glob.glob(os.path.join(os.path.dirname(__file__), '../../../run/physicsrecorder/recordings/*.prc')), key=os.path.getmtime)[-1]
name = {v: k for k, v in T.items()}
combat = {"CLICK", "ATTACK", "ATTACK_RESULT"}
ticks = set(); recs = []
with PrcFile.open(F) as fh:
    for fr in fh.frames():
        n = name.get(fr.type_id)
        d = decode_payload(fr.type_id, fr.payload) if n not in ("FRAME", "LOOK_DELTA", "STATS") else None
        recs.append((fr.seq, fr.tick, n, d))
        if n in combat: ticks.add(fr.tick)
own = next(d["entityId"] for _, _, n, d in recs if n == "SELF_INFO")
pre = {}
for seq, tick, n, d in recs:
    if n == "PLAYER_POST": pre[tick + 1] = d   # state before the next tick's click
for t in sorted(ticks):
    print("== tick", t)
    for seq, tick, n, d in recs:
        if tick != t or n in ("FRAME", "LOOK_DELTA", "TICK_START", "TICK_END", "CLOCK", "OTHER_PLAYER", "PROJECTILE", "PKT_APPLY_BEGIN", "PKT_APPLY_END"): continue
        if n == "NET_TX" and d["packetId"] in (0x03, 0x04, 0x05, 0x06, 0x00): continue
        if n in ("NET_RX", "NET_TX"):
            print("  %6d %s %s" % (seq, n, d["packet"] if "packet" in d else hex(d["packetId"])), d["data"].hex()[:20]); continue
        if n == "CLICK":
            print("  %6d CLICK btn=%s flags=%s lcc=%d hit=%s ent=%s hitVec=(%.3f,%.3f,%.3f) eye=(%.3f,%.3f,%.3f) yawHead=%.2f yaw=%.2f pitch=%.2f reach=%.1f" % (
                seq, d["button"], d["flags"], d["leftClickCounter"], d["hitType"], d["hitEntityId"], d["hitX"], d["hitY"], d["hitZ"], d["eyeX"], d["eyeY"], d["eyeZ"], d["yawHead"], d["yaw"], d["pitch"], d["reach"]))
        elif n == "ATTACK":
            print("  %6d ATTACK target=%d kind=%s flags=%s motion=(%.5f,%.5f,%.5f) yaw=%.2f item=%d kb=%d dmg=%.1f tgt=(%.3f,%.3f,%.3f) goal=(%.3f,%.3f,%.3f) inc=%d hurt=%d hrt=%d hp=%.1f dist=%.3f" % (
                seq, d["targetId"], d["targetKind"], d["flags"], d["motionX"], d["motionY"], d["motionZ"], d["yaw"], d["heldItemId"], d["knockbackLevel"], d["attackDamage"],
                d["targetX"], d["targetY"], d["targetZ"], d["targetGoalX"], d["targetGoalY"], d["targetGoalZ"], d["targetIncrementsLeft"], d["targetHurtTime"], d["targetHurtResistantTime"], d["targetHealth"], d["distance"]))
            last_attack = d
        elif n == "ATTACK_RESULT":
            r = [d["motionX"] / last_attack["motionX"] if last_attack["motionX"] else None, d["motionZ"] / last_attack["motionZ"] if last_attack["motionZ"] else None]
            print("  %6d ATTACK_RESULT target=%d motion=(%.5f,%.5f,%.5f) flags=%s ratio x,z=%s" % (seq, d["targetId"], d["motionX"], d["motionY"], d["motionZ"], d["flags"], r))
        elif n in ("PLAYER_PRE", "PLAYER_POST"):
            print("  %6d %s sprint=%s motion=(%.5f,%.5f,%.5f)" % (seq, n, "sprinting" in d["flags"], d["motionX"], d["motionY"], d["motionZ"]))
