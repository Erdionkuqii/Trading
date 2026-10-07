// Bygger resultatkortene (total, ansiktsstruktur, kategorier, sterke og svake punkter).
import { ANSIKT_FELT, KATEGORI_FELT, el, formaterScore, nivaa, scoreEtikett } from "./felles.js";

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

// Alle delene i resultatet, i visningsrekkefølge.
export function lagResultatDeler(resultat) {
  const deler = [lagTotal(resultat.total)];
  if (resultat.usikkerhet) deler.push(lagUsikkerhet(resultat.usikkerhet));
  deler.push(
    lagGruppe("Ansiktsstruktur", ANSIKT_FELT, resultat.ansiktsstruktur),
    lagGruppe("Øvrige kategorier", KATEGORI_FELT, resultat.kategorier),
    lagPunkter(resultat),
  );
  return deler;
}
