import { api, el, fmtDate, fmtTemps, initNav, messageErreur } from "/static/commun.js";

const moi = await initNav("atelier");
document.getElementById("duree-max").textContent = moi.duree_max;

// ------------------------------------------------------------------ envoi
const form = document.getElementById("form-envoi");
const champFichier = document.getElementById("fichier");
const depot = document.getElementById("depot");
const bouton = document.getElementById("envoyer");
const erreur = document.getElementById("envoi-erreur");
const barre = document.getElementById("envoi-barre");
const etatEnvoi = document.getElementById("envoi-etat");
let fichier = null;

// options selon ce qui est installé sur le serveur et les choix faits
const selSelection = document.getElementById("selection");
const selFond = document.getElementById("fond");
const champMasque = document.getElementById("masque");
if (!moi.capacites.sam2) {
  selSelection.options[0].disabled = true;
  selSelection.options[0].textContent = "Au clic (SAM 2) : non installé";
  selSelection.value = "auto";
}
if (!moi.capacites.propainter) {
  selFond.options[0].disabled = true;
  selFond.options[0].textContent = "IA ProPainter : non installé";
  selFond.value = "rapide";
}
if (!moi.capacites.sam2 || !moi.capacites.propainter) {
  const manque = [!moi.capacites.sam2 && "SAM 2 (choisir une personne au clic)", !moi.capacites.propainter && "ProPainter (clean plate IA)"].filter(Boolean);
  const info = el("p", { class: "message", style: "margin-top:.8rem" },
    `Non installé sur ce serveur : ${manque.join(" et ")}. Voir « Outils d'IA » dans le README pour les installer. ` +
    "En attendant, choisissez « Toutes (automatique) » puis « Seulement ceux que je choisis » pour cliquer sur un personnage dans la vidéo.");
  document.getElementById("aide-selection").closest("p").after(info);
}
function majChamps() {
  const s = selSelection.value;
  document.getElementById("champ-type").hidden = s !== "auto";
  document.getElementById("champ-masque").hidden = s !== "importee";
  document.getElementById("champ-mode").hidden = selFond.value !== "rapide";
  document.getElementById("aide-selection").hidden = s !== "manuelle";
  // choix par points sur la vidéo : seulement avec la détection automatique
  document.getElementById("champ-qui").hidden = s !== "auto";
  const choixPoints = form.querySelector('input[name="qui"]:checked')?.value === "choix";
  document.getElementById("choix-zone").hidden = s !== "auto" || !choixPoints;
}
selSelection.addEventListener("change", majChamps);
selFond.addEventListener("change", majChamps);
majChamps();

const marge = document.getElementById("marge");
marge.addEventListener("input", () => (document.getElementById("marge-val").textContent = marge.value));

function choisir(f) {
  if (!f) return;
  fichier = f;
  document.getElementById("depot-titre").textContent = f.name;
  const info = document.getElementById("depot-info");
  info.textContent = `${(f.size / 1048576).toFixed(1)} Mo`;
  if (f.size > moi.max_mo * 1048576) {
    info.textContent += ` — trop lourd (maximum ${moi.max_mo} Mo)`;
    bouton.disabled = true;
    return;
  }
  bouton.disabled = false;
  const v = document.createElement("video");
  v.preload = "metadata";
  v.src = URL.createObjectURL(f);
  v.onloadedmetadata = () => {
    if (isFinite(v.duration)) {
      info.textContent += ` · ${fmtTemps(v.duration)} · ${v.videoWidth}×${v.videoHeight}`;
      if (v.duration > moi.duree_max) info.textContent += ` — seules ${moi.duree_max} s seront traitées : choisissez le début de l'extrait`;
    }
    URL.revokeObjectURL(v.src);
  };
  chargerChoix(f);
}

