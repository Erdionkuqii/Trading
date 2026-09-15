"""Mech Model - external liquidity -> internal liquidity.

1. price hits an external liquidity level (15m+ unfilled FVG, 1H/4H swing,
   session high/low, previous day high/low)
2. liquidity is taken - by the tag of the level itself, by an internal swing
   being swept, or both, depending on ``sweep_mode``
3. a 5m-or-lower FVG inverts -> entry (highest valid timeframe wins)
4. stop beyond the swept leg / the entry gap
5. target the nearest unfilled 5m or 15m FVG, else a fixed 1:1
"""

from __future__ import annotations

from datetime import timedelta

from ..core.candles import format_timeframe
from .base import BaseDetector, Candidate, MarketContext, SetupState, SweepInfo


class MechDetector(BaseDetector):
    name = "mech"

    def _arm(self, ctx: MarketContext) -> None:
        """Step 1: an external level was tagged by this candle."""
        cfg = self.config
        for hit in ctx.hits:
            level = hit.level
            direction = level.bias
            if any(c.level is not None and c.level.id == level.id for c in self.candidates):
                continue
            if not self._room_for_candidate():
                break
            # With sweep_mode "level_tag" or "either" the tag of the level is
            # itself the liquidity grab, so the setup goes straight to watching
            # for the entry gap instead of waiting for a second event.
            tag_is_sweep = cfg.sweep_mode in ("level_tag", "either")
            state = SetupState.WAITING_FOR_IFVG if tag_is_sweep else SetupState.WAITING_FOR_SWEEP
            budget = cfg.max_wait_sweep_minutes + (
                cfg.max_wait_ifvg_minutes if tag_is_sweep else 0
            )
            candidate = Candidate(
                model=self.name,
                direction=direction,
                state=state,
                created_ts=ctx.ts,
                updated_ts=ctx.ts,
                deadline=ctx.ts + timedelta(minutes=budget),
                level=level,
            )
            candidate.note(
                ctx.ts,
                f"step 1: hit {level.label} @ {level.price:g} "
                f"(priority {level.priority}) -> {direction} bias",
            )
            if tag_is_sweep:
                extreme = hit.candle.high if direction == "short" else hit.candle.low
                candidate.sweep = SweepInfo(None, hit.candle.ts, extreme)
                candidate.note(ctx.ts, "step 2: the level tag is the liquidity grab")
            self.candidates.append(candidate)

    def _pre_entry_invalid(self, candidate: Candidate, ctx: MarketContext) -> str | None:
        """Give up when price simply runs through the level."""
        cfg = self.config
        level = candidate.level
        if level is None or cfg.overshoot_atr_mult <= 0:
            return None
        atr = ctx.atr_of(cfg.impulse_tf) or ctx.atr_of(cfg.base_tf)
        if atr <= 0:
            return None
        slack = cfg.overshoot_atr_mult * atr
        close = ctx.candle.close
        if candidate.direction == "short" and close > level.price + slack:
            return f"price accepted above {level.label}"
        if candidate.direction == "long" and close < level.price - slack:
            return f"price accepted below {level.label}"
        return None

    def _resolve_target(
        self, candidate: Candidate, ctx: MarketContext, entry: float, risk: float
    ) -> tuple[float, str] | None:
        """Step 5: nearest unfilled internal FVG, else a fixed RR fallback."""
        cfg = self.config
        side = "above" if candidate.direction == "long" else "below"
        min_distance = risk * cfg.min_rr
        best: tuple[float, float, str] | None = None  # (distance, price, label)
        for tf in cfg.internal_fvg_tfs:
            tracker = ctx.fvg_trackers.get(tf)
            if tracker is None:
                continue
            state = tracker.nearest_unfilled(entry, side, min_distance=min_distance)
            if state is None:
                continue
            price = state.fvg.bottom if side == "above" else state.fvg.top
            distance = abs(price - entry)
            label = f"{format_timeframe(tf)} unfilled {state.fvg.direction} FVG"
            if best is None or distance < best[0]:
                best = (distance, price, label)
        if best is not None:
            return best[1], best[2]
        offset = risk * cfg.fallback_rr
        target = entry + offset if candidate.direction == "long" else entry - offset
        return target, f"fallback {cfg.fallback_rr:g}R"
