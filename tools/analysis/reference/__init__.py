"""Executable reference implementations of known server knockback formulas (PLAN.md 16.1).

Each module has NAME, SOURCE, DEFAULTS, ``apply(hit, params=DEFAULTS) -> HitOutput`` and
``server_yaw(client_yaw)``.
"""

from . import selenium_detailed, selenium_legacy, selenium_modern, spigot_1_8_8
from .types import DrawsExhausted, HitInputs, HitOutput

REFERENCES = {
    module.NAME: module
    for module in (spigot_1_8_8, selenium_legacy, selenium_detailed, selenium_modern)
}

__all__ = ["REFERENCES", "HitInputs", "HitOutput", "DrawsExhausted"]
