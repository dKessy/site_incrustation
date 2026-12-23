"""Serveur web : comptes (mots de passe générés par l'admin), envoi des vidéos, suivi des traitements."""
from __future__ import annotations

import gc
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
import cv2
import numpy as np
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import traitement
from .ia import capacites

log = logging.getLogger("incrustation")

ICI = Path(__file__).resolve().parent
STATIQUE = ICI / "static"
DATA = Path(os.environ.get("DATA_DIR", ICI.parent / "data")).resolve()
TRAVAUX = DATA / "travaux"
TRAVAUX.mkdir(parents=True, exist_ok=True)

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
AUTH = bool(ADMIN_PASSWORD)  # sans mot de passe admin : usage local, pas de comptes
MAX_MO = int(os.environ.get("MAX_UPLOAD_MB", "500"))
DUREE_MAX = float(os.environ.get("MAX_DUREE", "60"))
HTTPS = os.environ.get("HTTPS_ONLY", "0") == "1"

EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".gif", ".mpg", ".mpeg", ".wmv", ".flv"}
FICHIERS = {"fond.mp4", "masque.mp4", "original.mp4", "apercu.jpg", "roto.mp4"}
RE_ID = re.compile(r"^[0-9a-f]{12}$")
RE_NOM = re.compile(r"^[A-Za-z0-9._-]{2,32}$")
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"


def _cle_secrete() -> str:
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    f = DATA / "secret.key"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        f.chmod(0o600)
    return f.read_text().strip()


app = FastAPI(title="Incrustation", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=_cle_secrete(), session_cookie="incrustation",
                   max_age=14 * 24 * 3600, same_site="lax", https_only=HTTPS)
app.mount("/static", StaticFiles(directory=STATIQUE), name="static")


@app.middleware("http")
async def sans_cache_statique(request: Request, call_next):
    # Le navigateur doit revérifier les scripts et styles à chaque visite, sinon après une mise à jour
    # il garde l'ancienne version (réponse 304 rapide si rien n'a changé).
    reponse = await call_next(request)
    if request.url.path.startswith("/static/"):
        reponse.headers["Cache-Control"] = "no-cache"
    return reponse

executeur = ThreadPoolExecutor(max_workers=int(os.environ.get("TRAVAUX_SIMULTANES", "1")))
# La préparation (découpage en images) est rapide : file à part pour ne pas attendre un long clean plate.
executeur_prepa = ThreadPoolExecutor(max_workers=2)
_verrou_etat = threading.Lock()


# --------------------------------------------------------------------------- comptes

def _db() -> sqlite3.Connection:
    c = sqlite3.connect(DATA / "utilisateurs.db")
    c.row_factory = sqlite3.Row
    return c


def _sql(requete: str, args: tuple = (), un: bool = False):
    c = _db()
    try:
        cur = c.execute(requete, args)
        res = cur.fetchone() if un else cur.fetchall()
        c.commit()
        return res
    finally:
        c.close()


_sql("""CREATE TABLE IF NOT EXISTS utilisateurs (
    nom TEXT PRIMARY KEY, sel BLOB NOT NULL, hash BLOB NOT NULL, actif INTEGER NOT NULL DEFAULT 1,
    cree_le REAL NOT NULL, derniere_connexion REAL)""")


def _hacher(mdp: str, sel: bytes) -> bytes:
    return hashlib.scrypt(mdp.encode(), salt=sel, n=2 ** 14, r=8, p=1, dklen=32)


def generer_mdp() -> str:
    return "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(3))


def _definir_mdp(nom: str, mdp: str) -> None:
    sel = secrets.token_bytes(16)
    _sql("UPDATE utilisateurs SET sel=?, hash=? WHERE nom=?", (sel, _hacher(mdp, sel), nom))


_echecs: dict[str, list[float]] = {}


def _trop_d_essais(ip: str) -> bool:
    maintenant = time.time()
    _echecs[ip] = [t for t in _echecs.get(ip, []) if maintenant - t < 900]
    return len(_echecs[ip]) >= 8


def courant(request: Request) -> dict | None:
    if not AUTH:
        return {"nom": "local", "admin": True}
    nom = request.session.get("u")
    if not nom:
        return None
    if nom == "admin":
        return {"nom": "admin", "admin": True}
    r = _sql("SELECT actif FROM utilisateurs WHERE nom=?", (nom,), un=True)
    if not r or not r["actif"]:
        request.session.clear()
        return None
    return {"nom": nom, "admin": False}


