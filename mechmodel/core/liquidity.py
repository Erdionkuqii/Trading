"""External liquidity levels and hit detection (step 1 of both models).

Priority order comes straight from the spec:

1. 15m (or higher) unfilled FVG   - highest priority, used most of the time
2. 1H swing high/low
3. 4H swing high/low
4. Session high/low (London, Asia, NY AM)
5. Previous day's high/low

A level is *external liquidity* only while it is untouched.  Once price trades
into it the level is consumed and removed from the book - that touch is what
arms a Mech setup, and it is also what makes the level unusable as a
Continuation target.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from .candles import Candle, format_timeframe
from .fvg import FVGState

Side = Literal["resistance", "support"]

#: kind -> priority (lower number = higher priority)
DEFAULT_PRIORITY: dict[str, int] = {
    "fvg_htf": 1,
    "swing_1h": 2,
    "swing_4h": 3,
    "session": 4,
    "prev_day": 5,
}

_ids = itertools.count(1)


@dataclass
class LiquidityLevel:
    """One resting pool of external liquidity."""

    kind: str
    side: Side
    price: float                       # the price that counts as "hit"
    created_ts: datetime
    label: str = ""
    zone: tuple[float, float] | None = None   # (bottom, top) for FVG levels
    tf_minutes: int = 0
    priority: int = 9
    meta: dict = field(default_factory=dict)
    touched_ts: datetime | None = None
    id: int = field(default_factory=lambda: next(_ids))

    @property
    def bias(self) -> Literal["short", "long"]:
        """Trade direction a reaction from this level implies."""
        return "short" if self.side == "resistance" else "long"

    @property
    def active(self) -> bool:
        return self.touched_ts is None

    def is_hit_by(self, candle: Candle) -> bool:
        if candle.close_ts <= self.created_ts:
            return False
        if self.side == "resistance":
            return candle.high >= self.price
        return candle.low <= self.price

    def target_price(self) -> float:
        """Conservative price to use when this level is a take-profit target."""
        if self.zone is None:
            return self.price
        bottom, top = self.zone
        return top if self.side == "support" else bottom

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "side": self.side,
            "price": self.price,
            "label": self.label or self.kind,
            "timeframe": format_timeframe(self.tf_minutes) if self.tf_minutes else "",
            "created_ts": self.created_ts.isoformat(),
            "priority": self.priority,
        }


@dataclass(frozen=True, slots=True)
class LevelHit:
    level: LiquidityLevel
    candle: Candle

    @property
    def bias(self) -> Literal["short", "long"]:
        return self.level.bias


@dataclass
class LiquidityBook:
    """Registry of untouched external levels, ordered by priority."""

    max_age: timedelta = timedelta(days=3)
    max_levels: int = 400
    priority: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_PRIORITY))
    levels: list[LiquidityLevel] = field(default_factory=list, init=False)
    consumed: list[LiquidityLevel] = field(default_factory=list, init=False)

    # -- construction -----------------------------------------------------
    def add(self, level: LiquidityLevel, reference_price: float | None = None) -> LiquidityLevel | None:
        """Register a level.  Levels already on the wrong side of price are dropped."""
        if reference_price is not None:
            if level.side == "resistance" and level.price <= reference_price:
                return None
            if level.side == "support" and level.price >= reference_price:
                return None
        level.priority = self.priority.get(level.kind, level.priority)
        if any(
            other.kind == level.kind
            and other.side == level.side
            and abs(other.price - level.price) < 1e-9
            for other in self.levels
        ):
            return None
        self.levels.append(level)
        if len(self.levels) > self.max_levels:
            self.levels.sort(key=lambda lv: lv.created_ts)
            del self.levels[: len(self.levels) - self.max_levels]
        return level

    def add_fvg(self, state: FVGState, reference_price: float | None = None) -> LiquidityLevel | None:
        """A 15m+ unfilled FVG - the highest-priority external level."""
        fvg = state.fvg
        side: Side = "support" if fvg.direction == "bullish" else "resistance"
        level = LiquidityLevel(
            kind="fvg_htf",
            side=side,
            price=fvg.proximal,
            created_ts=fvg.confirmed_ts,
            label=f"{fvg.timeframe} {fvg.direction} FVG",
            zone=(fvg.bottom, fvg.top),
            tf_minutes=fvg.tf_minutes,
            meta={"fvg_id": fvg.id},
        )
        return self.add(level, reference_price)

    def add_swing(self, swing, reference_price: float | None = None) -> LiquidityLevel | None:
        kind = "swing_1h" if swing.tf_minutes == 60 else "swing_4h" if swing.tf_minutes == 240 else "swing_htf"
        side: Side = "resistance" if swing.kind == "high" else "support"
        level = LiquidityLevel(
            kind=kind,
            side=side,
            price=swing.price,
            created_ts=swing.confirmed_ts,
            label=f"{swing.timeframe} swing {swing.kind}",
            tf_minutes=swing.tf_minutes,
        )
        return self.add(level, reference_price)

    def add_session(self, session_range, reference_price: float | None = None) -> list[LiquidityLevel]:
        out = []
        for side, price, tag in (
            ("resistance", session_range.high, "high"),
            ("support", session_range.low, "low"),
        ):
            level = LiquidityLevel(
                kind="session",
                side=side,  # type: ignore[arg-type]
                price=price,
                created_ts=session_range.end,
                label=f"{session_range.name} {tag}",
                meta={"session": session_range.name},
            )
            added = self.add(level, reference_price)
            if added:
                out.append(added)
        return out

    def add_day(self, day_range, reference_price: float | None = None) -> list[LiquidityLevel]:
        out = []
        for side, price, tag in (
            ("resistance", day_range.high, "high"),
            ("support", day_range.low, "low"),
        ):
            level = LiquidityLevel(
                kind="prev_day",
                side=side,  # type: ignore[arg-type]
                price=price,
                created_ts=day_range.end,
                label=f"prev day {tag}",
            )
            added = self.add(level, reference_price)
            if added:
                out.append(added)
        return out

    # -- runtime ----------------------------------------------------------
    def check_hits(self, candle: Candle, consume: bool = True) -> list[LevelHit]:
        """Levels touched by ``candle``, best priority first."""
        hits: list[LevelHit] = []
        for level in list(self.levels):
            if level.is_hit_by(candle):
                level.touched_ts = candle.ts
                hits.append(LevelHit(level, candle))
                if consume:
                    self.levels.remove(level)
                    self.consumed.append(level)
        hits.sort(key=lambda h: (h.level.priority, -h.level.tf_minutes))
        if len(self.consumed) > self.max_levels:
            del self.consumed[: len(self.consumed) - self.max_levels]
        return hits

    def expire(self, now: datetime) -> None:
        cutoff = now - self.max_age
        self.levels = [lv for lv in self.levels if lv.created_ts >= cutoff]

    def untouched(self, side: Side | None = None) -> list[LiquidityLevel]:
        out = [lv for lv in self.levels if lv.active]
        if side is not None:
            out = [lv for lv in out if lv.side == side]
        return sorted(out, key=lambda lv: (lv.priority, -lv.tf_minutes))

    def nearest(
        self,
        price: float,
        direction: Literal["long", "short"],
        min_distance: float = 0.0,
    ) -> LiquidityLevel | None:
        """Nearest untouched level in the trade direction - Continuation target."""
        side: Side = "resistance" if direction == "long" else "support"
        best, best_dist = None, float("inf")
        for level in self.untouched(side):
            dist = (level.price - price) if direction == "long" else (price - level.price)
            if dist < min_distance or dist <= 0:
                continue
            if dist < best_dist:
                best, best_dist = level, dist
        return best

    def best_by_priority(
        self,
        price: float,
        direction: Literal["long", "short"],
        min_distance: float = 0.0,
        max_distance: float | None = None,
    ) -> LiquidityLevel | None:
        """Highest-priority untouched level ahead of price (ties -> nearest)."""
        side: Side = "resistance" if direction == "long" else "support"
        candidates = []
        for level in self.untouched(side):
            dist = (level.price - price) if direction == "long" else (price - level.price)
            if dist < min_distance or dist <= 0:
                continue
            if max_distance is not None and dist > max_distance:
                continue
            candidates.append((level.priority, dist, level))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[0], item[1]))
        return candidates[0][2]
