"""Trade simulation and reporting."""

import unittest
from datetime import timedelta

from mechmodel.backtest import run_backtest, simulate_trade
from mechmodel.models import Signal

from tests.helpers import START, from_rows, ramp
from tests.scenarios import mech_candles, mech_config


def signal(direction="long", entry=5000.0, stop=4990.0, target=5020.0, ts=None):
    return Signal(
        model="mech",
        instrument="ES",
        direction=direction,
        ts=ts or START,
        entry=entry,
        stop=stop,
        target=target,
        entry_tf=1,
        context={"sessions": ["ny_am"]},
    )


class SimulateTradeTests(unittest.TestCase):
    def candles(self, rows):
        return from_rows(rows)

    def test_target_first(self):
        candles = self.candles([(5000, 5005, 4995, 5002), (5002, 5021, 5001, 5020)])
        trade = simulate_trade(signal(), candles, 0)
        self.assertEqual(trade.outcome, "target")
        self.assertAlmostEqual(trade.r_multiple, 2.0)
        self.assertEqual(trade.bars_held, 2)

    def test_stop_first(self):
        candles = self.candles([(5000, 5005, 4989, 4991)])
        trade = simulate_trade(signal(), candles, 0)
        self.assertEqual(trade.outcome, "stop")
        self.assertAlmostEqual(trade.r_multiple, -1.0)

    def test_same_candle_hits_both_is_pessimistic(self):
        candles = self.candles([(5000, 5025, 4985, 5010)])
        self.assertEqual(simulate_trade(signal(), candles, 0).outcome, "stop")
        self.assertEqual(
            simulate_trade(signal(), candles, 0, pessimistic=False).outcome, "target"
        )

    def test_timeout_exits_at_the_close(self):
        candles = self.candles(ramp(5000, 5010, 30))
        trade = simulate_trade(signal(), candles, 0, max_hold_minutes=5)
        self.assertEqual(trade.outcome, "timeout")
        self.assertGreater(trade.r_multiple, 0)
        self.assertLess(trade.r_multiple, 2.0)

    def test_still_open_when_data_runs_out(self):
        candles = self.candles([(5000, 5001, 4999, 5000)])
        trade = simulate_trade(signal(), candles, 0, max_hold_minutes=600)
        self.assertEqual(trade.outcome, "open")

    def test_short_side(self):
        candles = self.candles([(5000, 5002, 4978, 4980)])
        trade = simulate_trade(signal("short", 5000, 5010, 4980), candles, 0)
        self.assertEqual(trade.outcome, "target")
        self.assertAlmostEqual(trade.r_multiple, 2.0)

    def test_slippage_hurts_both_ends(self):
        candles = self.candles([(5000, 5005, 4995, 5002), (5002, 5021, 5001, 5020)])
        clean = simulate_trade(signal(), candles, 0)
        slipped = simulate_trade(signal(), candles, 0, slippage_ticks=4, tick_size=0.25)
        self.assertLess(slipped.r_multiple, clean.r_multiple)

    def test_excursions(self):
        candles = self.candles([(5000, 5010, 4995, 5005), (5005, 5021, 5004, 5020)])
        trade = simulate_trade(signal(), candles, 0)
        self.assertAlmostEqual(trade.mfe_r, 2.1, places=4)
        self.assertAlmostEqual(trade.mae_r, -0.5, places=4)


class ReportTests(unittest.TestCase):
    def build(self):
        candles = mech_candles() + from_rows(
            ramp(5019.5, 4995, 40),
            start=mech_candles()[-1].ts + timedelta(minutes=1),
        )
        return run_backtest(candles, mech_config(), max_hold_minutes=240)

    def test_scores_the_scenario_signal(self):
        report = self.build()
        self.assertEqual(len(report.trades), 1)
        trade = report.trades[0]
        self.assertEqual(trade.outcome, "target")
        self.assertGreater(trade.r_multiple, 1.0)

    def test_stats(self):
        report = self.build()
        stats = report.stats()
        self.assertEqual(stats["signals"], 1)
        self.assertEqual(stats["wins"], 1)
        self.assertEqual(stats["win_rate"], 1.0)
        self.assertGreater(stats["signals_per_week"], 0)
        self.assertAlmostEqual(stats["total_r"], trade_r(report))
        self.assertEqual(stats["max_drawdown_r"], 0.0)
        self.assertGreater(stats["gross_usd"], 0)

    def test_grouping(self):
        report = self.build()
        self.assertEqual(list(report.group("model")), ["mech"])
        self.assertEqual(list(report.group("direction")), ["short"])
        self.assertEqual(list(report.group("entry_tf")), ["1m"])
        self.assertEqual(list(report.group("external")), ["swing_1h"])
        with self.assertRaises(KeyError):
            report.group("nonsense")

    def test_summary_and_dict(self):
        report = self.build()
        text = report.summary()
        self.assertIn("win rate", text)
        self.assertIn("expectancy", text)
        data = report.to_dict()
        self.assertEqual(data["instrument"], "ES")
        self.assertEqual(len(data["trades"]), 1)

    def test_empty_report_does_not_divide_by_zero(self):
        report = run_backtest([], mech_config())
        stats = report.stats()
        self.assertEqual(stats["signals"], 0)
        self.assertEqual(stats["win_rate"], 0.0)
        self.assertIn("signals", report.summary())


def trade_r(report):
    return sum(t.r_multiple for t in report.trades)


if __name__ == "__main__":
    unittest.main()
