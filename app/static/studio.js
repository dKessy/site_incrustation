// Studio live : décor (vidéo restaurée) + webcam détourée en temps réel, composés dans un <canvas>.
import { api, el, fmtTemps, initNav } from "/static/commun.js";

const MEDIAPIPE = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14";
const MODELE_IA = "https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter/float16/latest/selfie_segmenter.tflite";
const LARGEUR_PERSONNE_MAX = 960;

await initNav("studio");

const $ = (id) => document.getElementById(id);
const scene = $("scene");
const ctx = scene.getContext("2d");

// ------------------------------------------------------------------ réglages
const DEFAUT = {
  methode: "ia", seuil: 0.5, douceur: 0.15, flou: 2,
  tolerance: 45, adoucissement: 25, despill: true, cle: "#00ff00",
  echelle: 0.75, x: 0.5, y: 1.0, lum: 100, contraste: 100, satu: 100, teinte: 0,
  miroir: true, ombre: true, dessin: false,
};
let reg = { ...DEFAUT };
try { Object.assign(reg, JSON.parse(localStorage.getItem("studio-reglages") || "{}")); } catch {}
const sauver = () => { try { localStorage.setItem("studio-reglages", JSON.stringify(reg)); } catch {} };

const champs = [...document.querySelectorAll("[data-reg]")];
function afficherReglages() {
  for (const c of champs) {
    const k = c.dataset.reg;
    if (c.type === "checkbox") c.checked = !!reg[k];
    else c.value = reg[k];
    const o = document.querySelector(`output[data-pour="${k}"]`);
    if (o) o.textContent = typeof reg[k] === "number" ? +(+reg[k]).toFixed(2) : reg[k];
  }
  $("couleur-cle").value = reg.cle;
  $("reglages-ia").hidden = reg.methode !== "ia";
  $("reglages-chroma").hidden = reg.methode !== "chroma";
}
for (const c of champs) {
  c.addEventListener("input", () => {
    const k = c.dataset.reg;
    reg[k] = c.type === "checkbox" ? c.checked : c.type === "range" ? parseFloat(c.value) : c.value;
    afficherReglages();
    sauver();
    if (k === "methode" && reg.methode === "ia") chargerIA();
  });
}
$("couleur-cle").addEventListener("input", (e) => { reg.cle = e.target.value; sauver(); });
$("reinit").addEventListener("click", () => { reg = { ...DEFAUT, methode: reg.methode, cle: reg.cle }; sauver(); afficherReglages(); });
afficherReglages();

// ------------------------------------------------------------------ décor
const fond = el("video", { playsInline: true, preload: "auto", loop: true });
let fondImage = null;
const choixFond = $("choix-fond");
const fichierFond = $("fichier-fond");

async function listerFonds() {
  let travaux = [];
  try { travaux = (await api("/api/travaux")).filter((t) => t.statut === "termine"); } catch {}
  choixFond.replaceChildren(
    el("option", { value: "" }, travaux.length ? "— Choisir un décor —" : "— Aucun décor traité pour l'instant —"),
    ...travaux.map((t) => el("option", { value: `/api/travaux/${t.id}/fond.mp4` }, t.nom_fichier)),
    el("option", { value: "@fichier" }, "Fichier de cet ordinateur…"),
  );
  const id = new URLSearchParams(location.search).get("travail");
  if (id && travaux.some((t) => t.id === id)) {
    choixFond.value = `/api/travaux/${id}/fond.mp4`;
    chargerFond(choixFond.value, travaux.find((t) => t.id === id).nom_fichier);
  }
}

function chargerFond(url, nom, estImage = false) {
  fond.pause();
  fondImage = null;
  $("info-fond").textContent = "Chargement…";
  if (estImage) {
    const img = new Image();
    img.onload = () => {
      fondImage = img;
      fond.removeAttribute("src"); fond.load();
      tailleScene(img.naturalWidth, img.naturalHeight);
      $("info-fond").textContent = `${nom} · image ${img.naturalWidth}×${img.naturalHeight}`;
    };
    img.src = url;
    return;
  }
  fond.src = url;
  fond.onloadedmetadata = () => {
    tailleScene(fond.videoWidth, fond.videoHeight);
    $("info-fond").textContent = `${nom} · ${fmtTemps(fond.duration)} · ${fond.videoWidth}×${fond.videoHeight}`;
  };
  fond.onerror = () => ($("info-fond").textContent = "Impossible de lire cette vidéo dans le navigateur.");
}

