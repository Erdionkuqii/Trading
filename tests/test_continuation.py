"""Continuation Model: rip -> retrace into an internal FVG -> sweep -> IFVG."""

import unittest

from mechmodel.core.structure import find_impulse
from mechmodel.engine import Engine
from mechmodel.models import SetupState

from tests.helpers import from_rows, ramp
from tests.scenarios import continuation_candles, continuation_config, continuation_rows


def run(candles, config=None):
    engine = Engine(config or continuation_config())
    return engine, engine.run(candles)


class ImpulseTests(unittest.TestCase):
    def make(self, prices):
        return from_rows([(p, p + 1, p - 1, p) for p in prices], tf=5)

    def test_finds_a_clean_leg(self):
        leg = find_impulse(self.make([100, 102, 105, 109, 114, 118]), "up", min_size=5)
        self.assertIsNotNone(leg)
        self.assertEqual(leg.trade_direction, "long")
        self.assertLess(leg.retrace_ratio, 0.2)

    def test_rejects_a_deep_retracement(self):
        prices = [100, 112, 101, 113, 114]
        self.assertIsNone(find_impulse(self.make(prices), "up", min_size=5, max_retrace=0.3))

    def test_rejects_a_leg_that_is_too_small(self):
        self.assertIsNone(find_impulse(self.make([100, 101, 102, 103]), "up", min_size=20))

    def test_rejects_a_stale_leg(self):
        prices = [100, 110, 120, 118, 117, 116, 115, 114]
        self.assertIsNone(
            find_impulse(self.make(prices), "up", min_size=5, max_bars_since_extreme=2)
        )


class ContinuationHappyPathTests(unittest.TestCase):
    def setUp(self):
        self.engine, self.signals = run(continuation_candles())

    def test_exactly_one_signal(self):
        self.assertEqual(len(self.signals), 1)

    def test_signal_shape(self):
        signal = self.signals[0]
        self.assertEqual(signal.model, "continuation")
        self.assertEqual(signal.direction, "long")
        self.assertEqual(signal.entry, 5051.25)   # close of the inverting candle, ticked
        self.assertEqual(signal.entry_tf, 1)

    def test_stop_sits_below_the_swept_low(self):
        signal = self.signals[0]
        self.assertEqual(signal.stop, 5047.25)    # sweep low 5047.8 minus the buffer
        self.assertLess(signal.stop, signal.entry)

    def test_target_is_the_external_level_not_an_internal_gap(self):
        signal = self.signals[0]
        self.assertEqual(signal.context["target_level"]["kind"], "swing_1h")
        self.assertIn("external", signal.context["target_source"])
        self.assertAlmostEqual(signal.target, signal.context["target_level"]["price"], places=2)
        self.assertGreater(signal.rr, 5)

    def test_context_records_the_rip_and_the_retrace(self):
        context = self.signals[0].context
        self.assertEqual(context["leg"]["direction"], "up")
        self.assertEqual(context["retrace_fvg"]["timeframe"], "5m")
        self.assertEqual(context["retrace_fvg"]["direction"], "bullish")
        self.assertEqual(context["sweep"]["swing"]["kind"], "low")
        self.assertEqual(context["ifvg"]["direction"], "bearish")   # inverted to bullish

    def test_one_candidate_per_rip(self):
        """The leg extends bar by bar - that must not spawn a candidate each time."""
        engine, _ = run(from_rows(continuation_rows(setup=False)))
        legs = {
            (c.leg.direction, c.leg.start_ts)
            for c in engine.active_candidates + engine.expired_candidates()
            if c.leg
        }
        self.assertEqual(len(engine.active_candidates + engine.expired_candidates()), len(legs))


class ContinuationNegativeTests(unittest.TestCase):
    def test_retrace_without_a_sweep_is_not_a_signal(self):
        engine, signals = run(continuation_candles(setup=False))
        self.assertEqual(signals, [])
        states = [c.state for c in engine.active_candidates]
        self.assertTrue(
            {SetupState.WAITING_FOR_RETRACE, SetupState.WAITING_FOR_SWEEP} & set(states)
        )

    def test_sweep_without_inversion_is_not_a_signal(self):
        engine, signals = run(continuation_candles(trigger=False))
        self.assertEqual(signals, [])
        self.assertEqual(
            [c.state for c in engine.active_candidates], [SetupState.WAITING_FOR_IFVG]
        )

    def test_setup_moves_to_the_next_gap_when_the_first_one_breaks(self):
        engine, signals = run(continuation_candles())
        log = " ".join(signals[0].context["log"])
        self.assertIn("retrace FVG broken", log)
        self.assertEqual(log.count("step 2"), 2)

    def test_reaching_the_target_before_entry_kills_the_setup(self):
        rows = continuation_rows(setup=False)
        rows += ramp(5052, 5110, 30)     # runs straight into the external target
        engine, signals = run(from_rows(rows))
        self.assertEqual(signals, [])
        reasons = " ".join(c.log[-1] for c in engine.expired_candidates())
        self.assertIn("target reached before entry", reasons)

    def test_no_external_target_means_no_setup(self):
        """Without a level to aim at, a rip is not a Continuation setup."""
        engine, signals = run(
            continuation_candles(), continuation_config(structure_tfs=(240,))
        )
        self.assertEqual(signals, [])
        self.assertEqual(engine.active_candidates, [])


if __name__ == "__main__":
    unittest.main()
