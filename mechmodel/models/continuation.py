"""Continuation Model - internal liquidity -> external liquidity.

1. price rips toward an external level without a deep retracement
2. it retraces into a 5m/15m FVG created *inside* that move
3. an internal swing forms and is swept
4. a 1-3m FVG inverts -> entry
5. target is the external level from step 1 (not an internal gap)
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Sequence

from ..core.structure import find_impulse
from .base import BaseDetector, Candidate, MarketContext, SetupState, SweepInfo


class ContinuationDetector(BaseDetector):
    name = "continuation"

    def __init__(self, config) -> None:
        super().__init__(config)
        self._seen_legs: list[tuple[str, datetime, datetime]] = []

    def _entry_timeframes(self) -> Sequence[int]:
        return self.config.continuation_entry_tfs

    # -- step 1 ------------------------------------------------------------
    def _arm(self, ctx: MarketContext) -> None:
        cfg = self.config
        if cfg.impulse_tf not in ctx.closed:
            return  # only evaluate when an impulse-timeframe candle closes
        history = ctx.history.get(cfg.impulse_tf, [])
        if len(history) < 6:
            return
        atr = ctx.atr_of(cfg.impulse_tf)
        if atr <= 0:
            return
        window = history[-cfg.impulse_lookback :]
        min_size = cfg.min_impulse_atr * atr

        for leg_dir in ("up", "down"):
            leg = find_impulse(
                window,
                leg_dir,  # type: ignore[arg-type]
                min_size=min_size,
                max_retrace=cfg.max_impulse_retrace,
            )
            if leg is None:
                continue
            direction = leg.trade_direction
            # the same rip extends bar by bar - refresh the live candidate
            # instead of arming a new one for every closed impulse candle
            existing = self._find_for_leg(leg)
            if existing is not None:
                existing.leg = leg
                existing.meta["pending_gaps"] = self._legs_gaps(ctx, leg.start_ts, direction)
                existing.deadline = max(
                    existing.deadline,
                    ctx.ts + timedelta(minutes=cfg.max_wait_retrace_minutes),
                )
                continue
            key = (leg.direction, leg.start_ts, leg.end_ts)
            if any(k[0] == leg.direction and k[1] == leg.start_ts for k in self._seen_legs):
                continue
            if not self._room_for_candidate():
                continue
            target_level = ctx.book.best_by_priority(
                ctx.candle.close, direction, min_distance=atr * 0.5
            )
            if target_level is None:
                continue
            gaps = self._legs_gaps(ctx, leg.start_ts, direction)
            if not gaps:
                continue
            self._seen_legs.append(key)
            if len(self._seen_legs) > 200:
                del self._seen_legs[:-200]
            candidate = Candidate(
                model=self.name,
                direction=direction,
                state=SetupState.WAITING_FOR_RETRACE,
                created_ts=ctx.ts,
                updated_ts=ctx.ts,
                deadline=ctx.ts + timedelta(minutes=cfg.max_wait_retrace_minutes),
                target_level=target_level,
                leg=leg,
            )
            candidate.meta["pending_gaps"] = gaps
            candidate.note(
                ctx.ts,
                f"step 1: {leg.direction} rip {leg.size:g} pts "
                f"(retrace {leg.retrace_ratio:.0%}) toward {target_level.label} @ "
                f"{target_level.price:g}",
            )
            self.candidates.append(candidate)

    def _find_for_leg(self, leg) -> Candidate | None:
        for candidate in self.candidates:
            if (
                candidate.alive
                and candidate.state is SetupState.WAITING_FOR_RETRACE
                and candidate.leg is not None
                and candidate.leg.direction == leg.direction
                and candidate.leg.start_ts == leg.start_ts
            ):
                return candidate
        return None

    def _legs_gaps(self, ctx: MarketContext, since: datetime, direction: str) -> list:
        """Unfilled 5m/15m gaps created inside the impulse leg."""
        wanted = "bullish" if direction == "long" else "bearish"
        gaps = []
        for tf in self.config.retrace_fvg_tfs:
            tracker = ctx.fvg_trackers.get(tf)
            if tracker is None:
                continue
            for state in tracker.active(direction=wanted, since=since):  # type: ignore[arg-type]
                if state.is_unfilled(max_fill=0.5):
                    gaps.append(state)
        gaps.sort(key=lambda s: (-s.fvg.tf_minutes, -s.fvg.confirmed_ts.timestamp()))
        return gaps[:6]

    # -- step 2 ------------------------------------------------------------
    def _track_retrace(self, candidate: Candidate, ctx: MarketContext) -> None:
        cfg = self.config
        candle = ctx.candle
        for state in candidate.meta.get("pending_gaps", []):
            gap = state.fvg
            if state.inverted or state.mitigated:
                continue
            if not candle.touches(gap.bottom, gap.top):
                continue
            candidate.retrace_fvg = state
            candidate.meta["retrace_ts"] = candle.ts
            candidate.note(
                ctx.ts,
                f"step 2: retrace into {gap.timeframe} {gap.direction} FVG "
                f"[{gap.bottom:g}, {gap.top:g}]",
            )
            # the retrace into the gap is the same kind of liquidity grab the
            # Mech Model gets from tagging an external level
            tag_is_sweep = cfg.sweep_mode in ("level_tag", "either")
            if tag_is_sweep:
                extreme = candle.low if candidate.direction == "long" else candle.high
                candidate.sweep = SweepInfo(None, candle.ts, extreme)
                candidate.note(ctx.ts, "step 3: the retrace into the gap is the liquidity grab")
            candidate.transition(
                ctx.ts,
                SetupState.WAITING_FOR_IFVG if tag_is_sweep else SetupState.WAITING_FOR_SWEEP,
                ctx.ts
                + timedelta(
                    minutes=cfg.max_wait_sweep_minutes
                    + (cfg.max_wait_ifvg_minutes if tag_is_sweep else 0)
                ),
            )
            return

    def _sweep_window_start(self, candidate: Candidate) -> datetime:
        return candidate.meta.get("retrace_ts", candidate.created_ts)

    # -- invalidation -------------------------------------------------------
    def _pre_entry_invalid(self, candidate: Candidate, ctx: MarketContext) -> str | None:
        level = candidate.target_level
        if level is not None and level.touched_ts is not None:
            return "external target reached before entry"
        state = candidate.retrace_fvg
        if state is not None and state.inverted:
            if candidate.state is SetupState.WAITING_FOR_SWEEP:
                # price retraced past this gap before the sweep - the next gap
                # down the leg is still a valid step-2 destination
                return self._rearm_retrace(candidate, ctx)
            return "retrace FVG inverted against the setup"
        if candidate.state is SetupState.WAITING_FOR_RETRACE:
            gaps = candidate.meta.get("pending_gaps", [])
            if gaps and all(g.inverted or g.mitigated for g in gaps):
                return "all retrace FVGs consumed"
        return None

    def _rearm_retrace(self, candidate: Candidate, ctx: MarketContext) -> str | None:
        """Move the setup down to the next unbroken FVG of the same leg."""
        remaining = [
            g
            for g in candidate.meta.get("pending_gaps", [])
            if not g.inverted and not g.mitigated
        ]
        if not remaining:
            return "all retrace FVGs consumed"
        candidate.retrace_fvg = None
        candidate.watched_swings.clear()
        candidate.sweep = None
        candidate.note(ctx.ts, "retrace FVG broken - waiting for the next gap in the leg")
        candidate.state = SetupState.WAITING_FOR_RETRACE
        candidate.deadline = max(
            candidate.deadline,
            ctx.ts + timedelta(minutes=self.config.max_wait_retrace_minutes),
        )
        self._track_retrace(candidate, ctx)
        return None

    # -- step 5 ------------------------------------------------------------
    def _resolve_target(
        self, candidate: Candidate, ctx: MarketContext, entry: float, risk: float
    ) -> tuple[float, str] | None:
        level = candidate.target_level
        if level is None:
            return None
        return level.target_price(), f"external {level.label}"
