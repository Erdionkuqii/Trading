"""The four-step model: bias, key level, manipulation-leg IFVG, execution."""

import unittest
from datetime import datetime, timedelta, timezone

from mechmodel.config import EngineConfig
from mechmodel.core.bias import BiasEngine
from mechmodel.core.fvg import FVGTracker
from mechmodel.core.keylevels import KeyLevel, KeyLevelDetector
from mechmodel.data.synthetic import synthetic_series
from mechmodel.engine import Engine

from tests.helpers import START, from_rows, oscillate, ramp

UTC = timezone.utc


def model_config(**overrides):
    base = dict(models=("model",), require_bias=True)
    base.update(overrides)
    return EngineConfig.for_instrument("ES", **base)


class KeyLevelTests(unittest.TestCase):
    """Step 2 - the four kinds of key level."""

    def run_rows(self, rows, tf=5):
        tracker = FVGTracker(tf_minutes=tf)
        detector = KeyLevelDetector(tf_minutes=tf)
        found = []
        for candle in from_rows(rows, tf=tf):
            tracker.push(candle)
            found.extend(detector.push(candle, tracker))
        return found, tracker

    def gap_rows(self):
        # bullish FVG [101, 103]
        return [(100, 101, 99, 100.5), (101, 104, 100.5, 103.8), (104, 106, 103, 105)]

    def test_unmitigated_gap_is_a_key_level(self):
        found, _ = self.run_rows(self.gap_rows())
        gaps = [f for f in found if f.kind == "fvg"]
        self.assertEqual(len(gaps), 1)
        self.assertEqual((gaps[0].bottom, gaps[0].top), (101, 103))
        self.assertEqual(gaps[0].trade_direction, "long")

    def test_intermediate_low_is_the_deepest_price_inside_the_gap(self):
        rows = self.gap_rows() + [(105, 106, 101.8, 104)]
        found, tracker = self.run_rows(rows)
        inter = [f for f in found if f.kind == "intermediate"]
        self.assertEqual(len(inter), 1)
        self.assertAlmostEqual(inter[0].bottom, 101.8)
        self.assertAlmostEqual(tracker.states[0].inside_extreme, 101.8)

    def test_an_intermediate_level_is_tapped_by_being_swept_not_touched(self):
        level = KeyLevel("intermediate", "bullish", 101.8, 101.8, 5, START)
        later = from_rows([(103, 104, 102.0, 103.5)], start=START + timedelta(minutes=10))[0]
        swept = from_rows([(103, 104, 101.5, 103.5)], start=START + timedelta(minutes=10))[0]
        self.assertFalse(level.is_tapped_by(later))   # traded near it, not through it
        self.assertTrue(level.is_tapped_by(swept))

    def test_rejection_block_is_the_wick_into_the_gap(self):
        rows = self.gap_rows() + [(105, 105.5, 102.0, 104.8)]
        found, _ = self.run_rows(rows)
        blocks = [f for f in found if f.kind == "rejection_block"]
        self.assertTrue(blocks)
        block = blocks[-1]
        self.assertAlmostEqual(block.bottom, 102.0)     # the low of the wick
        self.assertAlmostEqual(block.top, 104.8)        # the body
        self.assertAlmostEqual(block.eq, 103.4)         # 50% of the wick

    def test_cisd_is_the_open_of_the_run_that_hit_the_gap(self):
        rows = self.gap_rows() + [
            (105, 106, 104, 104.2),        # down-close run starts, open 105
            (104.2, 104.5, 102.0, 102.4),  # reaches into the gap
            (102.4, 102.6, 101.5, 101.8),
            (101.8, 105.0, 101.6, 104.8),  # up-close, but not through 105 yet
            (104.8, 106.0, 104.5, 105.5),  # body closes above 105 -> CISD
        ]
        found, _ = self.run_rows(rows)
        cisd = [f for f in found if f.kind == "cisd"]
        self.assertEqual(len(cisd), 1)
        self.assertAlmostEqual(cisd[0].top, 105.0)
        self.assertEqual(cisd[0].direction, "bullish")

    def test_a_run_that_never_reaches_the_gap_makes_no_cisd(self):
        rows = self.gap_rows() + [
            (110, 111, 109, 109.5),
            (109.5, 110, 108, 108.5),
            (108.5, 112, 108.4, 111.5),   # closes back above the run open
        ]
        found, _ = self.run_rows(rows)
        self.assertEqual([f for f in found if f.kind == "cisd"], [])


