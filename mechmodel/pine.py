"""Render detected signals as a Pine Script overlay for TradingView.

The live indicator in ``tradingview/mech_model.pine`` re-implements the models
inside TradingView.  This module does something different and complementary: it
bakes the signals *this* Python engine found into a tiny Pine script, so you can
drop them on a TradingView chart and check every entry, stop and target against
the real candles.  That is the fastest way to sanity-check a backtest, and to
see whether the Pine port and the Python engine agree.

Signals are encoded as one semicolon-separated string constant, which keeps the
script small and avoids Pine's argument-count limits on array literals.
"""

from __future__ import annotations

from typing import Iterable, Sequence

from .core.candles import format_timeframe
from .models import Signal

MAX_SIGNALS = 500  # Pine caps labels/lines per script


def _encode(signals: Sequence[Signal]) -> str:
    rows = []
    for signal in signals:
        rows.append(
            ",".join(
                (
                    str(int(signal.ts.timestamp() * 1000)),
                    "1" if signal.direction == "long" else "-1",
                    f"{signal.entry:g}",
                    f"{signal.stop:g}",
                    f"{signal.target:g}",
                    signal.model,
                    format_timeframe(signal.entry_tf),
                )
            )
        )
    return ";".join(rows)


def render_signal_overlay(
    signals: Iterable[Signal],
    title: str = "MechModel signals (exported)",
    instrument: str = "",
    note: str = "",
) -> str:
    """Return a standalone Pine v5 indicator that plots ``signals``."""
    ordered = sorted(signals, key=lambda s: s.ts)
    if len(ordered) > MAX_SIGNALS:
        ordered = ordered[-MAX_SIGNALS:]
        note = (note + " " if note else "") + f"(newest {MAX_SIGNALS} signals only)"
    payload = _encode(ordered)
    header_note = f"//  {note}\n" if note else ""
    return f'''//@version=5
// =============================================================================
//  {title}
//  {len(ordered)} signal(s){f" for {instrument}" if instrument else ""}, exported from the Python engine.
{header_note}//
//  Paste into the TradingView Pine Editor and add it to the SAME symbol and
//  timeframe you ran the analysis on.  Each marker shows entry, stop and
//  target exactly as the engine computed them.
// =============================================================================
indicator("{title}", overlay = true, max_labels_count = 500, max_lines_count = 500)

showLines = input.bool(true, "Draw stop / target lines")
lineBars  = input.int(30, "Line length (bars)", minval = 1)

data = "{payload}"

var array<int>    sTime  = array.new<int>()
var array<int>    sDir   = array.new<int>()
var array<float>  sEntry = array.new<float>()
var array<float>  sStop  = array.new<float>()
var array<float>  sTgt   = array.new<float>()
var array<string> sModel = array.new<string>()
var array<string> sTf    = array.new<string>()
var int cursor = 0

if barstate.isfirst and str.length(data) > 0
    array<string> rows = str.split(data, ";")
    for i = 0 to array.size(rows) - 1
        array<string> f = str.split(array.get(rows, i), ",")
        if array.size(f) == 7
            array.push(sTime,  int(str.tonumber(array.get(f, 0))))
            array.push(sDir,   int(str.tonumber(array.get(f, 1))))
            array.push(sEntry, str.tonumber(array.get(f, 2)))
            array.push(sStop,  str.tonumber(array.get(f, 3)))
            array.push(sTgt,   str.tonumber(array.get(f, 4)))
            array.push(sModel, array.get(f, 5))
            array.push(sTf,    array.get(f, 6))

bool isLong  = false
bool isShort = false

if barstate.isconfirmed
    // signals are sorted, so one moving cursor is enough
    while cursor < array.size(sTime) and array.get(sTime, cursor) < time
        cursor += 1
    while cursor < array.size(sTime) and array.get(sTime, cursor) < time_close
        int    dir   = array.get(sDir, cursor)
        float  entry = array.get(sEntry, cursor)
        float  stop  = array.get(sStop, cursor)
        float  tgt   = array.get(sTgt, cursor)
        string model = array.get(sModel, cursor)
        float  risk  = math.abs(entry - stop)
        float  rr    = risk > 0 ? math.abs(tgt - entry) / risk : 0
        isLong  := isLong  or dir > 0
        isShort := isShort or dir < 0
        label.new(bar_index, dir > 0 ? low : high,
             model + (dir > 0 ? "  LONG" : "  SHORT") +
             "\\nE  " + str.tostring(entry, format.mintick) +
             "\\nSL " + str.tostring(stop, format.mintick) +
             "\\nTP " + str.tostring(tgt, format.mintick) +
             "\\nRR " + str.tostring(rr, "#.##") +
             "  (" + array.get(sTf, cursor) + " IFVG)",
             style = dir > 0 ? label.style_label_up : label.style_label_down,
             color = dir > 0 ? color.new(color.teal, 15) : color.new(color.red, 15),
             textcolor = color.white, size = size.small)
        if showLines
            line.new(bar_index, entry, bar_index + lineBars, entry, color = color.gray)
            line.new(bar_index, stop,  bar_index + lineBars, stop,
                 color = color.red,  style = line.style_dashed)
            line.new(bar_index, tgt,   bar_index + lineBars, tgt,
                 color = color.teal, style = line.style_dashed)
        cursor += 1

plotshape(isLong,  title = "Long",  style = shape.triangleup,
     location = location.belowbar, color = color.teal, size = size.tiny)
plotshape(isShort, title = "Short", style = shape.triangledown,
     location = location.abovebar, color = color.red, size = size.tiny)
'''
