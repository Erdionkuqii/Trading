"""Impulse ("rip") detection - step 1 of the Continuation Model.

A rip is a directional leg that reaches toward an external level without a deep
retracement.  We measure it over a rolling window of closed candles on the
impulse timeframe (5m by default).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Sequence

from .candles import Candle

LegDirection = Literal["up", "down"]


@dataclass(frozen=True, slots=True)
class ImpulseLeg:
    direction: LegDirection
    start_ts: datetime
    start_price: float
    end_ts: datetime
    end_price: float
    size: float
    retrace_ratio: float
    bars: int

    @property
    def trade_direction(self) -> Literal["long", "short"]:
        return "long" if self.direction == "up" else "short"

    def to_dict(self) -> dict:
        return {
            "direction": self.direction,
            "start_ts": self.start_ts.isoformat(),
            "start_price": self.start_price,
            "end_ts": self.end_ts.isoformat(),
            "end_price": self.end_price,
            "size": round(self.size, 4),
            "retrace_ratio": round(self.retrace_ratio, 3),
        }


def find_impulse(
    candles: Sequence[Candle],
    direction: LegDirection,
    min_size: float,
    max_retrace: float = 0.5,
    max_bars_since_extreme: int = 3,
    min_bars: int = 3,
) -> ImpulseLeg | None:
    """Find a recent one-directional leg in ``candles``.

    ``max_bars_since_extreme`` keeps us from re-detecting stale legs: the leg's
    extreme must be one of the last few closed candles, i.e. the rip has just
    happened and the retracement has not run far yet.
    """
    n = len(candles)
    if n < min_bars + 1 or min_size <= 0:
        return None

    if direction == "up":
        anchor = min(range(n), key=lambda i: candles[i].low)
        tail = range(anchor + 1, n)
        if not tail:
            return None
        extreme = max(tail, key=lambda i: candles[i].high)
        start_price, end_price = candles[anchor].low, candles[extreme].high
        size = end_price - start_price
    else:
        anchor = max(range(n), key=lambda i: candles[i].high)
        tail = range(anchor + 1, n)
        if not tail:
            return None
        extreme = min(tail, key=lambda i: candles[i].low)
        start_price, end_price = candles[anchor].high, candles[extreme].low
        size = start_price - end_price

    if extreme <= anchor or size < min_size:
        return None
    if (extreme - anchor + 1) < min_bars:
        return None
    if (n - 1 - extreme) > max_bars_since_extreme:
        return None

    retrace = _deepest_pullback(candles, anchor, extreme, direction)
    ratio = retrace / size if size > 0 else 1.0
    if ratio > max_retrace:
        return None

    return ImpulseLeg(
        direction=direction,
        start_ts=candles[anchor].ts,
        start_price=start_price,
        end_ts=candles[extreme].ts,
        end_price=end_price,
        size=size,
        retrace_ratio=ratio,
        bars=extreme - anchor + 1,
    )


def _deepest_pullback(
    candles: Sequence[Candle], start: int, end: int, direction: LegDirection
) -> float:
    worst = 0.0
    if direction == "up":
        running = candles[start].high
        for i in range(start, end + 1):
            running = max(running, candles[i].high)
            worst = max(worst, running - candles[i].low)
    else:
        running = candles[start].low
        for i in range(start, end + 1):
            running = min(running, candles[i].low)
            worst = max(worst, candles[i].high - running)
    return worst
