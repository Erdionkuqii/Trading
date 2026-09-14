"""Live / near-real-time alerting (Phase 5).

Two feeds ship with the tool, both dependency-free:

* :class:`PollingCsvFeed` - tail a CSV that some other process appends closed
  1-minute bars to.  That keeps the vendor question (Databento, IBKR, Rithmic,
  Polygon, ...) out of this codebase: whatever writes the CSV is the adapter.
* :class:`ReplayFeed` - replay historical candles, optionally in real time, for
  paper-running the models.

Both yield :class:`~mechmodel.core.candles.Candle` objects, so any other source
can be dropped in by implementing ``stream()``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable, Iterator, Sequence

from .config import EngineConfig
from .core.candles import Candle
from .data.csv_source import read_csv_candles
from .engine import Engine
from .models import Signal
from .notify import Notifier, ConsoleNotifier


@dataclass
class ReplayFeed:
    """Replay a finite series, optionally paced (``speed=60`` -> 1 bar/second)."""

    candles: Sequence[Candle]
    speed: float = 0.0  # 0 = as fast as possible
    name: str = "replay"

    def stream(self) -> Iterator[Candle]:
        for candle in self.candles:
            yield candle
            if self.speed > 0:
                time.sleep(candle.tf_minutes * 60.0 / self.speed)


@dataclass
class PollingCsvFeed:
    """Tail a CSV of closed candles, yielding rows as they appear."""

    path: str | Path
    tf_minutes: int = 1
    tz: str = "UTC"
    poll_seconds: float = 5.0
    stop_after_idle: float | None = None
    name: str = "csv-poll"
    _last_ts: datetime | None = field(default=None, init=False)

    def stream(self) -> Iterator[Candle]:
        idle = 0.0
        while True:
            fresh = 0
            if Path(self.path).exists():
                for candle in read_csv_candles(self.path, self.tf_minutes, self.tz):
                    if self._last_ts is not None and candle.ts <= self._last_ts:
                        continue
                    self._last_ts = candle.ts
                    fresh += 1
                    yield candle
            if fresh:
                idle = 0.0
            else:
                idle += self.poll_seconds
                if self.stop_after_idle is not None and idle >= self.stop_after_idle:
                    return
            time.sleep(self.poll_seconds)


@dataclass
class LiveRunner:
    """Drive the engine from a feed and push every signal to a notifier."""

    engine: Engine
    notifier: Notifier = field(default_factory=ConsoleNotifier)
    on_candle: Callable[[Candle], None] | None = None
    heartbeat_minutes: int = 0
    signals: list[Signal] = field(default_factory=list, init=False)
    processed: int = field(default=0, init=False)

    @classmethod
    def build(
        cls,
        config: EngineConfig | None = None,
        notifier: Notifier | None = None,
        **kwargs,
    ) -> "LiveRunner":
        return cls(engine=Engine(config or EngineConfig()),
                   notifier=notifier or ConsoleNotifier(), **kwargs)

    def warmup(self, candles: Iterable[Candle]) -> int:
        """Prime the trackers with history without alerting on it."""
        count = 0
        for candle in candles:
            self.engine.push(candle)
            count += 1
        self.processed += count
        self.engine.signals.clear()
        return count

    def run(self, feed, max_candles: int | None = None) -> list[Signal]:
        """Consume ``feed`` until it ends (or ``max_candles`` is reached)."""
        last_beat: datetime | None = None
        for candle in feed.stream():
            for signal in self.engine.push(candle):
                self.signals.append(signal)
                self.notifier.send(signal)
            self.processed += 1
            if self.on_candle is not None:
                self.on_candle(candle)
            if self.heartbeat_minutes > 0:
                now = candle.close_ts
                if last_beat is None or now - last_beat >= timedelta(minutes=self.heartbeat_minutes):
                    last_beat = now
                    self._heartbeat(candle)
            if max_candles is not None and self.processed >= max_candles:
                break
        return self.signals

    def _heartbeat(self, candle: Candle) -> None:
        snapshot = self.engine.state_snapshot()
        states = ", ".join(
            f"{c['model']}/{c['direction']}:{c['state']}" for c in snapshot["candidates"]
        ) or "no live setups"
        print(
            f"[{candle.close_ts.isoformat()}] {self.engine.config.instrument} "
            f"{candle.close:g} | {len(snapshot['external_levels'])} external levels | {states}",
            flush=True,
        )
