"""Tier 1 of PLAN.md 16.4: the parametric vanilla-family knockback model, quantization detection,
and the candidate-formula interface of 16.7.

The model (one function, vectorized over hits)::

    vx = r.x / fH - h * gH * d^.x + extra_x
    vz = r.z / fH - h * gH * d^.z + extra_z
    vy = min(r.y / fV + v * gV, vLimit) + eV * sV * [p > 0]
    p  = kbLevel / kbDivisor + sprintPower * [attacker sprinting]
    extra = eH * sH * p * (-sin yaw, cos yaw)
    gH, gV only when the victim is on the ground, sH, sV only when the attacker is sprinting
    sent = quantize(v)

is evaluated with the arithmetic of a server family, so that it reproduces the server's integers
exactly when the parameters are right:

``exact``: double arithmetic throughout and ``Math.sin``/``Math.cos`` of the yaw in radians (no
sine table): a server that computes knockback without the lookup table.

``legacy`` (Spigot 1.8.8; reference/spigot_1_8_8.py, EntityHuman.attack, EntityLiving.a(Entity,
float, double, double), MathHelper): the attacker-victim length is ``MathHelper.sqrt`` rounded to
float, the motion is divided in place, the extra push is a float product
``-sin(yaw * 3.1415927F / 180F) * (float) p * (float) eH`` with the 1.8.8 sine table (index
truncated in float), the yaw is held as ``yaw % 360F``.

``modern`` (Selenium on 26.4; reference/_selenium.py and selenium_legacy/detailed): double
length and powers, the knockback event round trip ``o + ((o + (v - o)) - o)``, the extra power
as a float ``level / enchantmentFriction + sprintExtraPower`` turned into float amounts, the 26.4
sine table (index rounded, odd symmetry), the yaw wrapped to [-180, 180).

Quantization modes (reference/wire.py): ``trunc`` = ``(int)(clamp(v, 3.9) * 8000)`` (1.8.8),
``round`` = ``round(v * 8000)``, ``lp_round`` = LpVec3 then ViaBackwards >= 5.10 rounding,
``lp_trunc`` = LpVec3 then the older ViaBackwards truncation.

Candidate formulas (16.7): a Python file with ``apply(hit: HitInputs, params) -> HitOutput``
(the reference signature), ``DEFAULTS`` (the free parameters are its numeric entries) and
optionally ``server_yaw(client_yaw)``, ``NAME``, ``WIRE`` (a quantization mode). The reference
modules are candidates in this form.

numpy only (no scipy).
"""

from __future__ import annotations

import importlib.util
import math
import os
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from . import javamath as jm

FLAVOURS = ("legacy", "modern", "exact")
QUANTIZATIONS = ("trunc", "round", "lp_round", "lp_trunc")


@dataclass(frozen=True)
class ParamSpec:
    name: str
    vanilla: float
    lower: float
    upper: float
    # Readable name in the vanilla-family notation of PLAN 16.4 and the matching Selenium key.
    symbol: str
    selenium: Optional[str] = None


