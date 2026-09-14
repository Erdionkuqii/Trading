# Live-oppsett

Kort runbook for å få varsler på Discord/Telegram fra en maskin som står på.

## 1. Installer

```bash
git clone <repo> /opt/mechmodel && cd /opt/mechmodel
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/pip install websocket-client     # kun for Tradovate-feeden
```

## 2. Legg inn hemmeligheter

```bash
cp deploy/env.example deploy/.env
chmod 600 deploy/.env      # filen inneholder passord - ikke commit den
$EDITOR deploy/.env
```

## 3. Sjekk feeden før du stoler på varslene

```bash
set -a && source deploy/.env && set +a
python -m mechmodel feed --source tradovate --symbol "$TRADOVATE_SYMBOL" \
    --dry-run --max-candles 5
```

Sammenlign de fem barene mot charten din. Stemmer ikke tidsstempler eller
priser, er det feeden som må rettes først — alt annet bygger på den.

## 4. Tørrkjør modellene på historikk

```bash
python -m mechmodel backtest --csv data/es_1m.csv --json report.json
python -m mechmodel sweep    --csv data/es_1m.csv --grid min_gap_ticks=1,2,4
```

## 5. Start tjenesten

```bash
sudo cp deploy/mechmodel-live.service /etc/systemd/system/
sudo mkdir -p /var/log/mechmodel && sudo chown trading /var/log/mechmodel
sudo systemctl daemon-reload && sudo systemctl enable --now mechmodel-live
journalctl -u mechmodel-live -f
```

## Rulle kontrakt

Tradovate bruker frontmåned-symboler (ESH5, ESM5, ESU5, ESZ5). Ved rullering:
oppdater `TRADOVATE_SYMBOL` i `.env` og `systemctl restart mechmodel-live`.

## Varmstart

Motoren trenger historikk før den ser eksterne nivåer. Enten gir du feeden
`--history 400` (ber Tradovate om flere barer ved oppkobling), eller du kjører
`live --warmup-csv data/es_1m_history.csv` med en fil som dekker minst et par
døgn.
