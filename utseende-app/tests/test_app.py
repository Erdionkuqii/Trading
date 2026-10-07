import io

import pytest
from flask import Flask, request

import app as app_modul
from conftest import JPEG, PNG, WEBP, FalskKlient, nytt_svar


@pytest.fixture
def web():
    app_modul.app.testing = True
    return app_modul.app.test_client()


def send(web, forfra=None, profil=None, filnavn="bilde.jpg"):
    data = {}
    if forfra is not None:
        data["forfra"] = (io.BytesIO(forfra), filnavn)
    if profil is not None:
        data["profil"] = (io.BytesIO(profil), filnavn)
    return web.post("/api/vurder", data=data, content_type="multipart/form-data")


def test_forsiden_laster(web):
    svar = web.get("/")
    assert svar.status_code == 200
    assert "Utseendevurdering" in svar.get_data(as_text=True)


def test_vurdering_med_forfra_gir_resultat_og_total_regnes_i_backend(web, bruk_klient):
    klient = bruk_klient(FalskKlient(svar=nytt_svar(total=9.9)))
    svar = send(web, forfra=JPEG)
    assert svar.status_code == 200
    assert svar.get_json()["total"] == 5.8
    assert svar.headers["Cache-Control"] == "no-store"
    assert len(klient.kall) == 1


def test_forfra_og_profil_i_ulike_formater(web, bruk_klient):
    klient = bruk_klient(FalskKlient())
    svar = send(web, forfra=PNG, profil=WEBP, filnavn="x.bin")  # filnavnet spiller ingen rolle
    assert svar.status_code == 200
    blokker = klient.kall[0]["messages"][0]["content"]
    typer = [b["source"]["media_type"] for b in blokker if b["type"] == "image"]
    assert typer == ["image/png", "image/webp"]


def test_mangler_forfra(web, bruk_klient):
    klient = bruk_klient(FalskKlient())
    svar = send(web, profil=JPEG)
    assert svar.status_code == 400
    assert "forfra" in svar.get_json()["feil"]
    assert klient.kall == []


def test_feil_filtype_avvises_selv_med_jpg_navn(web, bruk_klient):
    klient = bruk_klient(FalskKlient())
    svar = send(web, forfra=b"GIF89a" + b"\x00" * 50, filnavn="bilde.jpg")
    assert svar.status_code == 415
    assert "jpg, png eller webp" in svar.get_json()["feil"]
    assert klient.kall == []


def test_for_stort_bilde_avvises(web, bruk_klient):
    klient = bruk_klient(FalskKlient())
    svar = send(web, forfra=JPEG + b"\x00" * (5 * 1024 * 1024))
    assert svar.status_code == 413
    assert "5 MB" in svar.get_json()["feil"]
    assert klient.kall == []


def test_altfor_stor_forespørsel_gir_json_feil(web):
    svar = send(web, forfra=JPEG + b"\x00" * (13 * 1024 * 1024))
    assert svar.status_code == 413
    assert "feil" in svar.get_json()


def test_avvisning_fra_claude_vises_som_ryddig_feil(web, bruk_klient):
    bruk_klient(FalskKlient(svar=nytt_svar(avvisning="Ingen ansikt er synlig.")))
    svar = send(web, forfra=JPEG)
    assert svar.status_code == 422
    assert "Ingen ansikt er synlig." in svar.get_json()["feil"]


def test_uventet_feil_krasjer_ikke(web, monkeypatch):
    def kast(*_):
        raise RuntimeError("hemmelig intern detalj")

    monkeypatch.setattr("vurdering.vurder", kast)
    svar = send(web, forfra=JPEG)
    assert svar.status_code == 500
    assert "hemmelig" not in svar.get_json()["feil"]


# --- bildene skal aldri til disk ---

def _forby_diskfiler(monkeypatch):
    def forbudt(*_, **__):
        raise AssertionError("Opplasting forsøkte å bruke en fil på disk")

    monkeypatch.setattr("werkzeug.wrappers.request.default_stream_factory", forbudt)


def test_store_bilder_leses_i_minnet_ikke_via_midlertidig_fil(web, bruk_klient, monkeypatch):
    _forby_diskfiler(monkeypatch)
    bruk_klient(FalskKlient())
    svar = send(web, forfra=JPEG + b"\x00" * (2 * 1024 * 1024))  # over Werkzeugs 500 KB-grense
    assert svar.status_code == 200


def test_kontroll_standard_werkzeug_ville_brukt_disk(monkeypatch):
    """Beviser at testen over er meningsfull: uten MinneRequest slår forbudet til."""
    _forby_diskfiler(monkeypatch)
    vanlig = Flask(__name__)
    vanlig.testing = True

    @vanlig.post("/")
    def les():
        return str(len(request.files["forfra"].read()))

    with pytest.raises(AssertionError):
        vanlig.test_client().post(
            "/",
            data={"forfra": (io.BytesIO(JPEG + b"\x00" * (2 * 1024 * 1024)), "a.jpg")},
            content_type="multipart/form-data",
        )