// ------------------------------------------------------------------ choix des personnages à effacer
const zoneChoix = document.getElementById("choix-zone");
const cadre = document.getElementById("choix-cadre");
const vChoix = document.getElementById("choix-video");
const calque = document.getElementById("choix-calque");
const points = document.getElementById("choix-points");
const attente = document.getElementById("choix-attente");
const msgChoix = document.getElementById("choix-msg");
const posChoix = document.getElementById("choix-position");
const btnChoix = document.getElementById("choix-lecture");
let cibles = []; // { x, y, t, calque }
let urlChoix = null;

const modeChoix = () => form.selection.value === "auto" && form.querySelector('input[name="qui"]:checked').value === "choix";
form.querySelectorAll('input[name="qui"]').forEach((r) => r.addEventListener("change", () => {
  majChamps();
  majChoix();
}));

function chargerChoix(f) {
  cibles.forEach((c) => URL.revokeObjectURL(c.calque));
  cibles = [];
  if (urlChoix) URL.revokeObjectURL(urlChoix);
  urlChoix = URL.createObjectURL(f);
  vChoix.src = urlChoix;
  cadre.hidden = false;
  document.getElementById("choix-transport").hidden = false;
  document.getElementById("choix-aide").textContent =
    "Mettez la vidéo sur un moment où le personnage est bien visible, puis cliquez au centre de lui. " +
    "Il se colore en violet : c'est lui qui sera effacé, et il sera suivi dans tout l'extrait. Vous pouvez en choisir plusieurs.";
  msgChoix.hidden = true;
  majChoix();
}

vChoix.addEventListener("error", () => {
  if (!vChoix.getAttribute("src")) return;
  msgChoix.className = "message erreur";
  msgChoix.textContent = "Votre navigateur ne sait pas lire ce format de vidéo, donc impossible de cliquer sur un personnage. " +
    "Convertissez-la en MP4 (H.264), par exemple avec HandBrake ou un convertisseur en ligne, puis redéposez-la.";
  msgChoix.hidden = false;
});

vChoix.addEventListener("loadedmetadata", () => {
  const d = parseFloat(form.debut.value) || 0;
  if (d > 0 && d < vChoix.duration) vChoix.currentTime = d;
  majChoix();
});
form.debut.addEventListener("change", () => {
  const d = parseFloat(form.debut.value) || 0;
  if (vChoix.duration && d < vChoix.duration) vChoix.currentTime = d;
  majChoix();
});
form.duree.addEventListener("change", majChoix);
form.type.addEventListener("change", () => {
  if (cibles.length) {
    msgChoix.className = "message";
    msgChoix.textContent = "Type de vidéo changé : si un personnage n'est plus bien détecté, supprimez-le et recliquez dessus.";
    msgChoix.hidden = false;
  }
});

btnChoix.addEventListener("click", () => (vChoix.paused ? vChoix.play() : vChoix.pause()));
vChoix.addEventListener("play", () => (btnChoix.textContent = "⏸"));
vChoix.addEventListener("pause", () => (btnChoix.textContent = "▶"));
vChoix.addEventListener("timeupdate", majChoix);
vChoix.addEventListener("seeked", majChoix);
posChoix.addEventListener("input", () => { if (vChoix.duration) vChoix.currentTime = (posChoix.value / 1000) * vChoix.duration; });
addEventListener("resize", majChoix);

// zone réellement occupée par l'image dans le lecteur (bandes noires exclues)
function rectImage() {
  const w0 = vChoix.clientWidth, h0 = vChoix.clientHeight, vw = vChoix.videoWidth, vh = vChoix.videoHeight;
  if (!vw || !vh) return null;
  const s = Math.min(w0 / vw, h0 / vh);
  return { x: (w0 - vw * s) / 2, y: (h0 - vh * s) / 2, w: vw * s, h: vh * s };
}

function plageTraitee() {
  const d = parseFloat(form.debut.value) || 0;
  const duree = Math.min(parseFloat(form.duree.value) || Infinity, moi.duree_max);
  return [d, d + duree];
}

