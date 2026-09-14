"""Swing detection - the spec's "higher than the two nearest candles" rule."""

import unittest

from mechmodel.core.swings import SwingTracker, detect_swing_points

from tests.helpers import from_rows


def wicks(rows):
    """(high, low) pairs -> candles with matching bodies."""
    return from_rows([((h + l) / 2, h, l, (h + l) / 2) for h, l in rows])


class SwingDetectionTests(unittest.TestCase):
    def test_spec_definition(self):
        candles = wicks([(10, 8), (12, 9), (11, 7), (13, 9), (12, 10)])
        swings = detect_swing_points(candles)
        self.assertEqual(
            [(s.kind, s.price) for s in swings],
            [("high", 12), ("low", 7), ("high", 13)],
        )

    def test_equal_highs_are_not_swings_when_strict(self):
        # index 2 has the same high as its left neighbour
        candles = wicks([(10, 8), (12, 9), (12, 7), (11, 8)])
        self.assertEqual(
            sorted(s.kind for s in detect_swing_points(candles, strict=True)), ["low"]
        )
        self.assertEqual(
            sorted(s.kind for s in detect_swing_points(candles, strict=False)), ["high", "low"]
        )

    def test_wider_fractal(self):
        candles = wicks([(10, 8), (11, 8), (14, 9), (11, 8), (10, 7)])
        swings = detect_swing_points(candles, left=2, right=2)
        self.assertEqual([(s.kind, s.price) for s in swings], [("high", 14)])

    def test_confirmation_has_no_lookahead(self):
        candles = wicks([(10, 8), (12, 9), (11, 7), (13, 9), (12, 10)])
        swing = detect_swing_points(candles)[0]
        # pivot is candle index 1; it can only be known once index 2 closed
        self.assertEqual(swing.ts, candles[1].ts)
        self.assertEqual(swing.confirmed_ts, candles[2].close_ts)

    def test_tracker_matches_batch(self):
        candles = wicks([(10, 8), (12, 9), (11, 7), (13, 9), (12, 10), (14, 11), (13, 10)])
        tracker = SwingTracker(tf_minutes=1)
        streamed = []
        for candle in candles:
            streamed.extend(tracker.push(candle))
        batch = detect_swing_points(candles)
        self.assertEqual(
            [(s.kind, s.price, s.ts) for s in streamed],
            [(s.kind, s.price, s.ts) for s in batch],
        )

    def test_sweep_detection(self):
        candles = wicks([(10, 8), (12, 9), (11, 7), (13, 9)])
        swing = detect_swing_points(candles)[0]  # swing high @ 12
        self.assertFalse(swing.is_swept_by(candles[2]))   # high 11 - no sweep
        self.assertTrue(swing.is_swept_by(candles[3]))    # high 13 - swept
        self.assertFalse(swing.is_swept_by(candles[3], buffer=2.0))

    def test_sweep_ignores_candles_before_confirmation(self):
        candles = wicks([(10, 8), (12, 9), (11, 7), (13, 9)])
        swing = detect_swing_points(candles)[0]
        self.assertFalse(swing.is_swept_by(candles[1]))

    def test_last_and_since(self):
        candles = wicks([(10, 8), (12, 9), (11, 7), (13, 9), (12, 10)])
        tracker = SwingTracker(tf_minutes=1)
        for candle in candles:
            tracker.push(candle)
        self.assertEqual(tracker.last("high").price, 13)
        self.assertEqual(tracker.last("low").price, 7)
        # the low at index 2 and the high at index 3
        self.assertEqual(len(tracker.since(candles[2].ts)), 2)
        self.assertEqual(len(tracker.since(candles[2].ts, kind='high')), 1)


if __name__ == "__main__":
    unittest.main()
