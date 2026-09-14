"""Candle sources: CSV files, a synthetic generator, and the live feed protocol."""

from .base import CandleSource, LiveFeed
from .csv_source import (
    CsvCandleSource,
    append_csv_candle,
    load_csv,
    read_csv_candles,
    write_csv_candles,
)
from .synthetic import synthetic_series

__all__ = [
    "CandleSource",
    "append_csv_candle",
    "CsvCandleSource",
    "LiveFeed",
    "load_csv",
    "read_csv_candles",
    "synthetic_series",
    "write_csv_candles",
]
