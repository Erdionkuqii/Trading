"""Fair Value Gaps, fill tracking and inversions (IFVG).

Definitions follow the spec:

* bullish FVG - ``high(c1) < low(c3)``; the gap is ``[high(c1), low(c3)]``
* bearish FVG - ``low(c1) > high(c3)``; the gap is ``[high(c3), low(c1)]``
* *unfilled* - price has not traded back into the zone since it formed
* *inverted* (IFVG) - price broke through and **closed** on the far side of the
  gap; the zone then flips polarity and becomes the entry trigger

:class:`FVGTracker` maintains these states for one timeframe as candles close.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Sequence

from .candles import Candle, format_timeframe

Direction = Literal["bullish", "bearish"]

_ids = itertools.count(1)


def opposite(direction: Direction) -> Direction:
    return "bearish" if direction == "bullish" else "bullish"


@dataclass(frozen=True, slots=True)
class FVG:
    """An immutable description of a gap (state lives in :class:`FVGState`)."""

    direction: Direction
    bottom: float
    top: float
    tf_minutes: int
    formed_ts: datetime      # open time of candle 3
    confirmed_ts: datetime   # close time of candle 3 - when it became known
    c1_ts: datetime
    id: int = field(default_factory=lambda: next(_ids))

    @property
    def timeframe(self) -> str:
        return format_timeframe(self.tf_minutes)

    @property
    def size(self) -> float:
        return self.top - self.bottom

    @property
    def mid(self) -> float:
        return (self.top + self.bottom) / 2.0

    @property
    def proximal(self) -> float:
        """The edge price reaches first: top of a bullish gap, bottom of a bearish one."""
        return self.top if self.direction == "bullish" else self.bottom

    @property
    def distal(self) -> float:
        """The far edge - where the gap is fully filled."""
        return self.bottom if self.direction == "bullish" else self.top

    def contains(self, price: float) -> bool:
        return self.bottom <= price <= self.top

    def overlaps(self, low: float, high: float) -> bool:
        return low <= self.top and high >= self.bottom

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "direction": self.direction,
            "timeframe": self.timeframe,
            "bottom": self.bottom,
            "top": self.top,
            "formed_ts": self.formed_ts.isoformat(),
        }


@dataclass
class FVGState:
    """Mutable fill / inversion state for one gap."""

    fvg: FVG
    filled_fraction: float = 0.0
    mitigated: bool = False           # price traded through the far edge
    inverted: bool = False            # closed through the far edge -> IFVG
    inverted_ts: datetime | None = None
    first_touch_ts: datetime | None = None
    retested_after_inversion: bool = False
    #: deepest price reached inside the zone - the intermediate low of a
    #: bullish gap, the intermediate high of a bearish one. Once the gap has
    #: been traded into, this is the level that matters, not the gap itself.
    inside_extreme: float | None = None
    inside_extreme_ts: datetime | None = None

    @property
    def unfilled(self) -> bool:
        return self.filled_fraction <= 0.0 and not self.inverted

    @property
    def inverse_direction(self) -> Direction:
        return opposite(self.fvg.direction)

    def is_unfilled(self, max_fill: float = 0.0) -> bool:
        """Unfilled within a tolerance (``max_fill`` = fraction of the gap)."""
        return not self.inverted and not self.mitigated and self.filled_fraction <= max_fill

    def update(self, candle: Candle) -> list["FVGEvent"]:
        """Apply one closed candle; return state-change events."""
        events: list[FVGEvent] = []
        fvg = self.fvg
        if candle.ts < fvg.confirmed_ts or fvg.size <= 0:
            return events

        if not self.inverted:
            if candle.touches(fvg.bottom, fvg.top):
                if self.first_touch_ts is None:
                    self.first_touch_ts = candle.ts
                    events.append(FVGEvent("touch", self, candle))
                reach = max(candle.low, fvg.bottom) if fvg.direction == "bullish" else min(
                    candle.high, fvg.top
                )
                if self.inside_extreme is None or (
                    reach < self.inside_extreme
                    if fvg.direction == "bullish"
                    else reach > self.inside_extreme
                ):
                    self.inside_extreme = reach
                    self.inside_extreme_ts = candle.ts
                if fvg.direction == "bullish":
                    penetration = fvg.top - max(candle.low, fvg.bottom)
                else:
                    penetration = min(candle.high, fvg.top) - fvg.bottom
                frac = max(0.0, min(1.0, penetration / fvg.size))
                if frac > self.filled_fraction:
                    self.filled_fraction = frac
            # full mitigation: traded through the far edge
            if fvg.direction == "bullish" and candle.low <= fvg.bottom:
                self.mitigated = True
                self.filled_fraction = 1.0
            elif fvg.direction == "bearish" and candle.high >= fvg.top:
                self.mitigated = True
                self.filled_fraction = 1.0
            # inversion: *close* beyond the far edge
            broke = (
                candle.close < fvg.bottom if fvg.direction == "bullish" else candle.close > fvg.top
            )
            if broke:
                self.inverted = True
                self.inverted_ts = candle.close_ts
                events.append(FVGEvent("inversion", self, candle))
        else:
            # after inversion the zone acts as support/resistance in the new
            # direction; a retest is an alternative (more conservative) entry.
            if not self.retested_after_inversion and candle.touches(fvg.bottom, fvg.top):
                self.retested_after_inversion = True
                events.append(FVGEvent("ifvg_retest", self, candle))
        return events


@dataclass(frozen=True, slots=True)
class FVGEvent:
    """Something happened to a gap on a closed candle."""

    kind: Literal["formed", "touch", "inversion", "ifvg_retest"]
    state: FVGState
    candle: Candle

    @property
    def fvg(self) -> FVG:
        return self.state.fvg

    @property
    def tf_minutes(self) -> int:
        return self.state.fvg.tf_minutes


def detect_fvgs(
    candles: Sequence[Candle],
    tf_minutes: int | None = None,
    min_gap: float = 0.0,
) -> list[FVG]:
    """Batch 3-candle FVG detection over a closed series."""
    out: list[FVG] = []
    tf = tf_minutes if tf_minutes is not None else (candles[0].tf_minutes if candles else 1)
    for i in range(2, len(candles)):
        gap = _gap_from(candles[i - 2], candles[i], tf, min_gap)
        if gap is not None:
            out.append(gap)
    return out


def _gap_from(c1: Candle, c3: Candle, tf_minutes: int, min_gap: float) -> FVG | None:
    if c1.high < c3.low and (c3.low - c1.high) > min_gap:
        return FVG("bullish", c1.high, c3.low, tf_minutes, c3.ts, c3.close_ts, c1.ts)
    if c1.low > c3.high and (c1.low - c3.high) > min_gap:
        return FVG("bearish", c3.high, c1.low, tf_minutes, c3.ts, c3.close_ts, c1.ts)
    return None


def is_fvg_unfilled(fvg: FVG, candles_after: Sequence[Candle], max_fill: float = 0.0) -> bool:
    """Spec helper: has price stayed out of the gap since it formed?"""
    state = FVGState(fvg)
    for candle in candles_after:
        state.update(candle)
    return state.is_unfilled(max_fill)


@dataclass
class FVGTracker:
    """Streaming FVG detection + fill/inversion tracking for one timeframe."""

    tf_minutes: int = 1
    min_gap: float = 0.0
    max_active: int = 200
    keep_inverted: int = 50

    states: list[FVGState] = field(default_factory=list, init=False)
    _last: list[Candle] = field(default_factory=list, init=False)

    def push(self, candle: Candle) -> list[FVGEvent]:
        """Feed one closed candle of this timeframe; return events."""
        events: list[FVGEvent] = []
        # 1. update existing gaps (a gap never reacts to the candle that formed it)
        for state in self.states:
            events.extend(state.update(candle))
        # 2. detect a new gap from the last three candles
        self._last.append(candle)
        if len(self._last) > 3:
            del self._last[0]
        if len(self._last) == 3:
            gap = _gap_from(self._last[0], self._last[2], self.tf_minutes, self.min_gap)
            if gap is not None:
                state = FVGState(gap)
                self.states.append(state)
                events.append(FVGEvent("formed", state, candle))
        self._prune()
        return events

    def _prune(self) -> None:
        if len(self.states) <= self.max_active:
            return
        live = [s for s in self.states if not s.inverted and not s.mitigated]
        dead = [s for s in self.states if s.inverted or s.mitigated][-self.keep_inverted :]
        merged = sorted(live + dead, key=lambda s: s.fvg.confirmed_ts)
        self.states = merged[-self.max_active :]

    # -- queries ----------------------------------------------------------
    def unfilled(
        self,
        direction: Direction | None = None,
        max_fill: float = 0.0,
        before: datetime | None = None,
    ) -> list[FVGState]:
        out = [s for s in self.states if s.is_unfilled(max_fill)]
        if direction is not None:
            out = [s for s in out if s.fvg.direction == direction]
        if before is not None:
            out = [s for s in out if s.fvg.confirmed_ts <= before]
        return out

    def active(self, direction: Direction | None = None, since: datetime | None = None) -> list[FVGState]:
        """Gaps that still exist (not inverted, not fully mitigated)."""
        out = [s for s in self.states if not s.inverted and not s.mitigated]
        if direction is not None:
            out = [s for s in out if s.fvg.direction == direction]
        if since is not None:
            out = [s for s in out if s.fvg.confirmed_ts >= since]
        return out

    def nearest_unfilled(
        self,
        price: float,
        side: Literal["above", "below"],
        max_fill: float = 0.0,
        min_distance: float = 0.0,
    ) -> FVGState | None:
        """Closest unfilled gap above/below ``price`` - used for take profit."""
        best: FVGState | None = None
        best_dist = float("inf")
        for state in self.unfilled(max_fill=max_fill):
            # target the edge price reaches first, coming from `price`
            edge = state.fvg.bottom if side == "above" else state.fvg.top
            if side == "above":
                dist = edge - price
            else:
                dist = price - edge
            if dist < min_distance or dist <= 0:
                continue
            if dist < best_dist:
                best, best_dist = state, dist
        return best

    def by_id(self, fvg_id: int) -> FVGState | None:
        for state in self.states:
            if state.fvg.id == fvg_id:
                return state
        return None
