"use strict";

const TILLATTE_TYPER = ["image/jpeg", "image/png", "image/webp"];
const MAKS_ORIGINAL_BYTES = 15 * 1024 * 1024;
const MAKS_SENDT_BYTES = 5 * 1024 * 1024;
const MAKS_SIDE_PX = 1600;
const TIMEOUT_MS = 240000;
const STATUS_MS = 8000;

const ANSIKT_FELT = [
  ["kjevelinje", "Kjevelinje"],
  ["kinnbein", "Kinnbein"],
  ["hake", "Hake"],
  ["symmetri", "Symmetri"],
  ["proporsjoner", "Proporsjoner"],
  ["oyeomraade", "Øyeområde"],
];
const KATEGORI_FELT = [
  ["haar", "Hår"],
  ["skjegg", "Skjegg"],
  ["hud", "Hud"],
  ["stil", "Stil og klær"],
  ["holdning", "Holdning"],
];
const SCORE_ETIKETTER = [
  [3, "Klart under snittet"],
  [4.5, "Under snittet"],
  [5.6, "Gjennomsnittlig"],
  [7, "Over snittet"],
  [8, "Klart over snittet"],
  [9, "Langt over snittet"],
  [Infinity, "Eksepsjonelt"],
];
const STATUS_TEKSTER = [
  "Leser bildene …",
  "Vurderer ansiktsstruktur …",
  "Vurderer hår, skjegg, hud og stil …",
  "Skriver begrunnelser …",
  "Setter sammen resultatet …",
];

const bilder = { forfra: null, profil: null };
const forhandsUrler = { forfra: null, profil: null };
let opptatt = false;

const skjema = document.getElementById("skjema");
const vurderKnapp = document.getElementById("vurder");
const lasterBoks = document.getElementById("laster");
const lasterTekst = document.getElementById("laster-tekst");
const feilBoks = document.getElementById("feil");
const resultatBoks = document.getElementById("resultat");
const felter = {
  forfra: document.querySelector('[data-felt="forfra"]'),
  profil: document.querySelector('[data-felt="profil"]'),
};

// --- små hjelpere ---

function el(tag, klasse, tekst) {
  const element = document.createElement(tag);
  if (klasse) element.className = klasse;
  if (tekst !== undefined) element.textContent = tekst;
  return element;
}

