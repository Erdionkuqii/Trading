"""Parameter sweeps and the in-sample / held-out split."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from mechmodel.cli import main
from mechmodel.config import EngineConfig
from mechmodel.data.synthetic import synthetic_series
from mechmodel.sweep import MAX_COMBOS, combinations, parse_grid, run_sweep

from tests.helpers import START


def candles(days=4, seed=5):
    return list(synthetic_series(START, minutes=int(days * 24 * 60), seed=seed))


class GridTests(unittest.TestCase):
    def test_parse(self):
        grid = parse_grid(["min_rr=1,1.5,2", "entry_mode=close,retest"])
        self.assertEqual(grid["min_rr"], [1, 1.5, 2])
        self.assertEqual(grid["entry_mode"], ["close", "retest"])

    def test_parse_rejects_nonsense(self):
        for bad in ("min_rr", "=1,2", "min_rr="):
            with self.assertRaises(ValueError):
                parse_grid([bad])

    def test_cartesian_product(self):
        combos = combinations({"a": [1, 2], "b": ["x", "y", "z"]})
        self.assertEqual(len(combos), 6)
        self.assertIn({"a": 2, "b": "y"}, combos)

    def test_empty_grid_is_a_single_baseline_run(self):
        self.assertEqual(combinations({}), [{}])

    def test_too_many_combinations_is_refused(self):
        with self.assertRaises(ValueError) as ctx:
            combinations({"a": list(range(MAX_COMBOS + 1))})
        self.assertIn("too many", str(ctx.exception))


class SweepTests(unittest.TestCase):
    def setUp(self):
        self.candles = candles()
        self.config = EngineConfig.for_instrument("ES")

    def test_every_combination_is_scored(self):
        report = run_sweep(self.candles, self.config, {"min_gap_ticks": [1, 4]}, split=0.7)
        self.assertEqual(len(report.rows), 2)
        for row in report.rows:
            self.assertIsNone(row.error)
            self.assertIn("expectancy_r", row.train)
            self.assertIsNotNone(row.test)

    def test_a_wider_gap_filter_produces_fewer_signals(self):
        report = run_sweep(self.candles, self.config, {"min_gap_ticks": [1, 8]}, split=0)
        by_setting = {row.overrides["min_gap_ticks"]: row.train["signals"] for row in report.rows}
        self.assertGreater(by_setting[1], by_setting[8])

    def test_split_zero_disables_the_held_out_block(self):
        report = run_sweep(self.candles, self.config, {"min_rr": [1.0]}, split=0)
        self.assertIsNone(report.rows[0].test)
        self.assertIsNone(report.split_ts)

    def test_held_out_trades_start_after_the_split(self):
        report = run_sweep(self.candles, self.config, {"min_rr": [1.0]}, split=0.6)
        self.assertIsNotNone(report.split_ts)
        # the warmup tail feeds the engine but must not be scored
        self.assertLessEqual(report.rows[0].test["signals"], report.rows[0].train["signals"] * 3)

    def test_ranking_uses_the_chosen_metric(self):
        report = run_sweep(
            self.candles, self.config, {"min_gap_ticks": [1, 2, 4]},
            split=0, metric="signals_per_week",
        )
        ranked = [row.train["signals_per_week"] for row in report.ranked()]
        self.assertEqual(ranked, sorted(ranked, reverse=True))
        self.assertEqual(report.best().train["signals_per_week"], ranked[0])

    def test_a_bad_parameter_is_reported_not_raised(self):
        report = run_sweep(self.candles, self.config, {"not_a_key": [1]}, split=0)
        self.assertIsNotNone(report.rows[0].error)
        self.assertEqual(report.ranked(), [])

    def test_bad_arguments(self):
        with self.assertRaises(ValueError):
            run_sweep([], self.config, {})
        with self.assertRaises(ValueError):
            run_sweep(self.candles, self.config, {}, split=1.5)
        with self.assertRaises(ValueError):
            run_sweep(self.candles, self.config, {}, metric="vibes")

    def test_summary_shows_both_blocks(self):
        report = run_sweep(self.candles, self.config, {"min_gap_ticks": [1, 4]}, split=0.7)
        text = report.summary()
        self.assertIn("in sample", text)
        self.assertIn("held out", text)
        self.assertIn("min_gap_ticks=1", text)
        self.assertIn("fitted to that slice", text)

    def test_json(self):
        report = run_sweep(self.candles, self.config, {"min_rr": [1.0]}, split=0.7)
        data = report.to_dict()
        self.assertEqual(data["metric"], "expectancy_r")
        self.assertEqual(len(data["rows"]), 1)


class SweepCliTests(unittest.TestCase):
    def test_cli_writes_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "sweep.json"
            with contextlib.redirect_stdout(io.StringIO()):
                code = main(["sweep", "--days", "3", "--grid", "min_gap_ticks=1,4",
                             "--json", str(out)])
            self.assertEqual(code, 0)
            data = json.loads(out.read_text())
            self.assertEqual(len(data["rows"]), 2)

    def test_cli_reports_a_bad_grid_cleanly(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["sweep", "--days", "2", "--grid", "oops"]), 2)


class FeedCliTests(unittest.TestCase):
    def test_feed_writes_candles_to_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "live.csv"
            with contextlib.redirect_stdout(io.StringIO()):
                code = main(["feed", "--source", "replay", "--days", "1",
                             "--max-candles", "20", "--out", str(out)])
            self.assertEqual(code, 0)
            from mechmodel.data.csv_source import load_csv

            self.assertEqual(len(load_csv(out)), 20)

    def test_feed_appends_without_duplicating_the_header(self):
        from mechmodel.data.csv_source import append_csv_candle, load_csv
        from tests.helpers import from_rows, ramp

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "live.csv"
            for candle in from_rows(ramp(5000, 5005, 5)):
                append_csv_candle(out, candle)
            self.assertEqual(out.read_text().count("timestamp"), 1)
            self.assertEqual(len(load_csv(out)), 5)

    def test_tradovate_without_credentials_fails_cleanly(self):
        import os

        saved = os.environ.pop("TRADOVATE_USERNAME", None)
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = main(["feed", "--source", "tradovate", "--symbol", "ESH5", "--dry-run"])
            self.assertEqual(code, 2)
        finally:
            if saved is not None:
                os.environ["TRADOVATE_USERNAME"] = saved

    def test_tradovate_without_a_symbol_is_refused(self):
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):
                main(["feed", "--source", "tradovate", "--dry-run"])


if __name__ == "__main__":
    unittest.main()
