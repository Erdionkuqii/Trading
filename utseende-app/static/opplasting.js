// Dra-og-slipp-felt, validering, nedskalering og forhåndsvisning av bildene.

const TILLATTE_TYPER = ["image/jpeg", "image/png", "image/webp"];
const MAKS_ORIGINAL_BYTES = 15 * 1024 * 1024;
const MAKS_SENDT_BYTES = 5 * 1024 * 1024;
const MAKS_SIDE_PX = 1600;

// De nedskalerte bildene som skal sendes. null betyr ikke valgt.
export const bilder = { forfra: null, profil: null };

const forhandsUrler = { forfra: null, profil: null };
const felter = {
  forfra: document.querySelector('[data-felt="forfra"]'),
  profil: document.querySelector('[data-felt="profil"]'),
};
let vedEndring = () => {};

function visFeltFeil(navn, tekst) {
  const boks = felter[navn].querySelector(".felt-feil");
  boks.textContent = tekst;
  boks.hidden = !tekst;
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
  vedEndring();
}

function fjernBilde(navn) {
  bilder[navn] = null;
  settForhandsvisning(navn, null);
  visFeltFeil(navn, "");
  felter[navn].querySelector("input").value = "";
  vedEndring();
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

export function nullstillBilder() {
  fjernBilde("forfra");
  fjernBilde("profil");
}

// vedEndring kalles hver gang et bilde legges til eller fjernes.
export function initOpplasting(ved) {
  vedEndring = ved;
  kobleFelt("forfra");
  kobleFelt("profil");
  // Hindrer at nettleseren åpner bildet hvis det slippes utenfor feltene.
  ["dragover", "drop"].forEach((hendelse) =>
    window.addEventListener(hendelse, (e) => e.preventDefault()),
  );
}