PARAMS: Tuple[ParamSpec, ...] = (
    ParamSpec("horizontal", jm.widen(jm.f32(0.4)), 0.0, 5.0, "h", "horizontal"),
    ParamSpec("vertical", jm.widen(jm.f32(0.4)), -2.0, 5.0, "v", "vertical"),
    ParamSpec("horizontalFriction", 2.0, 0.05, 1e6, "fH", "horizontalFriction"),
    ParamSpec("verticalFriction", 2.0, 0.05, 1e6, "fV", "verticalFriction"),
    ParamSpec("extraHorizontal", 0.5, -5.0, 5.0, "eH", "extraHorizontal"),
    ParamSpec("extraVertical", 0.1, -5.0, 5.0, "eV", "extraVertical"),
    ParamSpec("verticalLimit", 0.4000000059604645, -5.0, math.inf, "vLimit", "verticalLimit"),
    ParamSpec("groundHorizontal", 1.0, -10.0, 10.0, "gH", "groundHorizontal"),
    ParamSpec("groundVertical", 1.0, -10.0, 10.0, "gV", "groundVertical"),
    ParamSpec("sprintHorizontal", 1.0, -10.0, 10.0, "sH", "sprintHorizontal"),
    ParamSpec("sprintVertical", 1.0, -10.0, 10.0, "sV", "sprintVertical"),
    ParamSpec("sprintExtraPower", 1.0, 0.0, 10.0, "sprintPower", "sprintExtraPower"),
    ParamSpec("knockbackDivisor", 1.0, 0.05, 100.0, "kbDiv", "enchantmentFriction"),
)
PARAM_NAMES = tuple(p.name for p in PARAMS)
SPEC = {p.name: p for p in PARAMS}
VANILLA: Dict[str, float] = {p.name: p.vanilla for p in PARAMS}


def vanilla_params(**changes: float) -> Dict[str, float]:
    out = dict(VANILLA)
    out.update(changes)
    return out


def params_from_reference(name: str, params: Optional[Mapping[str, object]] = None) -> Dict[str, float]:
    """The tier-1 parameters that equal a reference module with ``params`` (for checking a fit)."""
    from .reference import REFERENCES
    module = REFERENCES[name]
    if name == "spigot_1_8_8":
        return dict(VANILLA)
    p = dict(module.DEFAULTS)
    if params:
        p.update(params)
    out = dict(VANILLA)
    for spec in PARAMS:
        if spec.selenium in p:
            out[spec.name] = float(p[spec.selenium])
    return out


# ------------------------------------------------------------------------------- inputs

@dataclass
class Inputs:
    """Per-hit model inputs as numpy arrays (one hit per element)."""

    attacker_x: np.ndarray
    attacker_z: np.ndarray
    victim_x: np.ndarray
    victim_z: np.ndarray
    yaw: np.ndarray            # client yaw (float32 values as sent); the flavour applies server_yaw
    sprint: np.ndarray         # bool, server-side sprint flag
    level: np.ndarray          # int, Knockback enchantment level
    r_x: np.ndarray
    r_y: np.ndarray
    r_z: np.ndarray
    on_ground: np.ndarray      # bool, victim's server-side on-ground flag
    resistance: np.ndarray     # knockbackResistance
    base_applied: Optional[np.ndarray] = None  # bool latent for 0 < resistance < 1

    def __len__(self) -> int:
        return len(self.attacker_x)

    def take(self, idx) -> "Inputs":
        return Inputs(**{k: (None if v is None else v[idx]) for k, v in self.__dict__.items()})


def inputs_from_arrays(**arrays) -> Inputs:
    return Inputs(**{k: np.asarray(v) for k, v in arrays.items()})


# ------------------------------------------------------------------------- arithmetic helpers

_LEGACY_TABLE = None
_MODERN_TABLE = None


def _tables():
    global _LEGACY_TABLE, _MODERN_TABLE
    if _LEGACY_TABLE is None:
        _LEGACY_TABLE = jm.legacy_sin_table()
        _MODERN_TABLE = jm.modern_sin_table()
    return _LEGACY_TABLE, _MODERN_TABLE


def server_yaw(yaw: np.ndarray, flavour: str) -> np.ndarray:
    """float32 server yaw: ``yaw % 360F`` (1.8.8) or ``wrapDegrees(yaw) % 360F`` (26.4)."""
    y = np.asarray(yaw, dtype=np.float32)
    with np.errstate(invalid="ignore"):
        y = np.where(np.isfinite(y), y, np.float32(0.0)).astype(np.float32)
        full = np.float32(360.0)
        if flavour == "legacy":
            return np.fmod(y, full).astype(np.float32)
        if flavour == "exact":
            return y
        half = np.float32(180.0)
        n = np.fmod(y, full).astype(np.float32)
        n = np.where(n >= half, (n - full).astype(np.float32), n).astype(np.float32)
        n = np.where(n < -half, (n + full).astype(np.float32), n).astype(np.float32)
        return np.fmod(n, full).astype(np.float32)


