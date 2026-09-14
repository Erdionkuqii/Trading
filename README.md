# Mech Model & Continuation Model — signalanalyse for ES/NQ

Python-verktøy som leser candle-data for ES/NQ futures og varsler når et **Mech
Model**- eller **Continuation Model**-oppsett (PB Trading / Patty & Blake)
trigger. Verktøyet gir **kun signaler** — det legger aldri inn ordre, og har
ingen kobling mot megler.

Kjernen bruker bare Python-standardbiblioteket (3.11+). Ingen pandas, numpy
eller nettverkskall. PyYAML er valgfritt (kun for YAML-config).

```bash
python -m mechmodel demo                       # syntetiske data, full backtest-rapport
python -m mechmodel scan     --csv data/es_1m.csv --tz America/Chicago
python -m mechmodel backtest --csv data/es_1m.csv --json report.json
python -m mechmodel levels   --csv data/es_1m.csv      # ekstern likviditet + aktive oppsett
python -m mechmodel live     --csv data/es_1m_live.csv --notify discord:<webhook>
```

---

## Innhold

1. [Modellene steg for steg](#modellene-steg-for-steg)
2. [Arkitektur](#arkitektur)
3. [Kom i gang](#kom-i-gang)
4. [CLI-kommandoer](#cli-kommandoer)
5. [Konfigurasjon](#konfigurasjon)
6. [Python-API](#python-api)
7. [Datakilder](#datakilder)
8. [Varslingskanaler](#varslingskanaler)
9. [Svar på de åpne spørsmålene](#svar-på-de-åpne-spørsmålene)
10. [Tester](#tester)
11. [Begrensninger](#begrensninger)

---

## Modellene steg for steg

Begge modellene ender i samme to steg — **intern sweep** etterfulgt av
**IFVG-entry** — så den delen er felles kode (`models/base.py`).

### Mech Model (ekstern → intern likviditet)

| Steg | Hva som kreves | Hvor det er implementert |
|---|---|---|
| 1 | Pris treffer et eksternt likviditetsnivå | `core/liquidity.py`, `MechDetector._arm` |
| 2 | Ny intern swing dannes på entry-TF og blir sveipet | `BaseDetector._track_sweep` |
| 3 | FVG på 5 min eller lavere inverterer (høyeste gyldige TF vinner) | `BaseDetector._track_ifvg` |
| 4 | Stop over/under sweep-benet og/eller FVG-sonen | `BaseDetector._stop_price` |
| 5 | Target = nærmeste ufylte 5m/15m FVG, ellers fast 1:1 | `MechDetector._resolve_target` |

Tilstandsmaskin:
`WAITING_FOR_EXTERNAL_HIT → WAITING_FOR_SWEEP → WAITING_FOR_IFVG → SIGNAL_TRIGGERED`

### Continuation Model (intern → ekstern likviditet)

| Steg | Hva som kreves | Hvor det er implementert |
|---|---|---|
| 1 | Rip mot et eksternt nivå uten stor retracement | `core/structure.py:find_impulse` |
| 2 | Retrace inn i en 5m/15m FVG dannet *inne i* bevegelsen | `ContinuationDetector._track_retrace` |
| 3 | Intern swing dannes og sveipes | felles `_track_sweep` |
| 4 | IFVG på 1–3 min | felles `_track_ifvg` |
| 5 | Target = det eksterne nivået fra steg 1 (ikke en intern FVG) | `ContinuationDetector._resolve_target` |

Tilstandsmaskin:
`WAITING_FOR_RIP → WAITING_FOR_RETRACE → WAITING_FOR_SWEEP → WAITING_FOR_IFVG → SIGNAL_TRIGGERED`

### Definisjoner som brukes

* **Swing high/low** — wicken er høyere/lavere enn de to nærmeste candlene
  (1-venstre/1-høyre fraktal, konfigurerbart via `swing_left`/`swing_right`).
  En swing blir først *bekreftet* når candlen etter har lukket — ingen
  look-ahead, verken i backtest eller live.
* **FVG** — bullish når `high(c1) < low(c3)`, bearish når `low(c1) > high(c3)`.
  `min_gap_ticks` filtrerer bort støy-gap.
* **Unfilled** — prisen har ikke handlet tilbake i sonen siden den ble dannet.
  Delvis fylling spores som `filled_fraction` (0.0–1.0).
* **IFVG** — prisen **lukker** på andre siden av gapet; sonen snur polaritet.
  En wick gjennom gapet er ikke nok (testet i `tests/test_fvg.py`).
* **Sweep** — manipulasjonsbenet tar alltid likviditet på motsatt side av
  tradet: short ⇒ swing **high** sveipes, long ⇒ swing **low** sveipes.

### Ekstern likviditet — prioritert rekkefølge

| Prioritet | Nivå | Config-felt |
|---|---|---|
| 1 | 15m+ ufylt FVG | `external_fvg_tfs` |
| 2 | 1H swing high/low | `structure_tfs` |
| 3 | 4H swing high/low | `structure_tfs` |
| 4 | Session high/low (London, Asia, NY AM) | `sessions` |
| 5 | Forrige dags high/low | `day_boundary` |

Et nivå er ekstern likviditet bare så lenge det er *urørt*. Første treff
konsumerer nivået — det er treffet som armer et Mech-oppsett, og det er også
grunnen til at nivået ikke lenger kan brukes som Continuation-target.

---

## Arkitektur

```
mechmodel/
├── core/
│   ├── candles.py     Candle, timeframe-parsing, Resampler (1m → 3/5/15m/1H/4H)
│   ├── swings.py      fraktal-deteksjon, batch + streaming, sweep-sjekk
│   ├── fvg.py         FVG-deteksjon, fyllingsgrad, mitigering, inversjon (IFVG)
│   ├── sessions.py    session-vinduer med DST, CME-døgn (18:00 New York)
│   ├── structure.py   impuls/rip-deteksjon for Continuation steg 1
│   ├── liquidity.py   nivåbok med prioritet, treff-deteksjon og konsumering
│   └── stats.py       rullerende ATR
├── models/
│   ├── base.py        felles tilstandsmaskin: sweep → IFVG → signal
│   ├── mech.py        Mech Model (steg 1 + target-regel)
│   └── continuation.py Continuation Model (rip, retrace, target-regel)
├── engine.py          multi-timeframe-motor som binder alt sammen
├── backtest.py        simulering, R-statistikk og rapport
├── live.py            replay- og CSV-polling-feed + LiveRunner
├── notify/            console, fil, desktop, Discord, Telegram
├── data/              CSV-lesing/skriving, syntetisk generator
├── config.py          EngineConfig (alle terskler samlet ett sted)
└── cli.py             kommandolinje
```

**Ingen look-ahead.** Motoren mates med lukkede 1-minutts candles. En høyere
timeframe blir synlig nøyaktig når dens siste basecandle lukker — et 15m-gap
som lukker 09:15 er tilgjengelig 09:15, ikke 09:14 og ikke 09:16. Testen
`test_higher_timeframes_appear_only_when_they_close` fastholder dette, og
`test_streaming_matches_batch` viser at candle-for-candle gir identiske
signaler som en batch-kjøring.

---

## Kom i gang

```bash
git clone <repo> && cd Trading
python -m mechmodel demo --days 20            # ingen datafil nødvendig

# egne data
python -m mechmodel scan --csv data/es_1m.csv --tz America/Chicago --instrument ES
```

CSV-format (kolonnenavn matches case-insensitivt, aliaser i parentes):

```
timestamp (time/date/datetime), open (o), high (h), low (l), close (c), volume (v)
2024-01-02T14:30:00Z,4780.25,4782.00,4779.50,4781.75,1523
```

Tidsstempler kan være ISO-8601, `YYYY-MM-DD HH:MM:SS` eller epoch
(sekunder/millisekunder). Naive tidsstempler tolkes i `--tz` og lagres som UTC.

---

## CLI-kommandoer

| Kommando | Hva den gjør |
|---|---|
| `demo` | Genererer syntetiske data og kjører hele pipelinen |
| `scan` | Lister alle signaler i et datasett (`--json` for maskinlesbart) |
| `backtest` | Scorer hvert signal mot stop/target, skriver rapport |
| `levels` | Viser urørt ekstern likviditet og aktive oppsett akkurat nå |
| `live` | Følger en voksende CSV og varsler ved nye signaler |
| `gen-sample` | Skriver en syntetisk 1m-CSV |
| `config` | Skriver ut / lagrer effektiv konfigurasjon |

Nyttige flagg: `--config fil.json`, `--set key=value` (JSON-verdier),
`--models mech`, `--start/--end`, `--slippage <ticks>`, `--max-hold <min>`.

```bash
# bare Mech, kun signaler i NY AM, 2 ticks slippage
python -m mechmodel backtest --csv data/es_1m.csv \
    --models mech --set 'trade_sessions=["ny_am"]' --slippage 2 --json report.json
```

Backtest-rapporten gir antall signaler, signaler/uke, win rate, forventning i
R, snitt vinner/taper, maks drawdown, samt oppdeling per modell, retning,
entry-timeframe og hvilken type eksternt nivå som armet oppsettet.

---

## Konfigurasjon

Alle terskler ligger i `EngineConfig` (`mechmodel/config.py`). Ferdige filer:
`config/es.json` og `config/nq.json`.

### Timeframes

| Felt | Standard | Betydning |
|---|---|---|
| `base_tf` | `1` | oppløsningen motoren mates med |
| `entry_tfs` | `(5, 3, 1)` | IFVG-søk, høyeste prioritet først (Mech) |
| `continuation_entry_tfs` | `(3, 1)` | samme for Continuation |
| `sweep_tf` | `1` | timeframe interne swings leses på |
| `internal_fvg_tfs` | `(5, 15)` | Mech take profit |
| `external_fvg_tfs` | `(15, 60, 240)` | FVG-er som teller som ekstern likviditet |
| `structure_tfs` | `(60, 240)` | swings som teller som ekstern likviditet |
| `impulse_tf` | `5` | timeframe rip-en måles på |
| `retrace_fvg_tfs` | `(15, 5)` | gap Continuation kan retrace inn i |

### Deteksjon og risiko

| Felt | Standard | Betydning |
|---|---|---|
| `min_gap_ticks` | `1.0` | minste gyldige FVG |
| `stop_buffer_ticks` | `2.0` | ekstra ticks utenfor beskyttet ekstrem |
| `stop_reference` | `"widest"` | `sweep`, `fvg` eller den sikreste av de to |
| `entry_mode` | `"close"` | `close` = lukk på inverteringscandlen, `retest` = vent på retest |
| `require_highest_tf_gap` | `true` | hold igjen et 1m-trigger mens et 5m-gap fortsatt er gyldig |
| `min_rr` | `1.0` | signaler under dette forkastes |
| `fallback_rr` | `1.0` | fast RR når ingen FVG-target finnes |
| `min_stop_ticks` / `max_stop_ticks` | `4` / `200` | fornuftssjekk på risiko |
| `overshoot_atr_mult` | `1.5` | forkast oppsettet når pris aksepterer forbi nivået |

### Timeout og parallellitet

| Felt | Standard | Betydning |
|---|---|---|
| `max_wait_sweep_minutes` | `90` | maks ventetid på sweep |
| `max_wait_ifvg_minutes` | `60` | maks ventetid på inversjon |
| `max_wait_retrace_minutes` | `180` | maks ventetid på retrace (Continuation) |
| `max_active_candidates` | `4` | hvor mange oppsett som kan være aktive samtidig |
| `signal_cooldown_minutes` | `0` | demp gjentatte signaler fra samme modell/retning |
| `allow_opposite_signals` | `true` | tillat long og short samtidig |
| `trade_sessions` | `()` | tom = alltid; ellers f.eks. `["ny_am", "london"]` |

---

## Python-API

```python
from mechmodel import Engine, EngineConfig, load_csv, run_backtest

config = EngineConfig.for_instrument("NQ", min_rr=1.5, signal_cooldown_minutes=15)
candles = load_csv("data/nq_1m.csv", tz="America/Chicago")

# 1) alle signaler
for signal in Engine(config).run(candles):
    print(signal.describe())
    print(signal.to_dict()["context"]["log"])   # full sporlogg for oppsettet

# 2) backtest
report = run_backtest(candles, config, max_hold_minutes=240)
print(report.summary())
print(report.group("session"))

# 3) streaming (live-modus)
engine = Engine(config)
for candle in candles:
    for signal in engine.push(candle):
        ...
print(engine.state_snapshot())     # aktive oppsett + urørt likviditet
```

Byggeklossene kan også brukes alene:

```python
from mechmodel import detect_swing_points, detect_fvgs, is_fvg_unfilled, find_impulse
```

---

## Datakilder

Pakken gjør **ingen nettverkskall**. Kontrakten er CSV inn (eller et hvilket
som helst objekt med `stream()` som gir `Candle`-objekter), slik at valg av
leverandør er frikoblet fra modell-logikken.

Aktuelle kilder for ES/NQ 1-minutts data:

| Kilde | Historikk | Live | Kommentar |
|---|---|---|---|
| Databento (CME MDP3) | ja | ja | tettest på kilden, betalt |
| Interactive Brokers (TWS API) | ~6 mnd på 1m | ja | krever kontodata-abonnement |
| Rithmic / CQG | begrenset | ja | typisk via prop-firma |
| Polygon.io futures | ja | ja | enkelt REST/WebSocket-API |
| TradingView-eksport | ja | nei | greit for backtest |

Adaptermønsteret: la et eget skript skrive lukkede 1m-barer til en CSV, og la
verktøyet følge den:

```bash
python my_databento_feed.py >> data/es_1m_live.csv &
python -m mechmodel live --csv data/es_1m_live.csv --warmup-csv data/es_1m_history.csv \
       --notify discord:<webhook-url> --heartbeat 60
```

Eller implementer `stream()` direkte og send feeden til `LiveRunner.run()`.

---

## Varslingskanaler

| Spec | Eksempel |
|---|---|
| `console` | `--notify console` |
| `file:PATH` | `--notify file:signals.log` (én JSON-linje per signal) |
| `desktop` | `--notify desktop` (notify-send / osascript) |
| `discord:URL` | `--notify discord:https://discord.com/api/webhooks/...` |
| `telegram:TOKEN:CHAT_ID` | `--notify telegram:123:456` |

Flere `--notify` kan kombineres. En kanal som feiler stopper aldri de andre
eller motoren (`MultiNotifier.errors` samler feilene).

---

## Svar på de åpne spørsmålene

**1. Datakilde.** Ikke låst inn. CSV-kontrakten over + `stream()`-protokollen
gjør at leverandøren byttes uten å røre modellene. Syntetisk generator følger
med, slik at alt kan kjøres og testes uten abonnement.

**2. Tidssoner og DST.** Alt regnes internt i UTC. Session-vinduer defineres i
en navngitt IANA-sone (`America/New_York` som standard) og løses opp per
kalenderdag med `zoneinfo`, så DST håndteres automatisk — NY AM ligger
14:30 UTC om vinteren og 13:30 UTC om sommeren. Handelsdøgnet følger CME
(18:00 New York), konfigurerbart via `day_boundary`. Aggregering til 1H/4H er
forankret i samme sone, slik at 4H-barene matcher det du ser i charten.

**3. Hvor mange kandidat-oppsett samtidig.** Styrt av `max_active_candidates`
(standard 4, halvparten per retning), `signal_cooldown_minutes` og
`allow_opposite_signals`. Hvert eksternt nivå gir maksimalt ett Mech-oppsett,
og hver rip gir maksimalt ett Continuation-oppsett (benet oppdateres etter
hvert som det forlenges i stedet for å arme et nytt oppsett per candle).

**4. Varslingskanal.** Discord, Telegram, desktop, fil og konsoll — se over.

---

## Tester

```bash
python -m unittest discover -s tests -t .     # 128 tester, ingen avhengigheter
# eller: pytest
```

Dekker blant annet:

* spec-definisjonene av swing, FVG, unfilled og IFVG, inkludert at en wick
  gjennom et gap *ikke* er en inversjon
* DST-skift for både session-vinduer og 4H-aggregering
* håndskrevne candle-scripts som fører hver modell gjennom alle fem stegene og
  gir nøyaktig ett signal med kjent entry, stop og target
  (`tests/scenarios.py`)
* negative tilfeller: treff uten sweep, sweep uten inversjon, inversjon uten
  sweep, timeout, pris som aksepterer forbi nivået, for stram stop, RR under
  minimum
* at et 1m-trigger holdes igjen mens et gyldig 5m-gap finnes
* backtest-regnestykket, inkludert pessimistisk antakelse når én candle
  inneholder både stop og target

---

## Begrensninger

* **Dette er ikke handelsrådgivning.** Verktøyet varsler; beslutningen er din.
* Backtesten fyller entry på lukk av inverteringscandlen og bruker 1m-barer.
  Når én candle inneholder både stop og target antas stop først — reelle
  utfall kan avvike i begge retninger. Slippage og kommisjon må settes selv
  (`--slippage`).
* Statistikk fra `demo` er basert på syntetiske data og sier **ingenting** om
  reell edge. Kjør på ekte ES/NQ-data før du trekker konklusjoner.
* Modellene ser bare på pris. Nyheter, volum og økonomisk kalender er ikke med.
