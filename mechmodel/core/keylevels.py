"""Step 2 - the key levels a setup is allowed to start from.

Four kinds, all of which must agree with the higher timeframe bias:

* ``fvg``              an unmitigated fair value gap
* ``intermediate``     the low (bullish) or high (bearish) left inside a gap
                       that has already been traded into. The gap itself is
                       spent; this level counts only once it is **swept**.
* ``cisd``             change in state of delivery - the opening price of the
                       run of down-close (bullish) or up-close (bearish)
                       candles that hit a gap or an intermediate level, once a
                       body has closed back through that price
* ``rejection_block``  the wick of a candle that traded into a gap or an
                       intermediate level, plus its 50%

Two or three of these, not twenty.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from .candles import Candle, format_timeframe
from .fvg import FVGState, FVGTracker

KeyKind = Literal["fvg", "intermediate", "cisd", "rejection_block"]
Direction = Literal["bullish", "bearish"]

_ids = itertools.count(1)


@dataclass
class KeyLevel:
    """A place price is allowed to turn from."""

    kind: KeyKind
    direction: Direction        # the way it should push price
    top: float
    bottom: float
    tf_minutes: int
    created_ts: datetime
    label: str = ""
    source: str = ""
    armed: bool = True          # intermediate levels arm on the sweep
    tapped_ts: datetime | None = None
    spent: bool = False
    id: int = field(default_factory=lambda: next(_ids))

    @property
    def timeframe(self) -> str:
        return format_timeframe(self.tf_minutes)

    @property
    def trade_direction(self) -> Literal["long", "short"]:
        return "long" if self.direction == "bullish" else "short"

    @property
    def eq(self) -> float:
        """50% of the zone - rejection blocks often give the midpoint."""
        return (self.top + self.bottom) / 2.0

    @property
    def proximal(self) -> float:
        """The edge price reaches first."""
        return self.top if self.direction == "bullish" else self.bottom

    def is_tapped_by(self, candle: Candle) -> bool:
        if self.spent or candle.close_ts <= self.created_ts:
            return False
        if self.kind == "intermediate":
            # the level only counts once it has been taken out
            return candle.low < self.bottom if self.direction == "bullish" else candle.high > self.top
        if self.direction == "bullish":
            return candle.low <= self.top
        return candle.high >= self.bottom

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "direction": self.direction,
            "timeframe": self.timeframe,
            "top": self.top,
            "bottom": self.bottom,
            "eq": self.eq,
            "label": self.label or self.kind,
            "source": self.source,
            "created_ts": self.created_ts.isoformat(),
        }


@dataclass
class _Run:
    """A run of consecutive same-direction closes, watched for a CISD."""

    open_price: float
    start_ts: datetime
    down: bool
    hit_level: bool = False
    extreme: float = 0.0


@dataclass
class KeyLevelDetector:
    """Finds key levels on one timeframe, using that timeframe's gaps."""

    tf_minutes: int
    #: a wick must be at least this deep to count as a rejection block
    min_wick: float = 0.0
    #: how far beyond the gap edge a run has to reach to count as "hitting" it
    touch_tolerance: float = 0.0

    levels: list[KeyLevel] = field(default_factory=list, init=False)
    _run: _Run | None = field(default=None, init=False)
    _pending: list[_Run] = field(default_factory=list, init=False)
    max_levels: int = 40

    # -- detection ---------------------------------------------------------
    def push(self, candle: Candle, tracker: FVGTracker) -> list[KeyLevel]:
        """Feed one closed candle of this timeframe; return new key levels."""
        found: list[KeyLevel] = []
        bull_hit, bear_hit = self._hits(candle, tracker)

        found.extend(self._rejection_blocks(candle, bull_hit, bear_hit))
        found.extend(self._cisd(candle, bull_hit, bear_hit))
        found.extend(self._intermediates(candle, tracker))
        found.extend(self._unmitigated(candle, tracker))

        for level in found:
            self.levels.append(level)
        if len(self.levels) > self.max_levels:
            del self.levels[: len(self.levels) - self.max_levels]
        return found

    def _hits(self, candle: Candle, tracker: FVGTracker) -> tuple[bool, bool]:
        """Did this candle reach into a live gap (or a swept intermediate)?"""
        bull = False
        bear = False
        for state in tracker.states:
            if state.inverted:
                continue
            gap = state.fvg
            if gap.confirmed_ts >= candle.close_ts:
                continue
            if gap.direction == "bullish":
                if candle.low <= gap.top + self.touch_tolerance:
                    bull = True
                if state.inside_extreme is not None and candle.low < state.inside_extreme:
                    bull = True
            else:
                if candle.high >= gap.bottom - self.touch_tolerance:
                    bear = True
                if state.inside_extreme is not None and candle.high > state.inside_extreme:
                    bear = True
        return bull, bear

    def _rejection_blocks(self, candle: Candle, bull_hit: bool, bear_hit: bool) -> list[KeyLevel]:
        out: list[KeyLevel] = []
        body_low = min(candle.open, candle.close)
        body_high = max(candle.open, candle.close)
        if bull_hit and (body_low - candle.low) > self.min_wick:
            out.append(
                KeyLevel(
                    "rejection_block", "bullish", body_low, candle.low, self.tf_minutes,
                    candle.close_ts,
                    label=f"{format_timeframe(self.tf_minutes)} rejection block",
                    source="wick into a bullish gap",
                )
            )
        if bear_hit and (candle.high - body_high) > self.min_wick:
            out.append(
                KeyLevel(
                    "rejection_block", "bearish", candle.high, body_high, self.tf_minutes,
                    candle.close_ts,
                    label=f"{format_timeframe(self.tf_minutes)} rejection block",
                    source="wick into a bearish gap",
                )
            )
        return out

    def _cisd(self, candle: Candle, bull_hit: bool, bear_hit: bool) -> list[KeyLevel]:
        """Track runs of same-direction closes and confirm them on a body close."""
        out: list[KeyLevel] = []
        down = candle.close < candle.open

        # 1. confirm any pending run this candle closes back through
        for run in list(self._pending):
            if run.down and candle.close > run.open_price:
                out.append(
                    KeyLevel(
                        "cisd", "bullish", run.open_price, run.open_price, self.tf_minutes,
                        candle.close_ts,
                        label=f"{format_timeframe(self.tf_minutes)} CISD",
                        source="close above the down-close run that hit the gap",
                    )
                )
                self._pending.remove(run)
            elif not run.down and candle.close < run.open_price:
                out.append(
                    KeyLevel(
                        "cisd", "bearish", run.open_price, run.open_price, self.tf_minutes,
                        candle.close_ts,
                        label=f"{format_timeframe(self.tf_minutes)} CISD",
                        source="close below the up-close run that hit the gap",
                    )
                )
                self._pending.remove(run)

        # 2. extend or start the current run
        if self._run is not None and self._run.down == down:
            self._run.hit_level = self._run.hit_level or (bull_hit if down else bear_hit)
        else:
            if self._run is not None and self._run.hit_level:
                self._pending.append(self._run)
                if len(self._pending) > 6:
                    del self._pending[:-6]
            self._run = _Run(candle.open, candle.ts, down, bull_hit if down else bear_hit)
        return out

    def _intermediates(self, candle: Candle, tracker: FVGTracker) -> list[KeyLevel]:
        out: list[KeyLevel] = []
        for state in tracker.states:
            if state.inverted or state.inside_extreme is None:
                continue
            if getattr(state, "_intermediate_made", False):
                continue
            if state.inside_extreme_ts is None or state.inside_extreme_ts > candle.ts:
                continue
            gap = state.fvg
            price = state.inside_extreme
            setattr(state, "_intermediate_made", True)
            out.append(
                KeyLevel(
                    "intermediate", gap.direction, price, price, self.tf_minutes,
                    candle.close_ts,
                    label=f"{gap.timeframe} intermediate {'low' if gap.direction == 'bullish' else 'high'}",
                    source="inside an already mitigated gap - valid once swept",
                )
            )
        return out

    def _unmitigated(self, candle: Candle, tracker: FVGTracker) -> list[KeyLevel]:
        out: list[KeyLevel] = []
        for state in tracker.states:
            if getattr(state, "_level_made", False):
                continue
            if state.fvg.confirmed_ts != candle.close_ts:
                continue
            setattr(state, "_level_made", True)
            gap = state.fvg
            out.append(
                KeyLevel(
                    "fvg", gap.direction, gap.top, gap.bottom, self.tf_minutes,
                    gap.confirmed_ts,
                    label=f"{gap.timeframe} {gap.direction} FVG",
                    source="unmitigated gap",
                )
            )
        return out

    # -- queries -----------------------------------------------------------
    def live(self, direction: Direction | None = None) -> list[KeyLevel]:
        out = [lv for lv in self.levels if not lv.spent]
        if direction is not None:
            out = [lv for lv in out if lv.direction == direction]
        return out
