"""Shared state-machine plumbing for the Mech and Continuation models.

Both models end with the same two steps - an *internal sweep* followed by an
*IFVG entry* - so that part lives here and each model only implements how a
candidate is armed (step 1/2) and how the target is chosen (step 5).

State flow::

    mech:          WAITING_FOR_EXTERNAL_HIT -> WAITING_FOR_SWEEP -> WAITING_FOR_IFVG -> SIGNAL_TRIGGERED
    continuation:  WAITING_FOR_RIP -> WAITING_FOR_RETRACE -> WAITING_FOR_SWEEP -> WAITING_FOR_IFVG -> SIGNAL_TRIGGERED
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Literal, Sequence

from ..config import EngineConfig
from ..core.bias import BiasReading
from ..core.smt import SmtSignal
from ..core.candles import Candle, format_timeframe
from ..core.fvg import FVGEvent, FVGState, FVGTracker
from ..core.liquidity import LevelHit, LiquidityBook, LiquidityLevel
from ..core.structure import ImpulseLeg
from ..core.swings import SwingPoint, SwingTracker

Direction = Literal["long", "short"]

_candidate_ids = itertools.count(1)
_signal_ids = itertools.count(1)


class SetupState(str, Enum):
    WAITING_FOR_EXTERNAL_HIT = "WAITING_FOR_EXTERNAL_HIT"
    WAITING_FOR_RIP = "WAITING_FOR_RIP"
    WAITING_FOR_RETRACE = "WAITING_FOR_RETRACE"
    WAITING_FOR_SWEEP = "WAITING_FOR_SWEEP"
    WAITING_FOR_IFVG = "WAITING_FOR_IFVG"
    SIGNAL_TRIGGERED = "SIGNAL_TRIGGERED"
    EXPIRED = "EXPIRED"


def opposite_direction(direction: Direction) -> Direction:
    return "short" if direction == "long" else "long"


def source_gap_direction(direction: Direction) -> str:
    """Which FVG polarity must invert to trigger ``direction``.

    A short needs a *bullish* gap that price closes below (it inverts bearish);
    a long needs a *bearish* gap that price closes above.
    """
    return "bullish" if direction == "short" else "bearish"


def sweep_swing_kind(direction: Direction) -> Literal["high", "low"]:
    """The manipulation leg always takes liquidity opposite the trade."""
    return "high" if direction == "short" else "low"


@dataclass
class MarketContext:
    """Everything the detectors may look at for one closed base candle."""

    instrument: str
    ts: datetime
    candle: Candle
    closed: dict[int, Candle] = field(default_factory=dict)
    fvg_events: dict[int, list[FVGEvent]] = field(default_factory=dict)
    new_swings: dict[int, list[SwingPoint]] = field(default_factory=dict)
    hits: list[LevelHit] = field(default_factory=list)
    book: LiquidityBook = field(default_factory=LiquidityBook)
    fvg_trackers: dict[int, FVGTracker] = field(default_factory=dict)
    swing_trackers: dict[int, SwingTracker] = field(default_factory=dict)
    history: dict[int, list[Candle]] = field(default_factory=dict)
    atr: dict[int, float] = field(default_factory=dict)
    active_sessions: tuple[str, ...] = ()
    #: step 1 - the higher timeframe read, None until there is enough history
    bias: "BiasReading | None" = None
    #: step 2 - key levels this candle tapped, best first
    key_levels_tapped: list = field(default_factory=list)
    #: the most recent SMT divergence, if a comparison feed is running
    smt: "SmtSignal | None" = None

    def atr_of(self, tf_minutes: int, fallback: float = 0.0) -> float:
        return self.atr.get(tf_minutes) or fallback


@dataclass
class SweepInfo:
    """What took liquidity, and how far that leg ran.

    ``swing`` is None when the tag of the external level itself counted as the
    sweep - there is no internal swing to point at, only the extreme of the
    move into the level.
    """

    swing: SwingPoint | None
    ts: datetime
    extreme: float

    def update_extreme(self, candle: Candle, direction: Direction) -> None:
        if direction == "short":
            self.extreme = max(self.extreme, candle.high)
        else:
            self.extreme = min(self.extreme, candle.low)

    def to_dict(self) -> dict:
        return {
            "swing": self.swing.to_dict() if self.swing else None,
            "source": "internal swing" if self.swing else "external level tag",
            "ts": self.ts.isoformat(),
            "extreme": self.extreme,
        }


@dataclass
class Signal:
    """A triggered setup - entry, stop, target and the context behind it."""

    model: str
    instrument: str
    direction: Direction
    ts: datetime
    entry: float
    stop: float
    target: float
    entry_tf: int
    context: dict = field(default_factory=dict)
    id: int = field(default_factory=lambda: next(_signal_ids))

    @property
    def risk(self) -> float:
        return abs(self.entry - self.stop)

    @property
    def reward(self) -> float:
        return abs(self.target - self.entry)

    @property
    def rr(self) -> float:
        return self.reward / self.risk if self.risk > 0 else 0.0

    @property
    def side(self) -> int:
        return 1 if self.direction == "long" else -1

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "model": self.model,
            "instrument": self.instrument,
            "direction": self.direction,
            "ts": self.ts.isoformat(),
            "entry": round(self.entry, 4),
            "stop": round(self.stop, 4),
            "target": round(self.target, 4),
            "risk": round(self.risk, 4),
            "rr": round(self.rr, 2),
            "entry_tf": format_timeframe(self.entry_tf),
            "context": self.context,
        }

    def describe(self) -> str:
        arrow = "LONG" if self.direction == "long" else "SHORT"
        ctx = self.context
        lines = [
            f"{self.instrument} {arrow} - {self.model} model",
            f"time    {self.ts.isoformat()}",
            f"entry   {self.entry:g}   ({format_timeframe(self.entry_tf)} IFVG)",
            f"stop    {self.stop:g}   (risk {self.risk:g})",
            f"target  {self.target:g}   (RR {self.rr:.2f})",
        ]
        level = ctx.get("external_level") or ctx.get("target_level")
        if level:
            tag = "external" if ctx.get("external_level") else "target level"
            lines.append(f"{tag} {level.get('label')} @ {level.get('price')}")
        sweep = ctx.get("sweep")
        if sweep:
            swing = sweep.get("swing")
            lines.append(
                f"sweep    {swing['timeframe']} swing {swing['kind']} @ {swing['price']:g}"
                if swing
                else f"sweep    {sweep.get('source', 'level tag')} (extreme {sweep.get('extreme')})"
            )
        if ctx.get("target_source"):
            lines.append(f"target from {ctx['target_source']}")
        return "\n".join(lines)


@dataclass
class Candidate:
    """One setup being tracked through the state machine."""

    model: str
    direction: Direction
    state: SetupState
    created_ts: datetime
    updated_ts: datetime
    deadline: datetime
    level: LiquidityLevel | None = None          # mech: the level that was hit
    target_level: LiquidityLevel | None = None   # continuation: step-1 target
    leg: ImpulseLeg | None = None
    retrace_fvg: FVGState | None = None
    sweep: SweepInfo | None = None
    watched_swings: list[SwingPoint] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    id: int = field(default_factory=lambda: next(_candidate_ids))

    def note(self, ts: datetime, text: str) -> None:
        self.log.append(f"{ts.isoformat()} {text}")
        self.updated_ts = ts

    def transition(self, ts: datetime, state: SetupState, deadline: datetime | None = None) -> None:
        self.note(ts, f"{self.state.value} -> {state.value}")
        self.state = state
        if deadline is not None:
            self.deadline = deadline

    @property
    def alive(self) -> bool:
        return self.state not in (SetupState.SIGNAL_TRIGGERED, SetupState.EXPIRED)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "model": self.model,
            "direction": self.direction,
            "state": self.state.value,
            "created_ts": self.created_ts.isoformat(),
            "level": self.level.to_dict() if self.level else None,
            "target_level": self.target_level.to_dict() if self.target_level else None,
            "sweep": self.sweep.to_dict() if self.sweep else None,
            "leg": self.leg.to_dict() if self.leg else None,
            "log": list(self.log),
        }


class BaseDetector:
    """Common step 2-4 machinery (internal sweep -> IFVG entry)."""

    name: str = "base"

    def __init__(self, config: EngineConfig) -> None:
        self.config = config
        self.candidates: list[Candidate] = []
        self.expired: list[Candidate] = []
        self.triggered: list[Candidate] = []

    # -- public API --------------------------------------------------------
    def on_step(self, ctx: MarketContext) -> list[Signal]:
        signals: list[Signal] = []
        self._arm(ctx)
        for candidate in list(self.candidates):
            signal = self._advance(candidate, ctx)
            if signal is not None:
                signals.append(signal)
        self._reap(ctx)
        return signals

    # -- to implement in subclasses ---------------------------------------
    def _arm(self, ctx: MarketContext) -> None:
        """Create new candidates from this step's events."""
        raise NotImplementedError

    def _entry_timeframes(self) -> Sequence[int]:
        return self.config.entry_tfs

    def _resolve_target(
        self, candidate: Candidate, ctx: MarketContext, entry: float, risk: float
    ) -> tuple[float, str] | None:
        """Return ``(target_price, source_label)`` or ``None`` to skip."""
        raise NotImplementedError

    def _pre_entry_invalid(self, candidate: Candidate, ctx: MarketContext) -> str | None:
        """Optional model-specific invalidation while waiting."""
        return None

    # -- shared state machine ---------------------------------------------
    def _advance(self, candidate: Candidate, ctx: MarketContext) -> Signal | None:
        if not candidate.alive:
            return None
        if ctx.ts > candidate.deadline:
            self._expire(candidate, ctx, "timeout")
            return None
        reason = self._pre_entry_invalid(candidate, ctx)
        if reason:
            self._expire(candidate, ctx, reason)
            return None
        if candidate.state is SetupState.WAITING_FOR_RETRACE:
            self._track_retrace(candidate, ctx)
            return None
        if candidate.state is SetupState.WAITING_FOR_SWEEP:
            self._track_sweep(candidate, ctx)
            return None
        if candidate.state is SetupState.WAITING_FOR_IFVG:
            if candidate.sweep is not None:
                candidate.sweep.update_extreme(ctx.candle, candidate.direction)
            self._note_late_sweep(candidate, ctx)
            return self._track_ifvg(candidate, ctx)
        return None

    def _track_retrace(self, candidate: Candidate, ctx: MarketContext) -> None:
        """Continuation step 2 - price pulls back into an internal FVG."""
        return None

    def _note_late_sweep(self, candidate: Candidate, ctx: MarketContext) -> None:
        """An internal swing swept after the setup was already armed.

        Only bookkeeping: it names the swing in the alert and can widen the
        protected extreme, but the setup is live either way.
        """
        if self.config.sweep_mode != "either" or candidate.sweep is None:
            return
        if candidate.sweep.swing is not None:
            return
        swing = self._swept_swing(candidate, ctx)
        if swing is not None:
            candidate.sweep.swing = swing
            candidate.note(
                ctx.ts, f"internal {swing.timeframe} swing {swing.kind} @ {swing.price:g} swept"
            )

    def _swept_swing(self, candidate: Candidate, ctx: MarketContext) -> SwingPoint | None:
        """Collect fresh internal swings and report one taken out by this candle."""
        cfg = self.config
        wanted = sweep_swing_kind(candidate.direction)
        window_start = self._sweep_window_start(candidate)
        for swing in ctx.new_swings.get(cfg.sweep_tf, ()):
            if swing.ts < window_start:
                continue
            if swing.kind == wanted or cfg.allow_opposite_sweep:
                candidate.watched_swings.append(swing)
        if len(candidate.watched_swings) > 12:
            del candidate.watched_swings[:-12]
        for swing in reversed(candidate.watched_swings):
            if swing.is_swept_by(ctx.candle, cfg.sweep_buffer):
                return swing
        return None

    def _track_sweep(self, candidate: Candidate, ctx: MarketContext) -> None:
        """Step 2: a fresh internal swing forms and is then swept."""
        cfg = self.config
        swing = self._swept_swing(candidate, ctx)
        if swing is None:
            return
        extreme = ctx.candle.high if candidate.direction == "short" else ctx.candle.low
        candidate.sweep = SweepInfo(swing, ctx.candle.ts, extreme)
        candidate.note(
            ctx.ts, f"internal {swing.timeframe} swing {swing.kind} @ {swing.price:g} swept"
        )
        candidate.transition(
            ctx.ts,
            SetupState.WAITING_FOR_IFVG,
            ctx.ts + timedelta(minutes=cfg.max_wait_ifvg_minutes),
        )

    def _sweep_window_start(self, candidate: Candidate) -> datetime:
        """Internal swings must form *after* the setup was armed."""
        return candidate.created_ts

    def _track_ifvg(self, candidate: Candidate, ctx: MarketContext) -> Signal | None:
        """Steps 3-5: the entry gap inverts, then build the signal."""
        cfg = self.config
        wanted = source_gap_direction(candidate.direction)
        window_start = candidate.created_ts - timedelta(minutes=cfg.ifvg_lookback_minutes)
        entry_tfs = list(self._entry_timeframes())

        inversions: list[tuple[int, FVGState, Candle]] = []
        for tf in entry_tfs:
            for event in ctx.fvg_events.get(tf, ()):
                trigger = event.kind == ("ifvg_retest" if cfg.entry_mode == "retest" else "inversion")
                if not trigger:
                    continue
                gap = event.fvg
                if gap.direction != wanted or gap.confirmed_ts < window_start:
                    continue
                inversions.append((tf, event.state, event.candle))
        if not inversions:
            return None

        inversions.sort(key=lambda item: item[0], reverse=True)
        tf, state, candle = inversions[0]

        if cfg.require_highest_tf_gap:
            higher = self._pending_higher_tf_gap(tf, wanted, window_start, ctx)
            if higher is not None:
                candidate.note(
                    ctx.ts,
                    f"{format_timeframe(tf)} IFVG ignored - {format_timeframe(higher)} gap still valid",
                )
                return None

        if cfg.trade_sessions and not set(cfg.trade_sessions) & set(ctx.active_sessions):
            self._expire(candidate, ctx, "outside configured trade sessions")
            return None

        return self._build_signal(candidate, ctx, tf, state, candle)

    def _pending_higher_tf_gap(
        self, tf: int, wanted: str, window_start: datetime, ctx: MarketContext
    ) -> int | None:
        """A still-valid gap on a higher entry timeframe outranks this trigger."""
        for higher in sorted(self._entry_timeframes(), reverse=True):
            if higher <= tf:
                break
            tracker = ctx.fvg_trackers.get(higher)
            if tracker is None:
                continue
            for state in tracker.active(direction=wanted, since=window_start):  # type: ignore[arg-type]
                return higher
        return None

    def _build_signal(
        self,
        candidate: Candidate,
        ctx: MarketContext,
        tf: int,
        state: FVGState,
        candle: Candle,
    ) -> Signal | None:
        cfg = self.config
        gap = state.fvg
        direction = candidate.direction
        if cfg.entry_mode == "close":
            entry = candle.close
        else:
            # a retest fills at the edge price reaches first: an inverted zone is
            # resistance for a short (approached from below) and support for a long
            entry = gap.bottom if direction == "short" else gap.top
        stop = self._stop_price(candidate, gap)
        risk = abs(entry - stop)
        if risk < cfg.min_stop:
            self._expire(candidate, ctx, f"stop too tight ({risk:g})")
            return None
        if risk > cfg.max_stop:
            self._expire(candidate, ctx, f"stop too wide ({risk:g})")
            return None

        resolved = self._resolve_target(candidate, ctx, entry, risk)
        if resolved is None:
            self._expire(candidate, ctx, "no valid target")
            return None
        target, target_source = resolved
        if direction == "long" and target <= entry:
            self._expire(candidate, ctx, "target behind entry")
            return None
        if direction == "short" and target >= entry:
            self._expire(candidate, ctx, "target behind entry")
            return None
        rr = abs(target - entry) / risk
        if rr < cfg.min_rr:
            self._expire(candidate, ctx, f"RR {rr:.2f} below minimum")
            return None

        signal = Signal(
            model=self.name,
            instrument=cfg.instrument,
            direction=direction,
            ts=ctx.ts,
            entry=cfg.round_price(entry),
            stop=cfg.round_price(stop),
            target=cfg.round_price(target),
            entry_tf=tf,
            context={
                "candidate_id": candidate.id,
                "external_level": candidate.level.to_dict() if candidate.level else None,
                "target_level": candidate.target_level.to_dict() if candidate.target_level else None,
                "leg": candidate.leg.to_dict() if candidate.leg else None,
                "retrace_fvg": candidate.retrace_fvg.fvg.to_dict() if candidate.retrace_fvg else None,
                "sweep": candidate.sweep.to_dict() if candidate.sweep else None,
                "smt": candidate.meta["smt"].to_dict() if candidate.meta.get("smt") else None,
                "ifvg": gap.to_dict(),
                "target_source": target_source,
                "sessions": list(ctx.active_sessions),
                "log": list(candidate.log),
            },
        )
        candidate.note(ctx.ts, f"signal {signal.id}: {direction} @ {signal.entry:g}")
        candidate.state = SetupState.SIGNAL_TRIGGERED
        self.triggered.append(candidate)
        return signal

    def _stop_price(self, candidate: Candidate, gap) -> float:
        """Step 4: beyond the swept swing leg and/or the entry gap."""
        cfg = self.config
        buffer = cfg.stop_buffer
        sweep_extreme = candidate.sweep.extreme if candidate.sweep else None
        if candidate.direction == "short":
            options = []
            if cfg.stop_reference in ("widest", "sweep") and sweep_extreme is not None:
                options.append(sweep_extreme)
            if cfg.stop_reference in ("widest", "fvg"):
                options.append(gap.top)
            return max(options) + buffer
        options = []
        if cfg.stop_reference in ("widest", "sweep") and sweep_extreme is not None:
            options.append(sweep_extreme)
        if cfg.stop_reference in ("widest", "fvg"):
            options.append(gap.bottom)
        return min(options) - buffer

    # -- bookkeeping -------------------------------------------------------
    def _expire(self, candidate: Candidate, ctx: MarketContext, reason: str) -> None:
        candidate.note(ctx.ts, f"expired: {reason}")
        candidate.state = SetupState.EXPIRED

    def _reap(self, ctx: MarketContext) -> None:
        keep: list[Candidate] = []
        for candidate in self.candidates:
            if candidate.alive:
                keep.append(candidate)
            elif candidate.state is SetupState.EXPIRED:
                self.expired.append(candidate)
        self.candidates = keep
        if len(self.expired) > 200:
            del self.expired[:-200]
        if len(self.triggered) > 200:
            del self.triggered[:-200]

    def _room_for_candidate(self, direction: Direction | None = None) -> bool:
        live = [c for c in self.candidates if c.alive]
        if direction is not None:
            live = [c for c in live if c.direction == direction]
            return len(live) < max(1, self.config.max_active_candidates // 2)
        return len(live) < self.config.max_active_candidates
