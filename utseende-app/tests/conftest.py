"""Felles hjelpere: falsk Claude-klient og eksempelsvar."""
import copy
import json
from types import SimpleNamespace

import pytest

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 64


def delvurdering(score, tekst="Begrunnelse."):
    return {"score": score, "begrunnelse": tekst}


def gyldig_svar():
    return {
        "avvisning": "",
        "total": 9.9,  # skal overstyres av backend
        "ansiktsstruktur": {
            "kjevelinje": delvurdering(6.0),
            "kinnbein": delvurdering(7.0),
            "hake": delvurdering(5.0),
            "symmetri": delvurdering(6.0),
            "proporsjoner": delvurdering(7.0),
            "oyeomraade": delvurdering(5.0),
        },
        "kategorier": {
            "haar": delvurdering(7.0),
            "skjegg": delvurdering(5.0),
            "hud": delvurdering(6.0),
            "stil": delvurdering(None, "Ikke nok synlig."),
            "holdning": delvurdering(4.0),
        },
        "sterke_punkter": ["Sterk 1.", "Sterk 2.", "Sterk 3."],
        "svake_punkter": [
            {"punkt": "Svak 1.", "tips": "Tips 1."},
            {"punkt": "Svak 2.", "tips": "Tips 2."},
            {"punkt": "Svak 3.", "tips": "Tips 3."},
        ],
        "usikkerhet": "",
    }


def nytt_svar(**endringer):
    svar = copy.deepcopy(gyldig_svar())
    svar.update(endringer)
    return svar


class FalskKlient:
    """Later som den er anthropic.Anthropic(). Husker kallene den får."""

    def __init__(self, svar=None, tekst=None, stop_reason="end_turn", feil=None):
        tekst = json.dumps(svar if svar is not None else gyldig_svar()) if tekst is None else tekst
        self.respons = SimpleNamespace(
            stop_reason=stop_reason,
            content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=tekst)],
            usage=SimpleNamespace(input_tokens=10, output_tokens=20),
        )
        self.feil = feil
        self.kall = []
        self.messages = self

    def create(self, **kwargs):
        self.kall.append(kwargs)
        if self.feil is not None:
            raise self.feil
        return self.respons


@pytest.fixture
def bruk_klient(monkeypatch):
    """Bytter ut den ekte klienten. Gir den falske tilbake så testen kan sjekke kallene."""

    def sett(klient):
        monkeypatch.setattr("vurdering.lag_klient", lambda: klient)
        return klient

    return sett
