"""Backtesting: replay the state machines over history and score every signal.

Each signal is simulated from the candle *after* it triggered - the entry is the
IFVG confirmation price, so the trade can only be managed from the next bar on.
When a single candle contains both the stop and the target we assume the stop
filled first (``pessimistic=True``); that keeps the numbers honest, since
1-minute bars cannot tell us the order in which the two were touched.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Iterable, Literal, Sequence

from .config import EngineConfig
from .core.candles import Candle, format_timeframe
from .engine import Engine
from .models import Signal

Outcome = Literal["target", "stop", "timeout", "open"]


@dataclass
class Trade:
    """One simulated signal."""

    signal: Signal
    outcome: Outcome
    exit_ts: datetime | None
    exit_price: float | None
    r_multiple: float
    bars_held: int
    mae_r: float = 0.0
    mfe_r: float = 0.0

    @property
    def won(self) -> bool:
        return self.outcome == "target"

    def to_dict(self) -> dict:
        data = self.signal.to_dict()
        data.pop("context", None)
        data.update(
            outcome=self.outcome,
            exit_ts=self.exit_ts.isoformat() if self.exit_ts else None,
            exit_price=self.exit_price,
            r_multiple=round(self.r_multiple, 3),
            bars_held=self.bars_held,
            mae_r=round(self.mae_r, 2),
            mfe_r=round(self.mfe_r, 2),
        )
        return data


@dataclass
class BacktestReport:
    instrument: str
    trades: list[Trade]
    start: datetime | None
    end: datetime | None
    candles: int
    suppressed: int = 0
    config: EngineConfig | None = None
    engine: Engine | None = field(default=None, repr=False)

    # -- aggregates --------------------------------------------------------
    @property
    def span_weeks(self) -> float:
        if not self.start or not self.end:
            return 0.0
        return max((self.end - self.start).total_seconds() / (7 * 86400), 1e-9)

    def stats(self, trades: Sequence[Trade] | None = None) -> dict:
        trades = list(self.trades if trades is None else trades)
        closed = [t for t in trades if t.outcome != "open"]
        wins = [t for t in closed if t.outcome == "target"]
        losses = [t for t in closed if t.outcome == "stop"]
        timeouts = [t for t in closed if t.outcome == "timeout"]
        rs = [t.r_multiple for t in closed]
        decided = len(wins) + len(losses)
        point_value = self.config.point_value if self.config else 0.0
        return {
            "signals": len(trades),
            "closed": len(closed),
            "wins": len(wins),
            "losses": len(losses),
            "timeouts": len(timeouts),
            "open": len(trades) - len(closed),
            "win_rate": (len(wins) / decided) if decided else 0.0,
            "win_rate_incl_timeouts": (len(wins) / len(closed)) if closed else 0.0,
            "total_r": sum(rs),
            "expectancy_r": (sum(rs) / len(rs)) if rs else 0.0,
            "avg_win_r": (statistics.fmean(t.r_multiple for t in wins) if wins else 0.0),
            "avg_loss_r": (statistics.fmean(t.r_multiple for t in losses) if losses else 0.0),
            "avg_planned_rr": (statistics.fmean(t.signal.rr for t in trades) if trades else 0.0),
            "max_drawdown_r": _max_drawdown([t.r_multiple for t in closed]),
            "signals_per_week": len(trades) / self.span_weeks if self.span_weeks else 0.0,
            "avg_bars_held": (statistics.fmean(t.bars_held for t in closed) if closed else 0.0),
            "gross_points": sum(t.r_multiple * t.signal.risk for t in closed),
            "gross_usd": sum(t.r_multiple * t.signal.risk for t in closed) * point_value,
        }

    def group(self, key: str) -> dict[str, dict]:
        buckets: dict[str, list[Trade]] = {}
        for trade in self.trades:
            if key == "model":
                name = trade.signal.model
            elif key == "direction":
                name = trade.signal.direction
            elif key == "entry_tf":
                name = format_timeframe(trade.signal.entry_tf)
            elif key == "session":
                sessions = trade.signal.context.get("sessions") or ["none"]
                name = ",".join(sessions)
            elif key == "target_source":
                name = str(trade.signal.context.get("target_source", "?"))
            elif key == "external":
                # mech setups carry the level they reacted from; continuation
                # setups carry the level they are aiming at
                level = trade.signal.context.get("external_level") or {}
                target = trade.signal.context.get("target_level") or {}
                name = str(level.get("kind") or f"target:{target.get('kind', '-')}")
            else:
                raise KeyError(f"unknown grouping {key!r}")
            buckets.setdefault(name, []).append(trade)
        return {name: self.stats(items) for name, items in sorted(buckets.items())}

    # -- output ------------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "instrument": self.instrument,
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "candles": self.candles,
            "suppressed": self.suppressed,
            "stats": self.stats(),
            "by_model": self.group("model"),
            "by_direction": self.group("direction"),
            "by_entry_tf": self.group("entry_tf"),
            "by_external_level": self.group("external"),
            "trades": [t.to_dict() for t in self.trades],
        }

    def summary(self) -> str:
        stats = self.stats()
        lines = [
            f"{self.instrument}  {_fmt_ts(self.start)} -> {_fmt_ts(self.end)}"
            f"  ({self.candles} x 1m candles, {self.span_weeks:.1f} weeks)",
            "",
            f"signals            {stats['signals']}  "
            f"({stats['signals_per_week']:.1f}/week, {self.suppressed} suppressed)",
            f"target / stop      {stats['wins']} / {stats['losses']}"
            f"   timeout {stats['timeouts']}   still open {stats['open']}",
            f"win rate           {stats['win_rate']:.1%}"
            f"   (incl. timeouts {stats['win_rate_incl_timeouts']:.1%})",
            f"expectancy         {stats['expectancy_r']:+.2f}R per signal"
            f"   total {stats['total_r']:+.1f}R",
            f"avg win / loss     {stats['avg_win_r']:+.2f}R / {stats['avg_loss_r']:+.2f}R"
            f"   planned RR {stats['avg_planned_rr']:.2f}",
            f"max drawdown       {stats['max_drawdown_r']:.1f}R",
            f"gross              {stats['gross_points']:+.2f} pts"
            f"   ({stats['gross_usd']:+,.0f} USD / 1 contract)",
        ]
        for title, key in (("by model", "model"), ("by direction", "direction"),
                           ("by entry timeframe", "entry_tf"), ("by external level", "external")):
            rows = self.group(key)
            if not rows:
                continue
            lines.append("")
            lines.append(title)
            for name, row in rows.items():
                lines.append(
                    f"  {name:<22} n={row['signals']:<4} win={row['win_rate']:.0%}"
                    f"  exp={row['expectancy_r']:+.2f}R  total={row['total_r']:+.1f}R"
                )
        return "\n".join(lines)


def _fmt_ts(ts: datetime | None) -> str:
    return ts.strftime("%Y-%m-%d %H:%M") if ts else "-"


def _max_drawdown(rs: Sequence[float]) -> float:
    peak = equity = worst = 0.0
    for r in rs:
        equity += r
        peak = max(peak, equity)
        worst = min(worst, equity - peak)
    return worst


def simulate_trade(
    signal: Signal,
    candles: Sequence[Candle],
    start_index: int,
    max_hold_minutes: int = 240,
    pessimistic: bool = True,
    slippage_ticks: float = 0.0,
    tick_size: float = 0.25,
) -> Trade:
    """Walk a signal forward candle by candle until stop, target or timeout."""
    slip = slippage_ticks * tick_size
    long = signal.direction == "long"
    entry = signal.entry + (slip if long else -slip)
    stop, target = signal.stop, signal.target
    risk = abs(entry - stop)
    if risk <= 0:
        return Trade(signal, "open", None, None, 0.0, 0)

    deadline = signal.ts + timedelta(minutes=max_hold_minutes)
    mae = mfe = 0.0
    bars = 0
    for candle in candles[start_index:]:
        if candle.ts < signal.ts:
            continue
        bars += 1
        excursion_up = (candle.high - entry) / risk
        excursion_down = (entry - candle.low) / risk
        if long:
            mfe, mae = max(mfe, excursion_up), min(mae, -excursion_down)
        else:
            mfe, mae = max(mfe, excursion_down), min(mae, -excursion_up)

        hit_stop = candle.low <= stop if long else candle.high >= stop
        hit_target = candle.high >= target if long else candle.low <= target
        if hit_stop and hit_target:
            if pessimistic:
                hit_target = False
            else:
                hit_stop = False
        if hit_stop:
            exit_price = stop - slip if long else stop + slip
            r = (exit_price - entry) / risk if long else (entry - exit_price) / risk
            return Trade(signal, "stop", candle.close_ts, exit_price, r, bars, mae, mfe)
        if hit_target:
            exit_price = target - slip if long else target + slip
            r = (exit_price - entry) / risk if long else (entry - exit_price) / risk
            return Trade(signal, "target", candle.close_ts, exit_price, r, bars, mae, mfe)
        if candle.close_ts >= deadline:
            exit_price = candle.close
            r = (exit_price - entry) / risk if long else (entry - exit_price) / risk
            return Trade(signal, "timeout", candle.close_ts, exit_price, r, bars, mae, mfe)
    return Trade(signal, "open", None, None, 0.0, bars, mae, mfe)


def run_backtest(
    candles: Iterable[Candle],
    config: EngineConfig | None = None,
    max_hold_minutes: int = 240,
    pessimistic: bool = True,
    slippage_ticks: float = 0.0,
) -> BacktestReport:
    """Run the engine over ``candles`` and score every signal it produces."""
    cfg = config or EngineConfig()
    series = list(candles)
    engine = Engine(cfg)
    pending: list[tuple[int, Signal]] = []
    for index, candle in enumerate(series):
        for signal in engine.push(candle):
            pending.append((index + 1, signal))

    trades = [
        simulate_trade(
            signal,
            series,
            index,
            max_hold_minutes=max_hold_minutes,
            pessimistic=pessimistic,
            slippage_ticks=slippage_ticks,
            tick_size=cfg.tick_size,
        )
        for index, signal in pending
    ]
    return BacktestReport(
        instrument=cfg.instrument,
        trades=trades,
        start=series[0].ts if series else None,
        end=series[-1].close_ts if series else None,
        candles=len(series),
        suppressed=len(engine.suppressed),
        config=cfg,
        engine=engine,
    )