def exiger(request: Request) -> dict:
    u = courant(request)
    if not u:
        raise HTTPException(401, "Connexion requise.")
    return u


def exiger_admin(request: Request) -> dict:
    u = exiger(request)
    if not u["admin"]:
        raise HTTPException(403, "Réservé à l'administrateur.")
    return u


# --------------------------------------------------------------------------- pages

def _page(nom: str) -> FileResponse:
    return FileResponse(STATIQUE / nom, headers={"Cache-Control": "no-store"})


@app.get("/", include_in_schema=False)
def page_atelier(request: Request):
    return _page("index.html") if courant(request) else RedirectResponse("/connexion")


@app.get("/studio", include_in_schema=False)
def page_studio(request: Request):
    return _page("studio.html") if courant(request) else RedirectResponse("/connexion")


@app.get("/admin", include_in_schema=False)
def page_admin(request: Request):
    u = courant(request)
    if not u:
        return RedirectResponse("/connexion")
    if not AUTH or not u["admin"]:
        return RedirectResponse("/")
    return _page("admin.html")


@app.get("/selection", include_in_schema=False)
def page_selection(request: Request):
    return _page("selection.html") if courant(request) else RedirectResponse("/connexion")


@app.get("/connexion", include_in_schema=False)
def page_connexion(request: Request):
    return RedirectResponse("/") if courant(request) else _page("connexion.html")


# --------------------------------------------------------------------------- API comptes

@app.get("/api/moi")
def moi(request: Request):
    u = courant(request)
    return {"connecte": bool(u), "auth": AUTH, **(u or {}), "duree_max": DUREE_MAX, "max_mo": MAX_MO,
            "capacites": capacites()}


@app.post("/api/connexion")
async def connexion(request: Request):
    if not AUTH:
        return {"ok": True}
    ip = request.client.host if request.client else "?"
    if _trop_d_essais(ip):
        raise HTTPException(429, "Trop d'essais. Réessayez dans 15 minutes.")
    d = await request.json()
    nom, mdp = str(d.get("nom", "")).strip(), str(d.get("mdp", ""))
    ok = False
    if nom == "admin":
        ok = hmac.compare_digest(mdp.encode(), ADMIN_PASSWORD.encode())
    else:
        r = _sql("SELECT sel, hash, actif FROM utilisateurs WHERE nom=?", (nom,), un=True)
        if r and r["actif"]:
            ok = hmac.compare_digest(_hacher(mdp, r["sel"]), r["hash"])
        else:
            _hacher(mdp, b"x" * 16)  # même temps de réponse que pour un compte existant
    if not ok:
        _echecs.setdefault(ip, []).append(time.time())
        raise HTTPException(401, "Identifiant ou mot de passe incorrect.")
    _echecs.pop(ip, None)
    if nom != "admin":
        _sql("UPDATE utilisateurs SET derniere_connexion=? WHERE nom=?", (time.time(), nom))
    request.session.clear()
    request.session["u"] = nom
    return {"ok": True}


@app.post("/api/deconnexion")
def deconnexion(request: Request):
    request.session.clear()
    return {"ok": True}


@app.post("/api/mot-de-passe")
async def changer_mdp(request: Request):
    u = exiger(request)
    if u["nom"] in ("admin", "local"):
        raise HTTPException(400, "Le mot de passe admin se change dans la configuration du serveur (ADMIN_PASSWORD).")
    d = await request.json()
    ancien, nouveau = str(d.get("ancien", "")), str(d.get("nouveau", ""))
    r = _sql("SELECT sel, hash FROM utilisateurs WHERE nom=?", (u["nom"],), un=True)
    if not r or not hmac.compare_digest(_hacher(ancien, r["sel"]), r["hash"]):
        raise HTTPException(400, "Ancien mot de passe incorrect.")
    if len(nouveau) < 8:
        raise HTTPException(400, "Le nouveau mot de passe doit faire au moins 8 caractères.")
    _definir_mdp(u["nom"], nouveau)
    return {"ok": True}


@app.get("/api/admin/utilisateurs")
def lister_utilisateurs(request: Request):
    exiger_admin(request)
    lignes = _sql("SELECT nom, actif, cree_le, derniere_connexion FROM utilisateurs ORDER BY cree_le DESC")
    return [dict(r) for r in lignes]