function tailleScene(w, h) {
  // Taille de travail : au moins 720 px de haut si possible, au plus 1920 de large.
  const f = Math.min(1920 / w, Math.max(1, 720 / h));
  scene.width = Math.round(w * f);
  scene.height = Math.round(h * f);
}

choixFond.addEventListener("change", () => {
  if (choixFond.value === "@fichier") return fichierFond.click();
  if (choixFond.value) chargerFond(choixFond.value, choixFond.selectedOptions[0].textContent);
});
fichierFond.addEventListener("change", () => {
  const f = fichierFond.files[0];
  if (f) chargerFond(URL.createObjectURL(f), f.name, f.type.startsWith("image/"));
});
listerFonds();

// transport
const btnLecture = $("lecture");
async function basculerLecture() {
  preparerAudio();
  if (fond.paused) { try { await fond.play(); } catch {} } else fond.pause();
}
btnLecture.addEventListener("click", basculerLecture);
$("debut").addEventListener("click", () => (fond.currentTime = 0));
$("boucle").addEventListener("change", (e) => (fond.loop = e.target.checked));
fond.addEventListener("play", () => (btnLecture.textContent = "⏸ Pause"));
fond.addEventListener("pause", () => (btnLecture.textContent = "▶ Lecture"));
const position = $("position");
let deplacePosition = false;
position.addEventListener("input", () => { deplacePosition = true; if (fond.duration) fond.currentTime = (position.value / 1000) * fond.duration; });
position.addEventListener("change", () => (deplacePosition = false));
fond.addEventListener("timeupdate", () => {
  $("temps").textContent = `${fmtTemps(fond.currentTime)} / ${fmtTemps(fond.duration)}`;
  if (!deplacePosition && fond.duration) position.value = (1000 * fond.currentTime) / fond.duration;
});
$("plein-ecran").addEventListener("click", () => scene.requestFullscreen?.());
document.addEventListener("keydown", (e) => {
  if (e.code === "Space" && !["INPUT", "SELECT", "BUTTON"].includes(document.activeElement.tagName)) { e.preventDefault(); basculerLecture(); }
});

// ------------------------------------------------------------------ caméra
const cam = el("video", { playsInline: true, muted: true });
let fluxCam = null;
const choixCamera = $("choix-camera");

async function demarrerCamera(deviceId) {
  if (!navigator.mediaDevices?.getUserMedia) {
    $("info-camera").textContent = "Caméra indisponible : ouvrez le site en https ou sur localhost.";
    return;
  }
  fluxCam?.getTracks().forEach((t) => t.stop());
  try {
    fluxCam = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 1280 }, height: { ideal: 720 }, ...(deviceId ? { deviceId: { exact: deviceId } } : {}) },
      audio: false,
    });
  } catch (e) {
    $("info-camera").textContent = "Accès à la caméra refusé ou impossible : " + e.message;
    return;
  }
  cam.srcObject = fluxCam;
  await cam.play();
  $("camera").textContent = "Couper la caméra";
  $("camera").classList.remove("primaire");
  const s = fluxCam.getVideoTracks()[0].getSettings();
  $("info-camera").textContent = `${s.width}×${s.height}`;
  const appareils = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput");
  choixCamera.replaceChildren(...appareils.map((d, i) => el("option", { value: d.deviceId }, d.label || `Caméra ${i + 1}`)));
  choixCamera.value = s.deviceId || "";
  choixCamera.hidden = appareils.length < 2;
  if (reg.methode === "ia") chargerIA();
}

$("camera").addEventListener("click", () => {
  if (fluxCam) {
    fluxCam.getTracks().forEach((t) => t.stop());
    fluxCam = null;
    cam.srcObject = null;
    $("camera").textContent = "Activer la caméra";
    $("camera").classList.add("primaire");
    $("info-camera").textContent = "";
    return;
  }
  demarrerCamera();
});
choixCamera.addEventListener("change", () => demarrerCamera(choixCamera.value));

// ------------------------------------------------------------------ détourage IA (MediaPipe, dans le navigateur)
let segmenteur = null;
let chargementIA = null;

