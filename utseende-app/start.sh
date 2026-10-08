#!/usr/bin/env bash
# Starter utseende-appen: lager miljø, installerer, sjekker nøkkelen og åpner nettleseren.
cd "$(dirname "$0")" || exit 1

PY=$(command -v python3 || command -v python)
if [ -z "$PY" ]; then
  echo "Python mangler. Installer det fra https://www.python.org/downloads/ og prøv igjen."
  exit 1
fi

if [ ! -d .venv ]; then
  echo "Lager Python-miljø (bare første gang) ..."
  "$PY" -m venv .venv || exit 1
fi
. .venv/bin/activate

echo "Installerer det appen trenger ..."
pip install -q -r requirements.txt || exit 1

if [ ! -f .env ]; then
  cp .env.example .env
fi

if grep -q "lim-inn" .env; then
  echo
  echo "Du må legge inn API-nøkkelen din først:"
  echo "  1. Åpne filen .env i mappen utseende-app (den åpnes nå, hvis mulig)."
  echo "  2. Bytt ut teksten etter ANTHROPIC_API_KEY= med nøkkelen din, og lagre."
  echo "  3. Kjør denne startfilen på nytt."
  open -e .env 2>/dev/null || xdg-open .env 2>/dev/null
  exit 0
fi

echo "Starter appen. Nettleseren åpnes av seg selv. Trykk Ctrl+C her for å stoppe."
python app.py
