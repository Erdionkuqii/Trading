"""Command line interface.

    python -m mechmodel demo
    python -m mechmodel scan      --csv data/es_1m.csv --instrument ES
    python -m mechmodel backtest  --csv data/es_1m.csv --instrument ES --json report.json
    python -m mechmodel sweep     --csv data/es_1m.csv --grid min_gap_ticks=1,2,4
    python -m mechmodel levels    --csv data/es_1m.csv
    python -m mechmodel live      --csv data/es_1m_live.csv --notify console --notify discord:<url>
    python -m mechmodel live      --source tradovate --symbol ESH5 --notify discord:<url>
    python -m mechmodel feed      --source tradovate --symbol ESH5 --out data/es_1m_live.csv
    python -m mechmodel export-pine --csv data/es_1m.csv --out signals.pine
    python -m mechmodel gen-sample --out data/sample_es_1m.csv --days 20
    python -m mechmodel config    --instrument NQ --out config/nq.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from .backtest import run_backtest
from .config import INSTRUMENTS, EngineConfig, load_config, save_config
from .core.candles import UTC, format_timeframe
from .data.csv_source import append_csv_candle, load_csv, write_csv_candles
from .data.synthetic import synthetic_series
from .engine import Engine
from .live import LiveRunner, PollingCsvFeed, ReplayFeed
from .notify import build_notifier
from .pine import render_signal_overlay
from .sweep import METRICS, parse_grid, run_sweep


# -- helpers ---------------------------------------------------------------
def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _coerce(value: str):
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _build_config(args: argparse.Namespace) -> EngineConfig:
    config = load_config(args.config) if getattr(args, "config", None) else None
    if config is None:
        config = EngineConfig.for_instrument(getattr(args, "instrument", None) or "ES")
    elif getattr(args, "instrument", None):
        # an explicit --instrument also brings its tick size and point value
        name = args.instrument.upper()
        config = config.with_(instrument=name, **INSTRUMENTS.get(name, {}))
    overrides = {}
    for item in getattr(args, "set", None) or []:
        key, _, raw = item.partition("=")
        if not key or not raw:
            raise SystemExit(f"--set expects key=value, got {item!r}")
        overrides[key.strip()] = _coerce(raw.strip())
    if overrides:
        config = EngineConfig.from_dict({**config.to_dict(), **overrides})
    if getattr(args, "models", None):
        config = config.with_(models=tuple(m.strip() for m in args.models.split(",") if m.strip()))
    return config


def _load_candles(args: argparse.Namespace):
    if getattr(args, "csv", None):
        return load_csv(
            args.csv,
            tf_minutes=args.tf,
            tz=args.tz,
            start=_parse_dt(getattr(args, "start", None)),
            end=_parse_dt(getattr(args, "end", None)),
        )
    days = getattr(args, "days", 10) or 10
    start = _parse_dt(getattr(args, "start", None)) or datetime(2024, 1, 2, tzinfo=timezone.utc)
    return list(
        synthetic_series(
            start,
            minutes=int(days * 24 * 60),
            seed=getattr(args, "seed", 7),
            start_price=5000.0 if (args.instrument or "ES").upper().startswith("ES") else 17500.0,
        )
    )


def _add_common(parser: argparse.ArgumentParser, csv_required: bool = False) -> None:
    parser.add_argument("--csv", required=csv_required, help="1-minute OHLCV CSV file")
    parser.add_argument("--tf", default=1, help="timeframe of the CSV rows (default 1m)")
    parser.add_argument("--tz", default="UTC", help="timezone of naive CSV timestamps")
    parser.add_argument("--instrument", help="ES, NQ, MES, MNQ (default ES)")
    parser.add_argument("--config", help="JSON/YAML config file")
    parser.add_argument("--set", action="append", metavar="KEY=VALUE", help="override a config key")
    parser.add_argument("--models", help="comma list: mech,continuation")
    parser.add_argument("--start", help="ISO start timestamp (UTC unless offset given)")
    parser.add_argument("--end", help="ISO end timestamp")


# -- commands ---------------------------------------------------------------
def cmd_scan(args: argparse.Namespace) -> int:
    config = _build_config(args)
    candles = _load_candles(args)
    engine = Engine(config)
    signals = engine.run(candles)
    if args.json:
        print(json.dumps([s.to_dict() for s in signals], indent=2, default=str))
        return 0
    if not signals:
        print("no signals")
    for signal in signals:
        print("-" * 62)
        print(signal.describe())
    print("-" * 62)
    print(
        f"{len(signals)} signal(s) from {len(candles)} candles "
        f"({config.instrument}, models: {', '.join(config.models)})"
    )
    if args.show_candidates:
        print("\nstill-live setups:")
        for candidate in engine.active_candidates:
            print(f"  {candidate.model:<13} {candidate.direction:<5} {candidate.state.value}")
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    config = _build_config(args)
    candles = _load_candles(args)
    report = run_backtest(
        candles,
        config,
        max_hold_minutes=args.max_hold,
        pessimistic=not args.optimistic,
        slippage_ticks=args.slippage,
    )
    print(report.summary())
    if args.json:
        Path(args.json).write_text(json.dumps(report.to_dict(), indent=2, default=str), "utf-8")
        print(f"\nwrote {args.json}")
    if args.trades_csv:
        _write_trades_csv(report, args.trades_csv)
        print(f"wrote {args.trades_csv}")
    return 0


def _write_trades_csv(report, path: str) -> None:
    import csv as _csv

    rows = [t.to_dict() for t in report.trades]
    if not rows:
        Path(path).write_text("", encoding="utf-8")
        return
    with Path(path).open("w", newline="", encoding="utf-8") as handle:
        writer = _csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def cmd_sweep(args: argparse.Namespace) -> int:
    config = _build_config(args)
    candles = _load_candles(args)
    report = run_sweep(
        candles,
        config,
        parse_grid(args.grid or []),
        max_hold_minutes=args.max_hold,
        slippage_ticks=args.slippage,
        split=args.split,
        metric=args.metric,
    )
    print(report.summary(top=args.top))
    if args.json:
        Path(args.json).write_text(json.dumps(report.to_dict(), indent=2, default=str), "utf-8")
        print(f"\nwrote {args.json}")
    return 0


def cmd_levels(args: argparse.Namespace) -> int:
    config = _build_config(args)
    candles = _load_candles(args)
    engine = Engine(config)
    engine.run(candles)
    snapshot = engine.state_snapshot()
    print(f"{config.instrument} @ {snapshot['last_ts']}  (last close {candles[-1].close:g})")
    print("\nuntouched external liquidity (priority order):")
    for level in engine.book.untouched():
        print(
            f"  [{level.priority}] {level.side:<10} {level.price:>10.2f}  "
            f"{level.label}  (since {level.created_ts.strftime('%m-%d %H:%M')})"
        )
    print("\nlive setups:")
    for candidate in engine.active_candidates:
        print(f"  {candidate.model:<13} {candidate.direction:<5} {candidate.state.value}")
        for line in candidate.log[-4:]:
            print(f"      {line}")
    return 0


def _build_feed(args: argparse.Namespace):
    """Pick a candle feed from --source."""
    source = getattr(args, "source", "csv")
    if source == "tradovate":
        from .data.tradovate import TradovateFeed

        symbol = getattr(args, "symbol", None)
        if not symbol:
            raise SystemExit("--symbol is required for the Tradovate feed (e.g. ESH5)")
        return TradovateFeed(symbol=symbol, tf_minutes=int(args.tf), history=args.history)
    if source == "replay" or getattr(args, "replay", False):
        return ReplayFeed(_load_candles(args), speed=getattr(args, "speed", 0.0))
    if not getattr(args, "csv", None):
        raise SystemExit("--csv is required for the csv feed (or use --source replay/tradovate)")
    return PollingCsvFeed(args.csv, tf_minutes=int(args.tf), tz=args.tz, poll_seconds=args.poll)


def cmd_feed(args: argparse.Namespace) -> int:
    """Pipe a live feed into a CSV the other commands can read."""
    feed = _build_feed(args)
    written = 0
    print(f"feed: {getattr(feed, 'name', 'feed')} -> "
          f"{'stdout' if args.dry_run else args.out} (ctrl-c to stop)")
    try:
        for candle in feed.stream():
            if args.dry_run:
                print(f"{candle.ts.isoformat()}  O {candle.open:g}  H {candle.high:g}  "
                      f"L {candle.low:g}  C {candle.close:g}  V {candle.volume:g}", flush=True)
            else:
                append_csv_candle(args.out, candle)
            written += 1
            if args.max_candles is not None and written >= args.max_candles:
                break
    except KeyboardInterrupt:
        print("\nstopped")
    print(f"{written} candle(s)")
    return 0


def cmd_live(args: argparse.Namespace) -> int:
    config = _build_config(args)
    notifier = build_notifier(args.notify or ["console"])
    runner = LiveRunner.build(config, notifier, heartbeat_minutes=args.heartbeat)
    if args.warmup_csv:
        warm = load_csv(args.warmup_csv, tf_minutes=args.tf, tz=args.tz)
        print(f"warmup: {runner.warmup(warm)} candles from {args.warmup_csv}")
    feed = _build_feed(args)
    print(f"feed: {getattr(feed, 'name', 'feed')} - ctrl-c to stop")
    try:
        runner.run(feed, max_candles=args.max_candles)
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        notifier.close()
    print(f"{len(runner.signals)} signal(s) from {runner.processed} candles")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    config = _build_config(args)
    candles = _load_candles(args)
    print(
        f"demo: {len(candles)} synthetic 1m candles "
        f"({candles[0].ts.date()} -> {candles[-1].ts.date()}), {config.instrument}\n"
        "NOTE: synthetic data - the statistics say nothing about the real edge.\n"
    )
    report = run_backtest(candles, config, max_hold_minutes=args.max_hold)
    print(report.summary())
    if report.trades:
        print("\nfirst signals:\n")
        for trade in report.trades[:3]:
            print(trade.signal.describe())
            print(f"  outcome: {trade.outcome} ({trade.r_multiple:+.2f}R)\n")
    return 0


def cmd_export_pine(args: argparse.Namespace) -> int:
    config = _build_config(args)
    candles = _load_candles(args)
    signals = Engine(config).run(candles)
    source = render_signal_overlay(
        signals,
        title=args.title,
        instrument=config.instrument,
        note=f"chart timeframe: {format_timeframe(config.base_tf)}",
    )
    Path(args.out).write_text(source, encoding="utf-8")
    print(f"wrote {args.out} with {len(signals)} signal(s)")
    print("paste it into the TradingView Pine Editor on the same symbol and timeframe")
    return 0


def cmd_gen_sample(args: argparse.Namespace) -> int:
    start = _parse_dt(args.start) or datetime(2024, 1, 2, tzinfo=timezone.utc)
    candles = synthetic_series(
        start,
        minutes=int(args.days * 24 * 60),
        seed=args.seed,
        start_price=args.price,
    )
    count = write_csv_candles(args.out, candles)
    print(f"wrote {count} candles to {args.out}")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    config = _build_config(args)
    if args.out:
        save_config(config, args.out)
        print(f"wrote {args.out}")
    else:
        print(json.dumps(config.to_dict(), indent=2))
    return 0


# -- entry point -------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mechmodel",
        description="Mech / Continuation model signal analyser for ES and NQ (signals only).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="list every signal in a data set")
    _add_common(scan)
    scan.add_argument("--days", type=float, default=10, help="synthetic days when no --csv")
    scan.add_argument("--seed", type=int, default=7)
    scan.add_argument("--json", action="store_true", help="emit JSON instead of text")
    scan.add_argument("--show-candidates", action="store_true")
    scan.set_defaults(func=cmd_scan)

    back = sub.add_parser("backtest", help="score every signal against stop/target")
    _add_common(back)
    back.add_argument("--days", type=float, default=20)
    back.add_argument("--seed", type=int, default=7)
    back.add_argument("--max-hold", type=int, default=240, help="minutes before a trade times out")
    back.add_argument("--optimistic", action="store_true",
                      help="assume target first when a candle hits both")
    back.add_argument("--slippage", type=float, default=0.0, help="ticks of slippage per fill")
    back.add_argument("--json", help="write the full report as JSON")
    back.add_argument("--trades-csv", help="write one row per trade")
    back.set_defaults(func=cmd_backtest)

    sweep = sub.add_parser("sweep", help="calibrate thresholds across a parameter grid")
    _add_common(sweep)
    sweep.add_argument("--days", type=float, default=30)
    sweep.add_argument("--seed", type=int, default=7)
    sweep.add_argument("--grid", action="append", metavar="KEY=V1,V2",
                       help="parameter values to try, repeatable")
    sweep.add_argument("--split", type=float, default=0.7,
                       help="fraction used in sample; the rest is held out (0 disables)")
    sweep.add_argument("--metric", default="expectancy_r", choices=METRICS)
    sweep.add_argument("--max-hold", type=int, default=240)
    sweep.add_argument("--slippage", type=float, default=0.0)
    sweep.add_argument("--top", type=int, default=20)
    sweep.add_argument("--json", help="write the full sweep as JSON")
    sweep.set_defaults(func=cmd_sweep)

    levels = sub.add_parser("levels", help="show external liquidity and live setups")
    _add_common(levels)
    levels.add_argument("--days", type=float, default=5)
    levels.add_argument("--seed", type=int, default=7)
    levels.set_defaults(func=cmd_levels)

    live = sub.add_parser("live", help="watch a growing CSV and alert on signals")
    _add_common(live)
    live.add_argument("--days", type=float, default=5)
    live.add_argument("--seed", type=int, default=7)
    live.add_argument("--notify", action="append",
                      help="console | desktop | file:PATH | discord:URL | telegram:TOKEN:CHAT")
    live.add_argument("--warmup-csv", help="history to prime the trackers with, silently")
    live.add_argument("--poll", type=float, default=5.0, help="seconds between polls")
    live.add_argument("--source", default="csv", choices=("csv", "replay", "tradovate"),
                      help="where candles come from")
    live.add_argument("--symbol", help="Tradovate contract symbol, e.g. ESH5")
    live.add_argument("--history", type=int, default=60, help="bars of history to request")
    live.add_argument("--replay", action="store_true", help="replay --csv instead of polling")
    live.add_argument("--speed", type=float, default=0.0, help="replay speed (60 = 1 bar/s)")
    live.add_argument("--heartbeat", type=int, default=0, help="status line every N minutes")
    live.add_argument("--max-candles", type=int, help="stop after N candles")
    live.set_defaults(func=cmd_live)

    feed = sub.add_parser("feed", help="write a live feed into a CSV")
    _add_common(feed)
    feed.add_argument("--source", default="tradovate", choices=("csv", "replay", "tradovate"))
    feed.add_argument("--symbol", help="Tradovate contract symbol, e.g. ESH5")
    feed.add_argument("--history", type=int, default=60)
    feed.add_argument("--out", default="data/live_1m.csv")
    feed.add_argument("--poll", type=float, default=5.0)
    feed.add_argument("--speed", type=float, default=0.0)
    feed.add_argument("--days", type=float, default=2)
    feed.add_argument("--seed", type=int, default=7)
    feed.add_argument("--dry-run", action="store_true", help="print bars instead of writing them")
    feed.add_argument("--max-candles", type=int)
    feed.set_defaults(func=cmd_feed)

    demo = sub.add_parser("demo", help="generate synthetic data and run everything")
    _add_common(demo)
    demo.add_argument("--days", type=float, default=20)
    demo.add_argument("--seed", type=int, default=7)
    demo.add_argument("--max-hold", type=int, default=240)
    demo.set_defaults(func=cmd_demo)

    pine = sub.add_parser(
        "export-pine", help="render the detected signals as a TradingView overlay"
    )
    _add_common(pine)
    pine.add_argument("--days", type=float, default=10)
    pine.add_argument("--seed", type=int, default=7)
    pine.add_argument("--out", default="signals.pine")
    pine.add_argument("--title", default="MechModel signals (exported)")
    pine.set_defaults(func=cmd_export_pine)

    gen = sub.add_parser("gen-sample", help="write a synthetic 1m CSV")
    gen.add_argument("--out", default="data/sample_es_1m.csv")
    gen.add_argument("--days", type=float, default=20)
    gen.add_argument("--seed", type=int, default=7)
    gen.add_argument("--price", type=float, default=5000.0)
    gen.add_argument("--start", help="ISO start timestamp")
    gen.set_defaults(func=cmd_gen_sample)

    conf = sub.add_parser("config", help="print or write the effective config")
    _add_common(conf)
    conf.add_argument("--out", help="write JSON here")
    conf.set_defaults(func=cmd_config)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:  # pragma: no cover
        return 130
    except (FileNotFoundError, ValueError, KeyError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
