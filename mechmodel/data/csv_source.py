"""CSV loading/writing for OHLCV candles.

Accepts the usual exports: ISO-8601 timestamps, ``YYYY-MM-DD HH:MM:SS``, or
epoch seconds/milliseconds.  Naive timestamps are interpreted in ``tz`` (many
ES/NQ exports are in exchange time, i.e. ``America/Chicago``), then stored UTC.

Header aliases are tolerant: ``time``/``date``/``datetime``/``timestamp`` for
the timestamp column, ``o/h/l/c/v`` or full names for the rest.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator, Sequence
from zoneinfo import ZoneInfo

from ..core.candles import UTC, Candle, parse_timeframe, validate_series

_TS_KEYS = ("timestamp", "time", "datetime", "date", "ts", "open_time")
_FIELD_ALIASES = {
    "open": ("open", "o"),
    "high": ("high", "h"),
    "low": ("low", "l"),
    "close": ("close", "c", "last"),
    "volume": ("volume", "v", "vol"),
}


def parse_timestamp(value: str | int | float, tz: str = "UTC") -> datetime:
    """Parse one timestamp cell into an aware UTC datetime."""
    if isinstance(value, (int, float)):
        return _from_epoch(float(value))
    text = str(value).strip()
    if not text:
        raise ValueError("empty timestamp")
    if text.replace(".", "", 1).replace("-", "", 1).isdigit() and ":" not in text and "-" not in text[1:]:
        return _from_epoch(float(text))
    normalised = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalised)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            raise ValueError(f"cannot parse timestamp {value!r}")
    if parsed.tzinfo is None:
        zone = UTC if tz.upper() == "UTC" else ZoneInfo(tz)
        parsed = parsed.replace(tzinfo=zone)
    return parsed.astimezone(UTC)


def _from_epoch(raw: float) -> datetime:
    if raw > 1e12:       # milliseconds
        raw /= 1000.0
    elif raw > 1e11:     # microseconds-ish guard
        raw /= 1_000_000.0
    return datetime.fromtimestamp(raw, tz=timezone.utc)


def _pick(row: dict[str, str], names: Sequence[str]) -> str | None:
    for name in names:
        if name in row and row[name] not in (None, ""):
            return row[name]
    return None


def read_csv_candles(
    path: str | Path,
    tf_minutes: int | str = 1,
    tz: str = "UTC",
    start: datetime | None = None,
    end: datetime | None = None,
) -> Iterator[Candle]:
    """Stream candles from a CSV file."""
    tf = parse_timeframe(tf_minutes)
    with Path(path).open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            return
        lower = {name: (name or "").strip().lower() for name in reader.fieldnames}
        for raw in reader:
            row = {lower[k]: v for k, v in raw.items() if k in lower}
            ts_raw = _pick(row, _TS_KEYS)
            if ts_raw is None:
                raise ValueError(f"{path}: no timestamp column in {reader.fieldnames}")
            ts = parse_timestamp(ts_raw, tz=tz)
            if start is not None and ts < start:
                continue
            if end is not None and ts >= end:
                break
            values = {}
            for field_name, aliases in _FIELD_ALIASES.items():
                cell = _pick(row, aliases)
                if cell is None:
                    if field_name == "volume":
                        cell = "0"
                    else:
                        raise ValueError(f"{path}: missing column {field_name}")
                values[field_name] = float(cell)
            yield Candle(ts, values["open"], values["high"], values["low"],
                         values["close"], values["volume"], tf)


def load_csv(
    path: str | Path,
    tf_minutes: int | str = 1,
    tz: str = "UTC",
    start: datetime | None = None,
    end: datetime | None = None,
    validate: bool = True,
) -> list[Candle]:
    """Read a whole CSV into memory."""
    candles = list(read_csv_candles(path, tf_minutes, tz, start, end))
    if validate:
        validate_series(candles)
    return candles


def write_csv_candles(path: str | Path, candles: Iterable[Candle]) -> int:
    """Write candles back out (used by the sample-data generator)."""
    count = 0
    with Path(path).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp", "open", "high", "low", "close", "volume"])
        for candle in candles:
            writer.writerow(
                [
                    candle.ts.isoformat(),
                    f"{candle.open:g}",
                    f"{candle.high:g}",
                    f"{candle.low:g}",
                    f"{candle.close:g}",
                    f"{candle.volume:g}",
                ]
            )
            count += 1
    return count


def append_csv_candle(path: str | Path, candle: Candle) -> None:
    """Append one closed candle, writing the header if the file is new."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fresh = not target.exists() or target.stat().st_size == 0
    with target.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if fresh:
            writer.writerow(["timestamp", "open", "high", "low", "close", "volume"])
        writer.writerow(
            [
                candle.ts.isoformat(),
                f"{candle.open:g}",
                f"{candle.high:g}",
                f"{candle.low:g}",
                f"{candle.close:g}",
                f"{candle.volume:g}",
            ]
        )


@dataclass
class CsvCandleSource:
    """:class:`~mechmodel.data.base.CandleSource` backed by a CSV file."""

    path: str | Path
    tf_minutes: int | str = 1
    tz: str = "UTC"

    def candles(
        self, start: datetime | None = None, end: datetime | None = None
    ) -> Iterator[Candle]:
        return read_csv_candles(self.path, self.tf_minutes, self.tz, start, end)
