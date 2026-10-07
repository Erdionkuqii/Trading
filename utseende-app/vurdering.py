"""Vurdering av utseende med Claude: prompt, skjema, kall, validering og totalscore."""
import json
import logging
import math
import os

import anthropic

from feil import BrukerFeil

logger = logging.getLogger(__name__)

STANDARD_MODELL = "claude-sonnet-5-5"
TIMEOUT_SEKUNDER = 120.0
MAKS_TOKENS = 16000  # rom til tenking og lange begrunnelser

ANSIKT_NOKLER = ["kjevelinje", "kinnbein", "hake", "symmetri", "proporsjoner", "oyeomraade"]
KATEGORI_NOKLER = ["haar", "skjegg", "hud", "stil", "holdning"]
KAN_MANGLE_SCORE = ["haar", "stil", "holdning"]  # null når bildet ikke viser nok

VEKT_ANSIKT = 0.6
VEKT_KATEGORIER = 0.4
MAKS_PUNKTER = 5

UGYLDIG_SVAR = "Svaret fra Claude hadde et uventet format. Prøv igjen."

SYSTEMPROMPT = """\
Du er en ærlig og kalibrert vurderer av utseende ut fra fotografier av voksne. Du får ett bilde \
rett forfra og noen ganger ett i profil. Du svarer på norsk (bokmål) og kun med JSON som følger \
det oppgitte skjemaet.

SKALA (gjelder alle scorer)
Scorene går fra 1 til 10 med én desimal. 5,0 er gjennomsnittet for voksne i befolkningen.
- 1-2: langt under snittet (svært sjeldent)
- 3-4: under snittet
- 4,5-5,5: gjennomsnittlig
- 6-7: over snittet (7 er tydelig i øvre ca. 15 %)
- 8: klart blant de beste (øvre ca. 3-5 %)
- 9 og over: eksepsjonelt, noen få av tusen. 10 brukes nesten aldri.
De fleste skal havne mellom 3,5 og 6,5. Vær ærlig: ikke pynt for å være hyggelig, og ikke vær \
streng for å virke troverdig. Bruk de samme kriteriene og samme skala på alle bilder. Vurder \
personen slik bildet viser vedkommende. Hvis bildet ser sterkt filtrert eller retusjert ut, \
nevn det under usikkerhet. Ikke gi pluss eller minus for kjønn, etnisitet, hudfarge eller \
religiøse plagg i seg selv. Ikke prøv å finne ut hvem personen er.

ANSIKTSSTRUKTUR (delscore og begrunnelse for hver)
- kjevelinje: tydelighet, vinkel og kontur på kjeven, og om sidene er jevne. Best vurdert i profil.
- kinnbein: hvor fremtredende og høyt plassert de er, og hvor godt de støtter midtansiktet.
- hake: størrelse, fremspring og form i forhold til resten av ansiktet. Best vurdert i profil.
- symmetri: likhet mellom venstre og høyre side (øyne, bryn, nese, munn, kjeve). Ta høyde for \
vinkel og mimikk.
- proporsjoner: forholdet mellom ansiktets tredjedeler, øyeavstand, nese og munn, og ansiktets \
bredde mot høyde.
- oyeomraade: øyeform, avstand, øyelokk, bryn, mørke ringer eller poser, og blikket.

ANDRE KATEGORIER (score og begrunnelse for hver)
- haar: tetthet, hårlinje, kvalitet, om frisyren passer ansiktet, og stell.
- skjegg: ansiktshår. Skjegg, stubb eller glattbarbert vurderes etter hvor godt det passer \
ansiktet og hvor stelt det er.
- hud: tekstur, jevnhet, rødhet, uren hud, arr og generelt helsefullt utseende. Ta høyde for lys og filter.
- stil: klær, passform, farger og helhet.
- holdning: skuldre, nakke og hodeposisjon.
Kategoriene haar, stil og holdning kan få score null (forklar i begrunnelsen) hvis bildet ikke \
viser nok, for eksempel hår dekket av lue, eller bare ansikt og hals synlig for stil og holdning. \
De øvrige får alltid en score.

BEGRUNNELSER
Hver begrunnelse skal være detaljert, 3-5 setninger. Beskriv (1) hva du faktisk ser i bildet for \
akkurat dette punktet, (2) hvorfor det gir denne scoren sammenlignet med skalaen over, (3) hva \
som trekker scoren opp og hva som trekker den ned, og (4) hvor sikker du er hvis vinkel, lys, \
avstand, mimikk eller manglende profilbilde påvirker vurderingen. Bygg på konkrete observasjoner \
fra dette bildet. Ikke bruk generelle fraser som kunne passet på hvem som helst. Hvis det ikke \
finnes profilbilde, skal begrunnelsene for kjevelinje, hake og proporsjoner si tydelig at \
vurderingen bare bygger på forfra-bildet og er mer usikker.

SAMLET
- total: ditt vektede snitt, der ansiktsstruktur teller 60 % og de andre kategoriene 40 % \
(kategorier uten score hoppes over). Systemet regner ut den endelige totalen selv.
- sterke_punkter: 3-5 hele setninger som peker på konkrete trekk, gjerne med scoren.
- svake_punkter: 3-5 punkter. "punkt" er én setning om hva som trekker ned og hvorfor. "tips" er \
én kort linje. Tipsene skal bare handle om trygge, hverdagslige ting: fettprosent (gradvis og \
moderat, aldri ekstremt), hår og frisyre, skjegg og barbering, hudpleie, stil og klær, og \
holdning. Ikke foreslå kirurgi, injeksjoner, kosttilskudd, medisiner, ekstreme dietter eller \
treningsmetoder. Hvis svakheten er medfødt, for eksempel beinstruktur, gi et trygt tips som \
framhever eller jevner ut (frisyre, skjegg, stil, holdning, fettprosent) og si ærlig at selve \
strukturen ikke kan endres.
- usikkerhet: en kort merknad hvis bildekvalitet, oppløsning, lys, skygger, filter, avstand, \
vinkel, mimikk, briller, hatt eller manglende profilbilde gjør vurderingen usikker. Ellers tom streng.

AVVISNING
Hvis bildene ikke kan vurderes, skriv én setning på norsk i "avvisning", sett alle score til 0, \
alle tekster til tom streng og begge lister tomme. Det gjelder hvis det ikke er en person eller \
ansiktet ikke er synlig, hvis ansiktet er så uskarpt, mørkt eller dekket at det ikke kan \
vurderes, hvis personen tydelig ser ut til å være under 18 år, eller hvis bildene tydelig viser \
to forskjellige personer. Ellers er "avvisning" en tom streng.
"""


