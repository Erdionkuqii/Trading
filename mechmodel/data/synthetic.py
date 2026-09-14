"""A deterministic synthetic 1-minute feed.

This is *not* market data - it exists so the demo, the tests and the backtester
can run without a vendor connection.  It produces ES/NQ-shaped behaviour:
quiet Asia, a London push, an active New York morning, plus occasional
impulse bursts that leave fair value gaps behind (which is what the models
need in order to have anything to detect).
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Iterator
from zoneinfo import ZoneInfo

from ..core.candles import UTC, Candle

_NY = ZoneInfo("America/New_York")

#: hour (New York) -> volatility multiplier
_PROFILE = {
    **{h: 0.45 for h in range(0, 2)},
    **{h: 0.8 for h in range(2, 5)},
    **{h: 0.6 for h in range(5, 9)},
    9: 1.6, 10: 1.5, 11: 1.1, 12: 0.8, 13: 0.9, 14: 1.0, 15: 1.3, 16: 0.7,
    **{h: 0.5 for h in range(17, 24)},
}


def synthetic_series(
    start: datetime,
    minutes: int,
    start_price: float = 5000.0,
    seed: int = 7,
    tick: float = 0.25,
    base_vol: float = 0.9,
    impulse_chance: float = 0.006,
    skip_weekend: bool = True,
) -> Iterator[Candle]:
    """Yield ``minutes`` synthetic 1-minute candles beginning at ``start``."""
    rng = random.Random(seed)
    price = start_price
    ts = start.astimezone(UTC)
    impulse_left = 0
    impulse_drift = 0.0

    emitted = 0
    while emitted < minutes:
        local = ts.astimezone(_NY)
        # CME equity futures: closed 17:00-18:00 ET daily and over the weekend
        closed = local.hour == 17
        if skip_weekend:
            if local.weekday() == 5:
                closed = True
            elif local.weekday() == 4 and local.hour >= 17:
                closed = True
            elif local.weekday() == 6 and local.hour < 18:
                closed = True
        if closed:
            ts += timedelta(minutes=1)
            continue

        vol = base_vol * _PROFILE.get(local.hour, 0.7)
        if impulse_left > 0:
            drift = impulse_drift * vol
            impulse_left -= 1
        else:
            drift = rng.gauss(0.0, 0.15) * vol
            if rng.random() < impulse_chance:
                impulse_left = rng.randint(6, 25)
                impulse_drift = rng.choice((-1.0, 1.0)) * rng.uniform(0.5, 1.3)

        open_price = price
        close_price = open_price + drift + rng.gauss(0.0, vol)
        wick_up = abs(rng.gauss(0.0, vol * 0.7))
        wick_down = abs(rng.gauss(0.0, vol * 0.7))
        high = max(open_price, close_price) + wick_up
        low = min(open_price, close_price) - wick_down
        price = close_price

        def snap(value: float) -> float:
            return round(round(value / tick) * tick, 4)

        o, h, l, c = snap(open_price), snap(high), snap(low), snap(close_price)
        h = max(h, o, c)
        l = min(l, o, c)
        yield Candle(ts, o, h, l, c, float(rng.randint(50, 4000)), 1)
        ts += timedelta(minutes=1)
        emitted += 1
