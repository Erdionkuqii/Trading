# data/

Put your 1-minute OHLCV CSV files here.  Expected columns (header names are
matched case-insensitively, aliases in parentheses):

    timestamp (time/date/datetime), open (o), high (h), low (l), close (c), volume (v)

Timestamps may be ISO-8601 (`2024-01-02T14:30:00Z`), `YYYY-MM-DD HH:MM:SS`, or
epoch seconds/milliseconds.  Naive timestamps are read in the timezone given by
`--tz` (CME exports are usually `America/Chicago`), then stored as UTC.

Generate a synthetic file to try the tool without a data vendor:

    python -m mechmodel gen-sample --out data/sample_es_1m.csv --days 20

CSV files in this directory are git-ignored.