function formaterScore(score) {
  return score.toLocaleString("nb-NO", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
}

function nivaa(score) {
  if (score < 4.5) return "lav";
  if (score < 5.6) return "midt";
  return "hoy";
}

function scoreEtikett(score) {
  return SCORE_ETIKETTER.find(([grense]) => score < grense)[1];
}

// --- opplasting og forhåndsvisning ---

function visFeltFeil(navn, tekst) {
  const boks = felter[navn].querySelector(".felt-feil");
  boks.textContent = tekst;
  boks.hidden = !tekst;
}

function oppdaterKnapp() {
  vurderKnapp.disabled = !bilder.forfra || opptatt;
}

function lastBilde(fil) {
  const url = URL.createObjectURL(fil);
  const bilde = new Image();
  bilde.src = url;
  return bilde.decode().then(
    () => { URL.revokeObjectURL(url); return bilde; },
    (feil) => { URL.revokeObjectURL(url); throw feil; },
  );
}

// Skalerer ned og koder om til JPEG. Det holder bildet under 5 MB og fjerner EXIF (f.eks. posisjon).
async function skalerNed(fil) {
  const bilde = await lastBilde(fil);
  const skala = Math.min(1, MAKS_SIDE_PX / Math.max(bilde.naturalWidth, bilde.naturalHeight));
  const lerret = document.createElement("canvas");
  lerret.width = Math.round(bilde.naturalWidth * skala);
  lerret.height = Math.round(bilde.naturalHeight * skala);
  const tegn = lerret.getContext("2d");
  tegn.fillStyle = "#ffffff";
  tegn.fillRect(0, 0, lerret.width, lerret.height);
  tegn.drawImage(bilde, 0, 0, lerret.width, lerret.height);
  return new Promise((ok, feil) => {
    lerret.toBlob((blob) => (blob ? ok(blob) : feil(new Error("toBlob"))), "image/jpeg", 0.9);
  });
}

function settForhandsvisning(navn, blob) {
  const felt = felter[navn];
  const bilde = felt.querySelector(".forhandsvisning");
  if (forhandsUrler[navn]) URL.revokeObjectURL(forhandsUrler[navn]);
  forhandsUrler[navn] = blob ? URL.createObjectURL(blob) : null;
  bilde.src = forhandsUrler[navn] || "";
  bilde.hidden = !blob;
  felt.querySelector(".slipp-tom").hidden = Boolean(blob);
  felt.querySelector(".slipp").classList.toggle("har-bilde", Boolean(blob));
  felt.querySelector(".fjern").hidden = !blob;
}

async function velgFil(navn, fil) {
  visFeltFeil(navn, "");
  if (!TILLATTE_TYPER.includes(fil.type)) {
    visFeltFeil(navn, "Bildet må være jpg, png eller webp.");
    return;
  }
  if (fil.size > MAKS_ORIGINAL_BYTES) {
    visFeltFeil(navn, "Bildet er større enn 15 MB.");
    return;
  }
  try {
    const blob = await skalerNed(fil);
    if (blob.size > MAKS_SENDT_BYTES) {
      visFeltFeil(navn, "Bildet er fortsatt større enn 5 MB etter nedskalering.");
      return;
    }
    bilder[navn] = blob;
    settForhandsvisning(navn, blob);
  } catch (feil) {
    visFeltFeil(navn, "Kunne ikke lese bildet. Prøv et annet bilde.");
  }
  oppdaterKnapp();
}

function fjernBilde(navn) {
  bilder[navn] = null;
  settForhandsvisning(navn, null);
  visFeltFeil(navn, "");
  felter[navn].querySelector("input").value = "";
  oppdaterKnapp();
}

function kobleFelt(navn) {
  const felt = felter[navn];
  const slipp = felt.querySelector(".slipp");
  const input = felt.querySelector("input");

  input.addEventListener("change", () => {
    if (input.files.length > 0) velgFil(navn, input.files[0]);
  });
  felt.querySelector(".fjern").addEventListener("click", () => fjernBilde(navn));

  ["dragenter", "dragover"].forEach((hendelse) =>
    slipp.addEventListener(hendelse, (e) => {
      e.preventDefault();
      slipp.classList.add("over");
    }),
  );
  ["dragleave", "drop"].forEach((hendelse) =>
    slipp.addEventListener(hendelse, () => slipp.classList.remove("over")),
  );
  slipp.addEventListener("drop", (e) => {
    e.preventDefault();
    if (e.dataTransfer.files.length > 0) velgFil(navn, e.dataTransfer.files[0]);
  });
}

// Hindrer at nettleseren åpner bildet hvis det slippes utenfor feltene.
["dragover", "drop"].forEach((hendelse) =>
  window.addEventListener(hendelse, (e) => e.preventDefault()),
);

// --- laste-indikator og feil ---

function startStatus() {
  let indeks = 0;
  lasterTekst.textContent = STATUS_TEKSTER[0];
  const id = setInterval(() => {
    indeks = Math.min(indeks + 1, STATUS_TEKSTER.length - 1);
    lasterTekst.textContent = STATUS_TEKSTER[indeks];
  }, STATUS_MS);
  return () => clearInterval(id);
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

// --- visning av resultatet ---

function lagTotal(total) {
  const boks = el("section", "total");
  boks.append(el("p", "total-overskrift", "Samlet score"));
  const ring = el("div", "ring nivaa-" + nivaa(total));
  ring.style.setProperty("--andel", String(total * 10));
  ring.style.setProperty("--farge", `var(--${nivaa(total)})`);
  const inni = el("div", "ring-inni");
  const tall = el("p", "total-tall", formaterScore(total));
  tall.append(el("span", "total-av", "av 10"));
  inni.append(tall);
  ring.append(inni);
  boks.append(
    ring,
    el("p", "total-etikett", scoreEtikett(total)),
    el("p", "total-forklaring", "5,0 er gjennomsnittet. Ansiktsstruktur teller 60 % og de øvrige kategoriene 40 %."),
  );
  return boks;
}

function lagUsikkerhet(tekst) {
  const boks = el("div", "usikkerhet");
  boks.append(el("strong", "", "Usikkerhet: "), document.createTextNode(tekst));
  return boks;
}

function lagKort(tittel, delvurdering) {
  const kort = el("article", "kort");
  const topp = el("div", "kort-topp");
  topp.append(el("h3", "", tittel));
  if (delvurdering.score === null) {
    topp.append(el("span", "kort-score ingen", "Ikke vurderbar"));
    kort.append(topp);
  } else {
    topp.append(el("span", "kort-score nivaa-" + nivaa(delvurdering.score), formaterScore(delvurdering.score)));
    const bar = el("div", "bar");
    const fyll = el("div", "bar-fyll nivaa-" + nivaa(delvurdering.score));
    fyll.style.width = delvurdering.score * 10 + "%";
    bar.append(fyll, el("i", "bar-snitt"));
    kort.append(topp, bar);
  }
  kort.append(el("p", "begrunnelse", delvurdering.begrunnelse));
  return kort;
}

function lagGruppe(tittel, felterListe, data) {
  const gruppe = el("section", "gruppe");
  const rutenett = el("div", "kort-rutenett");
  felterListe.forEach(([nokkel, navn]) => rutenett.append(lagKort(navn, data[nokkel])));
  gruppe.append(el("h2", "gruppe-tittel", tittel), rutenett);
  return gruppe;
}

function lagPunktBoks(klasse, tittel, elementer) {
  const boks = el("div", "punkt-boks " + klasse);
  boks.append(el("h2", "", tittel));
  const liste = el("ul");
  elementer.forEach((li) => liste.append(li));
  if (elementer.length === 0) liste.append(el("li", "", "Ingen."));
  boks.append(liste);
  return boks;
}

function lagPunkter(resultat) {
  const sterke = resultat.sterke_punkter.map((tekst) => {
    const li = el("li");
    li.append(el("p", "", tekst));
    return li;
  });
  const svake = resultat.svake_punkter.map((p) => {
    const li = el("li");
    const tips = el("p", "tips");
    tips.append(el("strong", "", "Tips: "), document.createTextNode(p.tips));
    li.append(el("p", "", p.punkt), tips);
    return li;
  });
  const rad = el("section", "punkter");
  rad.append(
    lagPunktBoks("sterk", "Sterkeste punkter", sterke),
    lagPunktBoks("svak", "Svakeste punkter", svake),
  );
  return rad;
}

function visResultat(resultat) {
  const deler = [lagTotal(resultat.total)];
  if (resultat.usikkerhet) deler.push(lagUsikkerhet(resultat.usikkerhet));
  deler.push(
    lagGruppe("Ansiktsstruktur", ANSIKT_FELT, resultat.ansiktsstruktur),
    lagGruppe("Øvrige kategorier", KATEGORI_FELT, resultat.kategorier),
    lagPunkter(resultat),
  );
  const ny = el("button", "knapp dempet ny", "Ny vurdering");
  ny.type = "button";
  ny.addEventListener("click", nyVurdering);
  deler.push(ny);
  resultatBoks.replaceChildren(...deler);
  resultatBoks.hidden = false;
  resultatBoks.scrollIntoView({ block: "start" });
}

function nyVurdering() {
  skjulFeilOgResultat();
  fjernBilde("forfra");
  fjernBilde("profil");
  window.scrollTo({ top: 0 });
}

// --- send til backend ---

async function sendInn(e) {
  e.preventDefault();
  if (!bilder.forfra || opptatt) return;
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
      visResultat(json);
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

kobleFelt("forfra");
kobleFelt("profil");
skjema.addEventListener("submit", sendInn);
