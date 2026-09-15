"""SMT divergence between two correlated instruments."""

import unittest
from datetime import datetime, timezone

from mechmodel.config import EngineConfig
from mechmodel.core.smt import SmtTracker
from mechmodel.data.synthetic import synthetic_series
from mechmodel.engine import Engine

from tests.helpers import from_rows

UTC = timezone.utc


class SmtTrackerTests(unittest.TestCase):
    """The chart symbol sweeps the level; the question is whether the other did."""

    #: a swing low at 8, then a sweep of it on the last candle
    PRIMARY = [(10, 11, 9, 10.5), (10.5, 11, 8, 8.5), (8.5, 10, 8.4, 9.8), (9.8, 10, 7.5, 9.0)]

    def run_pair(self, comparison_rows, **kwargs):
        tracker = SmtTracker(**kwargs)
        found = []
        for primary, other in zip(from_rows(self.PRIMARY), from_rows(comparison_rows)):
            signal = tracker.push(primary, other)
            if signal is not None:
                found.append(signal)
        return tracker, found

    def test_bullish_divergence_when_the_comparison_holds(self):
        comparison = [(10, 11, 9, 10.5), (10.5, 11, 8, 8.5), (8.5, 10, 8.4, 9.8),
                      (9.8, 10, 8.2, 9.0)]   # stays above its 8
        _, found = self.run_pair(comparison)
        self.assertEqual(len(found), 1)
        signal = found[0]
        self.assertEqual(signal.direction, "bullish")
        self.assertEqual(signal.swing.price, 8)
        self.assertEqual((signal.primary_reach, signal.comparison_reach), (7.5, 8.2))
        self.assertIn("bullish SMT", signal.label)

    def test_no_divergence_when_both_sweep(self):
        comparison = [(10, 11, 9, 10.5), (10.5, 11, 8, 8.5), (8.5, 10, 8.4, 9.8),
                      (9.8, 10, 7.0, 9.0)]   # takes its low too
        _, found = self.run_pair(comparison)
        self.assertEqual(found, [])

    def test_no_divergence_without_a_sweep(self):
        primary = [(10, 11, 9, 10.5), (10.5, 11, 8, 8.5), (8.5, 10, 8.4, 9.8),
                   (9.8, 10, 8.6, 9.0)]      # never takes the 8
        tracker = SmtTracker()
        found = [
            tracker.push(p, c)
            for p, c in zip(from_rows(primary), from_rows(primary))
        ]
        self.assertEqual([f for f in found if f], [])

    def test_bearish_divergence(self):
        primary = [(10, 10.5, 9, 9.5), (9.5, 12, 9.4, 11.5), (11.5, 11.8, 10, 10.4),
                   (10.4, 12.5, 10.2, 11.0)]          # takes the 12
        comparison = [(10, 10.5, 9, 9.5), (9.5, 12, 9.4, 11.5), (11.5, 11.8, 10, 10.4),
                      (10.4, 11.9, 10.2, 11.0)]       # fails to
        tracker = SmtTracker()
        found = [f for f in (tracker.push(p, c)
                             for p, c in zip(from_rows(primary), from_rows(comparison))) if f]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].direction, "bearish")

    def test_a_sweep_is_only_reported_once(self):
        comparison = [(10, 11, 9, 10.5), (10.5, 11, 8, 8.5), (8.5, 10, 8.4, 9.8),
                      (9.8, 10, 8.2, 9.0)]
        tracker, found = self.run_pair(comparison)
        extra = tracker.push(
            from_rows([(9.0, 9.5, 7.0, 8.0)], start=from_rows(self.PRIMARY)[-1].ts)[0],
            from_rows([(9.0, 9.5, 8.1, 8.0)], start=from_rows(self.PRIMARY)[-1].ts)[0],
        )
        self.assertEqual(len(found), 1)
        self.assertIsNone(extra)

    def test_buffer_makes_the_sweep_stricter(self):
        comparison = [(10, 11, 9, 10.5), (10.5, 11, 8, 8.5), (8.5, 10, 8.4, 9.8),
                      (9.8, 10, 8.2, 9.0)]
        _, found = self.run_pair(comparison, buffer=2.0)
        self.assertEqual(found, [])

    def test_misaligned_feeds_are_refused(self):
        primary = from_rows(self.PRIMARY)
        tracker = SmtTracker()
        with self.assertRaises(ValueError) as ctx:
            tracker.push(primary[0], primary[1])
        self.assertIn("not aligned", str(ctx.exception))

    def test_no_comparison_feed_is_a_no_op(self):
        tracker = SmtTracker()
        for candle in from_rows(self.PRIMARY):
            self.assertIsNone(tracker.push(candle, None))
        self.assertIsNone(tracker.last)


class SmtInEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        start = datetime(2024, 1, 2, tzinfo=UTC)
        cls.es = list(synthetic_series(start, minutes=60 * 24 * 8, seed=11))
        cls.nq = list(synthetic_series(start, minutes=60 * 24 * 8, seed=12, start_price=17500.0))

    def run_model(self, **overrides):
        config = EngineConfig.for_instrument(
            "ES", models=("model",), trade_sessions=("ny_am",),
            max_signals_per_day=0, max_active_candidates=50, **overrides,
        )
        engine = Engine(config)
        return engine, engine.run(self.es, self.nq)

    def test_requiring_smt_only_ever_removes_signals(self):
        _, loose = self.run_model()
        _, strict = self.run_model(require_smt=True)
        self.assertLessEqual(len(strict), len(loose))

    def test_every_signal_under_require_smt_carries_it(self):
        _, strict = self.run_model(require_smt=True)
        self.assertTrue(strict)
        for signal in strict:
            self.assertIsNotNone(signal.context.get("smt"))
            expected = "bullish" if signal.direction == "long" else "bearish"
            self.assertEqual(signal.context["smt"]["direction"], expected)

    def test_smt_is_recorded_as_confluence_without_being_required(self):
        _, loose = self.run_model()
        self.assertTrue(any(s.context.get("smt") for s in loose))

    def test_running_without_a_comparison_feed_still_works(self):
        config = EngineConfig.for_instrument("ES", models=("model",), trade_sessions=("ny_am",))
        engine = Engine(config)
        signals = engine.run(self.es)
        self.assertIsNone(engine.smt_signal)
        for signal in signals:
            self.assertIsNone(signal.context.get("smt"))

    def test_a_stale_reading_is_not_treated_as_confluence(self):
        _, fresh = self.run_model(smt_valid_bars=30)
        _, none = self.run_model(smt_valid_bars=0)
        self.assertGreaterEqual(
            sum(1 for s in fresh if s.context.get("smt")),
            sum(1 for s in none if s.context.get("smt")),
        )


if __name__ == "__main__":
    unittest.main()