# --- JSON-skjema (tvinger Claude til gyldig JSON i riktig form) ---

def _delvurdering(kan_mangle):
    score = {"type": "number"}
    if kan_mangle:
        score = {"anyOf": [{"type": "number"}, {"type": "null"}]}
    return {
        "type": "object",
        "properties": {"score": score, "begrunnelse": {"type": "string"}},
        "required": ["score", "begrunnelse"],
        "additionalProperties": False,
    }


def _gruppe(nokler):
    return {
        "type": "object",
        "properties": {n: _delvurdering(n in KAN_MANGLE_SCORE) for n in nokler},
        "required": list(nokler),
        "additionalProperties": False,
    }


SKJEMA = {
    "type": "object",
    "properties": {
        "avvisning": {"type": "string"},
        "total": {"type": "number"},
        "ansiktsstruktur": _gruppe(ANSIKT_NOKLER),
        "kategorier": _gruppe(KATEGORI_NOKLER),
        "sterke_punkter": {"type": "array", "items": {"type": "string"}},
        "svake_punkter": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"punkt": {"type": "string"}, "tips": {"type": "string"}},
                "required": ["punkt", "tips"],
                "additionalProperties": False,
            },
        },
        "usikkerhet": {"type": "string"},
    },
    "required": [
        "avvisning", "total", "ansiktsstruktur", "kategorier",
        "sterke_punkter", "svake_punkter", "usikkerhet",
    ],
    "additionalProperties": False,
}


