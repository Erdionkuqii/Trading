"""CSV loading, notifiers, live replay and the command line interface."""

import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mechmodel.cli import main
from mechmodel.config import EngineConfig, load_config, save_config
from mechmodel.data.csv_source import (
    CsvCandleSource,
    load_csv,
    parse_timestamp,
    write_csv_candles,
)
from mechmodel.live import LiveRunner, ReplayFeed
from mechmodel.notify import MultiNotifier, Notifier, build_notifier, format_signal

from tests.helpers import START, from_rows, ramp
from tests.scenarios import mech_candles, mech_config

UTC = timezone.utc


class TimestampTests(unittest.TestCase):
    def test_formats(self):
        expected = datetime(2024, 1, 2, 9, 30, tzinfo=UTC)
        self.assertEqual(parse_timestamp("2024-01-02T09:30:00Z"), expected)
        self.assertEqual(parse_timestamp("2024-01-02T09:30:00+00:00"), expected)
        self.assertEqual(parse_timestamp("2024-01-02 09:30:00"), expected)
        self.assertEqual(parse_timestamp("01/02/2024 09:30:00"), expected)
        self.assertEqual(parse_timestamp(expected.timestamp()), expected)
        self.assertEqual(parse_timestamp(str(int(expected.timestamp() * 1000))), expected)

    def test_naive_timestamps_use_the_given_timezone(self):
        self.assertEqual(
            parse_timestamp("2024-01-02 09:30:00", tz="America/Chicago"),
            datetime(2024, 1, 2, 15, 30, tzinfo=UTC),
        )

    def test_bad_timestamp(self):
        with self.assertRaises(ValueError):
            parse_timestamp("not a date")


class CsvTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "candles.csv"
        self.addCleanup(self.dir.cleanup)

    def test_round_trip(self):
        original = from_rows(ramp(5000, 5010, 20))
        write_csv_candles(self.path, original)
        loaded = load_csv(self.path)
        self.assertEqual(len(loaded), len(original))
        self.assertEqual(loaded[0].ts, original[0].ts)
        self.assertEqual(loaded[5].high, original[5].high)

    def test_column_aliases_and_missing_volume(self):
        self.path.write_text("date,o,h,l,c\n2024-01-02 09:30,10,12,9,11\n", encoding="utf-8")
        candle = load_csv(self.path)[0]
        self.assertEqual((candle.open, candle.high, candle.low, candle.close), (10, 12, 9, 11))
        self.assertEqual(candle.volume, 0.0)

    def test_missing_price_column_is_an_error(self):
        self.path.write_text("time,open,high\n2024-01-02 09:30,10,12\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_csv(self.path)

    def test_window_filter_and_source_protocol(self):
        write_csv_candles(self.path, from_rows(ramp(5000, 5010, 60)))
        source = CsvCandleSource(self.path)
        window = list(source.candles(start=START + timedelta(minutes=10),
                                     end=START + timedelta(minutes=20)))
        self.assertEqual(len(window), 10)


class NotifierTests(unittest.TestCase):
    def test_format_signal(self):
        from tests.scenarios import mech_candles as _mc
        from mechmodel.engine import Engine

        signal = Engine(mech_config()).run(_mc())[0]
        text = format_signal(signal)
        self.assertIn("ES SHORT", text)
        self.assertIn("entry", text)
        self.assertIn("**", format_signal(signal, style="markdown"))

    def test_file_notifier_writes_json_lines(self):
        from mechmodel.engine import Engine

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signals.log"
            notifier = build_notifier([f"file:{path}"])
            for signal in Engine(mech_config()).run(mech_candles()):
                notifier.send(signal)
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["direction"], "short")

    def test_unknown_notifier(self):
        with self.assertRaises(ValueError):
            build_notifier(["carrier-pigeon"])

    def test_telegram_spec_needs_a_chat_id(self):
        with self.assertRaises(ValueError):
            build_notifier(["telegram:token-only"])

    def test_one_broken_sink_does_not_stop_the_others(self):
        class Boom(Notifier):
            name = "boom"

            def send(self, signal):
                raise RuntimeError("nope")

        class Collect(Notifier):
            name = "collect"

            def __init__(self):
                self.seen = []

            def send(self, signal):
                self.seen.append(signal)

        from mechmodel.engine import Engine

        good = Collect()
        multi = MultiNotifier([Boom(), good])
        for signal in Engine(mech_config()).run(mech_candles()):
            multi.send(signal)
        self.assertEqual(len(good.seen), 1)
        self.assertEqual(len(multi.errors), 1)


