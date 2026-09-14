"""Swing high / swing low detection (fractals).

Definition from the spec: a candle's wick is a *swing high* when its high is
higher than the highs of the two nearest candles (one on each side).  That is a
1-left / 1-right fractal; ``left``/``right`` are configurable so the same code
serves 1H/4H structure (external liquidity) and 1-3m structure (internal
liquidity used by the sweep step).

:class:`SwingTracker` is the streaming version used by the state machines.  A
swing is only emitted once ``right`` candles have closed after it, which is
exactly when a live trader could know about it - no look-ahead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Sequence

from .candles import Candle, format_timeframe

SwingKind = Literal["high", "low"]


@dataclass(frozen=True, slots=True)
class SwingPoint:
    """A confirmed swing point."""

    kind: SwingKind
    price: float
    ts: datetime           # open time of the swing candle
    confirmed_ts: datetime  # close time of the candle that confirmed it
    tf_minutes: int
    index: int = -1        # index in the source series when known

    @property
    def timeframe(self) -> str:
        return format_timeframe(self.tf_minutes)

    def is_swept_by(self, candle: Candle, buffer: float = 0.0) -> bool:
        """True when ``candle`` takes out the swing (the sweep of step 2)."""
        if candle.ts < self.confirmed_ts:
            return False
        if self.kind == "high":
            return candle.high > self.price + buffer
        return candle.low < self.price - buffer

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "price": self.price,
            "ts": self.ts.isoformat(),
            "timeframe": self.timeframe,
        }


def detect_swing_points(
    candles: Sequence[Candle],
    left: int = 1,
    right: int = 1,
    strict: bool = True,
    tf_minutes: int | None = None,
) -> list[SwingPoint]:
    """Batch fractal detection over a closed series.

    ``strict`` requires the pivot to be strictly higher/lower than both
    neighbours.  With ``strict=False`` equal highs on the left side are allowed,
    which keeps double-tops from hiding the pivot.
    """
    if left < 1 or right < 1:
        raise ValueError("left and right must be >= 1")
    out: list[SwingPoint] = []
    n = len(candles)
    tf = tf_minutes if tf_minutes is not None else (candles[0].tf_minutes if candles else 1)
    for i in range(left, n - right):
        pivot = candles[i]
        if _is_pivot(candles, i, left, right, strict, high=True):
            out.append(SwingPoint("high", pivot.high, pivot.ts, candles[i + right].close_ts, tf, i))
        if _is_pivot(candles, i, left, right, strict, high=False):
            out.append(SwingPoint("low", pivot.low, pivot.ts, candles[i + right].close_ts, tf, i))
    out.sort(key=lambda s: (s.confirmed_ts, s.ts))
    return out


def _is_pivot(
    candles: Sequence[Candle], i: int, left: int, right: int, strict: bool, high: bool
) -> bool:
    pivot = candles[i].high if high else candles[i].low
    for k in range(1, left + 1):
        other = candles[i - k].high if high else candles[i - k].low
        if high:
            if pivot < other or (strict and pivot == other):
                return False
        else:
            if pivot > other or (strict and pivot == other):
                return False
    for k in range(1, right + 1):
        other = candles[i + k].high if high else candles[i + k].low
        if high:
            if pivot <= other:
                return False
        else:
            if pivot >= other:
                return False
    return True


@dataclass
class SwingTracker:
    """Streaming fractal detector for one timeframe."""

    tf_minutes: int = 1
    left: int = 1
    right: int = 1
    strict: bool = True
    max_history: int = 500

    _buf: list[Candle] = field(default_factory=list, init=False)
    swings: list[SwingPoint] = field(default_factory=list, init=False)
    _seen: int = field(default=0, init=False)

    def push(self, candle: Candle) -> list[SwingPoint]:
        """Feed one closed candle; return swings confirmed by it."""
        self._buf.append(candle)
        self._seen += 1
        out: list[SwingPoint] = []
        need = self.left + self.right + 1
        if len(self._buf) >= need:
            i = len(self._buf) - self.right - 1
            pivot = self._buf[i]
            abs_index = self._seen - self.right - 1
            if _is_pivot(self._buf, i, self.left, self.right, self.strict, high=True):
                out.append(
                    SwingPoint("high", pivot.high, pivot.ts, candle.close_ts, self.tf_minutes, abs_index)
                )
            if _is_pivot(self._buf, i, self.left, self.right, self.strict, high=False):
                out.append(
                    SwingPoint("low", pivot.low, pivot.ts, candle.close_ts, self.tf_minutes, abs_index)
                )
        if len(self._buf) > max(need, self.max_history):
            del self._buf[: len(self._buf) - max(need, self.max_history)]
        if out:
            self.swings.extend(out)
            if len(self.swings) > self.max_history:
                del self.swings[: len(self.swings) - self.max_history]
        return out

    def last(self, kind: SwingKind) -> SwingPoint | None:
        for swing in reversed(self.swings):
            if swing.kind == kind:
                return swing
        return None

    def since(self, ts: datetime, kind: SwingKind | None = None) -> list[SwingPoint]:
        """Swings whose pivot candle opened at/after ``ts``."""
        return [s for s in self.swings if s.ts >= ts and (kind is None or s.kind == kind)]
