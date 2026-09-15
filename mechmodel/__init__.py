"""Mech Model & Continuation Model signal analyser for ES / NQ futures.

Signals only - this package never places an order.

Quick start::

    from datetime import datetime, timezone
    from mechmodel import Engine, EngineConfig, load_csv

    engine = Engine(EngineConfig.for_instrument("ES"))
    for signal in engine.run(load_csv("es_1m.csv", tz="America/Chicago")):
        print(signal.describe())
"""

from .backtest import BacktestReport, Trade, run_backtest, simulate_trade
from .config import EngineConfig, load_config, save_config
from .core.bias import BiasEngine, BiasReading
from .core.candles import Candle, Resampler, format_timeframe, parse_timeframe, resample
from .core.fvg import FVG, FVGState, FVGTracker, detect_fvgs, is_fvg_unfilled
from .core.keylevels import KeyLevel, KeyLevelDetector
from .core.liquidity import LiquidityBook, LiquidityLevel
from .core.sessions import DEFAULT_SESSIONS, DailyTracker, SessionDef, SessionTracker
from .core.structure import ImpulseLeg, find_impulse
from .core.swings import SwingPoint, SwingTracker, detect_swing_points
from .data import CsvCandleSource, load_csv, synthetic_series, write_csv_candles
from .engine import Engine
from .live import LiveRunner, PollingCsvFeed, ReplayFeed
from .models import (
    ContinuationDetector,
    FourStepDetector,
    MechDetector,
    SetupState,
    Signal,
)
from .pine import render_signal_overlay
from .sweep import SweepReport, parse_grid, run_sweep

__version__ = "1.0.0"

__all__ = [
    "BacktestReport",
    "BiasEngine",
    "BiasReading",
    "Candle",
    "ContinuationDetector",
    "CsvCandleSource",
    "DEFAULT_SESSIONS",
    "DailyTracker",
    "Engine",
    "EngineConfig",
    "FVG",
    "FVGState",
    "FVGTracker",
    "FourStepDetector",
    "ImpulseLeg",
    "KeyLevel",
    "KeyLevelDetector",
    "LiquidityBook",
    "LiquidityLevel",
    "LiveRunner",
    "MechDetector",
    "PollingCsvFeed",
    "ReplayFeed",
    "Resampler",
    "SessionDef",
    "SessionTracker",
    "SetupState",
    "Signal",
    "SweepReport",
    "SwingPoint",
    "SwingTracker",
    "Trade",
    "__version__",
    "detect_fvgs",
    "detect_swing_points",
    "find_impulse",
    "format_timeframe",
    "is_fvg_unfilled",
    "load_config",
    "load_csv",
    "parse_grid",
    "parse_timeframe",
    "render_signal_overlay",
    "resample",
    "run_backtest",
    "run_sweep",
    "save_config",
    "simulate_trade",
    "synthetic_series",
    "write_csv_candles",
]
