"""Candle primitives, timeframe parsing and multi-timeframe aggregation.

Everything in this package works on timezone-aware UTC timestamps.  A candle's
``ts`` is always the *open* time of the bar; ``close_ts`` is derived from the
bar's timeframe.  Higher timeframes are built from a 1-minute base feed with
:class:`Resampler`, which closes a bucket the instant the last base candle of
that bucket closes (no artificial one-bar delay, no look-ahead).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Iterable, Iterator, Sequence
from zoneinfo import ZoneInfo

UTC = timezone.utc

_TF_UNIT_MINUTES = {"m": 1, "h": 60, "d": 1440}


def parse_timeframe(value: int | str) -> int:
    """Parse ``"15m"`` / ``"1h"`` / ``"4h"`` / ``240`` into minutes."""
    if isinstance(value, bool):  # bool is an int subclass - reject explicitly
        raise TypeError("timeframe must be int or str")
    if isinstance(value, int):
        if value <= 0:
            raise ValueError(f"timeframe must be positive, got {value}")
        return value
    text = str(value).strip().lower()
    if not text:
        raise ValueError("empty timeframe")
    if text.isdigit():
        return parse_timeframe(int(text))
    unit = text[-1]
    if unit not in _TF_UNIT_MINUTES:
        raise ValueError(f"unknown timeframe unit in {value!r}")
    head = text[:-1].strip()
    if not head.isdigit():
        raise ValueError(f"cannot parse timeframe {value!r}")
    return parse_timeframe(int(head) * _TF_UNIT_MINUTES[unit])


def format_timeframe(minutes: int) -> str:
    """Human label for a timeframe in minutes (``15`` -> ``"15m"``)."""
    if minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


@dataclass(frozen=True, slots=True)
class Candle:
    """A single OHLCV bar.  ``ts`` is the bar open time (tz-aware, stored UTC)."""

    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    tf_minutes: int = 1

    def __post_init__(self) -> None:
        if self.ts.tzinfo is None:
            raise ValueError("Candle.ts must be timezone-aware")
        if self.ts.tzinfo is not UTC:
            object.__setattr__(self, "ts", self.ts.astimezone(UTC))
        if self.high < self.low:
            raise ValueError(f"candle high < low at {self.ts.isoformat()}")
        if self.tf_minutes <= 0:
            raise ValueError("tf_minutes must be positive")

    @property
    def close_ts(self) -> datetime:
        return self.ts + timedelta(minutes=self.tf_minutes)

    @property
    def timeframe(self) -> str:
        return format_timeframe(self.tf_minutes)

    @property
    def mid(self) -> float:
        return (self.high + self.low) / 2.0

    @property
    def span(self) -> float:
        return self.high - self.low

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def bullish(self) -> bool:
        return self.close >= self.open

    def touches(self, low: float, high: float) -> bool:
        """True if the candle's range overlaps ``[low, high]``."""
        return self.low <= high and self.high >= low

    def to_row(self) -> dict:
        return {
            "ts": self.ts.isoformat(),
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "timeframe": self.timeframe,
        }


def _tzinfo(tz: str | ZoneInfo) -> ZoneInfo | timezone:
    if isinstance(tz, (ZoneInfo, timezone)):
        return tz
    if str(tz).upper() == "UTC":
        return UTC
    return ZoneInfo(str(tz))


