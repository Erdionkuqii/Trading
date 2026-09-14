"""Parameter sweeps for calibrating the thresholds against real data.

The shipped defaults were never calibrated against live ES/NQ data - they are
starting points.  This module runs the backtest across a grid of settings so
you can see what each knob actually does to signal frequency and expectancy.

Every row is scored twice: on the first part of the data (``train``) and on a
held-out tail (``test``).  A setting that looks good on one and bad on the
other is curve-fitted, not calibrated.  The gap between the two columns is the
most useful number in the output.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Sequence

from .backtest import BacktestReport, run_backtest
from .config import EngineConfig
from .core.candles import Candle

MAX_COMBOS = 400
WARMUP_CANDLES = 1500

METRICS = ("expectancy_r", "total_r", "win_rate", "signals_per_week")


def parse_grid(specs: Iterable[str]) -> dict[str, list[Any]]:
    """``["min_rr=1,1.5,2"]`` -> ``{"min_rr": [1.0, 1.5, 2.0]}``."""
    import json

    grid: dict[str, list[Any]] = {}
    for spec in specs:
        key, _, raw = spec.partition("=")
        key = key.strip()
        if not key or not raw:
            raise ValueError(f"--grid expects key=v1,v2,..., got {spec!r}")
        values: list[Any] = []
        for item in raw.split(","):
            item = item.strip()
            try:
                values.append(json.loads(item))
            except json.JSONDecodeError:
                values.append(item)
        if not values:
            raise ValueError(f"no values for {key!r}")
        grid[key] = values
    return grid


def combinations(grid: dict[str, list[Any]]) -> list[dict[str, Any]]:
    if not grid:
        return [{}]
    keys = list(grid)
    combos = [dict(zip(keys, values)) for values in itertools.product(*(grid[k] for k in keys))]
    if len(combos) > MAX_COMBOS:
        raise ValueError(
            f"{len(combos)} combinations is too many (limit {MAX_COMBOS}); "
            "narrow the grid or sweep one parameter at a time"
        )
    return combos


@dataclass
class SweepRow:
    overrides: dict[str, Any]
    train: dict[str, float]
    test: dict[str, float] | None
    error: str | None = None

    def label(self) -> str:
        if not self.overrides:
            return "(defaults)"
        return " ".join(f"{k}={v}" for k, v in self.overrides.items())


@dataclass
class SweepReport:
    rows: list[SweepRow]
    metric: str
    instrument: str
    split_ts: datetime | None
    candles: int

    def ranked(self) -> list[SweepRow]:
        good = [r for r in self.rows if r.error is None]
        return sorted(good, key=lambda r: r.train.get(self.metric, 0.0), reverse=True)

    def best(self) -> SweepRow | None:
        ranked = self.ranked()
        return ranked[0] if ranked else None

    def to_dict(self) -> dict:
        return {
            "instrument": self.instrument,
            "metric": self.metric,
            "candles": self.candles,
            "split_ts": self.split_ts.isoformat() if self.split_ts else None,
            "rows": [
                {"overrides": r.overrides, "train": r.train, "test": r.test, "error": r.error}
                for r in self.rows
            ],
        }

    def summary(self, top: int = 20) -> str:
        header = (
            f"{'setting':<42} {'n':>5} {'/wk':>6} {'win':>6} {'exp':>7} {'totR':>7}"
            f"   |{'n':>5} {'win':>6} {'exp':>7} {'totR':>7}"
        )
        lines = [
            f"{self.instrument}  {self.candles} candles  metric: {self.metric}",
            "",
            f"{'':<42} {'--- in sample ---':^34}   {'--- held out ---':^29}",
            header,
            "-" * len(header),
        ]
        for row in self.ranked()[:top]:
            train, test = row.train, row.test or {}
            lines.append(
                f"{row.label()[:42]:<42}"
                f" {train['signals']:>5.0f}"
                f" {train['signals_per_week']:>6.1f}"
                f" {train['win_rate']:>5.0%}"
                f" {train['expectancy_r']:>+7.2f}"
                f" {train['total_r']:>+7.1f}"
                f"   |{test.get('signals', 0):>5.0f}"
                f" {test.get('win_rate', 0):>5.0%}"
                f" {test.get('expectancy_r', 0):>+7.2f}"
                f" {test.get('total_r', 0):>+7.1f}"
            )
        broken = [r for r in self.rows if r.error]
        for row in broken:
            lines.append(f"{row.label()[:42]:<42}  error: {row.error}")
        lines.append("")
        lines.append(
            "Read the two blocks together. A setting that only works in the left\n"
            "block is fitted to that slice of history, not calibrated."
        )
        return "\n".join(lines)


def _evaluate(
    candles: Sequence[Candle],
    config: EngineConfig,
    max_hold_minutes: int,
    slippage_ticks: float,
    since: datetime | None = None,
) -> dict[str, float]:
    report = run_backtest(
        candles, config, max_hold_minutes=max_hold_minutes, slippage_ticks=slippage_ticks
    )
    if since is None:
        return report.stats()
    trades = [t for t in report.trades if t.signal.ts >= since]
    scoped = BacktestReport(
        instrument=report.instrument,
        trades=trades,
        start=since,
        end=report.end,
        candles=report.candles,
        config=config,
    )
    return scoped.stats()


def run_sweep(
    candles: Sequence[Candle],
    base_config: EngineConfig,
    grid: dict[str, list[Any]],
    max_hold_minutes: int = 240,
    slippage_ticks: float = 0.0,
    split: float = 0.7,
    metric: str = "expectancy_r",
) -> SweepReport:
    """Score every grid combination in sample and out of sample."""
    if metric not in METRICS:
        raise ValueError(f"unknown metric {metric!r}; pick one of {', '.join(METRICS)}")
    series = list(candles)
    if not series:
        raise ValueError("no candles to sweep over")
    if not 0.0 <= split < 1.0:
        raise ValueError("split must be in [0, 1)")

    cut = int(len(series) * split) if split > 0 else len(series)
    train = series[:cut] if split > 0 else series
    split_ts: datetime | None = None
    test: list[Candle] = []
    if split > 0 and cut < len(series):
        split_ts = series[cut].ts
        test = series[max(0, cut - WARMUP_CANDLES):]

    rows: list[SweepRow] = []
    for overrides in combinations(grid):
        try:
            config = EngineConfig.from_dict({**base_config.to_dict(), **overrides})
        except (KeyError, TypeError, ValueError) as exc:
            rows.append(SweepRow(overrides, {}, None, error=str(exc)))
            continue
        train_stats = _evaluate(train, config, max_hold_minutes, slippage_ticks)
        test_stats = (
            _evaluate(test, config, max_hold_minutes, slippage_ticks, since=split_ts)
            if test
            else None
        )
        rows.append(SweepRow(overrides, train_stats, test_stats))
    return SweepReport(
        rows=rows,
        metric=metric,
        instrument=base_config.instrument,
        split_ts=split_ts,
        candles=len(series),
    )
