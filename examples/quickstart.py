"""Minimal end-to-end example: detect setups, then score them.

    python examples/quickstart.py                      # synthetic data
    python examples/quickstart.py data/es_1m.csv       # your own CSV
"""

from __future__ import annotations

import sys
from pathlib import Path
from datetime import datetime, timezone

# allow running straight from a clone, without `pip install -e .`
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mechmodel import Engine, EngineConfig, load_csv, run_backtest, synthetic_series


def main(argv: list[str]) -> int:
    config = EngineConfig.for_instrument("ES", signal_cooldown_minutes=15)

    if len(argv) > 1:
        candles = load_csv(argv[1], tz="America/Chicago")
        print(f"loaded {len(candles)} candles from {argv[1]}")
    else:
        start = datetime(2024, 1, 2, tzinfo=timezone.utc)
        candles = list(synthetic_series(start, minutes=14 * 24 * 60, seed=11))
        print(f"generated {len(candles)} synthetic candles (not real market data)")

    # 1 - every signal, with the full reasoning trail
    engine = Engine(config)
    signals = engine.run(candles)
    print(f"\n{len(signals)} signal(s)\n")
    for signal in signals[:3]:
        print(signal.describe())
        for line in signal.context["log"]:
            print("   ", line)
        print()

    # 2 - what is still being watched right now
    snapshot = engine.state_snapshot()
    print(f"untouched external levels: {len(snapshot['external_levels'])}")
    for candidate in snapshot["candidates"]:
        print(f"  live setup: {candidate['model']} {candidate['direction']} {candidate['state']}")

    # 3 - how those signals would have resolved
    print()
    print(run_backtest(candles, config).summary())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
