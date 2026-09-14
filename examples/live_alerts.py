"""Run the models against a live 1-minute feed and alert on every signal.

Replace ``MyFeed`` with your vendor adapter - anything with a ``stream()``
method that yields closed :class:`mechmodel.Candle` objects works.  The example
uses the built-in CSV poller, so a separate process can simply append closed
bars to a file:

    python examples/live_alerts.py data/es_1m_live.csv data/es_1m_history.csv
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# allow running straight from a clone, without `pip install -e .`
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mechmodel import EngineConfig, LiveRunner, PollingCsvFeed, load_csv
from mechmodel.notify import build_notifier


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    live_csv, history_csv = argv[1], (argv[2] if len(argv) > 2 else None)

    specs = ["console"]
    if os.environ.get("DISCORD_WEBHOOK"):
        specs.append(f"discord:{os.environ['DISCORD_WEBHOOK']}")
    if os.environ.get("TELEGRAM_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
        specs.append(
            f"telegram:{os.environ['TELEGRAM_TOKEN']}:{os.environ['TELEGRAM_CHAT_ID']}"
        )
    specs.append("file:signals.log")

    config = EngineConfig.for_instrument(
        os.environ.get("INSTRUMENT", "ES"),
        signal_cooldown_minutes=15,
    )
    runner = LiveRunner.build(config, build_notifier(specs), heartbeat_minutes=30)

    if history_csv:
        warm = load_csv(history_csv, tz=os.environ.get("CSV_TZ", "UTC"))
        print(f"warmup: {runner.warmup(warm)} candles")

    feed = PollingCsvFeed(live_csv, tz=os.environ.get("CSV_TZ", "UTC"), poll_seconds=5.0)
    print(f"watching {live_csv} - ctrl-c to stop")
    try:
        runner.run(feed)
    except KeyboardInterrupt:
        print(f"\nstopped after {runner.processed} candles, {len(runner.signals)} signal(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
