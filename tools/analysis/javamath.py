"""Java arithmetic needed by the reference knockback formulas, reproduced exactly.

Conventions used by every caller:

* A Java ``double`` is a Python ``float``. Python's ``+ - * /`` and ``math.sqrt`` are the same
  IEEE-754 binary64 operations Java performs.
* A Java ``float`` is a ``numpy.float32`` scalar. An operation between two ``numpy.float32``
  values is rounded to binary32, as in Java. Never mix a ``numpy.float32`` with a Python float in
  one expression: build float constants with :func:`f32` and widen with :func:`widen` where Java
  widens, so that every float/double boundary is visible in the code.
* A Java ``int``/``long`` is a Python ``int``; the helpers that produce them wrap or saturate the
  way Java does.

``math.sin`` (the C library) is used for the lookup tables, never ``numpy.sin``: the tables are
single values rounded to float, and the tests compare them with tables produced by real JVMs.
"""

from __future__ import annotations

import math
import struct
from typing import Union

import numpy as np

F32 = np.float32

INT_MIN = -(1 << 31)
INT_MAX = (1 << 31) - 1
LONG_MIN = -(1 << 63)
LONG_MAX = (1 << 63) - 1

_F32_STRUCT = struct.Struct(">f")
_F64_STRUCT = struct.Struct(">d")
_U32_STRUCT = struct.Struct(">I")
_U64_STRUCT = struct.Struct(">Q")

Number = Union[int, float, np.float32]


# --------------------------------------------------------------------------- conversions

def f32(value: Number) -> np.float32:
    """Java ``(float) value`` for a double or int, or a float literal such as ``0.4F``."""
    with np.errstate(over="ignore", invalid="ignore"):
        return np.float32(value)


def widen(value: np.float32) -> float:
    """Java's implicit float-to-double conversion (exact)."""
    if not isinstance(value, np.float32):
        raise TypeError("widen() expects a numpy.float32, got %r" % type(value).__name__)
    return float(value)


def _truncate(value: float, low: int, high: int) -> int:
    if value != value:  # NaN
        return 0
    if value >= high:
        return high
    if value <= low:
        return low
    return int(value)  # truncation toward zero


def d2i(value: float) -> int:
    """Java ``(int) value`` for a double: toward zero, saturating, NaN gives 0."""
    return _truncate(float(value), INT_MIN, INT_MAX)


def f2i(value: np.float32) -> int:
    """Java ``(int) value`` for a float."""
    if not isinstance(value, np.float32):
        raise TypeError("f2i() expects a numpy.float32, got %r" % type(value).__name__)
    return _truncate(float(value), INT_MIN, INT_MAX)


def d2l(value: float) -> int:
    """Java ``(long) value`` for a double."""
    return _truncate(float(value), LONG_MIN, LONG_MAX)


def float_bits(value: np.float32) -> int:
    """``Float.floatToRawIntBits`` as an unsigned 32-bit integer."""
    return _U32_STRUCT.unpack(_F32_STRUCT.pack(float(value)))[0]


def float_from_bits(bits: int) -> np.float32:
    """``Float.intBitsToFloat``."""
    return np.float32(_F32_STRUCT.unpack(_U32_STRUCT.pack(bits & 0xFFFFFFFF))[0])


def double_bits(value: float) -> int:
    """``Double.doubleToRawLongBits`` as an unsigned 64-bit integer."""
    return _U64_STRUCT.unpack(_F64_STRUCT.pack(value))[0]


def double_from_bits(bits: int) -> float:
    """``Double.longBitsToDouble``."""
    return _F64_STRUCT.unpack(_U64_STRUCT.pack(bits & 0xFFFFFFFFFFFFFFFF))[0]


# --------------------------------------------------------------------------- java.lang.Math

def java_min(a: float, b: float) -> float:
    """``Math.min(double, double)``: NaN if either is NaN, and -0.0 is below 0.0."""
    if a != a or b != b:
        return math.nan
    if a == 0.0 and b == 0.0:
        return a if math.copysign(1.0, a) < 0.0 else b
    return a if a <= b else b