class BiasTests(unittest.TestCase):
    """Step 1 - respected versus disrespected gaps."""

    def read(self, engine, price):
        return engine.bias_engine.read(
            engine.last_ts, price, engine.fvg_trackers, engine.swing_trackers
        )

    def test_bias_needs_a_margin_before_it_commits(self):
        engine = BiasEngine(min_margin=5.0)
        reading = engine.read(START, 100.0, {}, {})
        self.assertEqual(reading.direction, "neutral")
        self.assertIsNone(reading.trade_direction)
        self.assertFalse(reading.allows("long"))

    def test_respecting_bullish_gaps_reads_bullish(self):
        tracker = FVGTracker(tf_minutes=60)
        rows = [
            (100, 101, 99, 100.5), (101, 104, 100.5, 103.8), (104, 106, 103, 105),
            (105, 106, 102.5, 105.5),   # taps into the gap and leaves -> respected
            (105.5, 108, 105, 107.5),
        ]
        for candle in from_rows(rows, tf=60):
            tracker.push(candle)
        reading = BiasEngine(timeframes=(60,)).read(
            START + timedelta(hours=6), 107.5, {60: tracker}, {}
        )
        self.assertEqual(reading.direction, "bullish")
        self.assertTrue(reading.allows("long"))
        self.assertFalse(reading.allows("short"))

    def test_disrespecting_bullish_gaps_reads_bearish(self):
        tracker = FVGTracker(tf_minutes=60)
        rows = [
            (100, 101, 99, 100.5), (101, 104, 100.5, 103.8), (104, 106, 103, 105),
            (105, 105.5, 100, 100.5),   # closes straight through it -> disrespected
        ]
        for candle in from_rows(rows, tf=60):
            tracker.push(candle)
        reading = BiasEngine(timeframes=(60,)).read(
            START + timedelta(hours=5), 100.5, {60: tracker}, {}
        )
        self.assertEqual(reading.direction, "bearish")

    def test_higher_timeframes_outvote_lower_ones(self):
        engine = BiasEngine(timeframes=(240, 60), weights={240: 3.0, 60: 1.0})
        self.assertGreater(engine.weights[240], engine.weights[60])


class FourStepEngineTests(unittest.TestCase):
    """The whole model over synthetic data - shape, not profitability."""

    @classmethod
    def setUpClass(cls):
        cls.candles = list(
            synthetic_series(datetime(2024, 1, 2, tzinfo=UTC), minutes=60 * 24 * 10, seed=11)
        )

    _cache: dict = {}

    def run_model(self, **overrides):
        key = tuple(sorted(overrides.items()))
        if key not in self._cache:
            engine = Engine(model_config(**overrides))
            self._cache[key] = (engine, engine.run(self.candles))
        return self._cache[key]

    def test_every_signal_follows_the_bias(self):
        engine, signals = self.run_model(trade_sessions=("ny_am",))
        self.assertTrue(signals)
        for signal in signals:
            log = " ".join(signal.context["log"])
            expected = "bullish" if signal.direction == "long" else "bearish"
            self.assertIn(f"bias {expected}", log)

    def test_every_signal_names_all_four_steps(self):
        _, signals = self.run_model(trade_sessions=("ny_am",))
        for signal in signals:
            log = " ".join(signal.context["log"])
            self.assertIn("step 1", log)
            self.assertIn("step 2", log)
            self.assertIn("step 3", log)
            self.assertIn("highest timeframe", log)

    def test_the_daily_trade_limit_holds(self):
        engine, signals = self.run_model(trade_sessions=("ny_am",), max_signals_per_day=2)
        per_day: dict = {}
        for signal in signals:
            key = signal.ts.astimezone(engine.daily_tracker_tz).date()
            per_day[key] = per_day.get(key, 0) + 1
        self.assertTrue(per_day)
        self.assertLessEqual(max(per_day.values()), 2)
        self.assertTrue(any("daily trade limit" in why for _, why in engine.suppressed))

    def test_signals_only_print_in_the_window(self):
        _, signals = self.run_model(trade_sessions=("ny_am",))
        for signal in signals:
            self.assertIn("ny_am", signal.context["sessions"])

    def test_reward_is_capped_at_max_rr(self):
        _, signals = self.run_model(trade_sessions=("ny_am",), max_rr=3.0)
        for signal in signals:
            self.assertLessEqual(signal.rr, 3.01)
            self.assertGreaterEqual(signal.rr, 1.0)

    def test_turning_the_bias_filter_off_allows_more_setups(self):
        _, strict = self.run_model(trade_sessions=("ny_am",))
        _, loose = self.run_model(trade_sessions=("ny_am",), require_bias=False)
        self.assertGreaterEqual(len(loose), len(strict))

    def test_the_stop_sits_beyond_the_leg_extreme(self):
        _, signals = self.run_model(trade_sessions=("ny_am",))
        for signal in signals:
            if signal.direction == "long":
                self.assertLess(signal.stop, signal.entry)
            else:
                self.assertGreater(signal.stop, signal.entry)


if __name__ == "__main__":
    unittest.main()
