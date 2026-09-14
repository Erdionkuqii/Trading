"""Candle primitives, timeframe parsing and aggregation."""

import unittest
from datetime import datetime, timedelta, timezone

from mechmodel.core.candles import (
    Candle,
    Resampler,
    format_timeframe,
    parse_timeframe,
    resample,
    validate_series,
)

from tests.helpers import START, from_rows, ramp


class TimeframeTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_timeframe("15m"), 15)
        self.assertEqual(parse_timeframe("1h"), 60)
        self.assertEqual(parse_timeframe("4h"), 240)
        self.assertEqual(parse_timeframe(3), 3)
        self.assertEqual(parse_timeframe("240"), 240)

    def test_parse_rejects_nonsense(self):
        for bad in ("", "abc", "1w", "-5", 0):
            with self.assertRaises((ValueError, TypeError)):
                parse_timeframe(bad)

    def test_format(self):
        self.assertEqual(format_timeframe(15), "15m")
        self.assertEqual(format_timeframe(60), "1h")
        self.assertEqual(format_timeframe(240), "4h")


class CandleTests(unittest.TestCase):
    def test_requires_timezone(self):
        with self.assertRaises(ValueError):
            Candle(datetime(2024, 1, 2, 9, 0), 1, 2, 0, 1)

    def test_normalises_to_utc(self):
        from zoneinfo import ZoneInfo

        candle = Candle(datetime(2024, 1, 2, 9, 0, tzinfo=ZoneInfo("America/New_York")), 1, 2, 0, 1)
        self.assertEqual(candle.ts.hour, 14)
        self.assertEqual(candle.ts.tzinfo, timezone.utc)

    def test_rejects_inverted_range(self):
        with self.assertRaises(ValueError):
            Candle(START, 1, 0.5, 2.0, 1)

    def test_close_ts_uses_timeframe(self):
        candle = Candle(START, 1, 2, 0, 1, tf_minutes=15)
        self.assertEqual(candle.close_ts, START + timedelta(minutes=15))

    def test_touches(self):
        candle = Candle(START, 10, 12, 8, 11)
        self.assertTrue(candle.touches(11, 15))
        self.assertTrue(candle.touches(0, 8))
        self.assertFalse(candle.touches(13, 20))


class ResampleTests(unittest.TestCase):
    def setUp(self):
        self.base = from_rows(ramp(5000, 5030, 30, wick=0.5))

    def test_aggregates_ohlc(self):
        out = resample(self.base, 15)
        self.assertEqual(len(out), 2)
        first = out[0]
        self.assertEqual(first.open, self.base[0].open)
        self.assertEqual(first.close, self.base[14].close)
        self.assertEqual(first.high, max(c.high for c in self.base[:15]))
        self.assertEqual(first.low, min(c.low for c in self.base[:15]))
        self.assertEqual(first.tf_minutes, 15)

    def test_bucket_closes_with_its_last_base_candle(self):
        """No artificial delay: the 15m bar is emitted by the 09:14 candle."""
        r = Resampler(15)
        emitted = []
        for candle in self.base[:15]:
            emitted.extend(r.push(candle))
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0].close_ts, self.base[14].close_ts)

    def test_partial_bucket_only_on_flush(self):
        r = Resampler(15)
        for candle in self.base[:10]:
            r.push(candle)
        self.assertIsNotNone(r.forming)
        self.assertEqual(len(r.flush()), 1)
        self.assertEqual(len(r.flush()), 0)

    def test_anchor_timezone_follows_dst(self):
        """A 4H bucket anchored to 18:00 New York shifts with DST, not UTC."""
        r = Resampler(240, tz="America/New_York", day_offset_minutes=18 * 60)
        winter = datetime(2024, 1, 10, 23, 30, tzinfo=timezone.utc)   # 18:30 EST
        summer = datetime(2024, 7, 10, 22, 30, tzinfo=timezone.utc)   # 18:30 EDT
        _, w_start, _ = r._bucket(winter)
        _, s_start, _ = r._bucket(summer)
        self.assertEqual(w_start, datetime(2024, 1, 10, 23, 0, tzinfo=timezone.utc))
        self.assertEqual(s_start, datetime(2024, 7, 10, 22, 0, tzinfo=timezone.utc))

    def test_validate_series_rejects_disorder(self):
        shuffled = [self.base[1], self.base[0]]
        with self.assertRaises(ValueError):
            validate_series(shuffled)


if __name__ == "__main__":
    unittest.main()
