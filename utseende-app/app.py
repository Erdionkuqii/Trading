"""Lokal nettapp som vurderer utseende fra bilder. Start med: python app.py"""
import io
import logging
import os
import threading
import webbrowser
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, Request, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

load_dotenv(Path(__file__).with_name(".env"))

import bilder  # noqa: E402  (etter load_dotenv, så miljøvariabler er klare)
import vurdering  # noqa: E402
from feil import BrukerFeil  # noqa: E402

logging.basicConfig(level=logging.INFO)

MAKS_FORESPORSEL_BYTES = 12 * 1024 * 1024  # forfra + profil, med god margin


class MinneRequest(Request):
    """Holder opplastede filer i minnet. Werkzeug skriver ellers filer over 500 KB til disk."""

    def _get_file_stream(self, total_content_length, content_type, filename=None, content_length=None):
        return io.BytesIO()


app = Flask(__name__)
app.request_class = MinneRequest
app.config["MAX_CONTENT_LENGTH"] = MAKS_FORESPORSEL_BYTES


@app.get("/")
def forside():
    return render_template("index.html")


@app.post("/api/vurder")
def api_vurder():
    try:
        forfra = bilder.les_bilde(request.files.get("forfra"), "forfra")
        if forfra is None:
            raise BrukerFeil("Last opp et bilde rett forfra.", 400)
        profil = bilder.les_bilde(request.files.get("profil"), "profil")
        return jsonify(vurdering.vurder(forfra, profil))
    except BrukerFeil as feil:
        return jsonify({"feil": feil.melding}), feil.status
    except HTTPException:
        raise  # f.eks. 413 for store opplastinger, håndteres under
    except Exception:
        app.logger.exception("Uventet feil under vurdering")
        return jsonify({"feil": "Noe gikk galt på serveren. Prøv igjen."}), 500


@app.errorhandler(413)
def for_stor_foresporsel(_feil):
    return jsonify({"feil": "Bildene er for store. Hvert bilde kan være maks 5 MB."}), 413


@app.after_request
def ikke_cache_api(respons):
    if request.path.startswith("/api/"):
        respons.headers["Cache-Control"] = "no-store"
    return respons


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("Advarsel: ANTHROPIC_API_KEY mangler. Legg den i .env (se README).")
    threading.Timer(1.0, webbrowser.open, args=[f"http://127.0.0.1:{port}"]).start()
    app.run(host="127.0.0.1", port=port)