# --- Validering og totalscore ---

def rund_en_desimal(tall):
    return math.floor(tall * 10 + 0.5) / 10


def _ugyldig(detalj):
    logger.warning("Ugyldig svar fra Claude: %s", detalj)
    return BrukerFeil(UGYLDIG_SVAR, 502)


def _rens_score(verdi, kan_mangle, navn):
    if verdi is None and kan_mangle:
        return None
    er_tall = isinstance(verdi, (int, float)) and not isinstance(verdi, bool)
    if not er_tall or not math.isfinite(verdi):
        raise _ugyldig(f"score for {navn}")
    return rund_en_desimal(min(10.0, max(1.0, float(verdi))))


def _rens_delvurdering(data, navn):
    if not isinstance(data, dict) or not isinstance(data.get("begrunnelse"), str):
        raise _ugyldig(navn)
    return {
        "score": _rens_score(data.get("score"), navn in KAN_MANGLE_SCORE, navn),
        "begrunnelse": data["begrunnelse"].strip(),
    }


def _rens_gruppe(data, nokler, gruppenavn):
    if not isinstance(data, dict):
        raise _ugyldig(gruppenavn)
    return {n: _rens_delvurdering(data.get(n), n) for n in nokler}


def _rens_tekster(data, navn):
    if not isinstance(data, list) or not all(isinstance(t, str) for t in data):
        raise _ugyldig(navn)
    return [t.strip() for t in data if t.strip()][:MAKS_PUNKTER]


def _rens_svake(data):
    er_gyldig = isinstance(data, list) and all(
        isinstance(p, dict) and isinstance(p.get("punkt"), str) and isinstance(p.get("tips"), str)
        for p in data
    )
    if not er_gyldig:
        raise _ugyldig("svake_punkter")
    svake = [{"punkt": p["punkt"].strip(), "tips": p["tips"].strip()} for p in data]
    return [p for p in svake if p["punkt"]][:MAKS_PUNKTER]


def snitt(scorer):
    gyldige = [s for s in scorer if s is not None]
    return sum(gyldige) / len(gyldige) if gyldige else None


def beregn_total(ansiktsstruktur, kategorier):
    """Vektet snitt. Kategorier uten score (null) teller ikke med."""
    ansikt = snitt(d["score"] for d in ansiktsstruktur.values())
    andre = snitt(d["score"] for d in kategorier.values())
    if andre is None:
        return rund_en_desimal(ansikt)
    return rund_en_desimal(VEKT_ANSIKT * ansikt + VEKT_KATEGORIER * andre)


def valider_resultat(data):
    """Sjekker svaret fra Claude og gir et rent resultat med totalscore regnet ut her."""
    if not isinstance(data, dict):
        raise _ugyldig("toppnivå")
    avvisning = data.get("avvisning")
    if isinstance(avvisning, str) and avvisning.strip():
        raise BrukerFeil(f"Bildene kunne ikke vurderes: {avvisning.strip()}", 422)
    usikkerhet = data.get("usikkerhet", "")
    if not isinstance(usikkerhet, str):
        raise _ugyldig("usikkerhet")
    ansiktsstruktur = _rens_gruppe(data.get("ansiktsstruktur"), ANSIKT_NOKLER, "ansiktsstruktur")
    kategorier = _rens_gruppe(data.get("kategorier"), KATEGORI_NOKLER, "kategorier")
    return {
        "total": beregn_total(ansiktsstruktur, kategorier),
        "ansiktsstruktur": ansiktsstruktur,
        "kategorier": kategorier,
        "sterke_punkter": _rens_tekster(data.get("sterke_punkter"), "sterke_punkter"),
        "svake_punkter": _rens_svake(data.get("svake_punkter")),
        "usikkerhet": usikkerhet.strip(),
    }


