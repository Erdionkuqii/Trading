// Sammenligningsfanen: lagrede vurderinger side om side, sortert etter totalscore.
import { ANSIKT_FELT, KATEGORI_FELT, el, formaterScore, nivaa, scoreEtikett } from "./felles.js";
import { fjern, hentAlle, tomAlt } from "./lagring.js";

function rangert(oppforinger) {
  return [...oppforinger].sort((a, b) => b.resultat.total - a.resultat.total);
}

// Høyeste score i en rad. Gir null hvis det ikke finnes noe å utheve (under to scorer, eller alle like).
function besteScore(scorer) {
  const gyldige = scorer.filter((s) => s !== null);
  const hoyest = Math.max(...gyldige);
  const alleLike = gyldige.every((s) => s === hoyest);
  return gyldige.length >= 2 && !alleLike ? hoyest : null;
}

function lagKnapp(tekst, ved) {
  const knapp = el("button", "lenkeknapp", tekst);
  knapp.type = "button";
  knapp.addEventListener("click", ved);
  return knapp;
}

function lagKolonneTopp(oppforing, plass, handlinger) {
  // Innholdet ligger i en div: display:grid direkte på en th ville brutt tabelloppsettet.
  const topp = el("th", "kol-topp");
  topp.scope = "col";
  const innhold = el("div", "kol-innhold");
  innhold.append(el("span", "plass", `#${plass}`), el("strong", "navn", oppforing.navn));
  // Raden finnes alltid, så navn og knapper står på samme linje i alle kolonner.
  innhold.append(oppforing.medProfil ? el("span", "merke-plass") : el("span", "merke", "uten profil"));
  const knapper = el("div", "kol-knapper");
  knapper.append(
    lagKnapp("Åpne", () => handlinger.onApne(oppforing)),
    lagKnapp("Fjern", () => {
      fjern(oppforing.id);
      handlinger.onEndring();
    }),
  );
  innhold.append(knapper);
  topp.append(innhold);
  return topp;
}

function lagCelle(score, beste, medEtikett) {
  const celle = el("td");
  if (score === null) {
    celle.title = "Ikke vurderbar";
    celle.append(el("span", "ingen", "–"));
    return celle;
  }
  celle.append(el("span", "celle-score nivaa-" + nivaa(score), formaterScore(score)));
  if (medEtikett) celle.append(el("small", "celle-etikett", scoreEtikett(score)));
  if (score === beste) {
    celle.classList.add("beste");
    celle.title = "Høyest";
  }
  return celle;
}

function lagRad(navn, hentScore, oppforinger, klasse, medEtikett) {
  const rad = el("tr", klasse);
  const tittel = el("th", "", navn);
  tittel.scope = "row";
  rad.append(tittel);
  const scorer = oppforinger.map(hentScore);
  const beste = besteScore(scorer);
  scorer.forEach((score) => rad.append(lagCelle(score, beste, medEtikett)));
  return rad;
}

function lagGruppeRad(tittel, antallKolonner) {
  const rad = el("tr", "gruppe-rad");
  const celle = el("th", "", tittel);
  celle.colSpan = antallKolonner + 1;
  rad.append(celle);
  return rad;
}

function lagTabell(oppforinger, handlinger) {
  const tabell = el("table", "sammenlign");
  const hode = el("thead");
  const hodeRad = el("tr");
  hodeRad.append(el("th", "", ""));
  oppforinger.forEach((o, indeks) => hodeRad.append(lagKolonneTopp(o, indeks + 1, handlinger)));
  hode.append(hodeRad);

  const kropp = el("tbody");
  kropp.append(lagRad("Samlet score", (o) => o.resultat.total, oppforinger, "total-rad", true));
  kropp.append(lagGruppeRad("Ansiktsstruktur", oppforinger.length));
  ANSIKT_FELT.forEach(([nokkel, navn]) =>
    kropp.append(lagRad(navn, (o) => o.resultat.ansiktsstruktur[nokkel].score, oppforinger)),
  );
  kropp.append(lagGruppeRad("Øvrige kategorier", oppforinger.length));
  KATEGORI_FELT.forEach(([nokkel, navn]) =>
    kropp.append(lagRad(navn, (o) => o.resultat.kategorier[nokkel].score, oppforinger)),
  );

  tabell.append(hode, kropp);
  const ramme = el("div", "tabell-ramme");
  ramme.append(tabell);
  return ramme;
}

function lagNotater(oppforinger) {
  const notater = el("div", "notater");
  const manglerProfil = oppforinger.some((o) => !o.medProfil);
  if (oppforinger.length === 1) {
    notater.append(el("p", "liten", "Lagre minst én vurdering til for å sammenligne."));
  }
  if (manglerProfil && oppforinger.length > 1) {
    notater.append(
      el(
        "p",
        "liten",
        "Vurderinger «uten profil» er mer usikre på kjevelinje, hake og proporsjoner. Sammenlign dem med forsiktighet.",
      ),
    );
  }
  notater.append(
    el("p", "liten", "Høyeste score i hver rad er uthevet. Vurderingene er lagret bare i denne nettleseren. Bildene lagres ikke."),
  );
  return notater;
}

function lagFjernAlle(handlinger) {
  const knapp = el("button", "knapp dempet", "Fjern alle lagrede vurderinger");
  knapp.type = "button";
  knapp.addEventListener("click", () => {
    if (window.confirm("Slette alle lagrede vurderinger? Dette kan ikke angres.")) {
      tomAlt();
      handlinger.onEndring();
    }
  });
  return knapp;
}

// handlinger: { onApne(oppforing), onEndring() }
export function visSammenligning(boks, handlinger) {
  const oppforinger = rangert(hentAlle());
  if (oppforinger.length === 0) {
    boks.replaceChildren(
      el("p", "tom-melding", "Ingen lagrede vurderinger ennå. Gjør en vurdering og trykk «Lagre til sammenligning»."),
    );
    return;
  }
  boks.replaceChildren(lagTabell(oppforinger, handlinger), lagNotater(oppforinger), lagFjernAlle(handlinger));
}
