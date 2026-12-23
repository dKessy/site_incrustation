// Sélection des personnes à enlever (SAM 2), suivi sur la vidéo, puis lancement du clean plate.
import { api, el, fmtTemps, initNav } from "/static/commun.js";

const COULEURS = ["#ff5c7c", "#4cc9f0", "#ffd166", "#06d6a0", "#b388ff", "#ff9f43", "#f15bb5", "#9ef01a"];
const $ = (id) => document.getElementById(id);

const moi = await initNav("");
const id = new URLSearchParams(location.search).get("travail");
if (!id) location.href = "/";

const vue = $("vue");
const ctx = vue.getContext("2d");
let travail = await api(`/api/travaux/${id}`);
$("titre").textContent = travail.nom_fichier;

let objets = travail.objets?.length ? travail.objets : [{ id: 1, nom: "Personne 1", clics: [] }];
let actif = objets[0].id;
let outil = "plus";
let image = 0;
let n = 0;

if (!moi.capacites.sam2) {
  $("info-sam").textContent = "SAM 2 n'est pas installé sur ce serveur : la sélection au clic est indisponible.";
}
if (!moi.capacites.propainter) {
  $("fond").value = "rapide";
  $("fond").options[0].disabled = true;
} else {
  $("fond").value = travail.params.fond || "propainter";
}
$("marge").value = travail.params.marge ?? 1;
$("marge-val").textContent = $("marge").value;
$("marge").addEventListener("input", () => ($("marge-val").textContent = $("marge").value));

// ------------------------------------------------------------------ images, masques, aperçus
const images = new Map();      // i -> Promise<HTMLImageElement>
const suivis = new Map();      // i -> Promise<ImageBitmap|null> (masque du suivi)
const apercus = new Map();     // i -> {cle, carte: ImageData} (masque instantané)

function chargerImage(url) {
  return new Promise((ok, ko) => {
    const img = new Image();
    img.onload = () => ok(img);
    img.onerror = ko;
    img.src = url;
  });
}

function imageDe(i) {
  if (!images.has(i)) {
    images.set(i, chargerImage(`/api/travaux/${id}/images/${i}`));
    if (images.size > 60) images.delete(images.keys().next().value);
  }
  return images.get(i);
}

function suiviDe(i) {
  if (!travail.suivi_ok) return Promise.resolve(null);
  if (!suivis.has(i)) {
    suivis.set(i, chargerImage(`/api/travaux/${id}/masques/${i}?v=${travail.suivi_version || 0}`).catch(() => null));
    if (suivis.size > 60) suivis.delete(suivis.keys().next().value);
  }
  return suivis.get(i);
}

function clicsImage(i) {
  return objets.map((o) => ({ ...o, clics: o.clics.filter((c) => c.image === i) })).filter((o) => o.clics.length);
}

