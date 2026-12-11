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
}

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
  const fd = new FormData();
  fd.append("fichier", fichier);
  for (const nom of ["type", "mode", "debut", "duree", "largeur", "marge"]) fd.append(nom, form[nom].value || "0");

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
const MODES = { auto: "caméra auto", fixe: "caméra fixe", mobile: "caméra qui bouge" };
const STATUTS = { en_attente: "En attente", en_cours: "En cours", termine: "Terminé", erreur: "Erreur" };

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
  c.meta.textContent = [
    TYPES[p.type], r ? MODES[r.mode] + (p.mode === "auto" ? " (détectée)" : "") : MODES[p.mode],
    r ? `${r.duree} s · ${r.largeur}×${r.hauteur}` : null,
    moi.admin && moi.auth ? `par ${t.proprietaire}` : null, fmtDate(t.cree_le),
  ].filter(Boolean).join(" · ");

  const actif = t.statut === "en_attente" || t.statut === "en_cours";
  c.prog.hidden = !(actif || t.statut === "erreur");
  c.prog.firstElementChild.hidden = !actif;
  c.prog.firstElementChild.firstElementChild.style.width = (t.progression || 0) + "%";
  c.prog.lastElementChild.textContent = actif ? `${(t.progression || 0).toFixed(0)} % — ${t.message}` : t.message;
  c.prog.lastElementChild.style.color = t.statut === "erreur" ? "var(--erreur)" : "";

  if (c.statut !== t.statut) {
    c.statut = t.statut;
    c.resultat.replaceChildren();
    if (t.statut === "termine") {
      c.resultat.append(comparateur(t));
      if (r && r.couverture === 0) c.resultat.append(el("p", { class: "message", style: "margin-top:.6rem" }, "Aucun personnage n'a été détecté. Essayez un autre type de vidéo."));
    }
    const base = `/api/travaux/${t.id}/`;
    c.actions.replaceChildren(
      t.statut === "termine" && el("a", { class: "bouton primaire petit", href: `/studio?travail=${t.id}` }, "Ouvrir dans le Studio"),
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
    );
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
