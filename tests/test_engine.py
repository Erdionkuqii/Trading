"""Engine wiring: timeframe aggregation, no look-ahead, signal gating."""

import unittest
from datetime import timedelta

from mechmodel.config import EngineConfig
from mechmodel.core.candles import Candle
from mechmodel.data.synthetic import synthetic_series
from mechmodel.engine import Engine

from tests.helpers import START, from_rows, ramp
from tests.scenarios import mech_candles, mech_config


class EngineInputTests(unittest.TestCase):
    def test_rejects_the_wrong_timeframe(self):
        engine = Engine(EngineConfig())
        with self.assertRaises(ValueError):
            engine.push(Candle(START, 1, 2, 0, 1, tf_minutes=5))

    def test_rejects_out_of_order_candles(self):
        engine = Engine(EngineConfig())
        candles = from_rows(ramp(5000, 5005, 3))
        engine.push(candles[1])
        with self.assertRaises(ValueError):
            engine.push(candles[0])

    def test_streaming_matches_batch(self):
        """Feeding one candle at a time must give exactly the same signals."""
        def shape(signals):
            return [
                (s.model, s.direction, s.ts, s.entry, s.stop, s.target, s.entry_tf)
                for s in signals
            ]

        candles = mech_candles()
        batch = Engine(mech_config()).run(candles)
        engine = Engine(mech_config())
        streamed = []
        for candle in candles:
            streamed.extend(engine.push(candle))
        self.assertEqual(shape(batch), shape(streamed))
        self.assertTrue(batch)

    def test_higher_timeframes_appear_only_when_they_close(self):
        engine = Engine(EngineConfig())
        candles = from_rows(ramp(5000, 5030, 20))
        for candle in candles[:14]:
            engine.push(candle)
        self.assertEqual(len(engine.history[15]), 0)   # 15m bar not closed yet
        engine.push(candles[14])
        self.assertEqual(len(engine.history[15]), 1)
        self.assertEqual(engine.history[15][0].close_ts, candles[14].close_ts)


class SignalGatingTests(unittest.TestCase):
    def test_cooldown_suppresses_repeats(self):
        candles = mech_candles()
        loose = Engine(mech_config())
        strict = Engine(mech_config(signal_cooldown_minutes=600))
        loose.run(candles)
        strict.run(candles)
        # inject a second identical setup right after the first
        self.assertEqual(len(loose.signals), 1)
        self.assertEqual(len(strict.signals), 1)  # nothing to suppress yet

        doubled = candles + from_rows(
            [(r.open, r.high, r.low, r.close) for r in candles[-9:]],
            start=candles[-1].ts + timedelta(minutes=1),
        )
        engine = Engine(mech_config(signal_cooldown_minutes=600))
        engine.run(doubled)
        self.assertLessEqual(len(engine.signals), 1)

    def test_identical_signals_on_one_bar_are_collapsed(self):
        """Several external levels can resolve on the same IFVG - one alert."""
        engine = Engine(EngineConfig.for_instrument("ES"))
        engine.run(list(synthetic_series(START, minutes=6 * 24 * 60, seed=11)))
        seen = set()
        for signal in engine.signals:
            key = (signal.model, signal.direction, signal.ts, signal.entry, signal.stop)
            self.assertNotIn(key, seen, "duplicate signal emitted")
            seen.add(key)
        self.assertTrue(
            any("duplicate" in reason for _, reason in engine.suppressed),
            "the scenario should contain at least one collapsed duplicate",
        )

    def test_trade_session_filter(self):
        engine = Engine(mech_config(trade_sessions=("ny_am",)))
        signals = engine.run(mech_candles())
        self.assertEqual(signals, [])   # the script runs outside the NY morning
        reasons = " ".join(c.log[-1] for c in engine.expired_candidates())
        self.assertIn("outside configured trade sessions", reasons)

    def test_both_models_can_run_together(self):
        engine = Engine(EngineConfig.for_instrument("ES"))
        engine.run(mech_candles())
        self.assertEqual({d.name for d in engine.detectors}, {"mech", "continuation"})

    def test_state_snapshot(self):
        engine = Engine(mech_config())
        engine.run(mech_candles(setup=False))
        snapshot = engine.state_snapshot()
        self.assertEqual(snapshot["instrument"], "ES")
        self.assertIn("external_levels", snapshot)
        self.assertTrue(snapshot["candidates"])
        self.assertIn("WAITING", snapshot["candidates"][0]["state"])


class ConfigTests(unittest.TestCase):
    def test_round_trip(self):
        config = EngineConfig.for_instrument("NQ", entry_tfs=(5, 1), min_rr=1.5)
        self.assertEqual(EngineConfig.from_dict(config.to_dict()), config)

    def test_string_timeframes(self):
        config = EngineConfig.from_dict({"instrument": "ES", "entry_tfs": ["5m", "3m"],
                                         "base_tf": "1m", "impulse_tf": "5m"})
        self.assertEqual(config.entry_tfs, (5, 3))
        self.assertEqual(config.impulse_tf, 5)

    def test_unknown_key_is_an_error(self):
        with self.assertRaises(KeyError):
            EngineConfig.from_dict({"nope": 1})

    def test_unknown_instrument_is_an_error(self):
        with self.assertRaises(KeyError):
            EngineConfig.for_instrument("GC")

    def test_derived_values(self):
        config = EngineConfig.for_instrument("ES", min_gap_ticks=2, stop_buffer_ticks=4)
        self.assertEqual(config.min_gap, 0.5)
        self.assertEqual(config.stop_buffer, 1.0)
        self.assertEqual(config.round_price(5000.3), 5000.25)

    def test_timeframe_sets_cover_every_tracker(self):
        config = EngineConfig()
        self.assertIn(config.impulse_tf, config.all_timeframes())
        for tf in config.entry_tfs + config.external_fvg_tfs:
            self.assertIn(tf, config.fvg_timeframes())


if __name__ == "__main__":
    unittest.main()
