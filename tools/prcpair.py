#!/usr/bin/env python3
"""Pair the recordings of the two players of a fight (PLAN.md section 15).

    prcpair.py A.prc B.prc [--out pair.json] [--report]
    prcpair.py A.prc [--out pair.json] [--report]          single-file (degraded) mode

Writes pair.json (docs/PAIR_FORMAT.md). Without --out and without --report the JSON goes to
standard output. --report prints the alignment quality (anchors, residual jitter, pings, shared
events) and the match table (matched / no_damage / unmatched velocity).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from analysis.pair import DEFAULT_WINDOW_TICKS, pair_paths  # noqa: E402
from prc.primitives import FormatError  # noqa: E402


def _fmt(v: Any, nd: int = 2) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def report(doc: Dict[str, Any], out=None) -> None:
    w = (out or sys.stdout).write
    w(f"pair.json format {doc['format']} v{doc['version']}, mode {doc['mode']}\n")
    w("files:\n")
    for f in doc["files"]:
        c = f["clock"]
        p = c["ping"]
        me = f["self"]
        anchors = ", ".join(f"{k} {v}" for k, v in c["anchors"].items())
        w(f"  {f['key']}  {f['path']}\n")
        w(f"     player {me['name']} (id {me['entityId']}), server {f['serverAddress']}, "
          f"{'clean end' if f['clean_end'] else 'no END record'}\n")
        w(f"     clock: anchors {anchors}{'' if c['absolute'] else ' (relative ticks)'}, "
          f"rejected {c['anchors_rejected']}, residual jitter {_fmt(c['residual_jitter_ticks'], 3)} ticks, "
          f"bursts {c['bursts']} ({c['bursts_ambiguous']} ambiguous)\n")
        w(f"     ping: {_fmt(p['rtt_ms'], 1)} ms from {p['source']} ({p['samples']} samples, jitter "
          f"{_fmt(p['jitter_ms'], 1)} ms), downstream jitter {_fmt(p['downstream_jitter_ms'], 2)} ms, "
          f"keep-alive turnaround {_fmt(p['keepalive_turnaround_ms'], 3)} ms"
          f"{', calibrated ' + _fmt(f['rtt_calibrated_ms'], 1) + ' ms' if f.get('rtt_calibrated_ms') is not None else ''}\n")
    s = doc.get("session")
    if s is not None:
        state = "same session" if s["same_session"] else "NOT the same session: " + "; ".join(s["reasons"])
        w(f"session: {state} (address {s['same_server_address']}, wall-clock overlap "
          f"{_fmt(s.get('wall_clock_overlap_s'), 1)} s, A seen in B {s['a_self_seen_in_b']}, "
          f"B seen in A {s['b_self_seen_in_a']})\n")
    a = doc.get("alignment") or {}
    sh = a.get("shared_events")
    if sh:
        kinds = ", ".join(f"{k} {v}" for k, v in sh.get("by_kind", {}).items())
        w(f"alignment: shared events {sh['count']} ({kinds}), same tick {_fmt(sh.get('same_tick_fraction'), 3)}, "
          f"offset A-B {_fmt(sh.get('median_offset_ticks'), 3)} ticks (MAD {_fmt(sh.get('mad_ticks'), 3)}), "
          f"sigma {_fmt(a.get('sigma_ticks'), 3)} ticks\n")
    for d in doc.get("directions", []):
        if "attacker" in d:
            w(f"direction {d['attacker']} -> {d['victim']}: attacks {d['attacks']}, victim hurt events "
              f"{d['victim_events']}, matched {d['matched']}, no_damage {d['no_damage']}, unmatched velocity "
              f"{d['unmatched_velocity']}, lag mode {d['lag_mode_ticks']} ticks, window {d['lag_window']}\n")
        else:
            w(f"{d['mode']}: " + ", ".join(f"{k} {v}" for k, v in d.items() if k not in ("mode", "file")) + "\n")
    summ = doc.get("summary", {})
    if "error" in summ:
        w(f"error: {summ['error']}\n")
        return
    labels = ", ".join(f"{k} {v}" for k, v in summ.get("labels", {}).items())
    causes = ", ".join(f"{k} {v}" for k, v in summ.get("unmatched_causes", {}).items())
    w(f"labels: {labels}" + (f" (unmatched causes: {causes})" if causes else "") + "\n\n")
    w(f"{'id':>4} {'tick':>8} {'label':<20} {'cause':<16} {'att':>4} {'vic':>4} {'lag':>4} "
      f"{'S12 raw':<22} {'sprint':<12} {'kb':>2} {'k':>6} {'p(k)':>5}  {'follow':>6}\n")
    for h in doc.get("hits", []):
        att = h.get("attacker") or {}
        vel = h.get("velocity") or {}
        vic = h.get("victim") or {}
        sp = att.get("sprint") or {}
        sprint = "-" if not sp else f"{'on' if sp.get('server') else 'off'}/{sp.get('source', '')[:7]}"
        raw = vel.get("raw")
        raw_s = "-" if raw is None else ",".join(str(v) for v in raw)
        vp = h.get("victim_position") or {}
        k = vp.get("k")
        pk = None
        for c in vp.get("candidates", []):
            if c.get("offset") == 0:
                pk = c.get("prob")
        att_id = att.get("entity_id")
        vic_id = vel.get("entity_id", vic.get("entity_id"))
        w(f"{h['id']:>4} {h['server_tick']:>8} {h['label']:<20} {h.get('cause', ''):<16} "
          f"{_fmt(att_id):>4} {_fmt(vic_id):>4} {_fmt(h.get('lag_ticks')):>4} {raw_s:<22} {sprint:<12} "
          f"{_fmt(att.get('knockback_level')):>2} {_fmt(k):>6} {_fmt(pk):>5}  {len(vel.get('follow_ups', [])):>6}\n")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Pair two .prc recordings of one fight (or analyse one alone).")
    ap.add_argument("a", metavar="A.prc")
    ap.add_argument("b", metavar="B.prc", nargs="?")
    ap.add_argument("--out", metavar="PATH", help="write pair.json here")
    ap.add_argument("--report", action="store_true", help="print alignment quality and the match table")
    ap.add_argument("--window", type=int, default=DEFAULT_WINDOW_TICKS,
                    help="matching window in server ticks, plus both pings (default %(default)s)")
    ap.add_argument("--rtt-a", type=float, metavar="MS", help="round trip of A in ms instead of the estimate")
    ap.add_argument("--rtt-b", type=float, metavar="MS", help="round trip of B in ms instead of the estimate")
    ap.add_argument("--force", action="store_true", help="pair even if the session check fails")
    ap.add_argument("--no-streams", action="store_true", help="leave out the per-file movement tables")
    args = ap.parse_args(argv)
    try:
        doc = pair_paths(args.a, args.b, window=args.window, rtt_ms=(args.rtt_a, args.rtt_b),
                         force=args.force, streams=not args.no_streams)
    except (OSError, FormatError) as e:
        print(f"prcpair: {e}", file=sys.stderr)
        return 2
    text = json.dumps(doc, separators=(",", ":"), allow_nan=False)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.write("\n")
    elif not args.report:
        sys.stdout.write(text + "\n")
    if args.report:
        report(doc)
    if doc.get("summary", {}).get("error"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
