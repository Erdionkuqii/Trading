import anthropic
import pytest

import vurdering
from bilder import finn_mediatype
from conftest import JPEG, PNG, WEBP, FalskKlient, gyldig_svar, nytt_svar
from feil import BrukerFeil

BILDE = {"media_type": "image/jpeg", "data": "QUJD"}


# --- bildetype ---

def test_finn_mediatype_kjenner_de_tre_formatene():
    assert finn_mediatype(JPEG) == "image/jpeg"
    assert finn_mediatype(PNG) == "image/png"
    assert finn_mediatype(WEBP) == "image/webp"


def test_finn_mediatype_avviser_annet():
    assert finn_mediatype(b"GIF89a" + b"\x00" * 20) is None
    assert finn_mediatype(b"<html>bilde.jpg</html>") is None
    assert finn_mediatype(b"") is None


# --- totalscore ---

def test_total_er_vektet_og_hopper_over_null():
    svar = vurdering.valider_resultat(gyldig_svar())
    # ansikt: snitt 6,0. Kategorier uten null (stil): (7+5+6+4)/4 = 5,5. 0,6*6,0 + 0,4*5,5 = 5,8
    assert svar["total"] == 5.8


def test_total_overstyrer_det_claude_oppgir():
    assert vurdering.valider_resultat(nytt_svar(total=9.9))["total"] == 5.8


def test_ansiktsstruktur_teller_mest():
    hoy_ansikt = gyldig_svar()
    lav_ansikt = gyldig_svar()
    for navn in vurdering.ANSIKT_NOKLER:
        hoy_ansikt["ansiktsstruktur"][navn]["score"] = 8.0
        lav_ansikt["ansiktsstruktur"][navn]["score"] = 4.0
    assert (
        vurdering.valider_resultat(hoy_ansikt)["total"]
        > vurdering.valider_resultat(lav_ansikt)["total"] + 2
    )


def test_rund_en_desimal():
    assert vurdering.rund_en_desimal(6.25) == 6.3
    assert vurdering.rund_en_desimal(6.24) == 6.2
    assert vurdering.rund_en_desimal(5.0) == 5.0


# --- validering ---

def test_score_holdes_mellom_1_og_10_med_en_desimal():
    svar = gyldig_svar()
    svar["ansiktsstruktur"]["hake"]["score"] = 12
    svar["ansiktsstruktur"]["symmetri"]["score"] = 0
    svar["ansiktsstruktur"]["kinnbein"]["score"] = 6.66
    rent = vurdering.valider_resultat(svar)["ansiktsstruktur"]
    assert (rent["hake"]["score"], rent["symmetri"]["score"], rent["kinnbein"]["score"]) == (10.0, 1.0, 6.7)


def test_null_er_lov_for_stil_men_ikke_for_ansiktsdeler():
    assert vurdering.valider_resultat(gyldig_svar())["kategorier"]["stil"]["score"] is None
    svar = gyldig_svar()
    svar["ansiktsstruktur"]["hake"]["score"] = None
    with pytest.raises(BrukerFeil):
        vurdering.valider_resultat(svar)


@pytest.mark.parametrize("dårlig", ["sju", True, [7], float("nan")])
def test_score_som_ikke_er_tall_gir_feil(dårlig):
    svar = gyldig_svar()
    svar["kategorier"]["hud"]["score"] = dårlig
    with pytest.raises(BrukerFeil) as feil:
        vurdering.valider_resultat(svar)
    assert feil.value.status == 502


def test_manglende_felt_gir_ryddig_feil():
    svar = gyldig_svar()
    del svar["ansiktsstruktur"]["kjevelinje"]
    with pytest.raises(BrukerFeil):
        vurdering.valider_resultat(svar)
    with pytest.raises(BrukerFeil):
        vurdering.valider_resultat([])


def test_avvisning_gir_422_med_grunn():
    with pytest.raises(BrukerFeil) as feil:
        vurdering.valider_resultat(nytt_svar(avvisning="Ansiktet er ikke synlig."))
    assert feil.value.status == 422
    assert "Ansiktet er ikke synlig." in feil.value.melding


def test_for_mange_punkter_kuttes_til_fem():
    svar = nytt_svar(
        sterke_punkter=[f"S{i}" for i in range(8)],
        svake_punkter=[{"punkt": f"P{i}", "tips": f"T{i}"} for i in range(8)],
    )
    rent = vurdering.valider_resultat(svar)
    assert len(rent["sterke_punkter"]) == 5
    assert len(rent["svake_punkter"]) == 5


