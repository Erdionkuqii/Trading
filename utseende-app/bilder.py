"""Lesing og validering av opplastede bilder. Alt skjer i minnet, ingenting lagres."""
import base64

from feil import BrukerFeil

MAKS_BYTES = 5 * 1024 * 1024  # grensen Claude API setter per bilde


def finn_mediatype(data):
    """Finner bildetypen ut fra de første bytene, ikke ut fra filnavnet."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def les_bilde(fil, etikett):
    """Leser én opplastet fil. Gir None hvis feltet er tomt, ellers {media_type, data}."""
    if fil is None or not fil.filename:
        return None
    data = fil.read(MAKS_BYTES + 1)
    if len(data) > MAKS_BYTES:
        raise BrukerFeil(f"Bildet ({etikett}) er større enn 5 MB.", 413)
    mediatype = finn_mediatype(data)
    if mediatype is None:
        raise BrukerFeil(f"Bildet ({etikett}) må være jpg, png eller webp.", 415)
    return {
        "media_type": mediatype,
        "data": base64.standard_b64encode(data).decode("ascii"),
    }
