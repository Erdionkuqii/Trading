// Hovedmodul: innsending til backend, lasteindikator, faner og lagring av resultater.
import { el } from "./felles.js";
import { hentAlle, lagreNy } from "./lagring.js";
import { bilder, initOpplasting, nullstillBilder } from "./opplasting.js";
import { visSammenligning } from "./sammenlign.js";
import { lagResultatDeler } from "./visning.js";

const TIMEOUT_MS = 240000;
const STATUS_MS = 8000;
const STATUS_TEKSTER = [
  "Leser bildene …",
  "Vurderer ansiktsstruktur …",
  "Vurderer hår, skjegg, hud og stil …",
  "Skriver begrunnelser …",
  "Setter sammen resultatet …",
];

let opptatt = false;

const skjema = document.getElementById("skjema");
const vurderKnapp = document.getElementById("vurder");
const lasterBoks = document.getElementById("laster");
const lasterTekst = document.getElementById("laster-tekst");
const feilBoks = document.getElementById("feil");
const resultatBoks = document.getElementById("resultat");
const sammenlignBoks = document.getElementById("sammenlign-innhold");
const sider = {
  vurdering: document.getElementById("side-vurdering"),
  sammenlign: document.getElementById("side-sammenlign"),
};
const faner = {
  vurdering: document.getElementById("fane-vurdering"),
  sammenlign: document.getElementById("fane-sammenlign"),
};

// --- faner ---

function oppdaterFaneTeller() {
  faner.sammenlign.textContent = `Sammenlign (${hentAlle().length})`;
}

function visFane(navn) {
  Object.keys(sider).forEach((side) => {
    const aktiv = side === navn;
    sider[side].hidden = !aktiv;
    faner[side].setAttribute("aria-selected", String(aktiv));
  });
  if (navn === "sammenlign") visSammenligning(sammenlignBoks, sammenlignHandlinger);
}

const sammenlignHandlinger = {
  onApne: apneLagret,
  onEndring: () => {
    oppdaterFaneTeller();
    visSammenligning(sammenlignBoks, sammenlignHandlinger);
  },
};

// --- tilstand og feil ---

function oppdaterKnapp() {
  vurderKnapp.disabled = !bilder.forfra || opptatt;
}

function settOpptatt(verdi) {
  opptatt = verdi;
  lasterBoks.hidden = !verdi;
  oppdaterKnapp();
}

function visFeil(tekst) {
  feilBoks.textContent = tekst;
  feilBoks.hidden = false;
}

function skjulFeilOgResultat() {
  feilBoks.hidden = true;
  resultatBoks.hidden = true;
  resultatBoks.replaceChildren();
}

function startStatus() {
  let indeks = 0;
  lasterTekst.textContent = STATUS_TEKSTER[0];
  const id = setInterval(() => {
    indeks = Math.min(indeks + 1, STATUS_TEKSTER.length - 1);
    lasterTekst.textContent = STATUS_TEKSTER[indeks];
  }, STATUS_MS);
  return () => clearInterval(id);
}

// --- resultat og lagring ---

function lagLagreRad(resultat, medProfil) {
  const standardNavn = `Person ${hentAlle().length + 1}`;
  const rad = el("form", "lagre-rad");
  const felt = el("input");
  felt.type = "text";
  felt.maxLength = 40;
  felt.value = standardNavn;
  felt.autocomplete = "off";
  felt.setAttribute("aria-label", "Navn på personen");
  const knapp = el("button", "knapp dempet", "Lagre til sammenligning");
  knapp.type = "submit";
  const status = el("span", "lagre-status");
  status.setAttribute("role", "status");
  rad.append(felt, knapp, status);

  rad.addEventListener("submit", (e) => {
    e.preventDefault();
    const svar = lagreNy({ navn: felt.value.trim() || standardNavn, medProfil, resultat });
    status.classList.toggle("feil", !svar.ok);
    status.textContent = svar.ok ? "Lagret. Se fanen Sammenlign." : svar.feil;
    if (svar.ok) {
      knapp.disabled = true;
      felt.disabled = true;
      oppdaterFaneTeller();
    }
  });
  return rad;
}

// kontekst: { medProfil } for en ny vurdering, eller { lagret: true, navn } for en lagret en
function visResultat(resultat, kontekst) {
  const bunn = el("div", "bunn");
  bunn.append(
    kontekst.lagret
      ? el("p", "liten", `Lagret vurdering: ${kontekst.navn}`)
      : lagLagreRad(resultat, kontekst.medProfil),
  );
  const ny = el("button", "knapp dempet", "Ny vurdering");
  ny.type = "button";
  ny.addEventListener("click", nyVurdering);
  bunn.append(ny);

  resultatBoks.replaceChildren(...lagResultatDeler(resultat), bunn);
  resultatBoks.hidden = false;
  resultatBoks.scrollIntoView({ block: "start" });
}

function apneLagret(oppforing) {
  skjulFeilOgResultat();
  visFane("vurdering");
  visResultat(oppforing.resultat, { lagret: true, navn: oppforing.navn });
}

function nyVurdering() {
  skjulFeilOgResultat();
  nullstillBilder();
  window.scrollTo({ top: 0 });
}

// --- send til backend ---

async function sendInn(e) {
  e.preventDefault();
  if (!bilder.forfra || opptatt) return;
  const medProfil = Boolean(bilder.profil);
  skjulFeilOgResultat();
  settOpptatt(true);
  const stoppStatus = startStatus();
  try {
    const data = new FormData();
    data.append("forfra", bilder.forfra, "forfra.jpg");
    if (bilder.profil) data.append("profil", bilder.profil, "profil.jpg");
    const svar = await fetch("/api/vurder", {
      method: "POST",
      body: data,
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    const json = await svar.json().catch(() => null);
    if (svar.ok && json) {
      visResultat(json, { medProfil });
    } else {
      visFeil((json && json.feil) || "Noe gikk galt. Prøv igjen.");
    }
  } catch (feil) {
    const tidsavbrudd = feil.name === "TimeoutError";
    visFeil(tidsavbrudd ? "Analysen tok for lang tid. Prøv igjen." : "Fikk ikke kontakt med serveren. Kjører appen fortsatt?");
  } finally {
    stoppStatus();
    settOpptatt(false);
  }
}

initOpplasting(oppdaterKnapp);
skjema.addEventListener("submit", sendInn);
Object.keys(faner).forEach((navn) => faner[navn].addEventListener("click", () => visFane(navn)));
oppdaterFaneTeller();
