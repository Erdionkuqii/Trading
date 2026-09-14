"""FVG detection, fill tracking and inversion (IFVG)."""

import unittest

from mechmodel.core.fvg import FVGTracker, detect_fvgs, is_fvg_unfilled

from tests.helpers import from_rows


class FVGDetectionTests(unittest.TestCase):
    def test_bullish_gap_matches_spec(self):
        """high(c1) < low(c3) -> gap between them."""
        candles = from_rows([
            (100, 101, 99, 100.5),
            (101, 104, 100.5, 103.8),
            (104, 106, 103, 105),
        ])
        gap = detect_fvgs(candles)[0]
        self.assertEqual(gap.direction, "bullish")
        self.assertEqual((gap.bottom, gap.top), (101, 103))
        self.assertEqual(gap.proximal, 103)   # price returns to the top first
        self.assertEqual(gap.distal, 101)

    def test_bearish_gap_matches_spec(self):
        candles = from_rows([
            (105, 106, 104, 104.5),
            (104.5, 105, 101, 101.5),
            (101.5, 102.5, 100, 100.5),
        ])
        gap = detect_fvgs(candles)[0]
        self.assertEqual(gap.direction, "bearish")
        self.assertEqual((gap.bottom, gap.top), (102.5, 104))

    def test_no_gap_when_candles_overlap(self):
        candles = from_rows([
            (100, 102, 99, 101),
            (101, 103, 100, 102),
            (102, 104, 101, 103),
        ])
        self.assertEqual(detect_fvgs(candles), [])

    def test_min_gap_filter(self):
        candles = from_rows([
            (100, 101, 99, 100.5),
            (101, 104, 100.5, 103.8),
            (104, 106, 101.25, 105),
        ])
        self.assertEqual(len(detect_fvgs(candles)), 1)
        self.assertEqual(detect_fvgs(candles, min_gap=1.0), [])


class FVGStateTests(unittest.TestCase):
    """All candles live on one timeline - a gap ignores anything before it formed."""

    def series(self, extra):
        rows = [
            (100, 101, 99, 100.5),
            (101, 104, 100.5, 103.8),
            (104, 106, 103, 105),   # bullish gap [101, 103]
        ] + list(extra)
        candles = from_rows(rows)
        return candles[:3], candles[3:]

    def track(self, extra):
        forming, after = self.series(extra)
        tracker = FVGTracker(tf_minutes=1)
        events = []
        for candle in forming + after:
            events.extend(tracker.push(candle))
        return tracker, events

    def test_unfilled_while_price_stays_away(self):
        forming, after = self.series([(105, 107, 103.5, 106)])
        self.assertTrue(is_fvg_unfilled(detect_fvgs(forming)[0], after))

    def test_touch_fills_it(self):
        forming, after = self.series([(105, 106, 102.0, 104)])
        gap = detect_fvgs(forming)[0]
        self.assertFalse(is_fvg_unfilled(gap, after))
        self.assertTrue(is_fvg_unfilled(gap, after, max_fill=0.6))

    def test_partial_fill_fraction(self):
        tracker, _ = self.track([(105, 106, 102.0, 104)])
        state = tracker.states[0]
        self.assertAlmostEqual(state.filled_fraction, 0.5)   # halfway into [101, 103]
        self.assertFalse(state.mitigated)

    def test_inversion_requires_a_close_beyond_the_gap(self):
        tracker, events = self.track([
            (105, 105, 100.5, 102),      # wick through, close inside -> mitigated only
        ])
        state = tracker.states[0]
        self.assertTrue(state.mitigated)
        self.assertFalse(state.inverted)
        self.assertNotIn("inversion", [e.kind for e in events])

        tracker, events = self.track([
            (105, 105, 100.5, 102),
            (102, 102.5, 100, 100.2),    # now closes below -> inverted
        ])
        state = tracker.states[0]
        self.assertIn("inversion", [e.kind for e in events])
        self.assertTrue(state.inverted)
        self.assertEqual(state.inverse_direction, "bearish")

    def test_ifvg_retest_event(self):
        tracker, events = self.track([
            (105, 105, 99, 100.2),        # inverts
            (100.2, 102, 100, 101),       # retests the inverted zone
        ])
        self.assertIn("ifvg_retest", [e.kind for e in events])

    def test_gap_ignores_the_candle_that_formed_it(self):
        tracker, events = self.track([])
        self.assertEqual([e.kind for e in events], ["formed"])
        self.assertEqual(tracker.states[0].filled_fraction, 0.0)


class FVGQueryTests(unittest.TestCase):
    def test_nearest_unfilled_targets_the_near_edge(self):
        tracker = FVGTracker(tf_minutes=5)
        for candle in from_rows([
            (100, 101, 99, 100.5),
            (101, 104, 100.5, 103.8),
            (104, 106, 103, 105),     # bullish gap [101, 103] below
            (105, 106, 104, 105.5),
            (105.5, 109, 105, 108.5),
            (109, 111, 108, 110),     # bullish gap [106, 108]
        ], tf=5):
            tracker.push(candle)
        below = tracker.nearest_unfilled(112, "below")
        self.assertEqual((below.fvg.bottom, below.fvg.top), (106, 108))
        far = tracker.nearest_unfilled(112, "below", min_distance=6)
        self.assertEqual((far.fvg.bottom, far.fvg.top), (101, 103))
        self.assertIsNone(tracker.nearest_unfilled(95, "below"))


if __name__ == "__main__":
    unittest.main()
