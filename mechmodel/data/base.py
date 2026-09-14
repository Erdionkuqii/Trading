"""Data-source protocols.

Historical sources yield closed candles in chronological order.  Live feeds
yield closed candles as they complete; implementations block between bars.
Keeping this narrow means a new vendor (Databento, IBKR, Polygon, Rithmic...)
only has to produce :class:`~mechmodel.core.candles.Candle` objects.
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable, Iterator, Protocol, runtime_checkable

from ..core.candles import Candle


@runtime_checkable
class CandleSource(Protocol):
    """A finite, chronological series of closed candles."""

    def candles(
        self, start: datetime | None = None, end: datetime | None = None
    ) -> Iterable[Candle]:
        ...


@runtime_checkable
class LiveFeed(Protocol):
    """An open-ended stream of closed candles, newest last."""

    def stream(self) -> Iterator[Candle]:
        ...
