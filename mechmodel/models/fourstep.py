"""The four-step model.

    1. higher timeframe bias + draw on liquidity   (core/bias.py)
    2. a valid key level                           (core/keylevels.py)
    3. the highest timeframe IFVG inside the manipulation leg
    4. entry on that close, stop at the leg extreme, low-hanging-fruit target

The part that is easy to get wrong is step 3: only gaps formed **inside the
manipulation leg** count, and of those, the highest timeframe wins. Gaps above
or below the leg are irrelevant no matter how clean they look.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Sequence

from ..core.candles import format_timeframe
from ..core.keylevels import KeyLevel
from .base import BaseDetector, Candidate, MarketContext, SetupState, Signal, SweepInfo


@dataclass
class Leg:
    """The swing-to-swing move that hit the key level."""

    start_ts: datetime
    start_price: float     # the swing the leg came from
    extreme: float         # the low (long) or high (short) it reached
    extreme_ts: datetime

    def update(self, candle, direction: str) -> None:
        if direction == "long":
            if candle.low < self.extreme:
                self.extreme, self.extreme_ts = candle.low, candle.ts
        else:
            if candle.high > self.extreme:
                self.extreme, self.extreme_ts = candle.high, candle.ts

    def to_dict(self) -> dict:
        return {
            "start_ts": self.start_ts.isoformat(),
            "start_price": self.start_price,
            "extreme": self.extreme,
        }


class FourStepDetector(BaseDetector):
    name = "model"

    def _entry_timeframes(self) -> Sequence[int]:
        return sorted(self.config.entry_tfs, reverse=True)

    # -- step 1 + 2 --------------------------------------------------------
    def _arm(self, ctx: MarketContext) -> None:
        cfg = self.config
        bias = ctx.bias
        for level in ctx.key_levels_tapped:
            direction = level.trade_direction
            if cfg.require_bias and not (bias and bias.allows(direction)):
                continue
            if any(
                c.meta.get("key_level") is not None
                and c.meta["key_level"].id == level.id
                for c in self.candidates
            ):
                continue
            if not self._room_for_candidate():
                break
            leg = self._leg_for(ctx, direction)
            if leg is None:
                continue
            smt = self._fresh_smt(ctx, direction)
            if cfg.require_smt and smt is None:
                continue
            candidate = Candidate(
                model=self.name,
                direction=direction,
                state=SetupState.WAITING_FOR_IFVG,
                created_ts=ctx.ts,
                updated_ts=ctx.ts,
                deadline=ctx.ts + timedelta(minutes=cfg.max_wait_ifvg_minutes),
            )
            candidate.meta["key_level"] = level
            candidate.meta["leg"] = leg
            candidate.sweep = SweepInfo(None, ctx.candle.ts, leg.extreme)
            candidate.note(
                ctx.ts,
                f"step 1: bias {bias.direction if bias else 'n/a'}"
                + (f" -> {bias.dol_label} @ {bias.dol:g}" if bias and bias.dol else ""),
            )
            candidate.note(
                ctx.ts,
                f"step 2: tapped {level.label} [{level.bottom:g}, {level.top:g}] "
                f"({level.source})",
            )
            if smt is not None:
                candidate.meta["smt"] = smt
                candidate.note(ctx.ts, f"confluence: {smt.label}")
            self.candidates.append(candidate)

    def _fresh_smt(self, ctx: MarketContext, direction: str):
        """An SMT reading only counts if it is recent and points our way."""
        smt = ctx.smt
        if smt is None:
            return None
        wanted = "bullish" if direction == "long" else "bearish"
        if smt.direction != wanted:
            return None
        age = ctx.ts - smt.ts
        if age.total_seconds() > self.config.smt_valid_bars * self.config.base_tf * 60:
            return None
        return smt

    def _leg_for(self, ctx: MarketContext, direction: str) -> Leg | None:
        """The manipulation leg: the swing the move into the level came from."""
        tf = max(self._entry_timeframes())
        tracker = ctx.swing_trackers.get(tf) or ctx.swing_trackers.get(self.config.sweep_tf)
        if tracker is None:
            return None
        want = "high" if direction == "long" else "low"
        for swing in reversed(tracker.swings[-40:]):
            if swing.kind != want:
                continue
            if swing.confirmed_ts > ctx.ts:
                continue
            extreme = ctx.candle.low if direction == "long" else ctx.candle.high
            return Leg(swing.ts, swing.price, extreme, ctx.candle.ts)
        return None

    # -- step 3 ------------------------------------------------------------
    def _track_ifvg(self, candidate: Candidate, ctx: MarketContext) -> Signal | None:
        """Only gaps inside the leg count, and the highest timeframe wins."""
        cfg = self.config
        leg: Leg = candidate.meta["leg"]
        leg.update(ctx.candle, candidate.direction)
        if candidate.sweep is not None:
            candidate.sweep.extreme = leg.extreme

        # a long needs a bearish gap (made on the way down) to invert bullish
        wanted = "bearish" if candidate.direction == "long" else "bullish"
        chosen_tf = self._highest_tf_in_leg(ctx, wanted, leg.start_ts)
        if chosen_tf is None:
            return None
        candidate.meta["entry_tf"] = chosen_tf

        for event in ctx.fvg_events.get(chosen_tf, ()):
            if event.kind != "inversion":
                continue
            gap = event.fvg
            if gap.direction != wanted or gap.confirmed_ts < leg.start_ts:
                continue
            if cfg.trade_sessions and not set(cfg.trade_sessions) & set(ctx.active_sessions):
                self._expire(candidate, ctx, "outside the trading window")
                return None
            candidate.note(
                ctx.ts,
                f"step 3: {format_timeframe(chosen_tf)} IFVG - the highest timeframe "
                f"gap inside the leg",
            )
            return self._build_signal(candidate, ctx, chosen_tf, event.state, event.candle)
        return None

    def _highest_tf_in_leg(self, ctx: MarketContext, wanted: str, since: datetime) -> int | None:
        for tf in self._entry_timeframes():
            tracker = ctx.fvg_trackers.get(tf)
            if tracker is None:
                continue
            for state in tracker.states:
                gap = state.fvg
                if (
                    gap.direction == wanted
                    and gap.confirmed_ts >= since
                    and not state.mitigated
                ):
                    return tf
        return None

    # -- step 4 ------------------------------------------------------------
    def _stop_price(self, candidate: Candidate, gap) -> float:
        """The swing low/high of the manipulation leg, plus a buffer."""
        leg: Leg = candidate.meta["leg"]
        buffer = self.config.stop_buffer
        if candidate.direction == "long":
            return min(leg.extreme, gap.bottom) - buffer
        return max(leg.extreme, gap.top) + buffer

    def _resolve_target(
        self, candidate: Candidate, ctx: MarketContext, entry: float, risk: float
    ) -> tuple[float, str] | None:
        """Low-hanging fruit: the obvious high or low, capped at max_rr."""
        cfg = self.config
        want = "high" if candidate.direction == "long" else "low"
        floor = risk * cfg.min_rr
        ceiling = risk * cfg.max_rr
        best: float | None = None
        label = ""
        for tf in cfg.target_tfs:
            tracker = ctx.swing_trackers.get(tf)
            if tracker is None:
                continue
            for swing in reversed(tracker.swings[-40:]):
                if swing.kind != want:
                    continue
                distance = (
                    swing.price - entry if candidate.direction == "long" else entry - swing.price
                )
                if distance < floor:
                    continue
                if best is None or distance < abs(best - entry):
                    best = swing.price
                    label = f"{swing.timeframe} swing {swing.kind}"
            if best is not None:
                break
        if best is None:
            capped = entry + ceiling if candidate.direction == "long" else entry - ceiling
            return capped, f"{cfg.max_rr:g}R (no obvious swing)"
        distance = abs(best - entry)
        if distance > ceiling:
            capped = entry + ceiling if candidate.direction == "long" else entry - ceiling
            return capped, f"capped at {cfg.max_rr:g}R ({label} was further)"
        return best, label
