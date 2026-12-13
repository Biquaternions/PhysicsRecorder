"""The blind set: formulas whose structure the fitting toolkit's authors have not seen."""

from . import (blind_01, blind_02, blind_03, blind_04, blind_05, blind_06, blind_07, blind_08)

BLIND = {m.NAME: m for m in (blind_01, blind_02, blind_03, blind_04, blind_05, blind_06,
                             blind_07, blind_08)}