function majChoix() {
  const t = vChoix.currentTime || 0;
  document.getElementById("choix-temps").textContent = `${fmtTemps(t)} / ${fmtTemps(vChoix.duration)}`;
  if (vChoix.duration) posChoix.value = (1000 * t) / vChoix.duration;
  const r = rectImage();
  const visibles = r ? cibles.filter((c) => Math.abs(c.t - t) < 0.25) : [];
  points.replaceChildren(...visibles.map((c) => el("span", { style: `left:${r.x + c.x * r.w}px; top:${r.y + c.y * r.h}px` })));
  const proche = visibles.sort((a, b) => Math.abs(a.t - t) - Math.abs(b.t - t))[0];
  calque.hidden = !proche;
  if (proche) {
    if (calque.getAttribute("src") !== proche.calque) calque.src = proche.calque;
    Object.assign(calque.style, { left: r.x + "px", top: r.y + "px", width: r.w + "px", height: r.h + "px" });
  }
  const [a, b] = plageTraitee();
  document.getElementById("choix-liste").replaceChildren(...cibles.map((c, i) => {
    const hors = c.t < a - 0.05 || c.t > b + 0.05;
    return el("span", { class: "puce" + (hors ? " hors" : ""), title: hors ? "Ce moment est en dehors de l'extrait traité" : "" },
      el("a", { href: "#", onclick: (e) => { e.preventDefault(); vChoix.pause(); vChoix.currentTime = c.t; } },
        `Personnage ${i + 1} · ${fmtTemps(c.t)}${hors ? " (hors extrait)" : ""}`),
      el("button", { type: "button", title: "Retirer", onclick: () => { URL.revokeObjectURL(c.calque); cibles.splice(i, 1); majChoix(); } }, "✕"));
  }));
}

cadre.addEventListener("click", async (e) => {
  const r = rectImage();
  if (!r || !attente.hidden) return;
  const b = vChoix.getBoundingClientRect();
  const x = (e.clientX - b.left - r.x) / r.w, y = (e.clientY - b.top - r.y) / r.h;
  if (x < 0 || x > 1 || y < 0 || y > 1) return;
  vChoix.pause();
  const t = vChoix.currentTime;
  if (cibles.length >= 10) { msgChoix.className = "message erreur"; msgChoix.textContent = "10 personnages maximum."; msgChoix.hidden = false; return; }

  // on envoie l'image affichée pour voir quelle silhouette sera retenue
  const c = document.createElement("canvas");
  const f = Math.min(1, 960 / vChoix.videoWidth);
  c.width = Math.round(vChoix.videoWidth * f);
  c.height = Math.round(vChoix.videoHeight * f);
  c.getContext("2d").drawImage(vChoix, 0, 0, c.width, c.height);
  const image = await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.9));
  const fd = new FormData();
  fd.append("image", image, "image.jpg");
  fd.append("type", form.type.value);
  fd.append("x", x);
  fd.append("y", y);
  attente.hidden = false;
  msgChoix.hidden = true;
  try {
    const rep = await fetch("/api/selection", { method: "POST", body: fd, credentials: "same-origin" });
    if (rep.status === 401) return (location.href = "/connexion");
    if (!rep.ok) {
      const j = await rep.json().catch(() => null);
      throw new Error(messageErreur(j, rep.status));
    }
    cibles.push({ x, y, t, calque: URL.createObjectURL(await rep.blob()) });
  } catch (err) {
    msgChoix.className = "message erreur";
    msgChoix.textContent = err.message;
    msgChoix.hidden = false;
  } finally {
    attente.hidden = true;
    majChoix();
  }
});

