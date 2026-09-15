"""The multi-timeframe engine.

Feed it closed 1-minute candles; it aggregates every timeframe the models need,
maintains FVG / swing / session / liquidity state, and runs the Mech and
Continuation state machines.  Nothing looks ahead: a higher-timeframe candle
becomes visible exactly when its last base candle closes.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Callable, Iterable
from zoneinfo import ZoneInfo

from .config import EngineConfig
from .core.bias import BiasEngine, BiasReading
from .core.candles import Candle, Resampler, format_timeframe
from .core.keylevels import KeyLevel, KeyLevelDetector
from .core.fvg import FVGEvent, FVGTracker
from .core.liquidity import LevelHit, LiquidityBook
from .core.sessions import DailyTracker, SessionTracker
from .core.smt import SmtSignal, SmtTracker
from .core.stats import RollingATR
from .core.swings import SwingPoint, SwingTracker
from .models import DETECTORS, BaseDetector, Candidate, MarketContext, Signal

SignalCallback = Callable[[Signal], None]


def _boundary_minutes(boundary: str) -> int:
    hh, _, mm = boundary.partition(":")
    return (int(hh) * 60 + int(mm or 0)) % 1440


class Engine:
    """Drives detection for a single instrument."""

    def __init__(
        self,
        config: EngineConfig | None = None,
        on_signal: SignalCallback | None = None,
    ) -> None:
        self.config = config or EngineConfig()
        cfg = self.config
        self.on_signal = on_signal

        offset = _boundary_minutes(cfg.day_boundary)
        self.resamplers: dict[int, Resampler] = {
            tf: Resampler(tf, tz=cfg.timezone, day_offset_minutes=offset)
            for tf in cfg.all_timeframes()
            if tf != cfg.base_tf
        }
        self.fvg_trackers: dict[int, FVGTracker] = {
            tf: FVGTracker(tf_minutes=tf, min_gap=cfg.min_gap) for tf in cfg.fvg_timeframes()
        }
        self.swing_trackers: dict[int, SwingTracker] = {
            tf: SwingTracker(
                tf_minutes=tf,
                left=cfg.swing_left,
                right=cfg.swing_right,
                strict=cfg.swing_strict,
            )
            for tf in cfg.swing_timeframes()
        }
        self.atr: dict[int, RollingATR] = {
            tf: RollingATR(cfg.atr_period) for tf in cfg.all_timeframes()
        }
        self.history: dict[int, list[Candle]] = defaultdict(list)
        self.key_detectors: dict[int, KeyLevelDetector] = {
            tf: KeyLevelDetector(tf_minutes=tf, min_wick=cfg.tick_size)
            for tf in cfg.key_level_tfs
        }
        self.smt = SmtTracker()
        self.smt_signal: SmtSignal | None = None
        self.bias_engine = BiasEngine(timeframes=tuple(cfg.bias_tfs))
        self.bias: BiasReading | None = None
        self.key_levels: list[KeyLevel] = []
        self.session_tracker = SessionTracker(definitions=cfg.sessions)
        self.daily_tracker = DailyTracker(tz=cfg.timezone, boundary=cfg.day_boundary)
        self.book = LiquidityBook()
        self.detectors: list[BaseDetector] = [
            DETECTORS[name](cfg) for name in cfg.models if name in DETECTORS
        ]
        self.signals: list[Signal] = []
        self.suppressed: list[tuple[Signal, str]] = []
        self.daily_tracker_tz = ZoneInfo(cfg.timezone)
        self.last_ts: datetime | None = None
        self._history_cap = max(300, cfg.impulse_lookback * 4)

    # -- ingestion ---------------------------------------------------------
    def push(self, candle: Candle, comparison: Candle | None = None) -> list[Signal]:
        """Process one closed base candle and return any signals it triggered.

        ``comparison`` is the matching candle of the correlated instrument
        (NQ when trading ES, and the other way round). Pass it to get SMT
        divergence; leave it out and SMT simply never reports.
        """
        cfg = self.config
        if candle.tf_minutes != cfg.base_tf:
            raise ValueError(
                f"engine expects {format_timeframe(cfg.base_tf)} candles, got {candle.timeframe}"
            )
        if self.last_ts is not None and candle.ts <= self.last_ts:
            raise ValueError(f"candles must be increasing: {candle.ts.isoformat()}")
        self.last_ts = candle.ts

        found_smt = self.smt.push(candle, comparison)
        if found_smt is not None:
            self.smt_signal = found_smt

        closed: dict[int, Candle] = {cfg.base_tf: candle}
        for tf, resampler in self.resamplers.items():
            for htf_candle in resampler.push(candle):
                closed[tf] = htf_candle

        fvg_events: dict[int, list[FVGEvent]] = {}
        new_swings: dict[int, list[SwingPoint]] = {}
        reference = candle.close

        # calendar state first - completed sessions/days become liquidity
        for session_range in self.session_tracker.push(candle):
            self.book.add_session(session_range, reference_price=reference)
        finished_day = self.daily_tracker.push(candle)
        if finished_day is not None:
            self.book.add_day(finished_day, reference_price=reference)

        for tf in sorted(closed):
            tf_candle = closed[tf]
            bucket = self.history[tf]
            bucket.append(tf_candle)
            if len(bucket) > self._history_cap:
                del bucket[: len(bucket) - self._history_cap]
            atr = self.atr.get(tf)
            if atr is not None:
                atr.push(tf_candle)

            tracker = self.fvg_trackers.get(tf)
            if tracker is not None:
                events = tracker.push(tf_candle)
                if events:
                    fvg_events[tf] = events
                if tf in cfg.external_fvg_tfs:
                    for event in events:
                        if event.kind == "formed":
                            self.book.add_fvg(event.state, reference_price=reference)

            detector = self.key_detectors.get(tf)
            if detector is not None and tracker is not None:
                for level in detector.push(tf_candle, tracker):
                    self.key_levels.append(level)
                if len(self.key_levels) > 300:
                    del self.key_levels[: len(self.key_levels) - 300]

            swing_tracker = self.swing_trackers.get(tf)
            if swing_tracker is not None:
                swings = swing_tracker.push(tf_candle)
                if swings:
                    new_swings[tf] = swings
                if tf in cfg.structure_tfs:
                    for swing in swings:
                        self.book.add_swing(swing, reference_price=reference)

        self.book.expire(candle.close_ts)
        hits: list[LevelHit] = self.book.check_hits(candle)

        # step 1 - the higher timeframe read
        self.bias = self.bias_engine.read(
            candle.close_ts, candle.close, self.fvg_trackers, self.swing_trackers
        )
        # step 2 - which key levels did this candle tap?
        tapped: list[KeyLevel] = []
        for level in self.key_levels:
            if level.is_tapped_by(candle):
                level.tapped_ts = candle.ts
                level.spent = True
                tapped.append(level)
        if tapped:
            self.key_levels = [lv for lv in self.key_levels if not lv.spent]
            tapped.sort(key=lambda lv: -lv.tf_minutes)

        ctx = MarketContext(
            instrument=cfg.instrument,
            ts=candle.close_ts,
            candle=candle,
            closed=closed,
            fvg_events=fvg_events,
            new_swings=new_swings,
            hits=hits,
            book=self.book,
            fvg_trackers=self.fvg_trackers,
            swing_trackers=self.swing_trackers,
            history=self.history,
            atr={tf: tracker.get() for tf, tracker in self.atr.items()},
            active_sessions=tuple(self.session_tracker.active_names(candle.ts)),
            bias=self.bias,
            key_levels_tapped=tapped,
            smt=self.smt_signal,
        )

        out: list[Signal] = []
        for detector in self.detectors:
            for signal in detector.on_step(ctx):
                if self._suppressed(signal):
                    continue
                out.append(signal)
                self.signals.append(signal)
                if self.on_signal is not None:
                    self.on_signal(signal)
        return out

    def _suppressed(self, signal: Signal) -> bool:
        """Answer to "how many setups may fire at once" - see README."""
        cfg = self.config
        if cfg.max_signals_per_day > 0:
            same_day = [
                s for s in self.signals
                if s.ts.astimezone(self.daily_tracker_tz).date()
                == signal.ts.astimezone(self.daily_tracker_tz).date()
            ]
            if len(same_day) >= cfg.max_signals_per_day:
                self.suppressed.append((signal, "daily trade limit reached"))
                return True
        # two candidates armed from different external levels can resolve on the
        # same IFVG; that is one trade, not two alerts
        for previous in reversed(self.signals):
            if previous.ts != signal.ts:
                break
            if (
                previous.model == signal.model
                and previous.direction == signal.direction
                and previous.entry == signal.entry
                and previous.stop == signal.stop
            ):
                self.suppressed.append((signal, "duplicate of a signal on the same bar"))
                return True
        if cfg.signal_cooldown_minutes > 0:
            window = timedelta(minutes=cfg.signal_cooldown_minutes)
            for previous in reversed(self.signals):
                if signal.ts - previous.ts > window:
                    break
                if previous.model == signal.model and previous.direction == signal.direction:
                    self.suppressed.append((signal, "cooldown"))
                    return True
        if not cfg.allow_opposite_signals:
            for previous in reversed(self.signals):
                if signal.ts - previous.ts > timedelta(minutes=cfg.max_wait_ifvg_minutes):
                    break
                if previous.direction != signal.direction:
                    self.suppressed.append((signal, "opposite direction already live"))
                    return True
        return False

    def run(
        self,
        candles: Iterable[Candle],
        comparison: Iterable[Candle] | None = None,
    ) -> list[Signal]:
        """Process a whole series and return every signal produced.

        ``comparison`` is the correlated instrument's series, aligned bar for
        bar with ``candles``.
        """
        out: list[Signal] = []
        if comparison is None:
            for candle in candles:
                out.extend(self.push(candle))
            return out
        for candle, other in zip(candles, comparison):
            out.extend(self.push(candle, other))
        return out

    # -- introspection -----------------------------------------------------
    @property
    def active_candidates(self) -> list[Candidate]:
        return [c for detector in self.detectors for c in detector.candidates if c.alive]

    def state_snapshot(self) -> dict:
        """Everything worth showing in a live status view."""
        return {
            "instrument": self.config.instrument,
            "last_ts": self.last_ts.isoformat() if self.last_ts else None,
            "signals": len(self.signals),
            "external_levels": [lv.to_dict() for lv in self.book.untouched()[:12]],
            "bias": self.bias.to_dict() if self.bias else None,
            "key_levels": [lv.to_dict() for lv in self.key_levels[-10:]],
            "candidates": [c.to_dict() for c in self.active_candidates],
            "atr": {format_timeframe(tf): round(t.get(), 3) for tf, t in self.atr.items()},
        }

    def expired_candidates(self) -> list[Candidate]:
        return [c for detector in self.detectors for c in detector.expired]

    def triggered_candidates(self) -> list[Candidate]:
        return [c for detector in self.detectors for c in detector.triggered]
