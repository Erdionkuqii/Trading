@echo off
rem Starter utseende-appen: lager miljo, installerer, sjekker nokkelen og apner nettleseren.
cd /d "%~dp0"

set PY=
where py >nul 2>nul && set PY=py
if not defined PY where python >nul 2>nul && set PY=python
if not defined PY goto mangler_python

if not exist .venv\Scripts\python.exe (
  echo Lager Python-miljo, bare forste gang ...
  %PY% -m venv .venv
  if errorlevel 1 goto feil
)
call .venv\Scripts\activate.bat

echo Installerer det appen trenger ...
pip install -q -r requirements.txt
if errorlevel 1 goto feil

if not exist .env copy .env.example .env >nul

findstr /c:"lim-inn" .env >nul
if not errorlevel 1 goto mangler_nokkel

echo Starter appen. Nettleseren apnes av seg selv. Lukk dette vinduet for a stoppe.
python app.py
pause
exit /b 0

:mangler_python
echo Python mangler. Installer det fra https://www.python.org/downloads/
echo Husk a huke av for "Add python.exe to PATH" under installasjonen. Prov igjen etterpa.
pause
exit /b 1

:mangler_nokkel
echo.
echo Du ma legge inn API-nokkelen din forst.
echo Filen .env apnes na i Notisblokk. Bytt ut teksten etter ANTHROPIC_API_KEY=
echo med nokkelen din, lagre, lukk Notisblokk og dobbeltklikk start.bat pa nytt.
notepad .env
pause
exit /b 0

:feil
echo Noe gikk galt under installasjonen. Se meldingen over.
pause
exit /b 1