def legacy_sin_cos(yaw32: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """MathHelper.sin/cos(yaw * 3.1415927F / 180.0F) of 1.8.8, float32."""
    table, _ = _tables()
    with np.errstate(over="ignore", invalid="ignore"):
        angle = (yaw32 * jm.LEGACY_PI_F / jm.LEGACY_180_F).astype(np.float32)
        a = (angle * np.float32(10430.378)).astype(np.float32)
        si = a.astype(np.int64) & 65535
        ci = (a + np.float32(16384.0)).astype(np.float32).astype(np.int64) & 65535
    return table[si], table[ci]


def modern_sin_cos(yaw32: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Mth.sin/cos((double) (yaw * Mth.DEG_TO_RAD)) of 26.4, float32."""
    _, table = _tables()
    with np.errstate(over="ignore", invalid="ignore"):
        angle = (yaw32 * jm.MODERN_DEG_TO_RAD).astype(np.float32).astype(np.float64)
        scale = 10430.378350470453
        pos = angle >= 0.0
        a = np.abs(angle)
        si = (a * scale + 0.5).astype(np.int64) & 65535
        ci = ((a * scale + 16384.0) + 0.5).astype(np.int64) & 65535
    s = np.where(pos, table[si], -table[si]).astype(np.float32)
    c = table[ci]
    return s, c


def exact_sin_cos(yaw32: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Math.sin/cos(Math.toRadians(yaw)) in double: a server that does not use a sine table."""
    a = np.asarray(yaw32, dtype=np.float64) * 0.017453292519943295
    return np.sin(a), np.cos(a)


def _java_round(v: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        f = np.floor(v)
        out = f + ((v - f) >= 0.5)
    return np.where(np.isfinite(v), out, 0.0)


def _lp_roundtrip(vx: np.ndarray, vy: np.ndarray, vz: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """LpVec3.write then LpVec3.read (reference/wire.py), vectorized."""
    lim = 1.7179869183E10
    comps = []
    for v in (vx, vy, vz):
        v = np.where(np.isnan(v), 0.0, np.clip(v, -lim, lim))
        comps.append(v)
    x, y, z = comps
    cb = np.maximum(np.abs(x), np.maximum(np.abs(y), np.abs(z)))
    zero = cb < 3.051944088384301E-5
    scale = np.where(zero, 1.0, np.ceil(cb))
    out = []
    for v in (x, y, z):
        packed = _java_round((v / scale * 0.5 + 0.5) * 32766.0).astype(np.int64)
        un = np.minimum((packed & 32767).astype(np.float64), 32766.0) * 2.0 / 32766.0 - 1.0
        out.append(np.where(zero, 0.0, un * scale))
    return out[0], out[1], out[2]


def quantize(vx: np.ndarray, vy: np.ndarray, vz: np.ndarray, mode: str) -> np.ndarray:
    """(n, 3) int64 of the integers a 1.8 client receives."""
    if mode == "trunc":
        out = []
        for v in (vx, vy, vz):
            with np.errstate(invalid="ignore"):
                c = np.where(v < -3.9, -3.9, v)
                c = np.where(c > 3.9, 3.9, c)
                q = np.where(np.isnan(c), 0.0, np.trunc(c * 8000.0))
            out.append(q)
        return np.stack(out, axis=1).astype(np.int64)
    if mode in ("lp_round", "lp_trunc"):
        vx, vy, vz = _lp_roundtrip(vx, vy, vz)
    out = []
    for v in (vx, vy, vz):
        with np.errstate(invalid="ignore", over="ignore"):
            if mode in ("round", "lp_round"):
                q = _java_round(v * 8000.0)
            elif mode == "lp_trunc":
                q = np.where(np.isfinite(v), np.trunc(v * 8000.0), 0.0)
            else:
                raise ValueError("unknown quantization %r (known: %s)" % (mode, ", ".join(QUANTIZATIONS)))
        out.append(np.clip(q, -32768, 32767))
    return np.stack(out, axis=1).astype(np.int64)


def quant_band(raw: np.ndarray, mode: str) -> Tuple[np.ndarray, np.ndarray]:
    """[lo, hi] of v * 8000 that gives ``raw`` under ``mode`` (lp modes widened by the LpVec3 step)."""
    raw = raw.astype(np.float64)
    if mode in ("trunc", "lp_trunc"):
        lo = np.where(raw > 0, raw, np.where(raw < 0, raw - 1.0, -1.0))
        hi = np.where(raw > 0, raw + 1.0, np.where(raw < 0, raw, 1.0))
    else:
        lo, hi = raw - 0.5, raw + 0.5
    if mode.startswith("lp"):
        # one LpVec3 step for scale 1 is 2 / 32766 * 8000 ~ 0.49 units; half of it either side
        lo = lo - 0.25
        hi = hi + 0.25
    return lo, hi


# ------------------------------------------------------------------------------ the model

def predict(x: Inputs, p: Mapping[str, float], flavour: str = "legacy") -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The velocity (three float64 arrays) the vanilla-family model gives for every hit."""
    h = float(p["horizontal"])
    v = float(p["vertical"])
    fH = float(p["horizontalFriction"])
    fV = float(p["verticalFriction"])
    eH = float(p["extraHorizontal"])
    eV = float(p["extraVertical"])
    vlim = float(p["verticalLimit"])
    gH = float(p["groundHorizontal"])
    gV = float(p["groundVertical"])
    sH = float(p["sprintHorizontal"])
    sV = float(p["sprintVertical"])
    sp = float(p["sprintExtraPower"])
    kbdiv = float(p["knockbackDivisor"])

    ground = np.asarray(x.on_ground, dtype=bool)
    sprint = np.asarray(x.sprint, dtype=bool)
    rx = np.asarray(x.r_x, dtype=np.float64)
    ry = np.asarray(x.r_y, dtype=np.float64)
    rz = np.asarray(x.r_z, dtype=np.float64)
    d0 = np.asarray(x.attacker_x, dtype=np.float64) - np.asarray(x.victim_x, dtype=np.float64)
    d1 = np.asarray(x.attacker_z, dtype=np.float64) - np.asarray(x.victim_z, dtype=np.float64)
    yaw32 = server_yaw(x.yaw, flavour)
    hp = np.where(ground, h * gH, h)
    vp = np.where(ground, v * gV, v)
    res = np.asarray(x.resistance, dtype=np.float64)
    if x.base_applied is not None:
        base = np.asarray(x.base_applied, dtype=bool)
    else:
        base = res <= 0.0
        base = base | ((res > 0.0) & (res < 1.0))  # unknown draw: assume applied
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        level32 = np.asarray(x.level).astype(np.float32)
        p32 = (level32 / np.float32(kbdiv)).astype(np.float32)
        p32 = (p32 + np.where(sprint, np.float32(sp), np.float32(0.0))).astype(np.float32)
        if flavour == "legacy":
            f1 = np.sqrt(d0 * d0 + d1 * d1).astype(np.float32).astype(np.float64)
            bx = rx / fH - (d0 / f1) * hp
            by = ry / fV + vp
            bz = rz / fH - (d1 / f1) * hp
            by = np.where(by > vlim, vlim, by)
            mx = np.where(base, bx, rx)
            my = np.where(base, by, ry)
            mz = np.where(base, bz, rz)
            extra = p32 > np.float32(0.0)
            s, c = legacy_sin_cos(yaw32)
            e32 = np.where(sprint, np.float32(eH * sH), np.float32(eH)).astype(np.float32)
            ex = ((-s * p32).astype(np.float32) * e32).astype(np.float32).astype(np.float64)
            ez = ((c * p32).astype(np.float32) * e32).astype(np.float32).astype(np.float64)
            ev = np.where(sprint, eV * sV, eV)
            mx = np.where(extra, mx + ex, mx)
            my = np.where(extra, my + ev, my)
            mz = np.where(extra, mz + ez, mz)
            return mx, my, mz
        if flavour not in ("modern", "smooth", "exact"):
            raise ValueError("unknown flavour %r (known: %s, smooth)" % (flavour, ", ".join(FLAVOURS)))
        smooth = flavour in ("smooth", "exact")
        if smooth:
            # double arithmetic everywhere: differentiable in the parameters (continuous fits)
            p64 = np.asarray(x.level, dtype=np.float64) / kbdiv + np.where(sprint, sp, 0.0)
        mag = np.sqrt(d0 * d0 + d1 * d1)
        bx = rx / fH + -((d0 / mag) * hp)
        by = ry / fV + vp
        bz = rz / fH + -((d1 / mag) * hp)
        by = np.where(by > vlim, vlim, by)
        # CraftEventFactory.selenium$callEntityKnockbackEvent: o + ((o + (v - o)) - o)
        out = []
        for o, b in ((rx, bx), (ry, by), (rz, bz)):
            k = b - o
            lf = o + k
            api = lf - o
            out.append(np.where(base, o + api, o))
        mx, my, mz = out
        if smooth:
            mx, my, mz = (np.where(base, bx, rx), np.where(base, by, ry), np.where(base, bz, rz))
            extra = p64 > 0.0
            hpow = p64 * eH * np.where(sprint, sH, 1.0)
        else:
            power = p32.astype(np.float64)
            amount_h = (power * eH).astype(np.float32)
            amount_v = (power * eV).astype(np.float32)
            extra = (amount_h > np.float32(0.0)) | (amount_v > np.float32(0.0))
            hpow = amount_h.astype(np.float64) * np.where(sprint, sH, 1.0)
        vert = np.where(sprint, eV * sV, eV)
        s, c = exact_sin_cos(yaw32) if flavour == "exact" else modern_sin_cos(yaw32)
        ex = -(s.astype(np.float64) * hpow)
        ez = c.astype(np.float64) * hpow
        nx, ny, nz = mx + ex, my + vert, mz + ez
        finite = np.isfinite(ex) & np.isfinite(ez) & np.isfinite(nx) & np.isfinite(ny) & np.isfinite(nz)
        apply = extra & finite
        return np.where(apply, nx, mx), np.where(apply, ny, my), np.where(apply, nz, mz)


def predict_ints(x: Inputs, p: Mapping[str, float], flavour: str, quant: str) -> np.ndarray:
    vx, vy, vz = predict(x, p, flavour)
    return quantize(vx, vy, vz, quant)


def degenerate(x: Inputs) -> np.ndarray:
    """Hits whose direction the server draws at random (|d|^2 < 1e-4)."""
    d0 = np.asarray(x.attacker_x, dtype=np.float64) - np.asarray(x.victim_x, dtype=np.float64)
    d1 = np.asarray(x.attacker_z, dtype=np.float64) - np.asarray(x.victim_z, dtype=np.float64)
    return d0 * d0 + d1 * d1 < 1.0E-4


# ------------------------------------------------------------------------ candidate formulas

@dataclass
class Candidate:
    """A formula with free parameters in the reference form (PLAN 16.7)."""

    name: str
    apply: Callable[..., Any]
    defaults: Dict[str, object]
    server_yaw: Callable[[float], float]
    free: Tuple[str, ...]           # numeric DEFAULTS entries (fitted)
    wire: Optional[str] = None      # quantization mode, if the module says
    module: Optional[ModuleType] = None

    def velocities(self, x: Inputs, params: Optional[Mapping[str, object]] = None) -> Tuple[np.ndarray, np.ndarray, np.ndarray, List[Any]]:
        from .reference.types import DrawsExhausted, HitInputs
        p = dict(self.defaults)
        if params:
            p.update(params)
        n = len(x)
        out = np.full((3, n), np.nan)
        outputs: List[Any] = []
        for i in range(n):
            res = float(x.resistance[i])
            hit = HitInputs(
                attacker_x=float(x.attacker_x[i]), attacker_y=0.0, attacker_z=float(x.attacker_z[i]),
                attacker_yaw=float(self.server_yaw(float(np.float32(x.yaw[i])))),
                attacker_sprinting=bool(x.sprint[i]), knockback_level=int(x.level[i]),
                victim_x=float(x.victim_x[i]), victim_y=0.0, victim_z=float(x.victim_z[i]),
                victim_motion_x=float(x.r_x[i]), victim_motion_y=float(x.r_y[i]), victim_motion_z=float(x.r_z[i]),
                victim_on_ground=bool(x.on_ground[i]), knockback_resistance=res,
                velocity_changed_draw=0.999999 if 0.0 < res < 1.0 else None,
                knockback_draw=(0.999999 if (x.base_applied is None or x.base_applied[i]) else 0.0) if 0.0 < res < 1.0 else None,
                degenerate_draws=(0.5,) * 4,
            )
            try:
                o = self.apply(hit, p)
            except (DrawsExhausted, ValueError, ZeroDivisionError, OverflowError):
                outputs.append(None)
                continue
            outputs.append(o)
            out[:, i] = o.velocity
        return out[0], out[1], out[2], outputs

    def ints(self, x: Inputs, params: Optional[Mapping[str, object]], quant: Optional[str] = None) -> np.ndarray:
        vx, vy, vz, outputs = self.velocities(x, params)
        mode = quant or self.wire or "trunc"
        return quantize(vx, vy, vz, mode)


def candidate_from_module(module: ModuleType) -> Candidate:
    if not hasattr(module, "apply"):
        raise ValueError("a candidate module needs apply(hit, params) -> HitOutput")
    defaults = dict(getattr(module, "DEFAULTS", {}) or {})
    free = tuple(k for k, v in defaults.items() if isinstance(v, (int, float)) and not isinstance(v, bool))
    sy = getattr(module, "server_yaw", None)
    if sy is None:
        from .reference import spigot_1_8_8
        sy = spigot_1_8_8.server_yaw
    return Candidate(name=getattr(module, "NAME", module.__name__), apply=module.apply, defaults=defaults,
                     server_yaw=sy, free=free, wire=getattr(module, "WIRE", None), module=module)


def load_candidate(path_or_name: str) -> Candidate:
    """A candidate from a .py file, or a reference module by name (``spigot_1_8_8``, ...)."""
    from .reference import REFERENCES
    if path_or_name in REFERENCES:
        cand = candidate_from_module(REFERENCES[path_or_name])
        if cand.wire is None:
            cand.wire = "lp_round" if path_or_name.startswith("selenium") else "trunc"
        return cand
    if not os.path.exists(path_or_name):
        raise FileNotFoundError(path_or_name)
    name = "prcfit_candidate_" + os.path.splitext(os.path.basename(path_or_name))[0]
    spec = importlib.util.spec_from_file_location(name, path_or_name)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return candidate_from_module(module)


__all__ = ["FLAVOURS", "QUANTIZATIONS", "PARAMS", "PARAM_NAMES", "SPEC", "VANILLA", "vanilla_params",
           "params_from_reference", "Inputs", "inputs_from_arrays", "server_yaw", "quantize", "quant_band",
           "predict", "predict_ints", "degenerate", "Candidate", "candidate_from_module", "load_candidate"]
