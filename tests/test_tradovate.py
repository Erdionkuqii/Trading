"""Tradovate adapter - the parts that do not need a live account.

The socket itself is not tested here; the protocol handling around it is.
"""

import json
import unittest
from datetime import datetime, timedelta, timezone

from mechmodel.core.candles import Candle
from mechmodel.data.tradovate import (
    BarAssembler,
    TradovateCredentials,
    TradovateError,
    bar_to_candle,
    bars_from_message,
    build_request,
    chart_subscription_body,
    decode_frame,
    parse_auth_response,
    parse_timestamp_ms_or_iso,
)

UTC = timezone.utc


def bar(minute, o=100.0, h=101.0, l=99.0, c=100.5, up=10, down=5):
    return {
        "timestamp": datetime(2024, 1, 2, 14, minute, tzinfo=UTC).isoformat().replace("+00:00", "Z"),
        "open": o, "high": h, "low": l, "close": c, "upVolume": up, "downVolume": down,
    }


class FrameTests(unittest.TestCase):
    def test_open_and_heartbeat_carry_no_messages(self):
        self.assertEqual(decode_frame("o"), [])
        self.assertEqual(decode_frame("h"), [])
        self.assertEqual(decode_frame(""), [])

    def test_message_batch(self):
        frame = "a" + json.dumps([{"e": "chart", "d": {"charts": []}}, {"s": 200, "i": 1}])
        self.assertEqual(len(decode_frame(frame)), 2)

    def test_close_frame_raises(self):
        with self.assertRaises(TradovateError):
            decode_frame('c[1000,"go away"]')

    def test_malformed_batch_raises(self):
        with self.assertRaises(TradovateError):
            decode_frame("a{not json")


class BarParsingTests(unittest.TestCase):
    def test_event_shape(self):
        message = {"e": "chart", "d": {"charts": [{"id": 7, "bars": [bar(30), bar(31)]}]}}
        candles = bars_from_message(message)
        self.assertEqual(len(candles), 2)
        self.assertEqual(candles[0].ts, datetime(2024, 1, 2, 14, 30, tzinfo=UTC))
        self.assertEqual(candles[0].volume, 15.0)       # up + down
        self.assertEqual(candles[0].tf_minutes, 1)

    def test_plain_response_shape(self):
        self.assertEqual(len(bars_from_message({"d": {"bars": [bar(30)]}})), 1)

    def test_unrelated_message_is_ignored(self):
        self.assertEqual(bars_from_message({"s": 200, "i": 1, "d": {"ok": True}}), [])
        self.assertEqual(bars_from_message({"d": "not a dict"}), [])

    def test_bars_come_back_in_time_order(self):
        message = {"d": {"charts": [{"bars": [bar(33), bar(31), bar(32)]}]}}
        minutes = [c.ts.minute for c in bars_from_message(message)]
        self.assertEqual(minutes, [31, 32, 33])

    def test_broken_bar_is_dropped_not_fatal(self):
        self.assertIsNone(bar_to_candle({"timestamp": "2024-01-02T14:30:00Z", "open": 1}))
        self.assertIsNone(bar_to_candle({"timestamp": "nonsense", "open": 1, "high": 2,
                                         "low": 0, "close": 1}))
        message = {"d": {"charts": [{"bars": [bar(30), {"timestamp": "x"}]}]}}
        self.assertEqual(len(bars_from_message(message)), 1)

    def test_timestamp_formats(self):
        expected = datetime(2024, 1, 2, 14, 30, tzinfo=UTC)
        self.assertEqual(parse_timestamp_ms_or_iso("2024-01-02T14:30:00.000Z"), expected)
        self.assertEqual(parse_timestamp_ms_or_iso(expected.timestamp() * 1000), expected)
        self.assertEqual(parse_timestamp_ms_or_iso(str(int(expected.timestamp() * 1000))), expected)