def java_max(a: float, b: float) -> float:
    """``Math.max(double, double)``: NaN if either is NaN, and 0.0 is above -0.0."""
    if a != a or b != b:
        return math.nan
    if a == 0.0 and b == 0.0:
        return a if math.copysign(1.0, a) > 0.0 else b
    return a if a >= b else b


def java_clamp(value: float, low: float, high: float) -> float:
    """``Math.clamp(double value, double min, double max)`` (Java 21)."""
    if low != low or high != high or low > high:
        raise ValueError("invalid clamp bounds %r, %r" % (low, high))
    return java_min(high, java_max(value, low))


def java_round(value: float) -> int:
    """``Math.round(double)``: the nearest long, ties toward positive infinity."""
    if value != value:
        return 0
    if value >= LONG_MAX:
        return LONG_MAX
    if value <= LONG_MIN:
        return LONG_MIN
    floor = math.floor(value)
    # value - floor is exact for every double, so the tie test needs no tolerance.
    return floor + 1 if value - floor >= 0.5 else floor


def ddiv(a: float, b: float) -> float:
    """Java ``a / b`` for doubles: a zero divisor gives an infinity or NaN instead of raising."""
    try:
        return a / b
    except ZeroDivisionError:
        if a != a or a == 0.0:
            return math.nan
        negative = (math.copysign(1.0, a) < 0.0) != (math.copysign(1.0, b) < 0.0)
        return -math.inf if negative else math.inf


def is_finite(value: float) -> bool:
    """``Double.isFinite``."""
    return not (value != value or value in (math.inf, -math.inf))


def float_rem(a: np.float32, b: np.float32) -> np.float32:
    """Java ``a % b`` for floats (the sign follows the dividend; the result is exact)."""
    if not isinstance(a, np.float32) or not isinstance(b, np.float32):
        raise TypeError("float_rem() expects numpy.float32 operands")
    x, y = float(a), float(b)
    if x != x or y != y or x in (math.inf, -math.inf) or y == 0.0:
        return np.float32(math.nan)
    return np.float32(math.fmod(x, y))


# --------------------------------------------------------------------------- 1.8.8 MathHelper

# EntityHuman.attack writes the conversion as ``yaw * 3.1415927F / 180.0F``: a float
# multiplication followed by a float division, not one multiplication by a constant.
LEGACY_PI_F = f32(3.1415927)
LEGACY_180_F = f32(180.0)
# EntityLiving.bF (the sprint-jump impulse) writes it as one float product: yaw * 0.017453292F.
LEGACY_JUMP_DEG_TO_RAD_F = f32(0.017453292)

_LEGACY_SIN_SCALE_F = f32(10430.378)
_LEGACY_COS_OFFSET_F = f32(16384.0)

_legacy_table = None


def legacy_sin_table() -> np.ndarray:
    """``MathHelper.b`` of 1.8.8 (MathHelper static initializer): 65536 floats."""
    global _legacy_table
    if _legacy_table is None:
        table = np.empty(65536, dtype=np.float32)
        for i in range(65536):
            # (float) Math.sin((double) i * 3.141592653589793D * 2.0D / 65536.0D)
            table[i] = np.float32(math.sin(i * 3.141592653589793 * 2.0 / 65536.0))
        table.setflags(write=False)
        _legacy_table = table
    return _legacy_table


def legacy_deg_to_rad(degrees: np.float32) -> np.float32:
    """``degrees * 3.1415927F / 180.0F`` in float arithmetic (EntityHuman.attack)."""
    if not isinstance(degrees, np.float32):
        raise TypeError("legacy_deg_to_rad() expects a numpy.float32")
    with np.errstate(over="ignore", invalid="ignore"):
        return degrees * LEGACY_PI_F / LEGACY_180_F


def legacy_sin(value: np.float32) -> np.float32:
    """``MathHelper.sin(float)`` of 1.8.8: ``b[(int) (f * 10430.378F) & 65535]``."""
    if not isinstance(value, np.float32):
        raise TypeError("legacy_sin() expects a numpy.float32")
    with np.errstate(over="ignore", invalid="ignore"):
        index = f2i(value * _LEGACY_SIN_SCALE_F) & 65535
    return legacy_sin_table()[index]