# --- svar fra Claude ---

def test_refusal_gir_ryddig_feil(bruk_klient):
    bruk_klient(FalskKlient(stop_reason="refusal"))
    with pytest.raises(BrukerFeil) as feil:
        vurdering.vurder(BILDE)
    assert feil.value.status == 422


def test_avkuttet_svar_gir_ryddig_feil(bruk_klient):
    bruk_klient(FalskKlient(stop_reason="max_tokens"))
    with pytest.raises(BrukerFeil):
        vurdering.vurder(BILDE)


@pytest.mark.parametrize("tekst", ["Beklager, det kan jeg ikke.", "", "{ikke json"])
def test_ugyldig_json_gir_ryddig_feil(bruk_klient, tekst):
    bruk_klient(FalskKlient(tekst=tekst))
    with pytest.raises(BrukerFeil) as feil:
        vurdering.vurder(BILDE)
    assert "JSON" in feil.value.melding


@pytest.mark.parametrize(
    "klasse, status",
    [
        (anthropic.AuthenticationError, 500),
        (anthropic.PermissionDeniedError, 500),
        (anthropic.NotFoundError, 500),
        (anthropic.RateLimitError, 429),
        (anthropic.BadRequestError, 400),
        (anthropic.APITimeoutError, 504),
        (anthropic.APIConnectionError, 502),
        (anthropic.InternalServerError, 502),
    ],
)
def test_api_feil_oversettes(bruk_klient, klasse, status):
    bruk_klient(FalskKlient(feil=klasse.__new__(klasse)))
    with pytest.raises(BrukerFeil) as feil:
        vurdering.vurder(BILDE)
    assert feil.value.status == status


def test_manglende_api_nokkel(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(BrukerFeil) as feil:
        vurdering.vurder(BILDE)
    assert "ANTHROPIC_API_KEY" in feil.value.melding


# --- kallet mot Claude ---

def test_kallet_bruker_modell_fra_env_skjema_og_systemprompt(bruk_klient, monkeypatch):
    monkeypatch.setenv("MODEL", "claude-sonnet-5-5")
    klient = bruk_klient(FalskKlient())
    vurdering.vurder(BILDE)
    kall = klient.kall[0]
    assert kall["model"] == "claude-sonnet-5-5"
    assert kall["system"] == vurdering.SYSTEMPROMPT
    assert kall["output_config"]["format"] == {"type": "json_schema", "schema": vurdering.SKJEMA}
    assert "temperature" not in kall and "thinking" not in kall


def test_modell_faller_tilbake_til_standard(monkeypatch):
    monkeypatch.delenv("MODEL", raising=False)
    assert vurdering.hent_modell() == "claude-sonnet-5-5"


def test_bare_forfra_sender_ett_bilde_og_nevner_manglende_profil(bruk_klient):
    klient = bruk_klient(FalskKlient())
    vurdering.vurder(BILDE)
    innhold = klient.kall[0]["messages"][0]["content"]
    assert [b["type"] for b in innhold].count("image") == 1
    assert "ikke lastet opp profilbilde" in innhold[-1]["text"]


def test_forfra_og_profil_sender_to_bilder_i_rekkefolge(bruk_klient):
    klient = bruk_klient(FalskKlient())
    profil = {"media_type": "image/png", "data": "REVG"}
    vurdering.vurder(BILDE, profil)
    bilder = [b for b in klient.kall[0]["messages"][0]["content"] if b["type"] == "image"]
    assert [b["source"]["data"] for b in bilder] == ["QUJD", "REVG"]
    assert bilder[1]["source"]["media_type"] == "image/png"


def test_skjemaet_er_lukket_og_krever_alle_felt():
    def delskjemaer(skjema):
        barn = list(skjema.get("properties", {}).values()) + skjema.get("anyOf", [])
        if "items" in skjema:
            barn.append(skjema["items"])
        return [skjema] + [s for b in barn for s in delskjemaer(b)]

    objekter = [s for s in delskjemaer(vurdering.SKJEMA) if s.get("type") == "object"]
    assert all(s["additionalProperties"] is False for s in objekter)
    assert all(set(s["required"]) == set(s["properties"]) for s in objekter)
    assert set(vurdering.SKJEMA["properties"]["ansiktsstruktur"]["properties"]) == set(vurdering.ANSIKT_NOKLER)
    assert set(vurdering.SKJEMA["properties"]["kategorier"]["properties"]) == set(vurdering.KATEGORI_NOKLER)