@app.post("/api/admin/utilisateurs")
async def creer_utilisateur(request: Request):
    exiger_admin(request)
    nom = str((await request.json()).get("nom", "")).strip()
    if not RE_NOM.match(nom) or nom.lower() in ("admin", "local"):
        raise HTTPException(400, "Identifiant invalide : 2 à 32 caractères parmi lettres, chiffres, point, tiret, tiret bas.")
    if _sql("SELECT 1 FROM utilisateurs WHERE nom=?", (nom,), un=True):
        raise HTTPException(409, "Cet identifiant existe déjà.")
    mdp = generer_mdp()
    sel = secrets.token_bytes(16)
    _sql("INSERT INTO utilisateurs (nom, sel, hash, actif, cree_le) VALUES (?, ?, ?, 1, ?)",
         (nom, sel, _hacher(mdp, sel), time.time()))
    return {"nom": nom, "mdp": mdp}


def _utilisateur_existant(nom: str) -> None:
    if not _sql("SELECT 1 FROM utilisateurs WHERE nom=?", (nom,), un=True):
        raise HTTPException(404, "Utilisateur introuvable.")


@app.post("/api/admin/utilisateurs/{nom}/reinitialiser")
def reinitialiser(nom: str, request: Request):
    exiger_admin(request)
    _utilisateur_existant(nom)
    mdp = generer_mdp()
    _definir_mdp(nom, mdp)
    return {"nom": nom, "mdp": mdp}


@app.post("/api/admin/utilisateurs/{nom}/actif")
async def activer(nom: str, request: Request):
    exiger_admin(request)
    _utilisateur_existant(nom)
    actif = bool((await request.json()).get("actif"))
    _sql("UPDATE utilisateurs SET actif=? WHERE nom=?", (int(actif), nom))
    return {"nom": nom, "actif": actif}


@app.delete("/api/admin/utilisateurs/{nom}")
def supprimer_utilisateur(nom: str, request: Request):
    exiger_admin(request)
    _utilisateur_existant(nom)
    _sql("DELETE FROM utilisateurs WHERE nom=?", (nom,))
    return {"ok": True}


# --------------------------------------------------------------------------- travaux (vidéos)
#
# Cycle d'un travail :
#   preparation (découpage en images)
#     -> selection manuelle : statut « selection », l'utilisateur clique sur les personnes (SAM 2),
#        lance le suivi (étape « suivi »), vérifie, corrige, puis lance le clean plate (étape « fond »)
#     -> selection auto / masque importé : on enchaîne directement sur l'étape « fond »
#   fond -> statut « termine »

def _dossier(id_: str) -> Path:
    if not RE_ID.match(id_):
        raise HTTPException(404, "Travail introuvable.")
    return TRAVAUX / id_


