# Utseendevurdering

Lokal nettapp som vurderer utseende fra bilder. Du laster opp ett bilde rett forfra og gjerne ett i
profil, og Claude gir score fra 1 til 10 med detaljert begrunnelse for ansiktsstruktur, hår, skjegg,
hud, stil og holdning, pluss sterke og svake punkter med trygge tips.

Du kan lagre vurderinger av flere personer og sammenligne dem side om side i fanen **Sammenlign**.

Appen er laget for bilder av voksne (18 år og eldre). Den er en modells subjektive vurdering, ikke en
objektiv måling.

## Kom i gang

Krever Python 3.10 eller nyere og en API-nøkkel fra Anthropic.

### Enklest: startfilen

Startfilen lager Python-miljø, installerer det appen trenger, hjelper deg med API-nøkkelen og
åpner nettleseren.

- **Windows:** dobbeltklikk `start.bat`. (Ikke testet på Windows ennå.)
- **Mac/Linux:** åpne Terminal, skriv `bash ` (med mellomrom), dra `start.sh` inn i vinduet og trykk
  Enter. Har du hentet koden med `git clone`, kan du også kjøre `./start.sh`.

Første gang åpnes filen `.env`. Lim inn API-nøkkelen etter `ANTHROPIC_API_KEY=`, lagre, og kjør
startfilen på nytt.

### Manuelt

```bash
cd utseende-app
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env             # Windows: copy .env.example .env
# Åpne .env og lim inn nøkkelen din i ANTHROPIC_API_KEY

python app.py
```

Åpne deretter <http://127.0.0.1:5000> i nettleseren.

## Innstillinger (`.env`)

| Variabel | Betydning |
| --- | --- |
| `ANTHROPIC_API_KEY` | API-nøkkelen din. Påkrevd. |
| `MODEL` | Modellen som brukes. Standard: `claude-sonnet-5-5`. |
| `PORT` | Valgfri. Standard: `5000`. |

`.env` ligger i `.gitignore` og blir ikke committet. Del aldri nøkkelen.

## Slik fungerer vurderingen

- Alle scorer går fra 1 til 10 med én desimal. **5,0 er gjennomsnittet.** Systemprompten har faste
  definisjoner og kalibreringsankere, slik at samme kriterier gjelder for alle bilder.
- **Ansiktsstruktur** (kjevelinje, kinnbein, hake, symmetri, proporsjoner, øyeområde) får hver sin
  delscore. **Øvrige kategorier** er hår, skjegg, hud, stil/klær og holdning.
- Hver delscore har en detaljert begrunnelse på 3–5 setninger: hva som er synlig, hvorfor det gir
  scoren, hva som trekker opp og ned, og hvor sikker vurderingen er.
- **Totalscoren regnes ut i backend**, ikke av Claude: ansiktsstruktur teller 60 % og øvrige
  kategorier 40 %, med lik vekt innen hver gruppe. Vektene står øverst i `vurdering.py`
  (`VEKT_ANSIKT`, `VEKT_KATEGORIER`).
- Hår, stil og holdning kan få `null` hvis bildet ikke viser nok (for eksempel lue eller tett
  utsnitt). De vises som «Ikke vurderbar» og teller ikke i snittet.
- Claude kan avvise bilder uten synlig ansikt, bilder som er for uskarpe eller mørke, bilder som ser
  ut til å vise noen under 18, og bilder av to tydelig forskjellige personer. Du får da en ryddig
  melding.
- Svake punkter får én tipslinje, og tipsene holder seg til trygge temaer: fettprosent, hår, skjegg,
  hud, stil og holdning.
- Modellen godtar ikke egen `temperature`, så samme bilde kan få små avvik mellom to kjøringer.
  Scorene er sammenlignbare mellom personer fordi kriteriene er faste, men vær forsiktig med å
  tolke forskjeller på noen tideler.

## Sammenligning av personer

1. Gjør en vurdering. Under resultatet skriver du et navn og trykker **Lagre til sammenligning**.
2. Gjenta for flere personer. Fanen **Sammenlign (n)** viser alle lagrede personer side om side, med
   høyeste totalscore til venstre og høyeste score i hver rad uthevet. «Åpne» viser hele den lagrede
   vurderingen igjen, og «Fjern» sletter én person. «Fjern alle» tømmer alt.
3. Vurderinger gjort **uten profilbilde** er merket, fordi kjevelinje, hake og proporsjoner er mer
   usikre uten profil. Sammenlign dem med forsiktighet mot vurderinger med profil.

Det som lagres er scorene og tekstene fra vurderingen og navnet du skrev, aldri bildene. Dataene
ligger i nettleserens lokale lagring (`localStorage`) på denne maskinen og sendes ingen steder. De er
knyttet til adressen og porten appen kjører på, så de er borte hvis du bytter `PORT` eller nettleser,
eller tømmer nettleserdata. Du kan lagre maks 30 personer.

## Personvern

- Bildene lagres **ikke** på disk eller i database. Serveren leser dem i minnet og sender dem videre
  til Claude API. Flask er satt opp slik at store opplastinger heller ikke havner i midlertidige
  filer (se `MinneRequest` i `app.py`).
- Bildene skaleres ned til maks 1600 px og kodes om til JPEG i nettleseren før sending. Det fjerner
  også EXIF-data som posisjon.
- Bildene sendes til Anthropic for analyse. Se Anthropics vilkår for hvordan de behandles.
- Appen lytter bare på `127.0.0.1`, så den er ikke tilgjengelig fra andre maskiner.

## Grenser og feilhåndtering

- Filtyper: jpg, png og webp. Nettleseren sjekker type og størrelse (maks 15 MB før nedskalering),
  og serveren sjekker typen på selve filinnholdet og at hvert bilde er under 5 MB.
- Ryddige norske feilmeldinger vises for blant annet: feil filtype, for stor fil, manglende
  API-nøkkel, avvist nøkkel, rate limit, nettverksfeil, tidsavbrudd, ugyldig JSON fra Claude og at
  Claude ikke vil vurdere bildet. Appen krasjer ikke.
- Svar fra Claude tvinges til gyldig JSON med structured outputs, og valideres i tillegg i backend
  (alle felt finnes, scorer holdes mellom 1 og 10 og avrundes til én desimal).
- Én vurdering kan ta opptil ett minutt fordi begrunnelsene er grundige.

## Tester

```bash
pip install -r requirements-dev.txt
pytest
```

Testene bruker en falsk Claude-klient og gjør ingen ekte API-kall. De dekker validering, vektet
totalscore, feilveier og at opplastinger ikke havner på disk. De dekker backend. Frontend
(opplasting, visning og sammenligning) har ingen automatiske tester i repoet.

## Filer

```
app.py             Flask-ruter og opplasting i minnet
vurdering.py       systemprompt, JSON-skjema, Claude-kall, validering og totalscore
bilder.py          lesing og validering av opplastede bilder
feil.py            feiltype med melding som kan vises til brukeren
templates/         index.html
static/            style.css og JavaScript-moduler:
                     app.js         innsending, lasteindikator, faner
                     opplasting.js  dra-og-slipp, validering og nedskalering av bilder
                     visning.js     resultatkortene
                     sammenlign.js  sammenligningstabellen
                     lagring.js     lagring av vurderinger i nettleseren
                     felles.js      felles konstanter og hjelpere
tests/             pytest-tester
```
