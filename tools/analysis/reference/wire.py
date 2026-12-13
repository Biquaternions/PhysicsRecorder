"""How a velocity is quantized on the wire.

* :func:`s12_encode`: Spigot 1.8.8 ``PacketPlayOutEntityVelocity(int, double, double, double)``.
* :func:`lp_vec3_pack` / :func:`lp_vec3_unpack`: Minecraft 26.4 ``net.minecraft.network.LpVec3``
  (``write``/``read``), the encoding of ``ClientboundSetEntityMotionPacket`` on a Selenium server.
* :func:`via_backwards_s12`: what ViaBackwards turns that packet into for clients older than
  1.21.9 (EntityPacketRewriter1_21_9 with ViaVersion's LowPrecisionVectorType.read and
  ``com.viaversion.viabackwards.utils.VelocityUtil.toLegacyVelocity``; read in the ViaBackwards
  source at 5.12.3-SNAPSHOT, commit 3dc2886c). Rounding is used since ViaBackwards 5.10.0
  (commit 33d3b1db); earlier releases truncated with ``(long) (v * 8000)``. ViaRewind passes
  the shorts on to a 1.8 client unchanged.
"""

from __future__ import annotations

import math
from typing import Tuple

from ..javamath import d2i, d2l, java_clamp, java_max, java_min, java_round

Vec3 = Tuple[float, float, float]
LpVec3 = Tuple[int, int, int, int]


def s12_encode(x: float, y: float, z: float) -> Tuple[int, int, int]:
    """The three integers PacketPlayOutEntityVelocity writes as shorts."""
    limit = 3.9
    out = []
    for value in (x, y, z):
        # Two separate comparisons, as in the constructor: NaN passes both and becomes 0.
        if value < -limit:
            value = -limit
        if value > limit:
            value = limit
        out.append(d2i(value * 8000.0))
    return (out[0], out[1], out[2])


_LP_ABS_MAX = 1.7179869183E10
_LP_ABS_MIN = 3.051944088384301E-5


def _lp_sanitize(value: float) -> float:
    return 0.0 if value != value else java_clamp(value, -_LP_ABS_MAX, _LP_ABS_MAX)


def _lp_pack(value: float) -> int:
    return java_round((value * 0.5 + 0.5) * 32766.0)


def _lp_unpack(value: int) -> float:
    return java_min(float(value & 32767), 32766.0) * 2.0 / 32766.0 - 1.0


def lp_vec3_pack(x: float, y: float, z: float) -> LpVec3:
    """LpVec3.write: (scale, x, y, z); (0, 0, 0, 0) stands for the single zero byte."""
    x = _lp_sanitize(x)
    y = _lp_sanitize(y)
    z = _lp_sanitize(z)
    # Mth.absMax(x, Mth.absMax(y, z))
    chessboard = java_max(abs(x), abs(java_max(abs(y), abs(z))))
    if chessboard < _LP_ABS_MIN:
        return (0, 0, 0, 0)
    scale = d2l(float(math.ceil(chessboard)))  # Mth.ceilLong
    divisor = float(scale)
    return (scale, _lp_pack(x / divisor), _lp_pack(y / divisor), _lp_pack(z / divisor))


def lp_vec3_unpack(packed: LpVec3) -> Vec3:
    """LpVec3.read: the vector a 26.4 client (or ViaVersion) reconstructs."""
    scale, x, y, z = packed
    if scale == 0:
        return (0.0, 0.0, 0.0)
    factor = float(scale)
    return (_lp_unpack(x) * factor, _lp_unpack(y) * factor, _lp_unpack(z) * factor)


def via_backwards_legacy_velocity(value: float) -> int:
    """VelocityUtil.toLegacyVelocity: ``(short) max(-32768, min(32767, Math.round(v * 8000.0)))``."""
    return max(-32768, min(32767, java_round(value * 8000.0)))


def via_backwards_s12(packed: LpVec3) -> Tuple[int, int, int]:
    """The S12 integers a pre-1.21.9 client receives for a 26.4 motion packet via ViaBackwards."""
    x, y, z = lp_vec3_unpack(packed)
    return (
        via_backwards_legacy_velocity(x),
        via_backwards_legacy_velocity(y),
        via_backwards_legacy_velocity(z),
    )
