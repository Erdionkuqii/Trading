"""SMT divergence between two correlated instruments (ES vs NQ).

At a key level, one instrument takes the liquidity and the other does not:

* **bullish SMT** - the chart symbol sweeps a swing low (makes a lower low)
  while the comparison symbol holds above its matching low
* **bearish SMT** - the chart symbol sweeps a swing high while the comparison
  symbol fails to make a higher high

That disagreement is the confirmation the video looks for when price arrives at
a key level, so this reports it rather than deciding anything on its own.

The two feeds must be aligned bar for bar; :class:`SmtTracker` pairs them as
they arrive and refuses mismatched timestamps.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from .candles import Candle
from .swings import SwingPoint, SwingTracker

Direction = Literal["bullish", "bearish"]


@dataclass(frozen=True, slots=True)
class SmtSignal:
    """One instrument took the liquidity, the other did not."""

    direction: Direction
    ts: datetime
    swing: SwingPoint
    primary_reach: float        # how far the chart symbol went
    comparison_reach: float     # how far the comparison went
    comparison_ref: float       # the comparison's level at the swing

    @property
    def label(self) -> str:
        side = "low" if self.direction == "bullish" else "high"
        return f"{self.direction} SMT at the {side}"

    def to_dict(self) -> dict:
        return {
            "direction": self.direction,
            "ts": self.ts.isoformat(),
            "swing": self.swing.to_dict(),
            "primary_reach": self.primary_reach,
            "comparison_reach": self.comparison_reach,
            "comparison_ref": self.comparison_ref,
        }


@dataclass
class _Watch:
    """A swing on the chart symbol, with the comparison's level beside it."""

    swing: SwingPoint
    comparison_level: float


@dataclass
class SmtTracker:
    """Pairs two aligned feeds and reports divergence at swept swings."""

    left: int = 1
    right: int = 1
    #: a sweep must clear the swing by this much to count
    buffer: float = 0.0
    #: swings older than this many bars stop being watched
    max_age: int = 120

    swings: SwingTracker = field(init=False)
    last: SmtSignal | None = field(default=None, init=False)
    _watch_high: list[_Watch] = field(default_factory=list, init=False)
    _watch_low: list[_Watch] = field(default_factory=list, init=False)
    _primary: list[Candle] = field(default_factory=list, init=False)
    _comparison: list[Candle] = field(default_factory=list, init=False)
    _base: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        self.swings = SwingTracker(left=self.left, right=self.right)

    def push(self, primary: Candle, comparison: Candle | None) -> SmtSignal | None:
        """Feed one aligned pair of closed candles."""
        if comparison is None:
            return None
        if comparison.ts != primary.ts:
            raise ValueError(
                f"SMT feeds are not aligned: {primary.ts.isoformat()} "
                f"vs {comparison.ts.isoformat()}"
            )
        self._primary.append(primary)
        self._comparison.append(comparison)
        self._trim()

        for swing in self.swings.push(primary):
            paired = self._comparison_at(swing.index)
            if paired is None:
                continue
            level = paired.high if swing.kind == "high" else paired.low
            watch = _Watch(swing, level)
            (self._watch_high if swing.kind == "high" else self._watch_low).append(watch)

        signal = self._check(primary, comparison)
        if signal is not None:
            self.last = signal
        return signal

    def _check(self, primary: Candle, comparison: Candle) -> SmtSignal | None:
        for watch in reversed(self._watch_low):
            if primary.low < watch.swing.price - self.buffer:
                # the chart symbol took the low; did the other one?
                if comparison.low > watch.comparison_level:
                    self._watch_low.remove(watch)
                    return SmtSignal(
                        "bullish", primary.close_ts, watch.swing,
                        primary.low, comparison.low, watch.comparison_level,
                    )
                self._watch_low.remove(watch)   # both swept - no divergence
        for watch in reversed(self._watch_high):
            if primary.high > watch.swing.price + self.buffer:
                if comparison.high < watch.comparison_level:
                    self._watch_high.remove(watch)
                    return SmtSignal(
                        "bearish", primary.close_ts, watch.swing,
                        primary.high, comparison.high, watch.comparison_level,
                    )
                self._watch_high.remove(watch)
        return None

    def _comparison_at(self, absolute_index: int) -> Candle | None:
        offset = absolute_index - self._base
        if 0 <= offset < len(self._comparison):
            return self._comparison[offset]
        return None

    def _trim(self) -> None:
        cap = max(self.max_age, self.left + self.right + 2)
        excess = len(self._primary) - cap
        if excess > 0:
            del self._primary[:excess]
            del self._comparison[:excess]
            self._base += excess
        for bucket in (self._watch_high, self._watch_low):
            if len(bucket) > 12:
                del bucket[: len(bucket) - 12]

    def recent(self, direction: Direction | None = None) -> SmtSignal | None:
        if self.last is None:
            return None
        if direction is not None and self.last.direction != direction:
            return None
        return self.last