def legacy_cos(value: np.float32) -> np.float32:
    """``MathHelper.cos(float)`` of 1.8.8: ``b[(int) (f * 10430.378F + 16384.0F) & 65535]``."""
    if not isinstance(value, np.float32):
        raise TypeError("legacy_cos() expects a numpy.float32")
    with np.errstate(over="ignore", invalid="ignore"):
        index = f2i(value * _LEGACY_SIN_SCALE_F + _LEGACY_COS_OFFSET_F) & 65535
    return legacy_sin_table()[index]


def legacy_sqrt(value: float) -> np.float32:
    """``MathHelper.sqrt(double)`` of 1.8.8: ``(float) Math.sqrt(d)``."""
    if value < 0.0 or value != value:
        return np.float32(math.nan)
    return f32(math.sqrt(value))


def legacy_server_yaw(client_yaw: Number) -> np.float32:
    """The yaw a 1.8.8 server holds for a yaw received in a movement packet.

    PlayerConnection.a(PacketPlayInFlying) -> Entity.setLocation -> Entity.setYawPitch stores
    ``yaw % 360.0F``; nothing else normalizes it. CraftBukkit's setYawPitch replaces NaN and
    infinities by 0 (and kicks the player for an infinity).
    """
    yaw = f32(client_yaw)
    if not math.isfinite(float(yaw)):
        return f32(0.0)
    return float_rem(yaw, f32(360.0))


# --------------------------------------------------------------------------- 26.x Mth

# Mth.DEG_TO_RAD = (float) (Math.PI / 180.0)
MODERN_DEG_TO_RAD = f32(math.pi / 180.0)

_MODERN_SIN_SCALE = 10430.378350470453

_modern_table = None


def modern_sin_table() -> np.ndarray:
    """``Mth.SIN`` of Minecraft 26.4: 65536 floats with the four exact quadrant values."""
    global _modern_table
    if _modern_table is None:
        table = np.empty(65536, dtype=np.float32)
        for i in range(65536):
            # (float) Math.sin(i / 10430.378350470453)
            table[i] = np.float32(math.sin(i / _MODERN_SIN_SCALE))
        table[0] = 0.0
        table[16384] = 1.0
        table[32768] = 0.0
        table[49152] = -1.0
        table.setflags(write=False)
        _modern_table = table
    return _modern_table


def modern_sin(value: float) -> np.float32:
    """``Mth.sin(double)`` of 26.4: rounds to the nearest table entry and is odd in its argument.

    The callers pass a float (``yRot * Mth.DEG_TO_RAD``) that Java widens to double; pass
    ``widen(...)`` of it here.
    """
    value = float(value)
    table = modern_sin_table()
    if value >= 0.0:
        return table[d2l(value * _MODERN_SIN_SCALE + 0.5) & 65535]
    return -table[d2l(-value * _MODERN_SIN_SCALE + 0.5) & 65535]


def modern_cos(value: float) -> np.float32:
    """``Mth.cos(double)`` of 26.4: even in its argument."""
    value = float(value)
    table = modern_sin_table()
    if value >= 0.0:
        return table[d2l(value * _MODERN_SIN_SCALE + 16384.0 + 0.5) & 65535]
    return table[d2l(-value * _MODERN_SIN_SCALE + 16384.0 + 0.5) & 65535]


def wrap_degrees(angle: np.float32) -> np.float32:
    """``Mth.wrapDegrees(float)`` of 26.4: into [-180, 180)."""
    if not isinstance(angle, np.float32):
        raise TypeError("wrap_degrees() expects a numpy.float32")
    full = f32(360.0)
    half = f32(180.0)
    normalized = float_rem(angle, full)
    if normalized >= half:
        normalized = normalized - full
    if normalized < -half:
        normalized = normalized + full
    return normalized


def modern_server_yaw(client_yaw: Number) -> np.float32:
    """The yaw a 26.4 server holds for a yaw received in a movement packet.

    ServerGamePacketListenerImpl.handleMovePlayer -> Entity.absSnapRotationTo stores
    ``Mth.wrapDegrees(yaw) % 360.0F``.
    """
    return float_rem(wrap_degrees(f32(client_yaw)), f32(360.0))
