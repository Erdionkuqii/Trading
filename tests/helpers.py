"""Helpers for building deterministic candle scripts in tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterable, Sequence

from mechmodel.core.candles import Candle

UTC = timezone.utc
START = datetime(2024, 1, 2, 0, 0, tzinfo=UTC)


def candle(ts: datetime, o: float, h: float, l: float, c: float, tf: int = 1) -> Candle:
    return Candle(ts, o, max(h, o, c), min(l, o, c), c, 100.0, tf)


def from_rows(rows: Sequence[tuple[float, float, float, float]], start: datetime = START,
              tf: int = 1) -> list[Candle]:
    """Build a series from explicit (open, high, low, close) rows."""
    return [
        candle(start + timedelta(minutes=tf * i), *row, tf=tf) for i, row in enumerate(rows)
    ]


def ramp(start_price: float, end_price: float, bars: int, wick: float = 0.5
         ) -> list[tuple[float, float, float, float]]:
    """A straight walk from ``start_price`` to ``end_price`` over ``bars`` candles."""
    rows = []
    step = (end_price - start_price) / max(bars, 1)
    price = start_price
    for _ in range(bars):
        o = price
        c = price + step
        rows.append((o, max(o, c) + wick, min(o, c) - wick, c))
        price = c
    return rows


def oscillate(centre: float, amplitude: float, bars: int, wick: float = 0.25
              ) -> list[tuple[float, float, float, float]]:
    """Chop around ``centre`` without leaving a directional footprint."""
    rows = []
    for i in range(bars):
        up = i % 2 == 0
        o = centre + (amplitude if not up else -amplitude) / 2
        c = centre + (amplitude if up else -amplitude) / 2
        rows.append((o, max(o, c) + wick, min(o, c) - wick, c))
    return rows


def concat(*chunks: Iterable[tuple[float, float, float, float]]
           ) -> list[tuple[float, float, float, float]]:
    rows: list[tuple[float, float, float, float]] = []
    for chunk in chunks:
        rows.extend(chunk)
    return rows
