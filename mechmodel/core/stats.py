"""Small rolling statistics helpers (stdlib only)."""

from __future__ import annotations

from dataclasses import dataclass, field

from .candles import Candle


@dataclass
class RollingATR:
    """Wilder-style ATR over closed candles of a single timeframe."""

    period: int = 14
    value: float | None = field(default=None, init=False)
    _prev_close: float | None = field(default=None, init=False)
    _seed: list[float] = field(default_factory=list, init=False)

    def push(self, candle: Candle) -> float | None:
        tr = candle.high - candle.low
        if self._prev_close is not None:
            tr = max(tr, abs(candle.high - self._prev_close), abs(candle.low - self._prev_close))
        self._prev_close = candle.close
        if self.value is None:
            self._seed.append(tr)
            if len(self._seed) >= self.period:
                self.value = sum(self._seed) / len(self._seed)
                self._seed.clear()
        else:
            self.value = (self.value * (self.period - 1) + tr) / self.period
        return self.value

    def get(self, fallback: float = 0.0) -> float:
        return self.value if self.value is not None else fallback
