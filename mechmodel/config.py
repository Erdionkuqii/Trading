"""Configuration for the detection engine.

Everything that is a judgement call (timeframes, buffers, timeouts, how many
setups may be live at once) lives here so the models stay readable.  Load from
JSON or YAML with :func:`load_config`, or build in code::

    cfg = EngineConfig.for_instrument("NQ", max_active_candidates=6)
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any, Literal

from .core.candles import parse_timeframe
from .core.sessions import DEFAULT_SESSIONS, NY, SessionDef

#: tick size and $ per point for the supported instruments
INSTRUMENTS: dict[str, dict[str, float]] = {
    "ES": {"tick_size": 0.25, "point_value": 50.0},
    "NQ": {"tick_size": 0.25, "point_value": 20.0},
    "MES": {"tick_size": 0.25, "point_value": 5.0},
    "MNQ": {"tick_size": 0.25, "point_value": 2.0},
}


@dataclass(frozen=True)
class EngineConfig:
    """All tunables for one instrument."""

    instrument: str = "ES"
    tick_size: float = 0.25
    point_value: float = 50.0

    # -- timeframes (minutes) --------------------------------------------
    base_tf: int = 1
    #: IFVG search order for the entry trigger, highest first. The rule is
    #: "the highest timeframe gap that exists inside the manipulation leg".
    entry_tfs: tuple[int, ...] = (5, 4, 3, 2, 1)
    #: timeframes bias is read from - daily carries the narrative
    bias_tfs: tuple[int, ...] = (1440, 240, 60)
    #: timeframes key levels are found on
    key_level_tfs: tuple[int, ...] = (5, 15, 30, 60, 240)
    #: where the low-hanging-fruit target is read from, nearest first
    target_tfs: tuple[int, ...] = (15, 5)
    #: timeframe the internal swing/sweep is read on (spec: 1-3 min)
    sweep_tf: int = 1
    #: internal liquidity used as Mech take profit
    internal_fvg_tfs: tuple[int, ...] = (5, 15)
    #: timeframes whose unfilled FVGs count as *external* liquidity
    external_fvg_tfs: tuple[int, ...] = (15, 60, 240)
    #: timeframes whose swings count as external liquidity
    structure_tfs: tuple[int, ...] = (60, 240)

    # -- session / calendar ----------------------------------------------
    sessions: tuple[SessionDef, ...] = DEFAULT_SESSIONS
    timezone: str = NY
    day_boundary: str = "18:00"
    #: only emit signals while one of these sessions is active (empty = always)
    trade_sessions: tuple[str, ...] = ()

    # -- detection thresholds --------------------------------------------
    swing_left: int = 1
    swing_right: int = 1
    swing_strict: bool = True
    #: a gap must be wider than this many ticks to count
    min_gap_ticks: float = 1.0
    #: extra ticks beyond the protected extreme when placing the stop
    stop_buffer_ticks: float = 2.0
    #: "widest" = beyond both the sweep extreme and the gap, the safer choice
    stop_reference: Literal["widest", "sweep", "fvg"] = "widest"
    #: "close" enters on the close of the inverting candle, "retest" waits for
    #: price to come back into the inverted zone
    entry_mode: Literal["close", "retest"] = "close"
    #: hold out for a higher-timeframe gap while one is still valid
    require_highest_tf_gap: bool = True
    #: a gap may be this old (minutes before the sweep) and still be the trigger
    ifvg_lookback_minutes: int = 45
    #: sweep must clear the swing by this many ticks
    sweep_buffer_ticks: float = 0.0
    #: How step 2 (the manipulation) may be satisfied.
    #:   "internal"  - a fresh internal swing must form after the level is
    #:                 tagged and then be swept (strictest, fires rarely)
    #:   "level_tag" - tagging the external level IS the sweep
    #:   "either"    - tagging the level arms the entry immediately, and an
    #:                 internal swing sweep still counts when it happens
    sweep_mode: Literal["internal", "level_tag", "either"] = "either"
    #: also accept an internal swing swept on the same side as the trade
    allow_opposite_sweep: bool = False

    # -- state machine timeouts (minutes) --------------------------------
    max_wait_sweep_minutes: int = 90
    max_wait_ifvg_minutes: int = 60
    max_wait_retrace_minutes: int = 180
    #: abandon a setup when price closes this many ATRs beyond the level
    overshoot_atr_mult: float = 1.5
    atr_period: int = 14

    # -- risk / targets ---------------------------------------------------
    min_rr: float = 1.0
    #: low-hanging fruit: never hold for more than this, take the obvious high
    max_rr: float = 3.0
    fallback_rr: float = 1.0
    #: only trade in the direction of the higher timeframe bias
    require_bias: bool = True
    #: the correlated instrument SMT is read against (ES <-> NQ)
    smt_symbol: str = ""
    #: refuse a setup unless SMT agrees with it at the key level
    require_smt: bool = False
    #: how many bars an SMT reading stays fresh
    smt_valid_bars: int = 30
    #: one to two trades a day
    max_signals_per_day: int = 2
    min_stop_ticks: float = 4.0
    max_stop_ticks: float = 200.0

    # -- continuation model ----------------------------------------------
    impulse_tf: int = 5
    impulse_lookback: int = 24
    min_impulse_atr: float = 2.5
    max_impulse_retrace: float = 0.5
    retrace_fvg_tfs: tuple[int, ...] = (15, 5)
    continuation_entry_tfs: tuple[int, ...] = (3, 1)

    # -- engine ------------------------------------------------------------
    max_active_candidates: int = 4
    #: drop a new signal from the same model+direction within this many minutes
    signal_cooldown_minutes: int = 0
    #: allow a long and a short signal to be live at the same time
    allow_opposite_signals: bool = True
    models: tuple[str, ...] = ("mech", "continuation")

    # -- derived -----------------------------------------------------------
    @property
    def min_gap(self) -> float:
        return self.min_gap_ticks * self.tick_size

    @property
    def stop_buffer(self) -> float:
        return self.stop_buffer_ticks * self.tick_size

    @property
    def sweep_buffer(self) -> float:
        return self.sweep_buffer_ticks * self.tick_size

    @property
    def min_stop(self) -> float:
        return self.min_stop_ticks * self.tick_size

    @property
    def max_stop(self) -> float:
        return self.max_stop_ticks * self.tick_size

    def all_timeframes(self) -> list[int]:
        """Every timeframe the engine must aggregate, ascending."""
        tfs = {
            self.base_tf,
            self.sweep_tf,
            self.impulse_tf,
            *self.bias_tfs,
            *self.key_level_tfs,
            *self.entry_tfs,
            *self.continuation_entry_tfs,
            *self.internal_fvg_tfs,
            *self.external_fvg_tfs,
            *self.structure_tfs,
            *self.retrace_fvg_tfs,
        }
        return sorted(tfs)

    def fvg_timeframes(self) -> list[int]:
        tfs = {
            *self.bias_tfs,
            *self.key_level_tfs,
            *self.entry_tfs,
            *self.continuation_entry_tfs,
            *self.internal_fvg_tfs,
            *self.external_fvg_tfs,
            *self.retrace_fvg_tfs,
        }
        return sorted(tfs)

    def swing_timeframes(self) -> list[int]:
        return sorted(
            {
                self.sweep_tf,
                self.impulse_tf,
                *self.structure_tfs,
                *self.bias_tfs,
                *self.entry_tfs,
                *self.target_tfs,
            }
        )

    def round_price(self, price: float) -> float:
        return round(price / self.tick_size) * self.tick_size

    def with_(self, **kwargs: Any) -> "EngineConfig":
        return replace(self, **kwargs)

    # -- (de)serialisation --------------------------------------------------
    @classmethod
    def for_instrument(cls, instrument: str, **overrides: Any) -> "EngineConfig":
        spec = INSTRUMENTS.get(instrument.upper())
        if spec is None:
            raise KeyError(
                f"unknown instrument {instrument!r}; known: {', '.join(sorted(INSTRUMENTS))}"
            )
        return cls(instrument=instrument.upper(), **spec, **overrides)  # type: ignore[arg-type]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EngineConfig":
        data = dict(data)
        instrument = str(data.pop("instrument", "ES")).upper()
        base = cls.for_instrument(instrument) if instrument in INSTRUMENTS else cls(instrument=instrument)
        known = {f.name: f for f in fields(cls)}
        kwargs: dict[str, Any] = {}
        tuple_tf_fields = {
            "entry_tfs",
            "bias_tfs",
            "key_level_tfs",
            "target_tfs",
            "internal_fvg_tfs",
            "external_fvg_tfs",
            "structure_tfs",
            "retrace_fvg_tfs",
            "continuation_entry_tfs",
        }
        for key, value in data.items():
            if key not in known:
                raise KeyError(f"unknown config key {key!r}")
            if key == "sessions":
                kwargs[key] = tuple(
                    SessionDef.parse(
                        item["name"], item["start"], item["end"], item.get("tz", NY)
                    )
                    for item in value
                )
            elif key in tuple_tf_fields:
                kwargs[key] = tuple(parse_timeframe(v) for v in value)
            elif key in {"base_tf", "sweep_tf", "impulse_tf"}:
                kwargs[key] = parse_timeframe(value)
            elif key in {"trade_sessions", "models"}:
                kwargs[key] = tuple(value)
            else:
                kwargs[key] = value
        return replace(base, **kwargs)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["sessions"] = [
            {
                "name": s.name,
                "start": s.start.strftime("%H:%M"),
                "end": s.end.strftime("%H:%M"),
                "tz": s.tz,
            }
            for s in self.sessions
        ]
        for key in ("entry_tfs", "bias_tfs", "key_level_tfs", "target_tfs", "internal_fvg_tfs",
                    "external_fvg_tfs", "structure_tfs",
                    "retrace_fvg_tfs", "continuation_entry_tfs", "trade_sessions", "models"):
            data[key] = list(data[key])
        return data


def load_config(path: str | Path) -> EngineConfig:
    """Load a config from ``.json``, ``.yaml`` or ``.yml``."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore
        except ModuleNotFoundError as exc:  # pragma: no cover - depends on env
            raise RuntimeError("PyYAML is required to read YAML configs") from exc
        data = yaml.safe_load(text) or {}
    else:
        data = json.loads(text)
    return EngineConfig.from_dict(data)


def save_config(config: EngineConfig, path: str | Path) -> None:
    Path(path).write_text(json.dumps(config.to_dict(), indent=2) + "\n", encoding="utf-8")