depot.addEventListener("click", () => champFichier.click());
depot.addEventListener("keydown", (e) => (e.key === "Enter" || e.key === " ") && champFichier.click());
champFichier.addEventListener("change", () => choisir(champFichier.files[0]));
["dragenter", "dragover"].forEach((t) => depot.addEventListener(t, (e) => { e.preventDefault(); depot.classList.add("survol"); }));
["dragleave", "drop"].forEach((t) => depot.addEventListener(t, (e) => { e.preventDefault(); depot.classList.remove("survol"); }));
depot.addEventListener("drop", (e) => choisir(e.dataTransfer.files[0]));

form.addEventListener("submit", (e) => {
  e.preventDefault();
  if (!fichier) return;
  erreur.hidden = true;
  if (selSelection.value === "importee" && !champMasque.files[0]) {
    erreur.textContent = "Choisissez la vidéo de masque à importer.";
    erreur.hidden = false;
    return;
  }
  if (modeChoix()) {
    const [a, b] = plageTraitee();
    const valides = cibles.filter((c) => c.t >= a - 0.05 && c.t <= b + 0.05);
    if (!valides.length) {
      erreur.textContent = cibles.length
        ? "Les personnages choisis sont en dehors de l'extrait traité (vérifiez le début et la durée)."
        : "Cliquez sur au moins un personnage dans la vidéo, ou choisissez « Tous les personnages ».";
      erreur.hidden = false;
      return;
    }
  }
  const fd = new FormData();
  fd.append("fichier", fichier);
  if (selSelection.value === "importee") fd.append("masque", champMasque.files[0]);
  for (const nom of ["selection", "fond", "type", "mode", "debut", "duree", "largeur", "marge"]) fd.append(nom, form[nom].value || "0");
  if (modeChoix()) {
    const [a, b] = plageTraitee();
    fd.append("cibles", JSON.stringify(cibles
      .filter((c) => c.t >= a - 0.05 && c.t <= b + 0.05)
      .map(({ x, y, t }) => ({ x, y, t }))));
  }

  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/travaux");
  xhr.responseType = "json";
  barre.hidden = false;
  bouton.disabled = true;
  xhr.upload.onprogress = (ev) => {
    if (!ev.lengthComputable) return;
    const pct = (100 * ev.loaded) / ev.total;
    barre.firstElementChild.style.width = pct + "%";
    etatEnvoi.textContent = pct < 100 ? `Envoi… ${pct.toFixed(0)} %` : "Vérification de la vidéo…";
  };
  xhr.onload = () => {
    barre.hidden = true;
    bouton.disabled = false;
    etatEnvoi.textContent = "";
    if (xhr.status === 401) return (location.href = "/connexion");
    if (xhr.status >= 400) {
      erreur.textContent = messageErreur(xhr.response, xhr.status);
      erreur.hidden = false;
      return;
    }
    etatEnvoi.textContent = "Vidéo envoyée, traitement lancé.";
    if (xhr.response?.params?.selection === "manuelle") return (location.href = `/selection?travail=${xhr.response.id}`);
    rafraichir();
  };
  xhr.onerror = () => {
    barre.hidden = true;
    bouton.disabled = false;
    erreur.textContent = "L'envoi a échoué (connexion interrompue ?).";
    erreur.hidden = false;
  };
  xhr.send(fd);
});

// ------------------------------------------------------------------ liste des travaux
const conteneur = document.getElementById("travaux");
const cartes = new Map();
const TYPES = { reel: "Vraie vidéo", anime: "Dessin animé", objet: "Autre" };
const MODES = { auto: "caméra auto", fixe: "caméra fixe", mobile: "caméra qui bouge", propainter: "clean plate IA" };
const STATUTS = { en_attente: "En attente", en_cours: "En cours", termine: "Terminé", erreur: "Erreur", selection: "À sélectionner" };
const SELECTIONS = { manuelle: "sélection au clic", auto: null, importee: "masque importé" };
const ETAPES = { preparation: "Préparation", suivi: "Suivi des personnes", fond: "Clean plate" };