function chargerIA() {
  if (chargementIA) return chargementIA;
  $("info-ia").textContent = "Chargement du modèle IA…";
  chargementIA = (async () => {
    try {
      const { FilesetResolver, ImageSegmenter } = await import(`${MEDIAPIPE}/vision_bundle.mjs`);
      const vision = await FilesetResolver.forVisionTasks(`${MEDIAPIPE}/wasm`);
      const options = (delegate) => ({
        baseOptions: { modelAssetPath: MODELE_IA, delegate },
        runningMode: "VIDEO", outputConfidenceMasks: true, outputCategoryMask: false,
      });
      try {
        segmenteur = await ImageSegmenter.createFromOptions(vision, options("GPU"));
      } catch {
        segmenteur = await ImageSegmenter.createFromOptions(vision, options("CPU"));
      }
      $("info-ia").textContent = "Modèle IA prêt.";
    } catch (e) {
      chargementIA = null;
      $("info-ia").textContent = "Le modèle IA n'a pas pu se charger (" + e.message + "). Essayez le mode fond vert.";
    }
  })();
  return chargementIA;
}

// ------------------------------------------------------------------ fabrication de l'image détourée
const personne = document.createElement("canvas");
const pctx = personne.getContext("2d", { willReadFrequently: true });
const masque = document.createElement("canvas");
const mctx = masque.getContext("2d");
let donneesMasque = null;
let tempsCam = -1;
let personnePrete = false;

function tailleCanvas(c, w, h) {
  if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
}

function smooth(a, b, x) {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a || 1e-6)));
  return t * t * (3 - 2 * t);
}

