"""Mech Model: external liquidity -> internal sweep -> IFVG entry."""

import unittest

from mechmodel.engine import Engine
from mechmodel.models import SetupState

from tests.helpers import from_rows
from tests.scenarios import mech_candles, mech_config, mech_rows


def run(candles, config=None):
    engine = Engine(config or mech_config())
    return engine, engine.run(candles)


class MechHappyPathTests(unittest.TestCase):
    def setUp(self):
        self.engine, self.signals = run(mech_candles())

    def test_exactly_one_signal(self):
        self.assertEqual(len(self.signals), 1)

    def test_signal_shape(self):
        signal = self.signals[0]
        self.assertEqual(signal.model, "mech")
        self.assertEqual(signal.direction, "short")
        self.assertEqual(signal.entry, 5019.5)     # close of the inverting candle
        self.assertEqual(signal.entry_tf, 1)

    def test_stop_sits_beyond_the_sweep_extreme(self):
        signal = self.signals[0]
        # manipulation leg topped at 5028.5, plus the 2-tick buffer
        self.assertEqual(signal.stop, 5029.0)
        self.assertGreater(signal.stop, signal.entry)

    def test_target_is_an_unfilled_internal_gap_with_enough_room(self):
        signal = self.signals[0]
        self.assertIn("FVG", signal.context["target_source"])
        self.assertLess(signal.target, signal.entry)
        self.assertGreaterEqual(signal.rr, 1.0)

    def test_context_records_every_step(self):
        context = self.signals[0].context
        self.assertEqual(context["external_level"]["kind"], "swing_1h")
        self.assertEqual(context["sweep"]["swing"]["kind"], "high")
        self.assertEqual(context["sweep"]["swing"]["price"], 5027.0)
        self.assertEqual(context["ifvg"]["direction"], "bullish")   # inverted to bearish
        log = " ".join(context["log"])
        self.assertIn("step 1", log)
        self.assertIn("swept", log)

    def test_target_falls_back_to_fixed_rr(self):
        engine, signals = run(mech_candles(), mech_config(internal_fvg_tfs=()))
        signal = signals[0]
        self.assertIn("fallback", signal.context["target_source"])
        self.assertAlmostEqual(signal.rr, 1.0, places=2)
        self.assertAlmostEqual(signal.target, signal.entry - signal.risk, places=6)


class MechEntryModeTests(unittest.TestCase):
    def test_retest_mode_waits_for_price_to_come_back_into_the_zone(self):
        rows = mech_rows()
        engine, signals = run(from_rows(rows), mech_config(entry_mode="retest"))
        self.assertEqual(signals, [])   # inversion alone is not enough

        rows = rows + [(5019.5, 5021.5, 5019.0, 5021.2)]   # rallies back into [5021, 5022]
        engine, signals = run(from_rows(rows), mech_config(entry_mode="retest"))
        self.assertEqual(len(signals), 1)
        # filled at the near edge of the inverted zone, not the far one
        self.assertEqual(signals[0].entry, 5021.0)
        self.assertEqual(signals[0].direction, "short")


class MechNegativeTests(unittest.TestCase):
    def test_external_hit_alone_is_not_a_signal(self):
        engine, signals = run(mech_candles(setup=False))
        self.assertEqual(signals, [])
        states = [c.state for c in engine.active_candidates]
        self.assertIn(SetupState.WAITING_FOR_SWEEP, states)

    def test_sweep_without_inversion_is_not_a_signal(self):
        engine, signals = run(mech_candles(trigger=False))
        self.assertEqual(signals, [])
        self.assertEqual(
            [c.state for c in engine.active_candidates], [SetupState.WAITING_FOR_IFVG]
        )

    def test_inversion_without_a_sweep_is_not_a_signal(self):
        """Drop the candle that takes out the internal swing high."""
        rows = mech_rows(setup=False)
        # same entry gap, but price never trades above the internal swing high
        rows += [
            (5019.2, 5021.0, 5018.5, 5020.5),
            (5020.5, 5025.0, 5020.25, 5024.75),
            (5025.0, 5025.5, 5022.0, 5025.0),    # gap [5021, 5022], no sweep of 5027
            (5025.0, 5025.2, 5019.0, 5019.5),    # inverts the gap
        ]
        engine, signals = run(from_rows(rows))
        self.assertEqual(signals, [])

    def test_setup_expires_when_the_sweep_never_comes(self):
        engine, signals = run(
            mech_candles(setup=False), mech_config(max_wait_sweep_minutes=1)
        )
        self.assertEqual(signals, [])
        reasons = [c.log[-1] for c in engine.expired_candidates()]
        self.assertTrue(any("timeout" in reason for reason in reasons))

    def test_price_running_through_the_level_invalidates_the_setup(self):
        rows = mech_rows(setup=False)
        rows += [(5021, 5060, 5020, 5058)]   # accepts far above the tagged level
        engine, signals = run(from_rows(rows))
        self.assertEqual(signals, [])
        reasons = " ".join(c.log[-1] for c in engine.expired_candidates())
        self.assertIn("accepted above", reasons)

    def test_stop_too_tight_is_rejected(self):
        engine, signals = run(mech_candles(), mech_config(min_stop_ticks=200))
        self.assertEqual(signals, [])
        reasons = " ".join(c.log[-1] for c in engine.expired_candidates())
        self.assertIn("stop too tight", reasons)

    def test_min_rr_filter(self):
        engine, signals = run(mech_candles(), mech_config(internal_fvg_tfs=(), min_rr=3.0))
        self.assertEqual(signals, [])


class MechTimeframePriorityTests(unittest.TestCase):
    """Spec: if both a 3m and a 5m gap exist, take the 5m one."""

    def test_lower_tf_trigger_waits_for_a_valid_higher_tf_gap(self):
        engine, signals = run(mech_candles(), mech_config(entry_tfs=(5, 3, 1)))
        self.assertEqual(signals, [])
        notes = " ".join(line for c in engine.active_candidates for line in c.log)
        self.assertIn("1m IFVG ignored - 5m gap still valid", notes)

    def test_disabling_the_preference_lets_the_1m_gap_trigger(self):
        engine, signals = run(
            mech_candles(), mech_config(entry_tfs=(5, 3, 1), require_highest_tf_gap=False)
        )
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0].entry_tf, 1)


if __name__ == "__main__":
    unittest.main()