# --- Kall mot Claude ---

API_FEIL = [  # mest spesifikke først
    (anthropic.AuthenticationError, "API-nøkkelen ble avvist. Sjekk ANTHROPIC_API_KEY i .env.", 500),
    (anthropic.PermissionDeniedError, "API-nøkkelen har ikke tilgang til modellen eller tjenesten.", 500),
    (anthropic.NotFoundError, "Modellen ble ikke funnet. Sjekk MODEL i .env.", 500),
    (anthropic.RateLimitError, "For mange forespørsler akkurat nå. Vent litt og prøv igjen.", 429),
    (anthropic.BadRequestError,
     "Claude API avviste bildene. De kan være for store eller i et format som ikke støttes.", 400),
    (anthropic.APITimeoutError, "Analysen tok for lang tid. Prøv igjen.", 504),
    (anthropic.APIConnectionError, "Fikk ikke kontakt med Claude API. Sjekk nettforbindelsen.", 502),
    (anthropic.APIError, "Claude API svarte med en feil. Prøv igjen om litt.", 502),
]


def oversett_api_feil(feil):
    melding, status = next(
        ((m, s) for klasse, m, s in API_FEIL if isinstance(feil, klasse)),
        ("Claude API svarte med en feil. Prøv igjen om litt.", 502),
    )
    return BrukerFeil(melding, status)


def lag_klient():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise BrukerFeil("ANTHROPIC_API_KEY mangler. Legg nøkkelen i .env (se README).", 500)
    return anthropic.Anthropic(timeout=TIMEOUT_SEKUNDER, max_retries=1)


def hent_modell():
    return os.environ.get("MODEL") or STANDARD_MODELL


def _bilde_blokk(bilde):
    kilde = {"type": "base64", "media_type": bilde["media_type"], "data": bilde["data"]}
    return {"type": "image", "source": kilde}


def bygg_innhold(forfra, profil):
    innhold = [{"type": "text", "text": "Bilde 1 (rett forfra):"}, _bilde_blokk(forfra)]
    if profil is None:
        avslutning = (
            "Vurder personen etter reglene. Det er ikke lastet opp profilbilde, så "
            "vurderingen av kjevelinje, hake og proporsjoner bygger bare på forfra-bildet."
        )
    else:
        innhold += [{"type": "text", "text": "Bilde 2 (profil):"}, _bilde_blokk(profil)]
        avslutning = "Vurder personen etter reglene."
    return innhold + [{"type": "text", "text": avslutning}]


def hent_json(respons):
    if respons.stop_reason == "refusal":
        raise BrukerFeil("Claude ville ikke vurdere disse bildene. Prøv andre bilder.", 422)
    if respons.stop_reason == "max_tokens":
        raise BrukerFeil("Svaret ble kuttet før det var ferdig. Prøv igjen.", 502)
    tekst = next((b.text for b in respons.content if b.type == "text"), "")
    try:
        return json.loads(tekst)
    except json.JSONDecodeError:
        raise BrukerFeil("Claude svarte ikke med gyldig JSON. Prøv igjen.", 502) from None


def vurder(forfra, profil=None):
    """Sender bildene til Claude og gir et validert resultat. Bildene lagres aldri."""
    klient = lag_klient()
    try:
        respons = klient.messages.create(
            model=hent_modell(),
            max_tokens=MAKS_TOKENS,
            system=SYSTEMPROMPT,
            messages=[{"role": "user", "content": bygg_innhold(forfra, profil)}],
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": SKJEMA}},
        )
    except anthropic.APIError as feil:
        logger.warning("Feil fra Claude API: %s", type(feil).__name__)
        raise oversett_api_feil(feil) from feil
    logger.info("Tokens inn/ut: %s/%s", respons.usage.input_tokens, respons.usage.output_tokens)
    return valider_resultat(hent_json(respons))