class LiveTests(unittest.TestCase):
    def test_replay_matches_a_batch_run(self):
        from mechmodel.engine import Engine

        candles = mech_candles()
        expected = Engine(mech_config()).run(candles)
        runner = LiveRunner.build(mech_config(), build_notifier(["file:/dev/null"]))
        runner.run(ReplayFeed(candles))
        self.assertEqual(len(runner.signals), len(expected))
        self.assertEqual(runner.processed, len(candles))

    def test_warmup_does_not_alert(self):
        candles = mech_candles()
        runner = LiveRunner.build(mech_config(), build_notifier(["file:/dev/null"]))
        runner.warmup(candles)
        self.assertEqual(runner.signals, [])
        self.assertEqual(runner.engine.signals, [])


class ConfigFileTests(unittest.TestCase):
    def test_json_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.json"
            config = EngineConfig.for_instrument("NQ", min_rr=2.0)
            save_config(config, path)
            self.assertEqual(load_config(path), config)

    def test_yaml_round_trip(self):
        try:
            import yaml  # noqa: F401
        except ModuleNotFoundError:
            self.skipTest("PyYAML not installed")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.yaml"
            path.write_text("instrument: NQ\nmin_rr: 2.0\nentry_tfs: ['5m', '1m']\n")
            config = load_config(path)
            self.assertEqual(config.instrument, "NQ")
            self.assertEqual(config.entry_tfs, (5, 1))


class CliTests(unittest.TestCase):
    """The CLI is exercised end to end; its output is captured to keep logs clean."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.dir.name)
        self.addCleanup(self.dir.cleanup)
        patcher = contextlib.redirect_stdout(io.StringIO())
        patcher.__enter__()
        self.addCleanup(patcher.__exit__, None, None, None)

    def test_gen_sample_then_scan(self):
        csv_path = self.tmp / "sample.csv"
        self.assertEqual(main(["gen-sample", "--out", str(csv_path), "--days", "2"]), 0)
        self.assertTrue(csv_path.exists())
        self.assertEqual(len(load_csv(csv_path)), 2 * 24 * 60)
        self.assertEqual(main(["scan", "--csv", str(csv_path), "--instrument", "ES"]), 0)

    def test_backtest_writes_reports(self):
        csv_path = self.tmp / "sample.csv"
        main(["gen-sample", "--out", str(csv_path), "--days", "3"])
        report = self.tmp / "report.json"
        trades = self.tmp / "trades.csv"
        code = main([
            "backtest", "--csv", str(csv_path), "--json", str(report),
            "--trades-csv", str(trades), "--slippage", "1",
        ])
        self.assertEqual(code, 0)
        data = json.loads(report.read_text())
        self.assertIn("stats", data)
        self.assertTrue(trades.exists())

    def test_config_overrides(self):
        out = self.tmp / "cfg.json"
        code = main(["config", "--instrument", "NQ", "--set", "min_rr=2.5",
                     "--set", 'entry_tfs=["5m","1m"]', "--out", str(out)])
        self.assertEqual(code, 0)
        config = load_config(out)
        self.assertEqual(config.instrument, "NQ")
        self.assertEqual(config.min_rr, 2.5)
        self.assertEqual(config.entry_tfs, (5, 1))

    def test_bad_override_is_reported(self):
        with self.assertRaises(SystemExit):
            main(["config", "--set", "oops"])

    def test_levels_and_demo(self):
        self.assertEqual(main(["levels", "--days", "2"]), 0)
        self.assertEqual(main(["demo", "--days", "2"]), 0)

    def test_live_replay_stops_at_max_candles(self):
        csv_path = self.tmp / "sample.csv"
        main(["gen-sample", "--out", str(csv_path), "--days", "1"])
        code = main(["live", "--csv", str(csv_path), "--replay",
                     "--notify", f"file:{self.tmp / 'sig.log'}", "--max-candles", "200"])
        self.assertEqual(code, 0)

    def test_missing_file_is_an_error_not_a_traceback(self):
        self.assertEqual(main(["scan", "--csv", str(self.tmp / "nope.csv")]), 2)


if __name__ == "__main__":
    unittest.main()
