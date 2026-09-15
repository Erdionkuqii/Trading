"""Hand-built candle scripts that walk each model through all of its steps."""

from __future__ import annotations

from mechmodel.config import EngineConfig

from tests.helpers import from_rows, oscillate, ramp

# ---------------------------------------------------------------- mech short
#
#  step 1  price tags a 1H swing high @ 5030.5
#  step 2  an internal 1m swing high @ 5027.0 forms, then gets swept
#  step 3  a 1m bullish FVG [5021, 5022] inverts -> short entry
#
MECH_SETUP_ROWS = [
    (5021.0, 5022.0, 5020.8, 5021.8),
    (5021.8, 5027.0, 5021.5, 5026.5),   # internal swing high @ 5027.0
    (5026.5, 5026.6, 5023.0, 5023.5),   # confirms the pivot
    (5023.5, 5023.8, 5019.0, 5019.2),
    (5019.2, 5021.0, 5018.5, 5020.5),   # c1 of the entry gap (high 5021)
    (5020.5, 5025.5, 5020.25, 5025.25),  # c2 displacement
    (5025.5, 5028.5, 5022.0, 5028.0),   # c3: gap [5021, 5022] and sweeps 5027
]
MECH_TRIGGER_ROW = (5028.0, 5028.25, 5019.0, 5019.5)   # closes below the gap -> IFVG


def mech_rows(setup=True, trigger=True):
    rows = []
    rows += oscillate(4995, 4, 60)                            # hour 0
    rows += ramp(4995, 5030, 30) + ramp(5030, 5000, 30)       # hour 1 -> 1H swing high
    rows += oscillate(5000, 4, 60)                            # hour 2 confirms it
    rows += ramp(5000, 5030.5, 40)                            # step 1: tag the level
    rows += ramp(5030.5, 5021, 8)
    if setup:
        rows += MECH_SETUP_ROWS
        if trigger:
            rows += [MECH_TRIGGER_ROW]
    else:
        rows += oscillate(5021, 3, 10)
    return rows


def mech_candles(**kwargs):
    return from_rows(mech_rows(**kwargs))


def mech_config(**overrides):
    """Only 1H swings count as external liquidity, so the script is unambiguous.

    ``sweep_mode="internal"`` is the strict path: an internal swing must form
    after the level is tagged and then be swept.  The shipped default is
    "either", covered in its own tests.
    """
    base = dict(
        models=("mech",),
        entry_tfs=(1,),
        external_fvg_tfs=(),
        structure_tfs=(60,),
        sweep_mode="internal",
    )
    base.update(overrides)
    return EngineConfig.for_instrument("ES", **base)


# -------------------------------------------------------- continuation long
#
#  step 1  a 50 point rip toward an untouched 1H swing high @ 5100.5
#  step 2  retrace into a 5m bullish FVG made inside that rip
#  step 3  an internal 1m swing low @ 5050.0 forms, then gets swept
#  step 4  a 1m bearish FVG [5049.4, 5050.8] inverts -> long entry
#
CONT_SETUP_ROWS = [
    (5052.0, 5052.2, 5050.0, 5050.3),   # internal swing low @ 5050.0
    (5050.3, 5051.6, 5050.2, 5051.4),   # confirms the pivot
    (5051.4, 5051.6, 5050.8, 5051.0),   # c1 of the entry gap (low 5050.8)
    (5051.0, 5051.1, 5048.6, 5048.8),   # c2 displacement
    (5048.8, 5049.4, 5047.8, 5049.0),   # c3: gap [5049.4, 5050.8] and sweeps 5050.0
]
CONT_TRIGGER_ROW = (5049.0, 5051.5, 5048.9, 5051.2)   # closes above the gap -> IFVG


def continuation_rows(setup=True, trigger=True):
    rows = []
    rows += oscillate(5000, 4, 60)                            # hour 0
    rows += ramp(5000, 5100, 30) + ramp(5100, 5010, 30)       # hour 1 -> 1H swing high
    rows += oscillate(5010, 4, 60)                            # hour 2 confirms it
    rows += ramp(5010, 5060, 40)                              # step 1: the rip
    rows += ramp(5060, 5052, 10)                              # step 2: retrace into a 5m FVG
    if setup:
        rows += CONT_SETUP_ROWS
        if trigger:
            rows += [CONT_TRIGGER_ROW]
    else:
        rows += oscillate(5052, 2, 10)
    return rows


def continuation_candles(**kwargs):
    return from_rows(continuation_rows(**kwargs))


def continuation_config(**overrides):
    base = dict(
        models=("continuation",),
        continuation_entry_tfs=(1,),
        external_fvg_tfs=(),
        structure_tfs=(60,),
        retrace_fvg_tfs=(5,),
        sweep_mode="internal",
    )
    base.update(overrides)
    return EngineConfig.for_instrument("ES", **base)
