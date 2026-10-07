// Lagrer vurderinger (aldri bilder) i nettleserens lokale lagring, bare på denne maskinen.
import { ANSIKT_FELT, KATEGORI_FELT } from "./felles.js";

const NOKKEL = "utseende.sammenligning.v1";
export const MAKS_LAGRET = 30;

function erTall(verdi) {
  return typeof verdi === "number" && Number.isFinite(verdi);
}

function erDelvurdering(d) {
  return Boolean(d) && typeof d.begrunnelse === "string" && (d.score === null || erTall(d.score));
}

function erGruppe(gruppe, felter) {
  return Boolean(gruppe) && felter.every(([nokkel]) => erDelvurdering(gruppe[nokkel]));
}

function erResultat(r) {
  return (
    Boolean(r) &&
    erTall(r.total) &&
    erGruppe(r.ansiktsstruktur, ANSIKT_FELT) &&
    erGruppe(r.kategorier, KATEGORI_FELT) &&
    Array.isArray(r.sterke_punkter) && r.sterke_punkter.every((t) => typeof t === "string") &&
    Array.isArray(r.svake_punkter) &&
    r.svake_punkter.every((p) => Boolean(p) && typeof p.punkt === "string" && typeof p.tips === "string") &&
    typeof r.usikkerhet === "string"
  );
}

// Ødelagte eller manipulerte oppføringer filtreres bort, så visningen ikke krasjer.
function erOppforing(o) {
  return (
    Boolean(o) &&
    typeof o.id === "string" &&
    typeof o.navn === "string" &&
    typeof o.medProfil === "boolean" &&
    erResultat(o.resultat)
  );
}

export function hentAlle() {
  try {
    const liste = JSON.parse(localStorage.getItem(NOKKEL) || "[]");
    return Array.isArray(liste) ? liste.filter(erOppforing) : [];
  } catch (feil) {
    return [];
  }
}

function skriv(liste) {
  try {
    localStorage.setItem(NOKKEL, JSON.stringify(liste));
    return true;
  } catch (feil) {
    return false;
  }
}

export function lagreNy({ navn, medProfil, resultat }) {
  const liste = hentAlle();
  if (liste.length >= MAKS_LAGRET) {
    return { ok: false, feil: `Du kan lagre maks ${MAKS_LAGRET} personer. Fjern noen først.` };
  }
  const id = Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  const oppforing = { id, navn, lagret: new Date().toISOString(), medProfil, resultat };
  if (!skriv([...liste, oppforing])) {
    return { ok: false, feil: "Kunne ikke lagre. Nettleseren blokkerer eller har full lagring." };
  }
  return { ok: true };
}

export function fjern(id) {
  skriv(hentAlle().filter((o) => o.id !== id));
}

export function tomAlt() {
  try {
    localStorage.removeItem(NOKKEL);
  } catch (feil) {
    // ingenting å tømme
  }
}