function comparateur(t) {
  const base = `/api/travaux/${t.id}/`;
  const dessous = el("video", { src: base + "fond.mp4", poster: base + "apercu.jpg", muted: true, playsInline: true, loop: true, preload: "metadata" });
  const dessus = el("video", { class: "dessus", src: base + "original.mp4", poster: base + "apercu.jpg", muted: true, playsInline: true, loop: true, preload: "metadata" });
  const sep = el("div", { class: "separateur" });
  const etiquetteG = el("span", { class: "etiquette gauche" }, "Original");
  const curseur = el("input", {
    type: "range", min: "0", max: "100", value: "50", "aria-label": "Comparer",
    oninput: () => {
      dessus.style.clipPath = `inset(0 ${100 - curseur.value}% 0 0)`;
      sep.style.left = curseur.value + "%";
    },
  });
  const cadre = el("div", { class: "comparateur" }, dessous, dessus, sep, etiquetteG, el("span", { class: "etiquette droite" }, "Fond restauré"), curseur);
  if (t.resultat) cadre.style.aspectRatio = `${t.resultat.largeur} / ${t.resultat.hauteur}`;

  const synchro = () => { if (Math.abs(dessus.currentTime - dessous.currentTime) > 0.08) dessus.currentTime = dessous.currentTime; };
  dessous.addEventListener("timeupdate", synchro);
  const lecture = el("button", {
    class: "petit",
    onclick: async () => {
      if (dessous.paused) { await Promise.all([dessous.play(), dessus.play()]); lecture.textContent = "Pause"; }
      else { dessous.pause(); dessus.pause(); lecture.textContent = "Lecture"; }
    },
  }, "Lecture");
  const vue = el("select", {
    style: "width:auto",
    onchange: () => {
      const t0 = dessous.currentTime;
      dessus.src = base + vue.value;
      etiquetteG.textContent = vue.value === "masque.mp4" ? "Masque" : "Original";
      dessus.addEventListener("loadedmetadata", () => { dessus.currentTime = t0; if (!dessous.paused) dessus.play(); }, { once: true });
    },
  }, el("option", { value: "original.mp4" }, "Original ↔ fond"), el("option", { value: "masque.mp4" }, "Masque ↔ fond"));
  return el("div", {}, cadre, el("div", { class: "ligne", style: "margin-top:.5rem" }, lecture, vue,
    el("small", { class: "discret" }, "Glissez sur l'image pour comparer")));
}