function hexVersRgb(h) {
  const n = parseInt(h.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function majPersonne() {
  const f = Math.min(1, LARGEUR_PERSONNE_MAX / cam.videoWidth);
  const w = Math.round(cam.videoWidth * f), h = Math.round(cam.videoHeight * f);
  tailleCanvas(personne, w, h);

  if (reg.methode === "ia") {
    if (!segmenteur) { personnePrete = false; return; }
    segmenteur.segmentForVideo(cam, performance.now(), (res) => {
      const m = res.confidenceMasks[res.confidenceMasks.length - 1];
      const mw = m.width, mh = m.height, conf = m.getAsFloat32Array();
      tailleCanvas(masque, mw, mh);
      if (!donneesMasque || donneesMasque.width !== mw || donneesMasque.height !== mh) donneesMasque = mctx.createImageData(mw, mh);
      const d = donneesMasque.data;
      const a = reg.seuil - reg.douceur / 2, b = reg.seuil + reg.douceur / 2;
      for (let i = 0, j = 3; i < conf.length; i++, j += 4) d[j] = 255 * smooth(a, b, conf[i]);
      mctx.putImageData(donneesMasque, 0, 0);
    });
    pctx.globalCompositeOperation = "source-over";
    pctx.filter = "none";
    pctx.clearRect(0, 0, w, h);
    pctx.drawImage(cam, 0, 0, w, h);
    pctx.globalCompositeOperation = "destination-in";
    pctx.filter = reg.flou > 0 ? `blur(${reg.flou}px)` : "none";
    pctx.drawImage(masque, 0, 0, w, h);
    pctx.globalCompositeOperation = "source-over";
    pctx.filter = "none";
  } else {
    pctx.clearRect(0, 0, w, h);
    pctx.drawImage(cam, 0, 0, w, h);
  }

  if (reg.methode === "chroma" || reg.dessin) {
    const img = pctx.getImageData(0, 0, w, h);
    const d = img.data;
    if (reg.methode === "chroma") incrustationChroma(d);
    if (reg.dessin) styleDessin(d);
    pctx.putImageData(img, 0, 0);
  }
  personnePrete = true;
}

function incrustationChroma(d) {
  const [kr, kg, kb] = hexVersRgb(reg.cle);
  const kcb = -0.168736 * kr - 0.331264 * kg + 0.5 * kb;
  const kcr = 0.5 * kr - 0.418688 * kg - 0.081312 * kb;
  const tol = reg.tolerance, dou = reg.adoucissement;
  // canal dominant de la couleur clé (pour retirer les reflets)
  const dom = kg >= kr && kg >= kb ? 1 : kb >= kr ? 2 : 0;
  for (let i = 0; i < d.length; i += 4) {
    const r = d[i], g = d[i + 1], b = d[i + 2];
    const cb = -0.168736 * r - 0.331264 * g + 0.5 * b;
    const cr = 0.5 * r - 0.418688 * g - 0.081312 * b;
    const dist = Math.hypot(cb - kcb, cr - kcr);
    d[i + 3] = 255 * Math.min(1, Math.max(0, (dist - tol) / dou));
    if (reg.despill) {
      const autres = dom === 1 ? Math.max(r, b) : dom === 2 ? Math.max(r, g) : Math.max(g, b);
      if (d[i + dom] > autres) d[i + dom] = autres;
    }
  }
}

function styleDessin(d) {
  const pas = 48;
  for (let i = 0; i < d.length; i += 4) {
    d[i] = Math.round(d[i] / pas) * pas;
    d[i + 1] = Math.round(d[i + 1] / pas) * pas;
    d[i + 2] = Math.round(d[i + 2] / pas) * pas;
  }
}

$("auto-cle").addEventListener("click", () => {
  if (!cam.videoWidth) return alert("Activez d'abord la caméra.");
  const c = document.createElement("canvas");
  c.width = 64; c.height = 36;
  const x = c.getContext("2d", { willReadFrequently: true });
  x.drawImage(cam, 0, 0, 64, 36);
  let r = 0, g = 0, b = 0, n = 0;
  for (const [x0, y0] of [[0, 0], [56, 0], [0, 28], [56, 28]]) {
    const d = x.getImageData(x0, y0, 8, 8).data;
    for (let i = 0; i < d.length; i += 4) { r += d[i]; g += d[i + 1]; b += d[i + 2]; n++; }
  }
  const hex = (v) => Math.round(v / n).toString(16).padStart(2, "0");
  reg.cle = `#${hex(r)}${hex(g)}${hex(b)}`;
  sauver();
  afficherReglages();
});

// ------------------------------------------------------------------ composition
let cadrePersonne = null; // zone occupée par la personne sur la scène (pour la déplacer à la souris)

function dessiner() {
  requestAnimationFrame(dessiner);
  const W = scene.width, H = scene.height;
  ctx.filter = "none";
  if (fondImage) ctx.drawImage(fondImage, 0, 0, W, H);
  else if (fond.readyState >= 2) ctx.drawImage(fond, 0, 0, W, H);
  else {
    ctx.fillStyle = "#111";
    ctx.fillRect(0, 0, W, H);
    ctx.fillStyle = "#666";
    ctx.font = `${Math.round(H / 24)}px system-ui, sans-serif`;
    ctx.textAlign = "center";
    ctx.fillText("Choisissez un décor à droite", W / 2, H / 2);
  }

  cadrePersonne = null;
  if (!fluxCam || cam.readyState < 2) return;
  if (cam.currentTime !== tempsCam) { tempsCam = cam.currentTime; majPersonne(); }
  if (!personnePrete) return;

  const h = reg.echelle * H;
  const w = (h * personne.width) / personne.height;
  const cx = reg.x * W, bas = reg.y * H;
  cadrePersonne = { x: cx - w / 2, y: bas - h, w, h };

  ctx.save();
  ctx.filter = `brightness(${reg.lum}%) contrast(${reg.contraste}%) saturate(${reg.satu}%) hue-rotate(${reg.teinte}deg)`;
  if (reg.ombre) {
    ctx.shadowColor = "rgba(0,0,0,.45)";
    ctx.shadowBlur = h * 0.04;
    ctx.shadowOffsetX = h * 0.015;
    ctx.shadowOffsetY = h * 0.01;
  }
  ctx.translate(cx, bas);
  if (reg.miroir) ctx.scale(-1, 1);
  ctx.drawImage(personne, -w / 2, -h, w, h);
  ctx.restore();
}
requestAnimationFrame(dessiner);

// déplacer / redimensionner à la souris ou au doigt
let glisse = null;
function versScene(e) {
  const r = scene.getBoundingClientRect();
  return { x: ((e.clientX - r.left) * scene.width) / r.width, y: ((e.clientY - r.top) * scene.height) / r.height };
}
scene.addEventListener("pointerdown", (e) => {
  const p = versScene(e);
  const c = cadrePersonne;
  if (!c || p.x < c.x || p.x > c.x + c.w || p.y < c.y || p.y > c.y + c.h) return;
  glisse = { dx: p.x - reg.x * scene.width, dy: p.y - reg.y * scene.height };
  scene.setPointerCapture(e.pointerId);
  scene.classList.add("glisse");
});
scene.addEventListener("pointermove", (e) => {
  if (!glisse) return;
  const p = versScene(e);
  reg.x = Math.min(1, Math.max(0, (p.x - glisse.dx) / scene.width));
  reg.y = Math.min(1.5, Math.max(0, (p.y - glisse.dy) / scene.height));
  afficherReglages();
});
scene.addEventListener("pointerup", () => { if (glisse) { glisse = null; scene.classList.remove("glisse"); sauver(); } });
scene.addEventListener("wheel", (e) => {
  if (!cadrePersonne) return;
  e.preventDefault();
  reg.echelle = Math.min(2, Math.max(0.1, reg.echelle * (1 - e.deltaY * 0.001)));
  afficherReglages();
  sauver();
}, { passive: false });

// ------------------------------------------------------------------ son et enregistrement
let audioCtx = null, sortieAudio = null;
function preparerAudio() {
  if (audioCtx) return audioCtx.resume();
  audioCtx = new AudioContext();
  sortieAudio = audioCtx.createMediaStreamDestination();
  const src = audioCtx.createMediaElementSource(fond);
  src.connect(audioCtx.destination); // on entend le décor
  src.connect(sortieAudio);          // et il part dans l'enregistrement
}

let enregistreur = null, micro = null, debutRec = 0, minuteurRec = null;
const btnRec = $("rec");

async function demarrerEnregistrement() {
  preparerAudio();
  await audioCtx.resume();
  if ($("rec-micro").checked) {
    try {
      micro = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      micro.noeud = audioCtx.createMediaStreamSource(micro);
      micro.noeud.connect(sortieAudio);
    } catch (e) {
      alert("Micro indisponible : " + e.message);
      micro = null;
    }
  }
  const flux = new MediaStream([...scene.captureStream(30).getVideoTracks(), ...sortieAudio.stream.getAudioTracks()]);
  const type = ["video/mp4;codecs=avc1,mp4a", "video/webm;codecs=vp9,opus", "video/webm;codecs=vp8,opus", "video/webm", "video/mp4"]
    .find((t) => MediaRecorder.isTypeSupported(t)) || "";
  const morceaux = [];
  enregistreur = new MediaRecorder(flux, { mimeType: type || undefined, videoBitsPerSecond: 8_000_000 });
  enregistreur.ondataavailable = (e) => e.data.size && morceaux.push(e.data);
  enregistreur.onstop = () => {
    const blob = new Blob(morceaux, { type: enregistreur.mimeType || "video/webm" });
    const ext = blob.type.includes("mp4") ? "mp4" : "webm";
    const nom = `incrustation-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.${ext}`;
    $("enregistrements").prepend(el("a", { href: URL.createObjectURL(blob), download: nom }, `⬇ ${nom} (${(blob.size / 1048576).toFixed(1)} Mo)`));
    flux.getTracks().forEach((t) => t.kind === "video" && t.stop());
    if (micro) { micro.noeud.disconnect(); micro.getTracks().forEach((t) => t.stop()); micro = null; }
    enregistreur = null;
    btnRec.textContent = "● Enregistrer";
    $("indic-rec").hidden = true;
    clearInterval(minuteurRec);
  };
  if ($("rec-depuis-debut").checked && !fondImage) fond.currentTime = 0;
  if (!fondImage) { try { await fond.play(); } catch {} }
  enregistreur.start(1000);
  debutRec = performance.now();
  btnRec.textContent = "■ Arrêter";
  $("indic-rec").hidden = false;
  minuteurRec = setInterval(() => ($("rec-temps").textContent = fmtTemps((performance.now() - debutRec) / 1000)), 500);
}

btnRec.addEventListener("click", () => (enregistreur ? enregistreur.stop() : demarrerEnregistrement()));
fond.addEventListener("ended", () => enregistreur && enregistreur.stop());