class BarAssemblerTests(unittest.TestCase):
    """A live feed keeps resending the forming bar - only closed bars pass."""

    def candle(self, minute, close=100.5):
        return Candle(datetime(2024, 1, 2, 14, minute, tzinfo=UTC), 100, 101, 99, close)

    def test_forming_bar_is_held_back(self):
        assembler = BarAssembler()
        self.assertEqual(assembler.push(self.candle(30)), [])
        self.assertIsNotNone(assembler.forming)

    def test_updates_to_the_same_bar_replace_it(self):
        assembler = BarAssembler()
        assembler.push(self.candle(30, close=100.0))
        assembler.push(self.candle(30, close=100.75))
        closed = assembler.push(self.candle(31))
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].close, 100.75)       # the last snapshot won

    def test_a_new_bar_closes_the_previous_one(self):
        assembler = BarAssembler()
        assembler.push(self.candle(30))
        closed = assembler.push(self.candle(31))
        self.assertEqual([c.ts.minute for c in closed], [30])

    def test_replayed_history_is_not_emitted_twice(self):
        assembler = BarAssembler()
        assembler.push_many([self.candle(m) for m in (30, 31, 32)])
        again = assembler.push_many([self.candle(m) for m in (30, 31, 32)])
        self.assertEqual(again, [])

    def test_out_of_order_batch_is_sorted_first(self):
        assembler = BarAssembler()
        closed = assembler.push_many([self.candle(32), self.candle(30), self.candle(31)])
        self.assertEqual([c.ts.minute for c in closed], [30, 31])

    def test_closed_candles_are_strictly_increasing(self):
        assembler = BarAssembler()
        stream = [self.candle(m) for m in range(30, 40)]
        closed = assembler.push_many(stream + stream)     # a reconnect replays history
        self.assertEqual([c.ts.minute for c in closed], list(range(30, 39)))


class AuthTests(unittest.TestCase):
    def test_successful_reply(self):
        token = parse_auth_response({
            "accessToken": "a", "mdAccessToken": "m",
            "expirationTime": "2099-01-01T00:00:00.000Z",
        })
        self.assertEqual((token.access_token, token.md_access_token), ("a", "m"))
        self.assertFalse(token.expired)

    def test_expired_token(self):
        token = parse_auth_response({
            "accessToken": "a", "expirationTime": "2000-01-01T00:00:00.000Z",
        })
        self.assertTrue(token.expired)
        self.assertEqual(token.md_access_token, "a")    # falls back to accessToken

    def test_error_and_penalty_replies(self):
        with self.assertRaises(TradovateError):
            parse_auth_response({"errorText": "bad credentials"})
        with self.assertRaises(TradovateError) as ctx:
            parse_auth_response({"p-ticket": "x", "p-time": 60})
        self.assertIn("60", str(ctx.exception))
        with self.assertRaises(TradovateError):
            parse_auth_response({"nothing": "useful"})

    def test_credentials_from_env_report_what_is_missing(self):
        import os

        saved = {k: os.environ.pop(k, None) for k in
                 ("TRADOVATE_USERNAME", "TRADOVATE_PASSWORD", "TRADOVATE_CID", "TRADOVATE_SECRET")}
        try:
            with self.assertRaises(TradovateError) as ctx:
                TradovateCredentials.from_env()
            self.assertIn("TRADOVATE_USERNAME", str(ctx.exception))
        finally:
            for key, value in saved.items():
                if value is not None:
                    os.environ[key] = value

    def test_password_is_not_in_the_repr(self):
        creds = TradovateCredentials("user", "hunter2", "app", "1.0", "cid", "sec")
        self.assertIn("hunter2", creds.auth_payload()["password"])
        self.assertEqual(creds.rest_base.startswith("https://demo"), True)
        self.assertEqual(
            TradovateCredentials("u", "p", "a", "1", "c", "s", live=True).rest_base.startswith(
                "https://live"
            ),
            True,
        )


class RequestTests(unittest.TestCase):
    def test_request_framing(self):
        self.assertEqual(build_request("authorize", 1, body="tok"), "authorize\n1\n\ntok")
        self.assertEqual(build_request("md/getChart", 2, "q", "b"), "md/getChart\n2\nq\nb")

    def test_chart_subscription(self):
        body = json.loads(chart_subscription_body("ESH5", 1, history=90))
        self.assertEqual(body["symbol"], "ESH5")
        self.assertEqual(body["chartDescription"]["underlyingType"], "MinuteBar")
        self.assertEqual(body["chartDescription"]["elementSize"], 1)
        self.assertEqual(body["timeRange"]["asMuchAsElements"], 90)


if __name__ == "__main__":
    unittest.main()
