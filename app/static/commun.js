// Fonctions partagées par toutes les pages.

export async function api(url, options = {}) {
  const opts = { credentials: "same-origin", ...options };
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
    opts.body = JSON.stringify(opts.body);
    opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  }
  const r = await fetch(url, opts);
  if (r.status === 401 && !url.endsWith("/api/connexion")) {
    location.href = "/connexion";
    throw new Error("Connexion requise.");
  }
  const json = (r.headers.get("content-type") || "").includes("json") ? await r.json() : null;
  if (!r.ok) throw new Error(messageErreur(json, r.status));
  return json;
}

export function messageErreur(json, status) {
  const d = json && json.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d) && d.length) return d.map((x) => x.msg).join(" ; ");
  return `Erreur ${status}`;
}

export function el(tag, attrs = {}, ...enfants) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (k in n && typeof v !== "string") n[k] = v;
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const e of enfants.flat()) if (e != null && e !== false) n.append(e instanceof Node ? e : String(e));
  return n;
}

export function fmtTemps(s) {
  if (!isFinite(s)) return "0:00";
  s = Math.max(0, s);
  const m = Math.floor(s / 60);
  return `${m}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
}

export function fmtDate(t) {
  if (!t) return "—";
  return new Date(t * 1000).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
}

let moiCache = null;

export async function initNav(page) {
  const moi = (moiCache ??= await api("/api/moi"));
  document.querySelectorAll(".barre-haut nav a").forEach((a) => a.classList.toggle("actif", a.dataset.page === page));
  const lienAdmin = document.querySelector('[data-page="admin"]');
  if (lienAdmin) lienAdmin.hidden = !(moi.auth && moi.admin);
  const compte = document.querySelector(".compte");
  if (compte && moi.auth) {
    compte.replaceChildren(...[
      el("span", {}, moi.nom),
      !moi.admin && el("button", { class: "petit", onclick: ouvrirMotDePasse }, "Mot de passe"),
      el("button", {
        class: "petit",
        onclick: async () => { await api("/api/deconnexion", { method: "POST" }); location.href = "/connexion"; },
      }, "Déconnexion"),
    ].filter(Boolean));
  }
  return moi;
}

function ouvrirMotDePasse() {
  const msg = el("div", { class: "message", hidden: true });
  const ancien = el("input", { type: "password", autocomplete: "current-password", required: true });
  const nouveau = el("input", { type: "password", autocomplete: "new-password", minlength: "8", required: true });
  const dlg = el("dialog", {},
    el("form", {
      onsubmit: async (e) => {
        e.preventDefault();
        try {
          await api("/api/mot-de-passe", { method: "POST", body: { ancien: ancien.value, nouveau: nouveau.value } });
          msg.className = "message ok"; msg.textContent = "Mot de passe changé."; msg.hidden = false;
          setTimeout(() => dlg.close(), 1200);
        } catch (err) {
          msg.className = "message erreur"; msg.textContent = err.message; msg.hidden = false;
        }
      },
    },
      el("h2", {}, "Changer mon mot de passe"),
      el("div", { class: "champ" }, el("label", {}, "Mot de passe actuel"), ancien),
      el("div", { class: "champ", style: "margin-top:.7rem" }, el("label", {}, "Nouveau mot de passe (8 caractères minimum)"), nouveau),
      el("div", { style: "margin-top:.8rem" }, msg),
      el("div", { class: "ligne", style: "margin-top:1rem; justify-content:flex-end" },
        el("button", { type: "button", onclick: () => dlg.close() }, "Annuler"),
        el("button", { class: "primaire" }, "Enregistrer")),
    ));
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
}
