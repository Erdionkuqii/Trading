"""Session windows, DST handling and trading-day boundaries."""

import unittest
from datetime import date, datetime, timedelta, timezone

from mechmodel.core.candles import Candle
from mechmodel.core.sessions import (
    DEFAULT_SESSIONS,
    DailyTracker,
    SessionDef,
    SessionTracker,
)

UTC = timezone.utc


def by_name(name):
    return next(s for s in DEFAULT_SESSIONS if s.name == name)


class SessionWindowTests(unittest.TestCase):
    def test_ny_am_shifts_with_dst(self):
        ny_am = by_name("ny_am")
        winter, _ = ny_am.window_for_day(date(2024, 3, 8))   # EST, UTC-5
        summer, _ = ny_am.window_for_day(date(2024, 3, 11))  # EDT, UTC-4
        self.assertEqual(winter, datetime(2024, 3, 8, 14, 30, tzinfo=UTC))
        self.assertEqual(summer, datetime(2024, 3, 11, 13, 30, tzinfo=UTC))

    def test_window_crossing_midnight(self):
        asia = by_name("asia")
        start, end = asia.window_for_day(date(2024, 1, 8))
        self.assertEqual(start, datetime(2024, 1, 9, 1, 0, tzinfo=UTC))  # 20:00 NY
        self.assertEqual(end, datetime(2024, 1, 9, 5, 0, tzinfo=UTC))    # 00:00 NY next day

    def test_window_containing(self):
        london = by_name("london")
        inside = datetime(2024, 1, 9, 8, 0, tzinfo=UTC)      # 03:00 NY
        outside = datetime(2024, 1, 9, 12, 0, tzinfo=UTC)
        self.assertIsNotNone(london.window_containing(inside))
        self.assertIsNone(london.window_containing(outside))

    def test_custom_session_in_local_exchange_time(self):
        tokyo = SessionDef.parse("tokyo", "09:00", "15:00", "Asia/Tokyo")
        start, end = tokyo.window_for_day(date(2024, 1, 9))
        self.assertEqual(start, datetime(2024, 1, 9, 0, 0, tzinfo=UTC))
        self.assertEqual(end, datetime(2024, 1, 9, 6, 0, tzinfo=UTC))


class SessionTrackerTests(unittest.TestCase):
    def feed(self, tracker, start, minutes, price_at):
        done = []
        for i in range(minutes):
            price = price_at(i)
            candle = Candle(start + timedelta(minutes=i), price, price + 1, price - 1, price)
            done.extend(tracker.push(candle))
        return done

    def test_records_high_low_and_completes(self):
        tracker = SessionTracker(definitions=[by_name("london")])
        start = datetime(2024, 1, 9, 6, 0, tzinfo=UTC)  # 01:00 NY
        done = self.feed(tracker, start, 60 * 5, lambda i: 5000 + (i % 50))
        self.assertEqual(len(done), 1)
        session = done[0]
        self.assertEqual(session.name, "london")
        self.assertEqual(session.start, datetime(2024, 1, 9, 7, 0, tzinfo=UTC))
        self.assertEqual(session.high, 5050.0)
        self.assertEqual(session.low, 4999.0)

    def test_active_names(self):
        tracker = SessionTracker()
        self.assertEqual(tracker.active_names(datetime(2024, 1, 9, 15, 0, tzinfo=UTC)), ["ny_am"])
        self.assertEqual(tracker.active_names(datetime(2024, 1, 9, 18, 0, tzinfo=UTC)), [])


class DailyTrackerTests(unittest.TestCase):
    def test_cme_day_boundary(self):
        tracker = DailyTracker(tz="America/New_York", boundary="18:00")
        start = datetime(2024, 1, 9, 20, 0, tzinfo=UTC)  # 15:00 NY, inside the 01-08 18:00 day
        finished = None
        for i in range(60 * 10):
            price = 5000 + (i % 30)
            candle = Candle(start + timedelta(minutes=i), price, price + 1, price - 1, price)
            result = tracker.push(candle)
            if result is not None:
                finished = result
        self.assertIsNotNone(finished)
        # the previous day ends 18:00 NY = 23:00 UTC
        self.assertEqual(finished.end, datetime(2024, 1, 9, 23, 0, tzinfo=UTC))
        self.assertEqual(tracker.previous, finished)

    def test_calendar_day_boundary(self):
        tracker = DailyTracker(tz="UTC", boundary="00:00")
        start = datetime(2024, 1, 9, 23, 50, tzinfo=UTC)
        finished = None
        for i in range(30):
            price = 5000 + i
            result = tracker.push(
                Candle(start + timedelta(minutes=i), price, price + 1, price - 1, price)
            )
            finished = result or finished
        self.assertEqual(finished.end, datetime(2024, 1, 10, 0, 0, tzinfo=UTC))
        self.assertEqual(finished.high, 5010.0)


if __name__ == "__main__":
    unittest.main()
