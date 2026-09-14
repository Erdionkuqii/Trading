"""Tradovate market-data adapter.

Tradovate has no indicator API - you cannot run these models inside the
platform the way you can inside TradingView.  What it does have is a market
data feed, so the split is:

    Tradovate  ->  1-minute bars  ->  this engine  ->  Discord / Telegram

The protocol pieces that are easy to get wrong (frame decoding, bar assembly,
knowing when a bar is actually closed) are pure functions here and are covered
by tests.  The socket itself is a thin wrapper.

    VERIFY BEFORE TRUSTING
    The endpoint paths and JSON field names below follow Tradovate's published
    API.  They have NOT been exercised against a live account from this
    repository.  Run ``python -m mechmodel feed --source tradovate --dry-run``
    first and compare a few bars against your chart before relying on alerts.

Requires ``websocket-client`` (``pip install websocket-client``) - imported
lazily, so the rest of the package stays dependency-free.

Credentials come from the environment, never from the command line:

    TRADOVATE_USERNAME, TRADOVATE_PASSWORD, TRADOVATE_APP_ID,
    TRADOVATE_APP_VERSION, TRADOVATE_CID, TRADOVATE_SECRET, TRADOVATE_DEVICE_ID
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterator, Sequence

from ..core.candles import UTC, Candle

DEMO_REST = "https://demo.tradovateapi.com/v1"
LIVE_REST = "https://live.tradovateapi.com/v1"
MD_SOCKET = "wss://md.tradovateapi.com/v1/websocket"

#: request endpoints - kept as constants so they are trivial to correct
AUTH_ENDPOINT = "/auth/accessTokenRequest"
CHART_ENDPOINT = "md/getChart"
AUTHORIZE_ENDPOINT = "authorize"


class TradovateError(RuntimeError):
    pass


# --------------------------------------------------------------------- auth
@dataclass(frozen=True)
class TradovateCredentials:
    username: str
    password: str
    app_id: str
    app_version: str
    cid: str
    secret: str
    device_id: str = ""
    live: bool = False

    @classmethod
    def from_env(cls, live: bool | None = None) -> "TradovateCredentials":
        def need(key: str) -> str:
            value = os.environ.get(key, "")
            if not value:
                raise TradovateError(f"environment variable {key} is not set")
            return value

        return cls(
            username=need("TRADOVATE_USERNAME"),
            password=need("TRADOVATE_PASSWORD"),
            app_id=os.environ.get("TRADOVATE_APP_ID", "mechmodel"),
            app_version=os.environ.get("TRADOVATE_APP_VERSION", "1.0"),
            cid=need("TRADOVATE_CID"),
            secret=need("TRADOVATE_SECRET"),
            device_id=os.environ.get("TRADOVATE_DEVICE_ID", ""),
            live=(os.environ.get("TRADOVATE_LIVE", "0") == "1") if live is None else live,
        )

    @property
    def rest_base(self) -> str:
        return LIVE_REST if self.live else DEMO_REST

    def auth_payload(self) -> dict:
        payload = {
            "name": self.username,
            "password": self.password,
            "appId": self.app_id,
            "appVersion": self.app_version,
            "cid": self.cid,
            "sec": self.secret,
        }
        if self.device_id:
            payload["deviceId"] = self.device_id
        return payload


@dataclass(frozen=True)
class AccessToken:
    access_token: str
    md_access_token: str
    expires_at: datetime | None = None

    @property
    def expired(self) -> bool:
        if self.expires_at is None:
            return False
        return datetime.now(UTC) >= self.expires_at


def parse_auth_response(payload: dict) -> AccessToken:
    """Pure part of authentication - shaped by Tradovate's documented reply."""
    if "errorText" in payload:
        raise TradovateError(f"Tradovate rejected the login: {payload['errorText']}")
    if payload.get("p-ticket"):
        raise TradovateError(
            "Tradovate returned a penalty ticket (too many login attempts); "
            f"retry in {payload.get('p-time', '?')}s"
        )
    access = payload.get("accessToken")
    md = payload.get("mdAccessToken", access)
    if not access:
        raise TradovateError(f"no accessToken in the reply: {sorted(payload)}")
    expires = None
    raw = payload.get("expirationTime")
    if raw:
        expires = parse_timestamp_ms_or_iso(raw)
    return AccessToken(access, md or access, expires)


