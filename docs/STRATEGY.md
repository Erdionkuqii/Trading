# The model, as I read it from the video

This is the spec the code is built to. Correct anything that is wrong here and
the code follows.

## Step 1 — HTF bias and draw on liquidity

Timeframes: **Daily, 4H, 1H** (15m only to double-check near the open).

Two questions:

1. **Which FVGs are we respecting vs disrespecting?**
   * bullish = respecting bullish FVGs (price taps them and leaves),
     disrespecting bearish FVGs (price closes through them)
   * bearish = the mirror
2. **Which swing high or low are we going towards?** That is the draw on
   liquidity (DOL) for the day.

Trades are only taken in the direction of that bias. No bias, no trade.

## Step 2 — a valid key level

Timeframes: **3m, 5m, 15m, 30m, 1H, 4H**, always with the HTF narrative.
Two or three levels, not twenty. Three kinds:

### a. Fair value gap
* an **unmitigated** FVG, or
* the **intermediate low** (bullish) / **intermediate high** (bearish) resting
  inside a gap that has already been traded into. The gap itself is spent; the
  level is that internal low/high, and it only becomes valid **once it is
  swept**.

### b. CISD — change in state of delivery
* bullish: a body close **above** the opening price of the candle or series of
  **down-close** candles that hit a FVG or an intermediate low
* bearish: a body close **below** the opening price of the series of
  **up-close** candles that hit a FVG or an intermediate high

Strongest when it sits on a FVG. Can stand alone.

### c. Rejection block
* bullish: the **wick** of a candle that traded into a FVG / intermediate low
* bearish: the wick of a candle that traded into a FVG / intermediate high
* draw the wick as a zone, and mark its 50% — price often takes the midpoint

## Step 3 — IFVG confirmation

Timeframes: **1m, 2m, 3m, 4m, 5m** (30s only for experienced discretion).

* The **manipulation leg** is the swing-to-swing move that hit the key level:
  swing high → swing low for a bullish setup, swing low → swing high for a
  bearish one.
* Look **only at gaps formed inside that leg**. Gaps above or below the leg are
  irrelevant — this is the most common mistake.
* Take the **highest timeframe gap that exists inside the leg** and wait for a
  body close through it on that timeframe. That close is the confirmation.

## Confluence — SMT divergence

At a key level, one instrument takes the liquidity and the other does not:

* **bullish SMT** — the chart symbol sweeps a swing low while the correlated
  one holds above its matching low
* **bearish SMT** — the chart symbol sweeps a swing high while the correlated
  one fails to make a higher high

ES against NQ. It is confluence, not a trigger: shown and logged whenever it is
present, and it can be made mandatory (`require_smt` / *Require SMT at the key
level*).

## Killzones

Drawn as ranges, because the range itself gets referenced — "NY retraced into
the London killzone range". New York time:

| Killzone | Window |
|---|---|
| Asia | 20:00–00:00 |
| London open | 02:00–05:00 |
| New York | 07:00–10:00 |
| London close | 10:00–12:00 |

Midnight open is drawn as a dotted line, reset each New York day.

## Step 4 — execution and risk

* **Entry**: market on the body close of the IFVG. If risk is bad, a limit at
  the IFVG or at the CISD instead.
* **Stop**: usually the swing low/high of the manipulation leg. Sometimes the
  body, the gap edge, or an order block.
* **Target**: low-hanging fruit — the most obvious high/low on the lower
  timeframe in the direction of the draw. **1:1 to 1:3 R**, not 1:10.
* **Break even**: often at the manipulation leg's opposite swing.
* **Window**: 09:30–11:00 New York only.
* **Limits**: one to two trades a day. One win, done. Two losses, done.

## Context levels seen in the chart example

Previous daily high/low, daily candle wick grades (0.25 / 0.5 / 0.75 of the
wick), old daily highs/lows as objectives. Order blocks are deliberately left
out. The wick grades are not built yet.

## What this replaces

The previous build looked for external liquidity → sweep → IFVG with no bias
filter, no key-level types, and an IFVG search that was not restricted to the
manipulation leg. Those three are the substantive differences.
