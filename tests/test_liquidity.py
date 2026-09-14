"""External liquidity: priority, hit detection and consumption."""

import unittest
from datetime import timedelta

from mechmodel.core.candles import Candle
from mechmodel.core.fvg import FVGTracker
from mechmodel.core.liquidity import LiquidityBook, LiquidityLevel
from mechmodel.core.sessions import SessionRange
from mechmodel.core.swings import SwingPoint

from tests.helpers import START, from_rows

T = START


def level(kind, side, price, tf=0):
    return LiquidityLevel(kind=kind, side=side, price=price, created_ts=T, label=kind, tf_minutes=tf)


class LiquidityBookTests(unittest.TestCase):
    def test_priority_order_follows_the_spec(self):
        book = LiquidityBook()
        book.add(level("prev_day", "resistance", 5100), reference_price=5000)
        book.add(level("session", "resistance", 5090), reference_price=5000)
        book.add(level("swing_4h", "resistance", 5080), reference_price=5000)
        book.add(level("swing_1h", "resistance", 5070), reference_price=5000)
        book.add(level("fvg_htf", "resistance", 5060, tf=15), reference_price=5000)
        self.assertEqual(
            [lv.kind for lv in book.untouched()],
            ["fvg_htf", "swing_1h", "swing_4h", "session", "prev_day"],
        )

    def test_levels_on_the_wrong_side_are_dropped(self):
        book = LiquidityBook()
        self.assertIsNone(book.add(level("swing_1h", "resistance", 4900), reference_price=5000))
        self.assertIsNone(book.add(level("swing_1h", "support", 5100), reference_price=5000))
        self.assertEqual(book.untouched(), [])

    def test_duplicate_prices_are_ignored(self):
        book = LiquidityBook()
        book.add(level("swing_1h", "resistance", 5100), reference_price=5000)
        self.assertIsNone(book.add(level("swing_1h", "resistance", 5100), reference_price=5000))
        self.assertEqual(len(book.untouched()), 1)

    def test_hit_consumes_the_level_and_sets_the_bias(self):
        book = LiquidityBook()
        book.add(level("session", "resistance", 5050), reference_price=5000)
        book.add(level("session", "support", 4950), reference_price=5000)
        candle = Candle(T + timedelta(minutes=5), 5000, 5055, 4990, 5040)
        hits = book.check_hits(candle)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].bias, "short")
        self.assertEqual([lv.kind for lv in book.untouched()], ["session"])
        self.assertEqual(book.untouched()[0].side, "support")

    def test_a_level_cannot_be_hit_by_the_candle_that_made_it(self):
        book = LiquidityBook()
        candle = Candle(T, 5000, 5055, 4990, 5040)
        book.add(
            LiquidityLevel("session", "resistance", 5050, created_ts=candle.close_ts),
            reference_price=5000,
        )
        self.assertEqual(book.check_hits(candle), [])

    def test_expiry(self):
        book = LiquidityBook(max_age=timedelta(hours=1))
        book.add(level("swing_1h", "resistance", 5100), reference_price=5000)
        book.expire(T + timedelta(hours=2))
        self.assertEqual(book.untouched(), [])

    def test_nearest_and_best_by_priority(self):
        book = LiquidityBook()
        book.add(level("session", "resistance", 5010), reference_price=5000)
        book.add(level("fvg_htf", "resistance", 5040, tf=15), reference_price=5000)
        self.assertEqual(book.nearest(5000, "long").kind, "session")
        self.assertEqual(book.best_by_priority(5000, "long").kind, "fvg_htf")
        self.assertIsNone(book.best_by_priority(5000, "long", min_distance=100))

    def test_add_from_trackers(self):
        book = LiquidityBook()
        tracker = FVGTracker(tf_minutes=15)
        for candle in from_rows([
            (5000, 5001, 4999, 5000.5),
            (5001, 5004, 5000.5, 5003.8),
            (5004, 5006, 5003, 5005),
        ], tf=15):
            tracker.push(candle)
        added = book.add_fvg(tracker.states[0], reference_price=5010)
        self.assertEqual(added.kind, "fvg_htf")
        self.assertEqual(added.side, "support")
        self.assertEqual(added.price, 5003)       # top of the bullish gap
        self.assertEqual(added.target_price(), 5003)

        swing = SwingPoint("high", 5100, T, T + timedelta(hours=1), 60)
        self.assertEqual(book.add_swing(swing, reference_price=5010).kind, "swing_1h")

        session = SessionRange("asia", T, T + timedelta(hours=4), high=5060, low=4980)
        kinds = [lv.side for lv in book.add_session(session, reference_price=5010)]
        self.assertEqual(sorted(kinds), ["resistance", "support"])


if __name__ == "__main__":
    unittest.main()