def request_access_token(
    credentials: TradovateCredentials, timeout: float = 20.0
) -> AccessToken:
    url = credentials.rest_base + AUTH_ENDPOINT
    body = json.dumps(credentials.auth_payload()).encode()
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:  # pragma: no cover - network
        raise TradovateError(f"auth failed with HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:  # pragma: no cover - network
        raise TradovateError(f"cannot reach Tradovate: {exc.reason}") from exc
    return parse_auth_response(payload)


# ------------------------------------------------------------- frame parsing
def parse_timestamp_ms_or_iso(value) -> datetime:
    """Tradovate mixes epoch milliseconds and ISO-8601 in different fields."""
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value) / 1000.0, tz=timezone.utc)
    text = str(value).strip()
    if text.isdigit():
        return datetime.fromtimestamp(int(text) / 1000.0, tz=timezone.utc)
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def decode_frame(frame: str) -> list[dict]:
    """Decode one socket frame into JSON messages.

    Tradovate speaks a SockJS-style framing: ``o`` open, ``h`` heartbeat,
    ``a[...]`` a batch of messages, ``c[...]`` close.
    """
    if not frame:
        return []
    kind, _, rest = frame[0], frame[1:2], frame[1:]
    if kind in ("o", "h"):
        return []
    if kind == "c":
        raise TradovateError(f"socket closed by Tradovate: {rest}")
    if kind != "a":
        return []
    try:
        messages = json.loads(rest)
    except json.JSONDecodeError as exc:
        raise TradovateError(f"cannot decode frame: {frame[:120]}") from exc
    return [m for m in messages if isinstance(m, dict)]


def bars_from_message(message: dict, tf_minutes: int = 1) -> list[Candle]:
    """Pull chart bars out of one decoded message.

    Handles both the event shape (``{"e": "chart", "d": {"charts": [...]}}``)
    and a plain response body carrying ``bars``.
    """
    data = message.get("d", message)
    if not isinstance(data, dict):
        return []
    charts = data.get("charts")
    if charts is None:
        charts = [data] if "bars" in data else []
    out: list[Candle] = []
    for chart in charts:
        if not isinstance(chart, dict):
            continue
        for bar in chart.get("bars") or []:
            candle = bar_to_candle(bar, tf_minutes)
            if candle is not None:
                out.append(candle)
    out.sort(key=lambda c: c.ts)
    return out


def bar_to_candle(bar: dict, tf_minutes: int = 1) -> Candle | None:
    try:
        ts = parse_timestamp_ms_or_iso(bar["timestamp"])
        high = float(bar["high"])
        low = float(bar["low"])
        volume = float(bar.get("upVolume", 0) or 0) + float(bar.get("downVolume", 0) or 0)
        return Candle(ts, float(bar["open"]), high, low, float(bar["close"]), volume, tf_minutes)
    except (KeyError, TypeError, ValueError):
        return None


@dataclass
class BarAssembler:
    """Turns a stream of bar updates into *closed* candles.

    A live feed keeps resending the bar that is still forming.  A bar is only
    handed on once a bar with a later timestamp shows up, which is exactly the
    guarantee the engine needs.
    """

    tf_minutes: int = 1
    _open: Candle | None = field(default=None, init=False)
    _last_emitted: datetime | None = field(default=None, init=False)

    def push(self, candle: Candle) -> list[Candle]:
        out: list[Candle] = []
        if self._last_emitted is not None and candle.ts <= self._last_emitted:
            return out                      # replay of something already handled
        if self._open is None:
            self._open = candle
            return out
        if candle.ts > self._open.ts:
            out.append(self._open)
            self._last_emitted = self._open.ts
            self._open = candle
        else:
            self._open = candle             # same bar, newer snapshot
        return out

    def push_many(self, candles: Sequence[Candle]) -> list[Candle]:
        out: list[Candle] = []
        for candle in sorted(candles, key=lambda c: c.ts):
            out.extend(self.push(candle))
        return out

    @property
    def forming(self) -> Candle | None:
        return self._open


