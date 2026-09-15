"""Step 1 - higher timeframe bias and draw on liquidity.

Two questions decide the day:

1. Which fair value gaps are we respecting, and which are we disrespecting?
   Bullish means bullish gaps hold (price taps them and leaves) while bearish
   gaps get closed through. Bearish is the mirror.
2. Which swing high or low are we moving towards? That is the draw on
   liquidity.

Nothing else is traded: no bias, no trade.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal, Sequence

from .candles import format_timeframe
from .fvg import FVGTracker
from .swings import SwingTracker

Direction = Literal["bullish", "bearish", "neutral"]

#: how much each timeframe's vote counts - the daily carries the narrative
DEFAULT_WEIGHTS: dict[int, float] = {1440: 3.0, 240: 2.0, 60: 1.0, 15: 0.5}


@dataclass
class TimeframeVote:
    tf_minutes: int
    bull: float = 0.0
    bear: float = 0.0
    respected: int = 0
    disrespected: int = 0

    @property
    def timeframe(self) -> str:
        return format_timeframe(self.tf_minutes)

    @property
    def lean(self) -> Direction:
        if self.bull > self.bear:
            return "bullish"
        if self.bear > self.bull:
            return "bearish"
        return "neutral"

    def to_dict(self) -> dict:
        return {
            "timeframe": self.timeframe,
            "bull": self.bull,
            "bear": self.bear,
            "lean": self.lean,
        }


@dataclass
class BiasReading:
    """The answer to both questions, as of one bar."""

    direction: Direction
    bull: float
    bear: float
    votes: dict[int, TimeframeVote] = field(default_factory=dict)
    dol: float | None = None
    dol_label: str = ""

    @property
    def margin(self) -> float:
        return abs(self.bull - self.bear)

    @property
    def trade_direction(self) -> Literal["long", "short"] | None:
        if self.direction == "bullish":
            return "long"
        if self.direction == "bearish":
            return "short"
        return None

    def allows(self, direction: Literal["long", "short"]) -> bool:
        return self.trade_direction == direction

    def to_dict(self) -> dict:
        return {
            "direction": self.direction,
            "bull": round(self.bull, 2),
            "bear": round(self.bear, 2),
            "dol": self.dol,
            "dol_label": self.dol_label,
            "votes": [v.to_dict() for v in self.votes.values()],
        }

    def describe(self) -> str:
        parts = [f"{v.timeframe}:{v.lean[:4]}" for v in self.votes.values()]
        dol = f" -> {self.dol_label} @ {self.dol:g}" if self.dol is not None else ""
        return f"{self.direction} ({' '.join(parts)}){dol}"


@dataclass
class BiasEngine:
    """Scores the two questions from the gap and swing trackers."""

    timeframes: Sequence[int] = (1440, 240, 60)
    weights: dict[int, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    #: only gaps this recent count toward the read
    lookback: timedelta = timedelta(days=10)
    #: how many gaps per timeframe, newest first
    max_gaps: int = 8
    #: the winning side must lead by this much, else neutral
    min_margin: float = 1.0

    def read(
        self,
        now: datetime,
        price: float,
        fvg_trackers: dict[int, FVGTracker],
        swing_trackers: dict[int, SwingTracker],
    ) -> BiasReading:
        cutoff = now - self.lookback
        votes: dict[int, TimeframeVote] = {}
        bull_total = 0.0
        bear_total = 0.0

        for tf in self.timeframes:
            tracker = fvg_trackers.get(tf)
            if tracker is None:
                continue
            weight = self.weights.get(tf, 1.0)
            vote = TimeframeVote(tf)
            recent = [s for s in tracker.states if s.fvg.confirmed_ts >= cutoff]
            for state in recent[-self.max_gaps :]:
                if state.inverted:
                    # closed through -> that polarity is being disrespected
                    vote.disrespected += 1
                    if state.fvg.direction == "bullish":
                        vote.bear += weight
                    else:
                        vote.bull += weight
                elif state.first_touch_ts is not None:
                    # tapped and left -> that polarity is being respected
                    vote.respected += 1
                    if state.fvg.direction == "bullish":
                        vote.bull += weight
                    else:
                        vote.bear += weight
            votes[tf] = vote
            bull_total += vote.bull
            bear_total += vote.bear

        direction: Direction = "neutral"
        if bull_total - bear_total >= self.min_margin:
            direction = "bullish"
        elif bear_total - bull_total >= self.min_margin:
            direction = "bearish"

        dol, label = self._draw_on_liquidity(direction, price, swing_trackers)
        return BiasReading(direction, bull_total, bear_total, votes, dol, label)

    def _draw_on_liquidity(
        self,
        direction: Direction,
        price: float,
        swing_trackers: dict[int, SwingTracker],
    ) -> tuple[float | None, str]:
        """The next obvious swing the market is moving towards."""
        if direction == "neutral":
            return None, ""
        want = "high" if direction == "bullish" else "low"
        best: float | None = None
        label = ""
        for tf in sorted(self.timeframes, reverse=True):
            tracker = swing_trackers.get(tf)
            if tracker is None:
                continue
            for swing in reversed(tracker.swings[-40:]):
                if swing.kind != want:
                    continue
                ahead = swing.price > price if want == "high" else swing.price < price
                if not ahead:
                    continue
                # nearest one still ahead of price wins
                if best is None or (
                    swing.price < best if want == "high" else swing.price > best
                ):
                    best = swing.price
                    label = f"{swing.timeframe} swing {swing.kind}"
            if best is not None:
                return best, label
        return None, ""
