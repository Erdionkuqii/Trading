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


class MechSweepModeTests(unittest.TestCase):
    """How step 2 may be satisfied.

    The strict path (an internal swing must form after the level is tagged and
    then be swept) is what the other tests in this file exercise. The shipped
    default treats the tag of the external level as the liquidity grab, so a
    setup that never prints a clean internal swing still trades.
    """

    def test_level_tag_alone_arms_the_entry(self):
        engine, signals = run(mech_candles(setup=False), mech_config(sweep_mode="level_tag"))
        states = [c.state for c in engine.active_candidates]
        self.assertIn(SetupState.WAITING_FOR_IFVG, states)
        self.assertNotIn(SetupState.WAITING_FOR_SWEEP, states)

    def test_strict_mode_still_waits_for_the_internal_swing(self):
        engine, signals = run(mech_candles(setup=False), mech_config(sweep_mode="internal"))
        self.assertEqual(
            [c.state for c in engine.active_candidates], [SetupState.WAITING_FOR_SWEEP]
        )

    def test_a_setup_with_no_internal_swing_still_fires(self):
        """The case the strict path dropped: inversion without a clean sweep."""
        rows = mech_rows(setup=False)
        rows += [
            (5019.2, 5021.0, 5018.5, 5020.5),   # c1 of the entry gap
            (5020.5, 5025.0, 5020.25, 5024.75),  # c2 displacement
            (5025.0, 5025.5, 5022.0, 5025.0),   # c3: gap [5021, 5022], no swing swept
            (5025.0, 5025.2, 5019.0, 5019.5),   # closes below the gap -> IFVG
        ]
        strict = run(from_rows(rows), mech_config(sweep_mode="internal"))[1]
        loose = run(from_rows(rows), mech_config(sweep_mode="either"))[1]
        self.assertEqual(strict, [])
        self.assertEqual(len(loose), 1)
        self.assertEqual(loose[0].direction, "short")

    def test_the_sweep_context_says_where_the_liquidity_came_from(self):
        _, signals = run(mech_candles(), mech_config(sweep_mode="level_tag"))
        self.assertEqual(len(signals), 1)
        sweep = signals[0].context["sweep"]
        self.assertIsNone(sweep["swing"])
        self.assertEqual(sweep["source"], "external level tag")
        self.assertIn("level tag", signals[0].describe())

    def test_either_mode_fires_no_later_than_the_strict_path(self):
        """Armed on the tag, it takes the first valid IFVG instead of waiting."""
        strict = run(mech_candles(), mech_config(sweep_mode="internal"))[1]
        loose = run(mech_candles(), mech_config(sweep_mode="either"))[1]
        self.assertEqual(len(strict), 1)
        self.assertEqual(len(loose), 1)
        self.assertLess(loose[0].ts, strict[0].ts)

    def test_a_sweep_that_happens_before_the_entry_gap_is_recorded(self):
        """When the swing is taken out first, the alert still names it."""
        rows = mech_rows(setup=False)
        rows += [
            # internal swing high @ 5026, built from overlapping candles so no
            # gap forms to trigger the entry early
            (5021.0, 5023.0, 5020.5, 5022.5),
            (5022.5, 5026.0, 5022.0, 5025.0),
            (5025.0, 5025.5, 5023.0, 5023.5),
            (5023.5, 5024.0, 5021.0, 5021.5),
            (5021.5, 5026.5, 5021.0, 5026.0),   # sweeps 5026
            # only now the entry gap forms and inverts
            (5026.0, 5026.5, 5025.0, 5025.5),
            (5025.5, 5029.0, 5025.3, 5028.5),
            (5028.5, 5030.0, 5027.0, 5029.5),   # bullish gap [5026.5, 5027]
            (5029.5, 5029.7, 5025.0, 5025.5),   # closes below it -> short
        ]
        _, signals = run(from_rows(rows), mech_config(sweep_mode="either"))
        self.assertEqual(len(signals), 1)
        swing = signals[0].context["sweep"]["swing"]
        self.assertIsNotNone(swing, "the swept internal swing should be named")
        self.assertEqual(swing["kind"], "high")
        self.assertIn("swept", " ".join(signals[0].context["log"]))

    def test_stop_protects_the_extreme_of_the_move_into_the_level(self):
        _, signals = run(mech_candles(), mech_config(sweep_mode="level_tag"))
        signal = signals[0]
        self.assertGreater(signal.stop, signal.entry)
        self.assertGreaterEqual(signal.stop, 5028.5)   # above the highest high after the tag

    def test_opposite_side_sweeps_are_off_by_default(self):
        default = mech_config()
        self.assertFalse(default.allow_opposite_sweep)
        self.assertTrue(default.with_(allow_opposite_sweep=True).allow_opposite_sweep)