def build_request(endpoint: str, request_id: int, query: str = "", body: str = "") -> str:
    """Tradovate frames a request as endpoint/id/query/body separated by \\n."""
    return f"{endpoint}\n{request_id}\n{query}\n{body}"


def chart_subscription_body(symbol: str, tf_minutes: int = 1, history: int = 60) -> str:
    return json.dumps(
        {
            "symbol": symbol,
            "chartDescription": {
                "underlyingType": "MinuteBar",
                "elementSize": tf_minutes,
                "elementSizeUnit": "UnderlyingUnits",
                "withHistogram": False,
            },
            "timeRange": {"asMuchAsElements": history},
        }
    )


# ---------------------------------------------------------------- live feed
@dataclass
class TradovateFeed:
    """Closed 1-minute candles from Tradovate's market data socket.

    ``symbol`` is a Tradovate contract symbol such as ``ESH5`` or ``NQM5`` -
    a front-month contract, not the continuous ``ES1!`` that TradingView uses.
    """

    symbol: str
    tf_minutes: int = 1
    credentials: TradovateCredentials | None = None
    token: AccessToken | None = None
    history: int = 60
    heartbeat_seconds: float = 2.5
    reconnect_seconds: float = 5.0
    max_reconnects: int = 30
    name: str = "tradovate"

    def _connect(self):
        try:
            from websocket import create_connection  # type: ignore
        except ModuleNotFoundError as exc:
            raise TradovateError(
                "the Tradovate feed needs the websocket-client package: "
                "pip install websocket-client"
            ) from exc
        return create_connection(MD_SOCKET, timeout=self.heartbeat_seconds * 2)

    def _token(self) -> AccessToken:
        if self.token is not None and not self.token.expired:
            return self.token
        credentials = self.credentials or TradovateCredentials.from_env()
        self.token = request_access_token(credentials)
        return self.token

    def stream(self) -> Iterator[Candle]:
        assembler = BarAssembler(self.tf_minutes)
        attempts = 0
        while attempts <= self.max_reconnects:
            try:
                yield from self._session(assembler)
                attempts = 0
            except TradovateError:
                raise
            except Exception as exc:  # noqa: BLE001 - any socket error is retryable
                attempts += 1
                if attempts > self.max_reconnects:
                    raise TradovateError(f"giving up after {attempts} reconnects: {exc}") from exc
                print(f"[tradovate] {exc} - reconnecting in {self.reconnect_seconds:g}s", flush=True)
                time.sleep(self.reconnect_seconds)

    def _session(self, assembler: BarAssembler) -> Iterator[Candle]:
        token = self._token()
        socket = self._connect()
        try:
            socket.send(build_request(AUTHORIZE_ENDPOINT, 1, body=token.md_access_token))
            socket.send(
                build_request(
                    CHART_ENDPOINT,
                    2,
                    body=chart_subscription_body(self.symbol, self.tf_minutes, self.history),
                )
            )
            last_beat = time.monotonic()
            while True:
                if time.monotonic() - last_beat >= self.heartbeat_seconds:
                    socket.send("[]")          # keepalive
                    last_beat = time.monotonic()
                try:
                    frame = socket.recv()
                except Exception:              # noqa: BLE001 - recv timeout is normal
                    continue
                if isinstance(frame, bytes):
                    frame = frame.decode("utf-8", "replace")
                for message in decode_frame(frame):
                    for candle in assembler.push_many(
                        bars_from_message(message, self.tf_minutes)
                    ):
                        yield candle
        finally:
            try:
                socket.close()
            except Exception:  # noqa: BLE001 - best effort
                pass