function majCarte(t) {
  let c = cartes.get(t.id);
  if (!c) {
    c = {
      racine: el("article", { class: "carte travail" }),
      badge: el("span", { class: "badge" }),
      meta: el("small", {}),
      prog: el("div", {}, el("div", { class: "barre-progression" }, el("span")), el("small", {})),
      resultat: el("div", {}),
      actions: el("div", { class: "ligne actions" }),
      statut: null,
    };
    c.racine.append(el("div", { class: "entete" }, el("strong", { title: t.nom_fichier }, t.nom_fichier), c.badge), c.meta, c.prog, c.resultat, c.actions);
    cartes.set(t.id, c);
  }
  c.badge.className = `badge ${t.statut}`;
  c.badge.textContent = STATUTS[t.statut] || t.statut;
  const p = t.params;
  const r = t.resultat;
  const sel = p.selection || "auto";
  c.meta.textContent = [
    sel === "auto" ? TYPES[p.type] : SELECTIONS[sel],
    sel === "auto" ? (p.cibles?.length ? `${p.cibles.length} personnage${p.cibles.length > 1 ? "s" : ""} choisi${p.cibles.length > 1 ? "s" : ""}` : "tous les personnages") : null,
    r ? MODES[r.mode] + (p.mode === "auto" && r.mode !== "propainter" ? " (détectée)" : "")
      : p.fond === "propainter" ? MODES.propainter : MODES[p.mode],
    r ? `${r.duree} s · ${r.largeur}×${r.hauteur}` : null,
    moi.admin && moi.auth ? `par ${t.proprietaire}` : null, fmtDate(t.cree_le),
  ].filter(Boolean).join(" · ");

  const actif = t.statut === "en_attente" || t.statut === "en_cours";
  c.prog.firstElementChild.hidden = !actif;
  c.prog.firstElementChild.firstElementChild.style.width = (t.progression || 0) + "%";
  c.prog.hidden = !(actif || t.statut === "erreur" || t.statut === "selection");
  c.prog.lastElementChild.textContent = actif
    ? `${ETAPES[t.etape] || ""} · ${(t.progression || 0).toFixed(0)} % — ${t.message}` : t.message;
  c.prog.lastElementChild.style.color = t.statut === "erreur" ? "var(--erreur)" : "";

  const cleEtat = `${t.statut}:${t.etape}:${t.suivi_ok}`;
  if (c.statut !== cleEtat) {
    c.statut = cleEtat;
    c.resultat.replaceChildren();
    if (t.statut === "termine") {
      c.resultat.append(comparateur(t));
      if (r && r.couverture === 0) c.resultat.append(el("p", { class: "message", style: "margin-top:.6rem" }, "Aucun personnage n'a été détecté. Essayez un autre type de vidéo."));
    }
    const base = `/api/travaux/${t.id}/`;
    const lienSelection = `/selection?travail=${t.id}`;
    c.actions.replaceChildren(...[
      t.statut === "selection" && el("a", { class: "bouton primaire petit", href: lienSelection },
        t.suivi_ok ? "Vérifier et créer le clean plate" : "Sélectionner les personnes"),
      actif && t.etape !== "preparation" && sel === "manuelle" && el("a", { class: "bouton petit", href: lienSelection }, "Suivre l'avancement"),
      t.statut === "termine" && el("a", { class: "bouton primaire petit", href: `/studio?travail=${t.id}` }, "Ouvrir dans le Studio"),
      t.statut === "termine" && t.video && moi.capacites.sam2 && el("a", { class: "bouton petit", href: lienSelection }, "Modifier la sélection"),
      t.statut === "termine" && el("a", { class: "bouton petit", href: base + "fond.mp4?telecharger=1" }, "Télécharger le fond"),
      t.statut === "termine" && el("a", { class: "bouton petit", href: base + "masque.mp4?telecharger=1" }, "Masque"),
      (t.statut === "erreur" || t.statut === "termine") && el("button", {
        class: "petit",
        onclick: async () => { await api(base + "relancer", { method: "POST" }); rafraichir(); },
      }, "Relancer"),
      el("span", { class: "espace" }),
      el("button", {
        class: "petit danger",
        onclick: async () => {
          if (!confirm(`Supprimer « ${t.nom_fichier} » et ses résultats ?`)) return;
          await api(`/api/travaux/${t.id}`, { method: "DELETE" });
          c.racine.remove();
          cartes.delete(t.id);
          rafraichir();
        },
      }, "Supprimer"),
    ].filter(Boolean));

  }
  return c.racine;
}

let minuteur = null;
async function rafraichir() {
  clearTimeout(minuteur);
  let liste = [];
  try {
    liste = await api("/api/travaux");
  } catch {
    minuteur = setTimeout(rafraichir, 5000);
    return;
  }
  const ids = new Set(liste.map((t) => t.id));
  for (const [id, c] of cartes) if (!ids.has(id)) { c.racine.remove(); cartes.delete(id); }
  liste.forEach((t, i) => {
    const n = majCarte(t);
    if (conteneur.children[i] !== n) conteneur.insertBefore(n, conteneur.children[i] || null);
  });
  document.getElementById("vide").hidden = liste.length > 0;
  const enFile = liste.filter((t) => t.statut === "en_attente").length;
  document.getElementById("file-info").textContent = enFile ? `${enFile} en attente` : "";
  if (liste.some((t) => t.statut === "en_attente" || t.statut === "en_cours")) minuteur = setTimeout(rafraichir, 1500);
}
rafraichir();