class Resampler:
    """Streaming aggregation of base candles into a higher timeframe.

    Buckets are anchored to local midnight in ``tz`` shifted by
    ``day_offset_minutes``.  The CME futures day starts 18:00 New York time, so
    ``Resampler(240, tz="America/New_York", day_offset_minutes=18 * 60)``
    reproduces the 4H bars most futures charts draw.  The default (UTC, no
    offset) is DST-free and is what the tests use.
    """

    def __init__(
        self,
        minutes: int | str,
        tz: str | ZoneInfo = "UTC",
        day_offset_minutes: int = 0,
    ) -> None:
        self.minutes = parse_timeframe(minutes)
        if self.minutes > 1440:
            raise ValueError("Resampler supports timeframes up to 1 day")
        self.tz = _tzinfo(tz)
        self.day_offset_minutes = day_offset_minutes % 1440
        self._key: tuple[date, int] | None = None
        self._open_ts: datetime | None = None
        self._end_ts: datetime | None = None
        self._o = self._h = self._l = self._c = 0.0
        self._v = 0.0

    # -- bucket maths -----------------------------------------------------
    def _bucket(self, ts: datetime) -> tuple[tuple[date, int], datetime, datetime]:
        local = ts.astimezone(self.tz)
        mins = local.hour * 60 + local.minute - self.day_offset_minutes
        day = local.date()
        if mins < 0:
            mins += 1440
            day -= timedelta(days=1)
        idx = mins // self.minutes
        base = datetime.combine(day, dtime(0, 0))
        start_local = base + timedelta(minutes=self.day_offset_minutes + idx * self.minutes)
        end_local = start_local + timedelta(minutes=self.minutes)
        start = start_local.replace(tzinfo=self.tz).astimezone(UTC)
        end = end_local.replace(tzinfo=self.tz).astimezone(UTC)
        return (day, idx), start, end

    # -- streaming API ----------------------------------------------------
    def push(self, candle: Candle) -> list[Candle]:
        """Feed one base candle; return higher-timeframe candles that closed."""
        out: list[Candle] = []
        key, start, end = self._bucket(candle.ts)
        if self._key is not None and key != self._key:
            out.append(self._emit())
        if self._key is None:
            self._start(key, start, end, candle)
        else:
            self._h = max(self._h, candle.high)
            self._l = min(self._l, candle.low)
            self._c = candle.close
            self._v += candle.volume
        if self._end_ts is not None and candle.close_ts >= self._end_ts:
            out.append(self._emit())
        return out

    def flush(self) -> list[Candle]:
        """Emit the in-progress (partial) bucket, if any."""
        return [self._emit()] if self._key is not None else []

    @property
    def forming(self) -> Candle | None:
        """The currently forming higher-timeframe candle (not yet closed)."""
        if self._key is None or self._open_ts is None:
            return None
        return Candle(self._open_ts, self._o, self._h, self._l, self._c, self._v, self.minutes)

    def _start(self, key, start: datetime, end: datetime, candle: Candle) -> None:
        self._key, self._open_ts, self._end_ts = key, start, end
        self._o, self._h, self._l, self._c = candle.open, candle.high, candle.low, candle.close
        self._v = candle.volume

    def _emit(self) -> Candle:
        assert self._open_ts is not None
        out = Candle(self._open_ts, self._o, self._h, self._l, self._c, self._v, self.minutes)
        self._key = self._open_ts = self._end_ts = None
        return out


def resample(
    candles: Iterable[Candle],
    minutes: int | str,
    tz: str | ZoneInfo = "UTC",
    day_offset_minutes: int = 0,
    include_partial: bool = False,
) -> list[Candle]:
    """Batch helper around :class:`Resampler`."""
    r = Resampler(minutes, tz=tz, day_offset_minutes=day_offset_minutes)
    out: list[Candle] = []
    for candle in candles:
        out.extend(r.push(candle))
    if include_partial:
        out.extend(r.flush())
    return out


def validate_series(candles: Sequence[Candle]) -> None:
    """Raise if candles are not strictly increasing in time."""
    prev: datetime | None = None
    for candle in candles:
        if prev is not None and candle.ts <= prev:
            raise ValueError(f"candles out of order at {candle.ts.isoformat()}")
        prev = candle.ts


def iter_window(candles: Sequence[Candle], start: datetime, end: datetime) -> Iterator[Candle]:
    for candle in candles:
        if candle.ts >= end:
            break
        if candle.ts >= start:
            yield candle
