// Felles konstanter og små hjelpere som flere moduler bruker.

export const ANSIKT_FELT = [
  ["kjevelinje", "Kjevelinje"],
  ["kinnbein", "Kinnbein"],
  ["hake", "Hake"],
  ["symmetri", "Symmetri"],
  ["proporsjoner", "Proporsjoner"],
  ["oyeomraade", "Øyeområde"],
];

export const KATEGORI_FELT = [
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

export function el(tag, klasse, tekst) {
  const element = document.createElement(tag);
  if (klasse) element.className = klasse;
  if (tekst !== undefined) element.textContent = tekst;
  return element;
}

export function formaterScore(score) {
  return score.toLocaleString("nb-NO", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
}

export function nivaa(score) {
  if (score < 4.5) return "lav";
  if (score < 5.6) return "midt";
  return "hoy";
}

export function scoreEtikett(score) {
  return SCORE_ETIKETTER.find(([grense]) => score < grense)[1];
}