def lire_etat(id_: str) -> dict | None:
    try:
        return json.loads((TRAVAUX / id_ / "etat.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def ecrire_etat(id_: str, **maj) -> dict | None:
    with _verrou_etat:
        dossier = TRAVAUX / id_
        if not dossier.exists():
            return None
        etat = lire_etat(id_) or {}
        etat.update(maj)
        tmp = dossier / "etat.json.tmp"
        tmp.write_text(json.dumps(etat, ensure_ascii=False))
        os.replace(tmp, dossier / "etat.json")
        return etat


def _travail_autorise(id_: str, u: dict) -> dict:
    _dossier(id_)
    etat = lire_etat(id_)
    if not etat or etat.get("supprimer") or (etat.get("proprietaire") != u["nom"] and not u["admin"]):
        raise HTTPException(404, "Travail introuvable.")
    return etat


def _occupe(etat: dict) -> bool:
    return etat.get("statut") in ("en_attente", "en_cours")


def _lancer(id_: str, etape: str, message: str = "En attente") -> dict | None:
    etat = ecrire_etat(id_, statut="en_attente", etape=etape, progression=0, message=message, erreur=None)
    (executeur_prepa if etape == "preparation" else executeur).submit(_executer, id_, etape)
    return etat


def _executer(id_: str, etape: str) -> None:
    try:
        _executer_interne(id_, etape)
    finally:
        # Une fois le traitement fini (ou planté), plus rien ne garde les fichiers temporaires ouverts.
        gc.collect()
        dossier = TRAVAUX / id_
        for tmp in dossier.glob("_*.npy") if dossier.exists() else []:
            try:
                tmp.unlink()
            except OSError:
                pass


def _executer_interne(id_: str, etape: str) -> None:
    etat = lire_etat(id_)
    if not etat or etat.get("statut") != "en_attente" or etat.get("etape") != etape:
        return
    ecrire_etat(id_, statut="en_cours", message="Démarrage", debut_le=time.time())
    dernier = [0.0]

    def progression(pct: float, message: str) -> None:
        e = lire_etat(id_)
        if not e or e.get("supprimer"):
            raise traitement.Annule()
        t = time.time()
        if t - dernier[0] >= 0.7:
            dernier[0] = t
            ecrire_etat(id_, progression=round(pct, 1), message=message)

    dossier = TRAVAUX / id_
    try:
        if etape == "preparation":
            video = traitement.preparer(dossier, etat["params"], progression)
            etat = ecrire_etat(id_, video=video)
            if etat["params"]["selection"] == "manuelle":
                ecrire_etat(id_, statut="selection", progression=100,
                            message="Cliquez sur les personnes à enlever.")
            else:
                _lancer(id_, "fond")
        elif etape == "suivi":
            res = traitement.suivre(dossier, etat["video"], etat.get("objets") or [], progression)
            ecrire_etat(id_, statut="selection", progression=100, suivi=res, suivi_ok=True,
                        message="Suivi terminé : vérifiez-le, corrigez si besoin, puis créez le clean plate.")
        elif etape == "fond":
            res = traitement.traiter(dossier, etat, progression)
            ecrire_etat(id_, statut="termine", progression=100, message="Terminé", resultat=res, fini_le=time.time())
        e = lire_etat(id_)
        if e and e.get("supprimer"):
            raise traitement.Annule()
    except traitement.Annule:
        shutil.rmtree(dossier, ignore_errors=True)
    except Exception as exc:  # on affiche l'erreur à l'utilisateur plutôt que de planter
        log.error("Travail %s (%s) en échec :\n%s", id_, etape, traceback.format_exc())
        message = str(exc) or exc.__class__.__name__
        if isinstance(exc, MemoryError):
            message = "Mémoire insuffisante : choisissez un extrait plus court ou une qualité plus basse."
        if etape == "suivi":  # on revient à la sélection pour pouvoir corriger
            ecrire_etat(id_, statut="selection", erreur=message, message="Le suivi a échoué : " + message)
        else:
            ecrire_etat(id_, statut="erreur", message=message)
        e = lire_etat(id_)
        if e and e.get("supprimer"):
            shutil.rmtree(dossier, ignore_errors=True)


@app.on_event("startup")
def reprise() -> None:
    # Vérifie dès le démarrage quels outils d'IA sont installés (charger PyTorch prend quelques secondes),
    # pour que la première page ouverte ne reste pas figée.
    threading.Thread(target=capacites, daemon=True).start()
    for d in TRAVAUX.iterdir():
        e = lire_etat(d.name) if d.is_dir() else None
        if e and e.get("supprimer"):
            shutil.rmtree(d, ignore_errors=True)
            continue
        if e and e.get("statut") in ("en_attente", "en_cours"):
            if e.get("etape") == "suivi":
                ecrire_etat(d.name, statut="selection", message="Suivi interrompu (serveur redémarré) : relancez-le.")
            else:
                ecrire_etat(d.name, statut="erreur", message="Interrompu : le serveur a redémarré. Relancez la vidéo.")
        for tmp in d.glob("_*.npy") if d.is_dir() else []:
            tmp.unlink(missing_ok=True)


@app.post("/api/travaux")
async def creer_travail(
    request: Request,
    fichier: UploadFile = File(...),
    masque: UploadFile | None = File(None),
    selection: str = Form("auto"),
    fond: str = Form("rapide"),
    type: str = Form("reel"),
    mode: str = Form("auto"),
    debut: float = Form(0),
    duree: float = Form(0),
    marge: float = Form(1.5),
    largeur: int = Form(960),
    cibles: str = Form(""),
):
    u = exiger(request)
    cap = capacites()
    if selection not in ("auto", "manuelle", "importee"):
        raise HTTPException(400, "Mode de sélection inconnu.")
    if selection == "manuelle" and not cap["sam2"]:
        raise HTTPException(400, "La sélection au clic (SAM 2) n'est pas installée sur ce serveur.")
    if fond not in ("rapide", "propainter"):
        raise HTTPException(400, "Méthode de fond inconnue.")
    if fond == "propainter" and not cap["propainter"]:
        raise HTTPException(400, "Le clean plate IA (ProPainter) n'est pas installé sur ce serveur.")
    if type not in traitement.MODELES:
        raise HTTPException(400, "Type de vidéo inconnu.")
    liste_cibles = _lire_cibles(cibles)
    if mode not in ("auto", "fixe", "mobile"):
        raise HTTPException(400, "Mode de caméra inconnu.")
    if largeur not in (640, 960, 1280, 1920):
        raise HTTPException(400, "Qualité inconnue.")
    if not (0 <= marge <= 10 and debut >= 0 and duree >= 0):
        raise HTTPException(400, "Paramètres invalides.")
    if selection == "importee" and (masque is None or not masque.filename):
        raise HTTPException(400, "Ajoutez la vidéo de masque (noir et blanc) à importer.")

    def extension(f: UploadFile) -> str:
        ext = Path(Path(f.filename or "video").name).suffix.lower()
        if ext not in EXTENSIONS:
            raise HTTPException(400, f"Format non pris en charge ({ext or 'sans extension'}).")
        return ext

    nom_fichier = Path(fichier.filename or "video").name
    ext = extension(fichier)
    ext_m = extension(masque) if selection == "importee" else None

    id_ = uuid.uuid4().hex[:12]
    dossier = TRAVAUX / id_
    dossier.mkdir(parents=True)
    total = 0

    async def enregistrer(f: UploadFile, chemin: Path) -> None:
        nonlocal total
        with open(chemin, "wb") as sortie:
            while bloc := await f.read(1 << 20):
                total += len(bloc)
                if total > MAX_MO * 1024 * 1024:
                    raise HTTPException(413, f"Fichier trop lourd (maximum {MAX_MO} Mo).")
                sortie.write(bloc)

    try:
        await enregistrer(fichier, dossier / f"source{ext}")
        info = traitement.sonder(dossier / f"source{ext}")
        if ext_m:
            await enregistrer(masque, dossier / f"masque_source{ext_m}")
            traitement.sonder(dossier / f"masque_source{ext_m}")
    except HTTPException:
        shutil.rmtree(dossier, ignore_errors=True)
        raise
    except ValueError as exc:
        shutil.rmtree(dossier, ignore_errors=True)
        raise HTTPException(400, str(exc))

    etat = {
        "id": id_, "proprietaire": u["nom"], "nom_fichier": nom_fichier, "cree_le": time.time(),
        "statut": "en_attente", "etape": "preparation", "progression": 0, "message": "En attente",
        "source": {k: info[k] for k in ("largeur", "hauteur", "fps", "duree", "audio")},
        "params": {"fichier": f"source{ext}", "selection": selection, "fond": fond, "type": type, "mode": mode,
                   "debut": debut, "duree": duree, "marge": marge, "largeur": largeur, "duree_max": DUREE_MAX,
                   "fichier_masque": f"masque_source{ext_m}" if ext_m else None,
                   "cibles": liste_cibles if selection == "auto" else []},
        "objets": [],
    }
    (dossier / "etat.json").write_text(json.dumps(etat, ensure_ascii=False))
    executeur_prepa.submit(_executer, id_, "preparation")
    return etat


def _lire_cibles(texte: str) -> list[dict]:
    """Points cliqués sur les personnages à effacer : [{"x": 0-1, "y": 0-1, "t": secondes}, ...]."""
    if not texte.strip():
        return []
    try:
        brut = json.loads(texte)
        cibles = [{"x": float(c["x"]), "y": float(c["y"]), "t": float(c["t"])} for c in brut]
    except (ValueError, TypeError, KeyError):
        raise HTTPException(400, "Sélection des personnages invalide.")
    if len(cibles) > 10 or any(not (0 <= c["x"] <= 1 and 0 <= c["y"] <= 1 and c["t"] >= 0) for c in cibles):
        raise HTTPException(400, "Sélection des personnages invalide.")
    return cibles


@app.post("/api/selection")
def apercu_selection(
    request: Request,
    image: UploadFile = File(...),
    type: str = Form("reel"),
    x: float = Form(...),
    y: float = Form(...),
):
    """Reçoit l'image affichée et le point cliqué ; renvoie (en PNG) la silhouette qui sera effacée."""
    exiger(request)
    if type not in traitement.MODELES or not (0 <= x <= 1 and 0 <= y <= 1):
        raise HTTPException(400, "Paramètres invalides.")
    donnees = image.file.read(15 * 1024 * 1024 + 1)
    if len(donnees) > 15 * 1024 * 1024:
        raise HTTPException(413, "Image trop lourde.")
    img = cv2.imdecode(np.frombuffer(donnees, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(400, "Image illisible.")
    m = traitement.apercu_selection(img, type, x, y)
    if m is None:
        raise HTTPException(422, "Aucun personnage trouvé à cet endroit. Cliquez au centre du personnage, "
                                 "ou changez le type de vidéo.")
    calque = np.zeros((*m.shape, 4), np.uint8)
    calque[..., :3] = (255, 92, 124)  # BGR : violet
    calque[..., 3] = (m > 0) * 150
    contour = cv2.morphologyEx(m, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)) > 0
    calque[contour] = (255, 255, 255, 255)
    ok, png = cv2.imencode(".png", calque)
    return Response(png.tobytes(), media_type="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/travaux")
def lister_travaux(request: Request):
    u = exiger(request)
    res = []
    for d in TRAVAUX.iterdir():
        e = lire_etat(d.name) if d.is_dir() else None
        if e and not e.get("supprimer") and (u["admin"] or e.get("proprietaire") == u["nom"]):
            res.append(e)
    return sorted(res, key=lambda e: e.get("cree_le", 0), reverse=True)


@app.get("/api/travaux/{id_}")
def voir_travail(id_: str, request: Request):
    return _travail_autorise(id_, exiger(request))


def _objets_valides(objets) -> list[dict]:
    """Nettoie la sélection envoyée par la page (ids, clics, coordonnées)."""
    if not isinstance(objets, list) or len(objets) > 20:
        raise HTTPException(400, "Sélection invalide.")
    res = []
    for o in objets:
        try:
            clics = [{"image": int(c["image"]), "x": float(c["x"]), "y": float(c["y"]), "positif": bool(c["positif"])}
                     for c in o.get("clics", [])[:500]]
            res.append({"id": int(o["id"]), "nom": str(o.get("nom", ""))[:40], "clics": clics})
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, "Sélection invalide.")
        if not 1 <= res[-1]["id"] <= 250:
            raise HTTPException(400, "Sélection invalide.")
    return res


def _video_prete(etat: dict) -> dict:
    if not etat.get("video"):
        raise HTTPException(409, "La vidéo est encore en préparation.")
    return etat["video"]


@app.get("/api/travaux/{id_}/images/{i}")
def image_travail(id_: str, i: int, request: Request):
    etat = _travail_autorise(id_, exiger(request))
    v = _video_prete(etat)
    if not 0 <= i < v["n"]:
        raise HTTPException(404, "Image introuvable.")
    return FileResponse(TRAVAUX / id_ / "images" / f"{i:05d}.jpg", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/travaux/{id_}/masques/{i}")
def masque_travail(id_: str, i: int, request: Request):
    etat = _travail_autorise(id_, exiger(request))
    chemin = TRAVAUX / id_ / "masques" / f"{i:05d}.png"
    if not etat.get("suivi_ok") or not chemin.exists():
        raise HTTPException(404, "Pas encore de suivi pour cette image.")
    return FileResponse(chemin, headers={"Cache-Control": "no-cache"})


@app.post("/api/travaux/{id_}/apercu")
async def apercu(id_: str, request: Request):
    """Masque instantané (SAM 2) des personnes cliquées sur une image : PNG en niveaux de gris où la
    valeur de chaque pixel est le numéro de la personne (0 = fond)."""
    etat = _travail_autorise(id_, exiger(request))
    v = _video_prete(etat)
    if not capacites()["sam2"]:
        raise HTTPException(400, "SAM 2 n'est pas installé sur ce serveur.")
    d = await request.json()
    i = int(d.get("image", 0))
    if not 0 <= i < v["n"]:
        raise HTTPException(400, "Image invalide.")
    objets = _objets_valides(d.get("objets", []))
    from starlette.concurrency import run_in_threadpool
    from .ia import rotoscopie

    try:
        etiquettes = await run_in_threadpool(rotoscopie.apercu, TRAVAUX / id_ / "images", i, objets)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    except Exception as exc:
        log.error("Aperçu SAM 2 en échec :\n%s", traceback.format_exc())
        raise HTTPException(500, f"Erreur de SAM 2 : {exc}")
    import cv2
    from fastapi.responses import Response

    ok, png = cv2.imencode(".png", etiquettes)
    return Response(png.tobytes(), media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/api/travaux/{id_}/selection")
async def enregistrer_selection(id_: str, request: Request):
    etat = _travail_autorise(id_, exiger(request))
    objets = _objets_valides((await request.json()).get("objets", []))
    if _occupe(etat):
        raise HTTPException(409, "Un traitement est en cours sur cette vidéo.")
    ecrire_etat(id_, objets=objets)
    return {"ok": True}


@app.post("/api/travaux/{id_}/suivre")
async def lancer_suivi(id_: str, request: Request):
    etat = _travail_autorise(id_, exiger(request))
    _video_prete(etat)
    if not capacites()["sam2"]:
        raise HTTPException(400, "SAM 2 n'est pas installé sur ce serveur.")
    if _occupe(etat):
        raise HTTPException(409, "Un traitement est déjà en cours sur cette vidéo.")
    objets = _objets_valides((await request.json()).get("objets", []))
    if not any(o["clics"] for o in objets):
        raise HTTPException(400, "Cliquez d'abord sur au moins une personne à enlever.")
    ecrire_etat(id_, objets=objets, suivi_ok=False)
    return _lancer(id_, "suivi")


@app.post("/api/travaux/{id_}/nettoyer")
async def lancer_nettoyage(id_: str, request: Request):
    etat = _travail_autorise(id_, exiger(request))
    _video_prete(etat)
    if _occupe(etat):
        raise HTTPException(409, "Un traitement est déjà en cours sur cette vidéo.")
    if not etat.get("suivi_ok"):
        raise HTTPException(400, "Lancez d'abord le suivi des personnes sélectionnées.")
    d = await request.json()
    params = dict(etat["params"], selection="manuelle")
    fond = d.get("fond", params.get("fond", "rapide"))
    if fond not in ("rapide", "propainter") or (fond == "propainter" and not capacites()["propainter"]):
        raise HTTPException(400, "Méthode de fond indisponible.")
    try:
        marge = float(d.get("marge", params.get("marge", 1.5)))
    except (TypeError, ValueError):
        raise HTTPException(400, "Marge invalide.")
    if not 0 <= marge <= 10:
        raise HTTPException(400, "Marge invalide.")
    params.update(fond=fond, marge=marge)
    if d.get("mode") in ("auto", "fixe", "mobile"):
        params["mode"] = d["mode"]
    ecrire_etat(id_, params=params, resultat=None)
    return _lancer(id_, "fond")


@app.post("/api/travaux/{id_}/relancer")
def relancer(id_: str, request: Request):
    etat = _travail_autorise(id_, exiger(request))
    if _occupe(etat):
        raise HTTPException(409, "Ce travail est déjà en cours.")
    if not etat.get("video"):
        return _lancer(id_, "preparation")
    if etat["params"].get("selection") == "manuelle" and not etat.get("suivi_ok"):
        return ecrire_etat(id_, statut="selection", message="Cliquez sur les personnes à enlever.")
    return _lancer(id_, "fond")


@app.delete("/api/travaux/{id_}")
def supprimer_travail(id_: str, request: Request):
    etat = _travail_autorise(id_, exiger(request))
    ecrire_etat(id_, supprimer=True)
    if not _occupe(etat):
        shutil.rmtree(TRAVAUX / id_, ignore_errors=True)
    # sinon le traitement s'arrête à la prochaine image et supprime le dossier
    return {"ok": True}


@app.get("/api/travaux/{id_}/{nom}")
def fichier_travail(id_: str, nom: str, request: Request, telecharger: int = 0):
    etat = _travail_autorise(id_, exiger(request))
    chemin = TRAVAUX / id_ / nom
    if nom not in FICHIERS or not chemin.exists():
        raise HTTPException(404, "Fichier introuvable.")
    base = Path(etat.get("nom_fichier", "video")).stem
    return FileResponse(chemin, filename=f"{base}_{nom}" if telecharger else None,
                        headers={"Cache-Control": "no-cache"})
