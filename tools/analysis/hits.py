"""The hit table of PLAN.md 16.2: one row per matched hit, the single input shape of every fit.

    table = hits.from_pair(json.load(open("pair.json")))      # level 2/3: pair.json
    table = hits.from_oracle(synth.oracle_table(...))          # level 1: synth.py oracle tables
    df = table.to_frame()                                      # pandas
    table.write("hits.csv")  /  table.write("hits.parquet")

Both builders produce the same columns, so the fit code (models.py, fit.py) has one input shape.
The victim position the server used is a small latent variable per hit (PLAN 15.3): every row
keeps its candidates (``table.candidates[i]``, a list of dicts with the position, on-ground flag,
prior probability and the residual motion under each hypothesis of shadow.py), and the flat
``victim_*`` / ``r_*`` columns hold the candidate with the highest prior. The fit re-picks per
hit (fit.py).

numpy is required; pandas only for ``to_frame``/``write``.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from . import shadow as shadow_mod

HYPOTHESES = shadow_mod.HYPOTHESES

# Column order of the flat table (pair rows and oracle rows have the same keys).
COLUMNS = (
    # identity and context
    "id", "source", "pair", "label", "cause", "server_tick", "scenario", "auto", "degraded",
    "alignment_ok", "alignment_sigma", "lag_ticks", "combo_index", "ticks_since_previous_hit",
    "ping_attacker_ms", "ping_victim_ms", "follow_ups", "regime", "packets",
    # targets
    "s12_x", "s12_y", "s12_z", "v_x", "v_y", "v_z", "v_h", "v_dir_deg", "v_along_d", "v_along_look",
    # attacker
    "attacker_file", "attacker_x", "attacker_y", "attacker_z", "attacker_yaw", "attacker_pitch",
    "attacker_sprint", "sprint_source", "sprint_agree", "attacker_client_sprinting",
    "ticks_since_sprint_start", "knockback_level", "held_item", "attacker_motion_x",
    "attacker_motion_y", "attacker_motion_z", "attacker_on_ground", "attacker_fall_distance",
    "attacker_critical", "reach",
    # victim (highest-prior candidate)
    "victim_file", "victim_move_index", "victim_x", "victim_y", "victim_z", "victim_on_ground",
    "victim_prior", "n_candidates", "victim_ticks_airborne", "victim_client_motion_x",
    "victim_client_motion_y", "victim_client_motion_z", "victim_sprinting", "victim_sneaking",
    "victim_blocking", "victim_input_forward", "victim_input_strafe", "knockback_resistance",
    "victim_potions", "victim_slipperiness", "victim_collided_h", "victim_collided_v",
    "external_kb_age", "r_uncertain",
    # reconstructed
    "r_legacy_x", "r_legacy_y", "r_legacy_z", "r_client_x", "r_client_y", "r_client_z",
    "r_zero_x", "r_zero_y", "r_zero_z",
    "d_x", "d_z", "d_len", "d_hat_x", "d_hat_z", "rel_height",
)

NAN = math.nan


@dataclass
class HitTable:
    rows: List[Dict[str, Any]]
    candidates: List[List[Dict[str, Any]]]
    meta: Dict[str, Any] = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.rows)

    def column(self, name: str, dtype=float) -> np.ndarray:
        values = [r.get(name) for r in self.rows]
        if dtype is float:
            return np.array([NAN if v is None else float(v) for v in values], dtype=np.float64)
        if dtype is bool:
            return np.array([bool(v) for v in values], dtype=bool)
        if dtype is int:
            return np.array([0 if v is None else int(v) for v in values], dtype=np.int64)
        return np.array(values, dtype=object)

    def subset(self, index: Iterable[int]) -> "HitTable":
        idx = list(index)
        return HitTable([self.rows[i] for i in idx], [self.candidates[i] for i in idx], dict(self.meta))

    def concat(self, other: "HitTable") -> "HitTable":
        offset = len(self.rows)
        rows = list(self.rows)
        for r in other.rows:
            r = dict(r)
            r["id"] = offset + int(r.get("id") or 0)
            rows.append(r)
        return HitTable(rows, self.candidates + other.candidates, dict(self.meta))

    def to_frame(self):
        import pandas as pd
        df = pd.DataFrame([{c: r.get(c) for c in COLUMNS} for r in self.rows], columns=list(COLUMNS))
        df["candidates"] = [json.dumps(c, default=_json_default) for c in self.candidates]
        return df

    def write(self, path: str) -> None:
        df = self.to_frame()
        if path.endswith(".parquet"):
            df.to_parquet(path, index=False)
        else:
            df.to_csv(path, index=False)


def _json_default(o: Any) -> Any:
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o).__name__)


# ---------------------------------------------------------------------------- derived columns

def _derived(row: Dict[str, Any]) -> None:
    """Targets in blocks/tick and their projections; d = attacker - victim."""
    raw = (row.get("s12_x"), row.get("s12_y"), row.get("s12_z"))
    if None not in raw:
        vx, vy, vz = (raw[0] / 8000.0, raw[1] / 8000.0, raw[2] / 8000.0)
    else:
        vx = vy = vz = NAN
    row["v_x"], row["v_y"], row["v_z"] = vx, vy, vz
    row["v_h"] = math.hypot(vx, vz)
    row["v_dir_deg"] = math.degrees(math.atan2(-vx, vz)) if row["v_h"] > 0 else NAN
    ax, az = row.get("attacker_x"), row.get("attacker_z")
    px, pz = row.get("victim_x"), row.get("victim_z")
    if None not in (ax, az, px, pz):
        dx, dz = ax - px, az - pz
        dl = math.hypot(dx, dz)
        row["d_x"], row["d_z"], row["d_len"] = dx, dz, dl
        row["d_hat_x"], row["d_hat_z"] = (dx / dl, dz / dl) if dl > 0 else (NAN, NAN)
        # along the attacker -> victim axis (away from the attacker), i.e. along -d
        row["v_along_d"] = -(vx * dx + vz * dz) / dl if dl > 0 else NAN
        if row.get("attacker_y") is not None and row.get("victim_y") is not None:
            row["rel_height"] = row["victim_y"] - row["attacker_y"]
    yaw = row.get("attacker_yaw")
    if yaw is not None:
        a = math.radians(yaw)
        row["v_along_look"] = vx * -math.sin(a) + vz * math.cos(a)


def _flatten_candidate(row: Dict[str, Any], cand: Optional[Dict[str, Any]]) -> None:
    if cand is None:
        for k in ("victim_move_index", "victim_x", "victim_y", "victim_z", "victim_on_ground", "victim_prior"):
            row.setdefault(k, None)
        for h in HYPOTHESES:
            for i, ax in enumerate("xyz"):
                row.setdefault("r_%s_%s" % (h, ax), NAN)
        return
    row["victim_move_index"] = cand.get("move_index")
    row["victim_x"], row["victim_y"], row["victim_z"] = cand["x"], cand["y"], cand["z"]
    row["victim_on_ground"] = bool(cand["onGround"])
    row["victim_prior"] = cand.get("prob")
    row["victim_ticks_airborne"] = cand.get("ticks_airborne")
    row["external_kb_age"] = cand.get("external_kb_age")
    row["r_uncertain"] = bool(cand.get("r_uncertain", False))
    for h in HYPOTHESES:
        r = cand["r"][h]
        for i, ax in enumerate("xyz"):
            row["r_%s_%s" % (h, ax)] = r[i]


def best_candidate(cands: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not cands:
        return None
    return max(cands, key=lambda c: (c.get("prob") or 0.0, -abs(c.get("offset") or 0)))


# ---------------------------------------------------------------------------- level 1: oracle

def from_oracle(table: Mapping[str, np.ndarray], wire: str = "auto", name: str = "oracle") -> HitTable:
    """A hit table from ``synth.oracle_table`` output (PLAN 16.1 level 1).

    ``wire`` picks the target integers: ``s12`` (the 1.8 encoding of the velocity), ``via`` (the
    S12 a 1.8 client gets from ViaBackwards for the LpVec3 of a Selenium server), ``auto`` (via
    when the table has LpVec3 columns, else s12). One candidate per hit (the true position); the
    ``legacy`` residual is the server's true motion, ``client`` is unavailable (NaN).
    """
    from .reference.wire import via_backwards_s12

    n = len(table["attacker_x"])
    if wire == "auto":
        wire = "via" if "lp_scale" in table else "s12"
    rows: List[Dict[str, Any]] = []
    cands: List[List[Dict[str, Any]]] = []
    for i in range(n):
        if wire == "via":
            s12 = via_backwards_s12((int(table["lp_scale"][i]), int(table["lp_x"][i]),
                                     int(table["lp_y"][i]), int(table["lp_z"][i])))
        else:
            s12 = (int(table["s12_x"][i]), int(table["s12_y"][i]), int(table["s12_z"][i]))
        r = (float(table["victim_motion_x"][i]), float(table["victim_motion_y"][i]), float(table["victim_motion_z"][i]))
        cand = {
            "move_index": 0, "offset": 0, "prob": 1.0,
            "x": float(table["victim_x"][i]), "y": float(table["victim_y"][i]), "z": float(table["victim_z"][i]),
            "onGround": bool(table["victim_on_ground"][i]),
            "r": {"legacy": r, "client": (NAN, NAN, NAN), "zero": (0.0, 0.0, 0.0)},
            "ticks_airborne": int(table["packets"][i]) if not bool(table["victim_on_ground"][i]) else 0,
            "external_kb_age": None,
        }
        packet_sent = bool(table["packet_sent"][i]) if "packet_sent" in table else True
        row: Dict[str, Any] = {
            "id": i, "source": "oracle", "pair": name, "label": "matched" if packet_sent else "matched_no_velocity",
            "cause": "melee", "server_tick": i, "scenario": str(table["regime"][i]), "auto": False,
            "degraded": False, "alignment_ok": True, "alignment_sigma": 0.0, "lag_ticks": 0,
            "combo_index": 0, "ticks_since_previous_hit": None, "ping_attacker_ms": None,
            "ping_victim_ms": None, "follow_ups": 0, "regime": str(table["regime"][i]),
            "packets": int(table["packets"][i]),
            "s12_x": s12[0], "s12_y": s12[1], "s12_z": s12[2],
            "attacker_file": "oracle", "attacker_x": float(table["attacker_x"][i]),
            "attacker_y": float(table["attacker_y"][i]), "attacker_z": float(table["attacker_z"][i]),
            # the oracle yaw is already the server's; both server_yaw rules are idempotent on it
            "attacker_yaw": float(table["attacker_yaw"][i]), "attacker_pitch": 0.0,
            "attacker_sprint": bool(table["attacker_sprinting"][i]), "sprint_source": "oracle",
            "sprint_agree": True, "attacker_client_sprinting": bool(table["attacker_sprinting"][i]),
            "ticks_since_sprint_start": None, "knockback_level": int(table["knockback_level"][i]),
            "held_item": None, "attacker_motion_x": None, "attacker_motion_y": None, "attacker_motion_z": None,
            "attacker_on_ground": None, "attacker_fall_distance": None, "attacker_critical": None, "reach": None,
            "victim_file": "oracle", "n_candidates": 1, "victim_client_motion_x": None,
            "victim_client_motion_y": None, "victim_client_motion_z": None, "victim_sprinting": None,
            "victim_sneaking": None, "victim_blocking": None, "victim_input_forward": None,
            "victim_input_strafe": None, "knockback_resistance": float(table["knockback_resistance"][i]),
            "victim_potions": None, "victim_slipperiness": None, "victim_collided_h": None,
            "victim_collided_v": None,
        }
        _flatten_candidate(row, cand)
        _derived(row)
        rows.append(row)
        cands.append([cand])
    return HitTable(rows, cands, {"source": "oracle", "wire": wire, "name": name})


# ------------------------------------------------------------------------- level 2/3: pair.json

def _file_annotations(path: Optional[str]) -> Dict[str, Any]:
    """SCENARIO labels and AUTO_INPUT clicks of one .prc file (empty if it cannot be read)."""
    out: Dict[str, Any] = {"scenarios": [], "auto_click_ticks": set(), "auto_runs": []}
    if not path or not os.path.exists(path):
        return out
    try:
        from prc.container import PrcFile
        from prc.records import decode_payload
    except Exception:  # pragma: no cover - prc is part of the repository
        return out
    try:
        with PrcFile.open(path) as pf:
            run_start = None
            for fr in pf.frames():
                if fr.type_id == 0x13:
                    d = decode_payload(0x13, fr.payload)
                    if d and "_error" not in d:
                        out["scenarios"].append((fr.seq, d.get("name")))
                elif fr.type_id == 0x15:
                    d = decode_payload(0x15, fr.payload) or {}
                    ev = d.get("event")
                    if ev == "RUN_START":
                        run_start = fr.seq
                    elif ev == "RUN_END":
                        out["auto_runs"].append((run_start, fr.seq))
                        run_start = None
                    elif ev == "KEY" and d.get("action") == "click":
                        # a synthetic click (FORMAT.md 7: only the attack binding is clicked)
                        out["auto_click_ticks"].add(fr.tick)
            if run_start is not None:
                out["auto_runs"].append((run_start, None))
    except Exception:
        return out
    return out


def _scenario_at(scenarios: Sequence[Tuple[int, Any]], seq: Optional[int]) -> Optional[str]:
    if seq is None:
        return None
    name = None
    for s, n in scenarios:
        if s <= seq:
            name = n
        else:
            break
    return name


def _ping(doc: Mapping[str, Any], key: Optional[str]) -> Optional[float]:
    for f in doc.get("files", ()):
        if f.get("key") == key:
            ping = (f.get("clock") or {}).get("ping") or {}
            return f.get("rtt_calibrated_ms") or ping.get("rtt_ms")
    return None


def from_pair(doc: Mapping[str, Any], name: str = "pair", labels: Sequence[str] = ("matched",),
              shadow_params: shadow_mod.ShadowParams = shadow_mod.ShadowParams(),
              read_files: bool = True) -> HitTable:
    """The hit table of one pair.json document (docs/PAIR_FORMAT.md).

    Rows: hits whose label is in ``labels`` and that have velocity integers. Victim candidates
    come from ``victim_position.candidates``; the residual motion under each hypothesis from the
    shadow model over ``streams`` (rows without streams get NaN residuals for legacy/client).
    ``read_files``: read the .prc files named in ``files`` for SCENARIO labels and the AUTO_INPUT
    click flag (silently skipped if a file is not found).
    """
    shadows = shadow_mod.shadow_for_pair(doc, shadow_params)
    files = {f.get("key"): f for f in doc.get("files", ())}
    ann = {k: (_file_annotations(f.get("path")) if read_files else _file_annotations(None)) for k, f in files.items()}
    rows: List[Dict[str, Any]] = []
    cands_all: List[List[Dict[str, Any]]] = []
    last_tick: Dict[Tuple[Any, Any], int] = {}
    combo: Dict[Tuple[Any, Any], int] = {}
    for h in doc.get("hits", ()):
        if h.get("label") not in labels:
            continue
        vel = h.get("velocity") or {}
        raw = vel.get("raw")
        if raw is None:
            continue
        att = h.get("attacker") or {}
        apos = att.get("position") or {}
        arot = att.get("rotation") or {}
        degraded = att.get("file") is None or apos.get("source") not in (None, "attacker_tx")
        if apos.get("x") is None and apos.get("raw") is not None:
            prec = apos.get("precision_blocks") or (1.0 / 32.0)
            apos = {"x": apos["raw"][0] * prec, "y": apos["raw"][1] * prec, "z": apos["raw"][2] * prec}
        yaw = arot.get("yaw")
        if yaw is None and arot.get("yaw_raw") is not None:
            yaw = arot["yaw_raw"] * 360.0 / 256.0
        if apos.get("x") is None or yaw is None:
            continue
        sprint = att.get("sprint") or {}
        rec = att.get("attack_record") or {}
        vfile = vel.get("file")
        sh = shadows.get(vfile)
        vstate = vel.get("victim_state") or {}

        cands: List[Dict[str, Any]] = []
        for c in (h.get("victim_position") or {}).get("candidates") or ():
            mi = c.get("move_index")
            kind = c.get("kind", "move")
            if kind == "move":
                rs = {hyp: (sh.at(hyp, mi) if sh is not None else ((0.0, 0.0, 0.0) if hyp == "zero" else (NAN, NAN, NAN)))
                      for hyp in HYPOTHESES}
            else:
                # a position the server set (S08 / spawn): the motion is what the shadow held after
                # the last movement packet before it; at spawn, a player standing on the ground
                # (0, (0 - 0.08) * 0.98, 0), as after any server tick on the ground (assumption: a
                # 1.8.8 server holds 0 until the first movement packet, the synthetic server the
                # standing value; the two differ only in r.y and only before the first packet)
                mi = c.get("residual_move_index")
                if mi is None:
                    legacy = (0.0, shadow_mod.GROUND_MOTION_Y, 0.0)
                else:
                    legacy = sh.at("legacy", mi) if sh is not None else (NAN, NAN, NAN)
                rs = {"legacy": legacy, "client": (NAN, NAN, NAN), "zero": (0.0, 0.0, 0.0)}
            airborne = int(sh.ticks_airborne[mi]) if sh is not None and mi is not None and mi < len(sh.ticks_airborne) else None
            ext = None
            if sh is not None and mi is not None and mi < len(sh.last_external):
                lt = sh.last_external[mi]
                if lt == lt:
                    ext = float(h.get("server_tick") or 0) - lt
            unc = bool(sh.uncertain[mi]) if sh is not None and mi is not None and mi < len(sh.uncertain) else False
            cands.append({
                "move_index": mi if kind == "move" else None, "kind": kind,
                "offset": c.get("offset"),
                "prob": c.get("prob"), "seq": c.get("seq"),
                "x": c["x"], "y": c["y"], "z": c["z"], "onGround": bool(c.get("onGround")),
                "r": rs, "ticks_airborne": airborne, "external_kb_age": ext, "r_uncertain": unc,
            })
        if not cands:
            vp = (h.get("victim") or {}).get("position") or {}
            if vp.get("raw") is not None:
                prec = vp.get("precision_blocks") or (1.0 / 32.0)
                cands.append({"move_index": None, "offset": 0, "prob": 1.0, "seq": None,
                              "x": vp["raw"][0] * prec, "y": vp["raw"][1] * prec, "z": vp["raw"][2] * prec,
                              "onGround": bool(vstate.get("onGround", True)),
                              "r": {"legacy": (NAN, NAN, NAN), "client": (NAN, NAN, NAN), "zero": (0.0, 0.0, 0.0)},
                              "ticks_airborne": None, "external_kb_age": None})
                degraded = True
            else:
                continue

        akey = att.get("file")
        pair_key = (att.get("entity_id"), vel.get("entity_id"))
        tick = h.get("server_tick")
        if pair_key in last_tick and tick is not None and tick - last_tick[pair_key] <= 30:
            combo[pair_key] += 1
        else:
            combo[pair_key] = 0
        if tick is not None:
            last_tick[pair_key] = tick
        a_ann = ann.get(akey) or {"scenarios": [], "auto_click_ticks": set()}
        v_ann = ann.get(vfile) or {"scenarios": []}
        scenario = _scenario_at(a_ann["scenarios"], att.get("c02_seq")) or _scenario_at(v_ann["scenarios"], vel.get("seq"))
        auto = att.get("client_tick") in a_ann["auto_click_ticks"] if akey else False
        motion = rec.get("motion") or (None, None, None)
        vmotion = vstate.get("motion") or (None, None, None)
        held = att.get("held_item") or {}
        al = h.get("alignment") or {}
        row: Dict[str, Any] = {
            "id": len(rows), "source": "pair", "pair": name, "label": h.get("label"), "cause": h.get("cause"),
            "server_tick": tick, "scenario": scenario, "auto": bool(auto), "degraded": bool(degraded),
            "alignment_ok": al.get("ok"), "alignment_sigma": al.get("sigma_ticks"), "lag_ticks": h.get("lag_ticks"),
            "combo_index": combo[pair_key], "ticks_since_previous_hit": h.get("ticks_since_previous_hit"),
            "ping_attacker_ms": _ping(doc, akey), "ping_victim_ms": _ping(doc, vfile),
            "follow_ups": len(vel.get("follow_ups") or ()), "regime": None, "packets": None,
            "s12_x": int(raw[0]), "s12_y": int(raw[1]), "s12_z": int(raw[2]),
            "attacker_file": akey, "attacker_x": apos["x"], "attacker_y": apos.get("y"), "attacker_z": apos["z"],
            "attacker_yaw": float(yaw), "attacker_pitch": arot.get("pitch"),
            "attacker_sprint": bool(sprint.get("server")), "sprint_source": sprint.get("source"),
            "sprint_agree": sprint.get("agree"), "attacker_client_sprinting": sprint.get("client_sprinting"),
            "ticks_since_sprint_start": sprint.get("server_ticks_since_sprint_start", sprint.get("ticks_since_sprint_start")),
            "knockback_level": int(att.get("knockback_level") or 0), "held_item": held.get("id"),
            "attacker_motion_x": motion[0], "attacker_motion_y": motion[1], "attacker_motion_z": motion[2],
            "attacker_on_ground": att.get("on_ground_sent"), "attacker_fall_distance": rec.get("fall_distance"),
            "attacker_critical": rec.get("critical_conditions"), "reach": rec.get("reach_distance"),
            "victim_file": vfile, "n_candidates": len(cands),
            "victim_client_motion_x": vmotion[0], "victim_client_motion_y": vmotion[1],
            "victim_client_motion_z": vmotion[2], "victim_sprinting": vstate.get("sprinting"),
            "victim_sneaking": vstate.get("sneaking"), "victim_blocking": vstate.get("blocking"),
            "victim_input_forward": vstate.get("inputForward"), "victim_input_strafe": vstate.get("inputStrafe"),
            "knockback_resistance": float(vstate.get("knockbackResistance") or 0.0),
            "victim_potions": json.dumps(vstate.get("potionEffects")) if vstate.get("potionEffects") else None,
            "victim_slipperiness": vstate.get("groundSlipperiness"),
            "victim_collided_h": vstate.get("collidedHorizontally"),
            "victim_collided_v": vstate.get("collidedVertically"),
        }
        _flatten_candidate(row, best_candidate(cands))
        _derived(row)
        rows.append(row)
        cands_all.append(cands)
    return HitTable(rows, cands_all, {"source": "pair", "name": name, "mode": doc.get("mode")})


def load_pairs(paths: Sequence[str], **kw) -> HitTable:
    """Hit tables of several pair.json files, concatenated (``pair`` column = file name)."""
    table: Optional[HitTable] = None
    for p in paths:
        with open(p) as fh:
            doc = json.load(fh)
        t = from_pair(doc, name=os.path.basename(p), **kw)
        table = t if table is None else table.concat(t)
    return table if table is not None else HitTable([], [])


__all__ = ["COLUMNS", "HYPOTHESES", "HitTable", "from_oracle", "from_pair", "load_pairs", "best_candidate"]