let controleur = null;
async function majApercu(i) {
  const sel = clicsImage(i);
  const cle = JSON.stringify(sel.map((o) => [o.id, o.clics]));
  if (!sel.length) { apercus.delete(i); return dessiner(); }
  if (apercus.get(i)?.cle === cle) return dessiner();
  controleur?.abort();
  controleur = new AbortController();
  $("chargement").hidden = false;
  try {
    const r = await fetch(`/api/travaux/${id}/apercu`, {
      method: "POST", headers: { "Content-Type": "application/json" }, signal: controleur.signal,
      body: JSON.stringify({ image: i, objets: sel }),
    });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Erreur ${r.status}`);
    const bmp = await createImageBitmap(await r.blob());
    const c = new OffscreenCanvas(bmp.width, bmp.height);
    const cx = c.getContext("2d", { willReadFrequently: true });
    cx.drawImage(bmp, 0, 0);
    apercus.set(i, { cle, carte: cx.getImageData(0, 0, bmp.width, bmp.height) });
    erreur("");
  } catch (e) {
    if (e.name !== "AbortError") erreur(e.message);
  } finally {
    $("chargement").hidden = true;
  }
  if (i === image) dessiner();
}

// ------------------------------------------------------------------ dessin
function hexRgb(h) {
  const v = parseInt(h.slice(1), 16);
  return [(v >> 16) & 255, (v >> 8) & 255, v & 255];
}
const couleurDe = (oid) => COULEURS[(objets.findIndex((o) => o.id === oid) + COULEURS.length) % COULEURS.length];

let dessinEnCours = 0;
async function dessiner() {
  const num = ++dessinEnCours;
  const i = image;
  const [img, suivi] = await Promise.all([imageDe(i), $("voir-suivi").checked ? suiviDe(i) : null]);
  if (num !== dessinEnCours) return;
  if (vue.width !== img.naturalWidth) { vue.width = img.naturalWidth; vue.height = img.naturalHeight; }
  const W = vue.width, H = vue.height;
  ctx.drawImage(img, 0, 0);

  const ap = apercus.get(i);
  if (suivi && !ap) {
    // masque du suivi : voile violet + contour blanc
    const c = new OffscreenCanvas(W, H);
    const cx = c.getContext("2d");
    cx.drawImage(suivi, 0, 0, W, H);
    cx.globalCompositeOperation = "source-in";
    cx.fillStyle = "rgba(124, 92, 255, 0.55)";
    cx.fillRect(0, 0, W, H);
    ctx.drawImage(c, 0, 0);
  }
  if (ap) {
    const { carte } = ap;
    const sortie = ctx.getImageData(0, 0, W, H);
    const d = sortie.data, e = carte.data;
    const pal = {};
    for (const o of objets) pal[o.id] = hexRgb(couleurDe(o.id));
    for (let p = 0, q = 0; q < e.length; p += 4, q += 4) {
      const v = e[q];
      if (!v || !pal[v]) continue;
      const [r, g, b] = pal[v];
      // contour : pixel dont un voisin n'est pas du même objet
      const x = (q / 4) % W;
      const bord = x === 0 || x === W - 1 || e[q - 4] !== v || e[q + 4] !== v || e[q - 4 * W] !== v || e[q + 4 * W] !== v;
      const a = bord ? 1 : 0.5;
      d[p] = d[p] * (1 - a) + r * a;
      d[p + 1] = d[p + 1] * (1 - a) + g * a;
      d[p + 2] = d[p + 2] * (1 - a) + b * a;
    }
    ctx.putImageData(sortie, 0, 0);
  }

  // points cliqués
  const rayon = Math.max(5, W / 140);
  for (const o of objets) {
    for (const c of o.clics) {
      if (c.image !== i) continue;
      ctx.beginPath();
      ctx.arc(c.x, c.y, rayon, 0, 2 * Math.PI);
      ctx.fillStyle = c.positif ? "#2ecc71" : "#ff3b3b";
      ctx.fill();
      ctx.lineWidth = rayon / 2.5;
      ctx.strokeStyle = o.id === actif ? "#fff" : couleurDe(o.id);
      ctx.stroke();
      ctx.fillStyle = "#fff";
      ctx.font = `bold ${rayon * 1.6}px system-ui`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(c.positif ? "+" : "−", c.x, c.y + 1);
    }
  }
  majPosition();
}

function majPosition() {
  const fps = travail.video?.fps || 25;
  const marques = new Set(objets.flatMap((o) => o.clics.map((c) => c.image)));
  $("pos").textContent = `${image + 1} / ${n} · ${fmtTemps(image / fps)}${marques.has(image) ? " ●" : ""}`;
}

// ------------------------------------------------------------------ liste des personnes
function majObjets() {
  $("objets").replaceChildren(...objets.map((o) => el("div", { class: `objet${o.id === actif ? " actif" : ""}` },
    el("label", { class: "case", style: "margin:0; flex:1" },
      el("input", { type: "radio", name: "objet", checked: o.id === actif, onchange: () => { actif = o.id; majObjets(); dessiner(); } }),
      el("span", { class: "pastille", style: `background:${couleurDe(o.id)}` }),
      o.nom || `Personne ${o.id}`,
      el("small", { class: "discret" }, ` · ${o.clics.length} clic${o.clics.length > 1 ? "s" : ""}`)),
    objets.length > 1 && el("button", {
      class: "petit danger", title: "Retirer cette personne",
      onclick: () => {
        objets = objets.filter((x) => x.id !== o.id);
        if (actif === o.id) actif = objets[0].id;
        changement();
      },
    }, "✕"),
  )));
}

$("ajouter-objet").addEventListener("click", () => {
  const nid = Math.max(0, ...objets.map((o) => o.id)) + 1;
  objets.push({ id: nid, nom: `Personne ${nid}`, clics: [] });
  actif = nid;
  majObjets();
});

function choisirOutil(o) {
  outil = o;
  $("outil-plus").classList.toggle("actif", o === "plus");
  $("outil-moins").classList.toggle("actif", o === "moins");
}
$("outil-plus").addEventListener("click", () => choisirOutil("plus"));
$("outil-moins").addEventListener("click", () => choisirOutil("moins"));

// ------------------------------------------------------------------ clics sur l'image
const historique = [];
let minuteurSauvegarde = null;

function changement() {
  majObjets();
  majApercu(image);
  clearTimeout(minuteurSauvegarde);
  minuteurSauvegarde = setTimeout(() => api(`/api/travaux/${id}/selection`, { method: "POST", body: { objets } }).catch(() => {}), 800);
  majBoutons();
}

function cliquer(e, positif) {
  if (occupe()) return;
  const r = vue.getBoundingClientRect();
  const x = ((e.clientX - r.left) * vue.width) / r.width;
  const y = ((e.clientY - r.top) * vue.height) / r.height;
  const o = objets.find((o) => o.id === actif);
  const clic = { image, x: Math.round(x * 10) / 10, y: Math.round(y * 10) / 10, positif };
  o.clics.push(clic);
  historique.push({ oid: o.id, clic });
  changement();
}
vue.addEventListener("click", (e) => cliquer(e, outil === "plus" && !e.altKey));
vue.addEventListener("contextmenu", (e) => { e.preventDefault(); cliquer(e, false); });

function annuler() {
  const h = historique.pop();
  if (!h) return;
  const o = objets.find((o) => o.id === h.oid);
  if (o) o.clics = o.clics.filter((c) => c !== h.clic);
  if (h.clic.image !== image) allerA(h.clic.image);
  changement();
}
$("annuler").addEventListener("click", annuler);
$("effacer-image").addEventListener("click", () => {
  for (const o of objets) o.clics = o.clics.filter((c) => c.image !== image);
  changement();
});

// ------------------------------------------------------------------ navigation
const curseur = $("curseur");
function allerA(i) {
  image = Math.max(0, Math.min(n - 1, i));
  curseur.value = image;
  dessiner();
  majApercu(image);
  for (const k of [image + 1, image + 2, image - 1]) if (k >= 0 && k < n) imageDe(k);
}
curseur.addEventListener("input", () => allerA(+curseur.value));
$("prec").addEventListener("click", () => allerA(image - 1));
$("suiv").addEventListener("click", () => allerA(image + 1));
$("voir-suivi").addEventListener("change", dessiner);
document.addEventListener("keydown", (e) => {
  if (["INPUT", "SELECT"].includes(document.activeElement.tagName) && document.activeElement.type !== "range") return;
  if (e.key === "ArrowLeft") { e.preventDefault(); allerA(image - (e.shiftKey ? 10 : 1)); }
  if (e.key === "ArrowRight") { e.preventDefault(); allerA(image + (e.shiftKey ? 10 : 1)); }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); annuler(); }
});
$("roto").addEventListener("timeupdate", () => {
  if (!$("roto").paused) allerA(Math.round($("roto").currentTime * (travail.video?.fps || 25)));
});

// ------------------------------------------------------------------ suivi et clean plate
const occupe = () => travail.statut === "en_attente" || travail.statut === "en_cours";

function erreur(msg) {
  $("erreur").textContent = msg;
  $("erreur").hidden = !msg;
}

function majBoutons() {
  const pret = travail.statut === "selection" || travail.statut === "termine" || travail.statut === "erreur";
  const aDesClics = objets.some((o) => o.clics.length);
  $("suivre").disabled = !pret || !aDesClics || !moi.capacites.sam2;
  $("suivre").textContent = travail.suivi_ok ? "Relancer le suivi" : "Suivre sur toute la vidéo";
  $("nettoyer").disabled = !pret || !travail.suivi_ok;
  $("verif").hidden = !travail.suivi_ok;

  const enSuivi = occupe() && travail.etape === "suivi";
  const enFond = occupe() && travail.etape === "fond";
  for (const [bloc, actifBloc] of [["etat-suivi", enSuivi], ["etat-fond", enFond]]) {
    $(bloc).hidden = !actifBloc;
    if (actifBloc) {
      $(bloc).querySelector("span").style.width = (travail.progression || 0) + "%";
      $(bloc).querySelector("small").textContent = `${(travail.progression || 0).toFixed(0)} % — ${travail.message}`;
    }
  }
  $("voir-resultat").hidden = travail.statut !== "termine";
  vue.style.cursor = occupe() ? "progress" : "crosshair";
}

$("suivre").addEventListener("click", async () => {
  erreur("");
  try {
    travail = await api(`/api/travaux/${id}/suivre`, { method: "POST", body: { objets } });
    surveiller();
  } catch (e) { erreur(e.message); }
});

$("nettoyer").addEventListener("click", async () => {
  erreur("");
  try {
    travail = await api(`/api/travaux/${id}/nettoyer`, {
      method: "POST", body: { fond: $("fond").value, marge: parseFloat($("marge").value) },
    });
    surveiller();
  } catch (e) { erreur(e.message); }
});

let minuteur = null;
async function surveiller() {
  clearTimeout(minuteur);
  const avant = travail;
  try { travail = await api(`/api/travaux/${id}`); } catch { minuteur = setTimeout(surveiller, 3000); return; }
  const avantOccupe = avant.statut === "en_attente" || avant.statut === "en_cours";
  if (avantOccupe && avant.etape === "suivi" && !occupe() && travail.suivi_ok) {
    travail.suivi_version = Date.now();
    suivis.clear();
    $("roto").src = `/api/travaux/${id}/roto.mp4?v=${travail.suivi_version}`;
    dessiner();
  }
  if (travail.statut === "selection" && travail.erreur) erreur(travail.erreur);
  if (travail.statut === "erreur") erreur(travail.message);
  if (!n && travail.video) demarrer();
  majBoutons();
  if (occupe() || travail.statut === "en_attente") minuteur = setTimeout(surveiller, 1500);
}

function demarrer() {
  n = travail.video.n;
  curseur.max = n - 1;
  if (travail.suivi_ok) $("roto").src = `/api/travaux/${id}/roto.mp4`;
  const premiere = Math.min(...objets.flatMap((o) => o.clics.map((c) => c.image)), Infinity);
  allerA(isFinite(premiere) ? premiere : 0);
}

majObjets();
majBoutons();
if (travail.video) demarrer();
else { ctx.fillStyle = "#111"; ctx.fillRect(0, 0, vue.width, vue.height); $("pos").textContent = "Préparation de la vidéo…"; }
surveiller();
