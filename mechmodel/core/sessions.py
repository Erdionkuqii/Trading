"""Session windows (Asia / London / New York AM) and trading-day boundaries.

All windows are defined in a named IANA timezone and resolved per calendar day,
so DST shifts are handled by :mod:`zoneinfo` instead of fixed UTC offsets.
Defaults are expressed in New York time because that is how ES/NQ traders label
these sessions; override them in the config if you prefer local exchange time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from typing import Sequence
from zoneinfo import ZoneInfo

from .candles import UTC, Candle

NY = "America/New_York"


def _parse_time(value: str | dtime) -> dtime:
    if isinstance(value, dtime):
        return value
    hh, _, mm = str(value).partition(":")
    return dtime(int(hh), int(mm or 0))


@dataclass(frozen=True)
class SessionDef:
    """A recurring intraday window, e.g. ``asia 20:00-00:00 America/New_York``."""

    name: str
    start: dtime
    end: dtime
    tz: str = NY

    @classmethod
    def parse(cls, name: str, start: str, end: str, tz: str = NY) -> "SessionDef":
        return cls(name, _parse_time(start), _parse_time(end), tz)

    def window_for_day(self, day: date) -> tuple[datetime, datetime]:
        """UTC window for the instance that *starts* on ``day`` (local date)."""
        tz = ZoneInfo(self.tz)
        start_local = datetime.combine(day, self.start).replace(tzinfo=tz)
        end_day = day if self.end > self.start else day + timedelta(days=1)
        end_local = datetime.combine(end_day, self.end).replace(tzinfo=tz)
        return start_local.astimezone(UTC), end_local.astimezone(UTC)

    def window_containing(self, ts: datetime) -> tuple[datetime, datetime] | None:
        local_day = ts.astimezone(ZoneInfo(self.tz)).date()
        for offset in (0, -1, 1):
            start, end = self.window_for_day(local_day + timedelta(days=offset))
            if start <= ts < end:
                return start, end
        return None


#: Session definitions in New York time - the convention used by PB/ICT traders.
DEFAULT_SESSIONS: tuple[SessionDef, ...] = (
    SessionDef.parse("asia", "20:00", "00:00", NY),
    SessionDef.parse("london", "02:00", "05:00", NY),
    SessionDef.parse("ny_am", "09:30", "11:00", NY),
)

#: The killzones drawn on the chart. Their ranges matter as much as their
#: highs and lows - "NY retraced into the London killzone range".
KILLZONES: tuple[SessionDef, ...] = (
    SessionDef.parse("asia_kz", "20:00", "00:00", NY),
    SessionDef.parse("london_open_kz", "02:00", "05:00", NY),
    SessionDef.parse("new_york_kz", "07:00", "10:00", NY),
    SessionDef.parse("london_close_kz", "10:00", "12:00", NY),
)


@dataclass
class SessionRange:
    """High/low of one concrete session instance."""

    name: str
    start: datetime
    end: datetime
    high: float = float("-inf")
    low: float = float("inf")
    high_ts: datetime | None = None
    low_ts: datetime | None = None
    complete: bool = False

    def update(self, candle: Candle) -> None:
        if candle.high > self.high:
            self.high, self.high_ts = candle.high, candle.ts
        if candle.low < self.low:
            self.low, self.low_ts = candle.low, candle.ts

    @property
    def valid(self) -> bool:
        return self.high_ts is not None and self.low_ts is not None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "high": self.high,
            "low": self.low,
        }


@dataclass
class SessionTracker:
    """Streams candles and emits session ranges as they complete."""

    definitions: Sequence[SessionDef] = DEFAULT_SESSIONS
    _open: dict[str, SessionRange] = field(default_factory=dict, init=False)
    completed: list[SessionRange] = field(default_factory=list, init=False)
    max_history: int = 60

    def push(self, candle: Candle) -> list[SessionRange]:
        done: list[SessionRange] = []
        for definition in self.definitions:
            current = self._open.get(definition.name)
            if current is not None and candle.ts >= current.end:
                current.complete = True
                if current.valid:
                    done.append(current)
                self._open.pop(definition.name, None)
                current = None
            window = definition.window_containing(candle.ts)
            if window is None:
                continue
            start, end = window
            if current is None or current.start != start:
                current = SessionRange(definition.name, start, end)
                self._open[definition.name] = current
            current.update(candle)
        if done:
            self.completed.extend(done)
            if len(self.completed) > self.max_history:
                del self.completed[: len(self.completed) - self.max_history]
        return done

    def current(self, name: str) -> SessionRange | None:
        return self._open.get(name)

    def active_names(self, ts: datetime) -> list[str]:
        out = []
        for definition in self.definitions:
            if definition.window_containing(ts) is not None:
                out.append(definition.name)
        return out


@dataclass(frozen=True)
class DayRange:
    """One trading day's high/low."""

    start: datetime
    end: datetime
    high: float
    low: float

    def to_dict(self) -> dict:
        return {"start": self.start.isoformat(), "high": self.high, "low": self.low}


@dataclass
class DailyTracker:
    """Trading-day high/low with a configurable day boundary.

    The CME equity index day runs 18:00 -> 17:00 New York time, so the default
    boundary is 18:00 in ``tz``.  Set ``boundary="00:00"`` for calendar days.
    """

    tz: str = NY
    boundary: str | dtime = "18:00"
    days: list[DayRange] = field(default_factory=list, init=False)
    _start: datetime | None = field(default=None, init=False)
    _end: datetime | None = field(default=None, init=False)
    _high: float = field(default=float("-inf"), init=False)
    _low: float = field(default=float("inf"), init=False)
    max_history: int = 10

    def __post_init__(self) -> None:
        self._boundary = _parse_time(self.boundary)

    def _bounds(self, ts: datetime) -> tuple[datetime, datetime]:
        tz = ZoneInfo(self.tz)
        local_day = ts.astimezone(tz).date()
        for offset in (0, -1, 1):
            day = local_day + timedelta(days=offset)
            start = datetime.combine(day, self._boundary).replace(tzinfo=tz).astimezone(UTC)
            end = (
                datetime.combine(day + timedelta(days=1), self._boundary)
                .replace(tzinfo=tz)
                .astimezone(UTC)
            )
            if start <= ts < end:
                return start, end
        raise AssertionError("unreachable: no day bounds found")

    def push(self, candle: Candle) -> DayRange | None:
        start, end = self._bounds(candle.ts)
        finished: DayRange | None = None
        if self._start is not None and start != self._start:
            finished = DayRange(self._start, self._end, self._high, self._low)  # type: ignore[arg-type]
            self.days.append(finished)
            if len(self.days) > self.max_history:
                del self.days[: len(self.days) - self.max_history]
            self._start = None
        if self._start is None:
            self._start, self._end = start, end
            self._high, self._low = candle.high, candle.low
        else:
            self._high = max(self._high, candle.high)
            self._low = min(self._low, candle.low)
        return finished

    @property
    def previous(self) -> DayRange | None:
        return self.days[-1] if self.days else None
