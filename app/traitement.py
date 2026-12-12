"""Traitement vidéo : détourage des personnages puis reconstruction du fond « comme s'il n'y avait personne ».

Étapes :
  1. lecture de la vidéo (ffmpeg) dans des fichiers temporaires sur disque (memmap) ;
  2. détourage image par image avec rembg (modèle choisi selon le type de vidéo) ;
  3. reconstruction du fond :
       - caméra fixe : on fabrique un « plan vide » en prenant, pour chaque pixel, la médiane
         des images où ce pixel n'est caché par personne ;
       - caméra qui bouge : pour chaque image, on va chercher le fond caché dans les images voisines
         (alignées par homographie) puis on comble le reste par inpainting ;
  4. encodage : fond.mp4 (avec le son d'origine), masque.mp4, original.mp4 et une miniature.
"""
from __future__ import annotations

import gc
import json
import math
import subprocess
import threading
import warnings
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

MODELES = {
    "reel": "u2net_human_seg",     # personnes filmées
    "anime": "isnet-anime",        # personnages de dessin animé / anime
    "objet": "isnet-general-use",  # animaux, objets, cas général
}

# Voisins consultés (en nombre d'images) pour retrouver le fond en mode « caméra qui bouge ».
DECALAGES = [1, -1, 2, -2, 3, -3, 5, -5, 8, -8, 12, -12, 18, -18, 25, -25,
             35, -35, 50, -50, 70, -70, 100, -100, 140, -140]

Progression = Callable[[float, str], None]


class Annule(Exception):
    """Levée par la fonction de progression quand l'utilisateur supprime le travail en cours."""


_sessions: dict = {}
_verrou_sessions = threading.Lock()


def _session(type_video: str):
    from rembg import new_session

    nom = MODELES.get(type_video, MODELES["reel"])
    with _verrou_sessions:
        if nom not in _sessions:
            _sessions[nom] = new_session(nom)
        return _sessions[nom]


# --------------------------------------------------------------------------- vidéo

def sonder(chemin: Path) -> dict:
    sortie = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(chemin)],
        capture_output=True, text=True,
    )
    if sortie.returncode != 0:
        raise ValueError("Ce fichier n'est pas une vidéo lisible.")
    d = json.loads(sortie.stdout or "{}")
    flux = d.get("streams", [])
    v = next((s for s in flux if s.get("codec_type") == "video"), None)
    if v is None:
        raise ValueError("Aucune piste vidéo trouvée dans ce fichier.")

    def fraction(txt: str) -> float:
        try:
            n, _, q = (txt or "0/1").partition("/")
            return float(n) / float(q or 1)
        except (ValueError, ZeroDivisionError):
            return 0.0

    fps = fraction(v.get("avg_frame_rate"))
    if not 1 <= fps <= 120:
        fps = fraction(v.get("r_frame_rate"))
    if not 1 <= fps <= 120:
        fps = 25.0

    largeur, hauteur = int(v["width"]), int(v["height"])
    rotation = 0
    try:
        rotation = int(float(v.get("tags", {}).get("rotate", 0)))
    except ValueError:
        pass
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(sd["rotation"])
    if abs(rotation) % 180 == 90:  # vidéo de téléphone tournée : ffmpeg la redresse au décodage
        largeur, hauteur = hauteur, largeur

    duree = float(d.get("format", {}).get("duration") or v.get("duration") or 0)
    audio = any(s.get("codec_type") == "audio" for s in flux)
    return {"largeur": largeur, "hauteur": hauteur, "fps": fps, "duree": duree, "audio": audio}


def dimensions(largeur: int, hauteur: int, largeur_max: int) -> tuple[int, int]:
    if largeur > largeur_max:
        hauteur = hauteur * largeur_max / largeur
        largeur = largeur_max
    return max(2, int(largeur) // 2 * 2), max(2, int(round(hauteur)) // 2 * 2)


def _lire_images(chemin: Path, debut: float, duree: float, W: int, H: int, fps: float):
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{debut:.3f}", "-i", str(chemin), "-t", f"{duree:.3f}",
           "-vf", f"scale={W}:{H}:flags=area", "-r", f"{fps:.5f}",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    taille = W * H * 3
    try:
        while True:
            buf = proc.stdout.read(taille)
            if len(buf) < taille:
                break
            yield np.frombuffer(buf, np.uint8).reshape(H, W, 3)
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()


class Encodeur:
    """Envoie des images brutes à ffmpeg et produit un MP4 H.264 (avec le son de la source si demandé)."""

    def __init__(self, chemin: Path, W: int, H: int, fps: float,
                 source: Path | None = None, debut: float = 0, duree: float = 0):
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
               "-s", f"{W}x{H}", "-r", f"{fps:.5f}", "-i", "-"]
        if source is not None:
            cmd += ["-ss", f"{debut:.3f}", "-t", f"{duree:.3f}", "-i", str(source),
                    "-map", "0:v", "-map", "1:a?", "-c:a", "aac", "-b:a", "160k", "-shortest"]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(chemin)]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    def ecrire(self, img: np.ndarray) -> None:
        self.proc.stdin.write(np.ascontiguousarray(img).tobytes())

    def fermer(self) -> None:
        self.proc.stdin.close()
        if self.proc.wait() != 0:
            raise RuntimeError("L'encodage vidéo a échoué.")

    def tuer(self) -> None:
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        self.proc.kill()
        self.proc.wait()


# --------------------------------------------------------------------------- détourage

def _masque(img_bgr: np.ndarray, session, seuil: int) -> np.ndarray:
    from PIL import Image
    from rembg import remove

    rgb = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))
    m = np.asarray(remove(rgb, session=session, only_mask=True))
    if m.ndim == 3:
        m = m[..., 0]
    return (m > seuil).astype(np.uint8) * 255


# --------------------------------------------------------------------------- choix d'un personnage précis

def _composante(m: np.ndarray, x: float, y: float) -> np.ndarray | None:
    """Garde seulement la silhouette sous le point (x, y) (coordonnées de 0 à 1), ou la plus proche."""
    nlab, lab = cv2.connectedComponents(m, connectivity=8)
    if nlab <= 1:
        return None
    H, W = m.shape
    xi, yi = min(W - 1, max(0, int(x * W))), min(H - 1, max(0, int(y * H)))
    k = int(lab[yi, xi])
    if k == 0:
        ys, xs = np.nonzero(lab)
        d2 = (xs - xi) ** 2 + (ys - yi) ** 2
        j = int(np.argmin(d2))
        if d2[j] > (0.06 * W) ** 2:
            return None
        k = int(lab[ys[j], xs[j]])
    return (lab == k).astype(np.uint8) * 255


def apercu_selection(img_bgr: np.ndarray, type_video: str, x: float, y: float, seuil: int = 110):
    """Pour la page web : silhouette qui sera retenue si l'on clique en (x, y) sur cette image."""
    return _composante(_masque(img_bgr, _session(type_video), seuil), x, y)


def _suivre(brut, n: int, depart: int, sel0: np.ndarray, W: int, sortie) -> None:
    """Suit un personnage d'image en image (en avant et en arrière) en gardant les silhouettes
    qui recouvrent sa position précédente. Le résultat est ajouté dans `sortie`."""
    r = max(3, int(0.04 * W))
    noyau = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1,) * 2)
    sortie[depart] = np.maximum(sortie[depart], sel0)
    for sens in (1, -1):
        ref = sel0
        taille = float((sel0 > 0).sum())  # taille habituelle du personnage, mise à jour lentement
        i = depart + sens
        while 0 <= i < n:
            nlab, lab, stats, _ = cv2.connectedComponentsWithStats(np.asarray(brut[i]), connectivity=8)
            if nlab > 1:
                zone = cv2.dilate(ref, noyau) > 0
                comptes = np.bincount(lab[zone], minlength=nlab)
                comptes[0] = 0
                aires = stats[:, cv2.CC_STAT_AREA]
                candidats = sorted((k for k in range(1, nlab) if comptes[k] > 0), key=lambda k: -comptes[k])
                garder, total = [], 0
                for k in candidats:
                    # le morceau qui recouvre le plus est toujours gardé ; les autres seulement s'ils
                    # recouvrent bien la position précédente et que la silhouette ne gonfle pas
                    if not garder or (comptes[k] >= 0.3 * aires[k] and total + aires[k] <= 1.4 * taille):
                        garder.append(k)
                        total += int(aires[k])
                if garder:
                    choisi = np.isin(lab, garder).astype(np.uint8) * 255
                    sortie[i] = np.maximum(sortie[i], choisi)
                    ref = choisi
                    taille = 0.9 * taille + 0.1 * total
            # si le personnage n'est plus visible, on garde sa dernière position pour le retrouver
            i += sens


# --------------------------------------------------------------------------- alignement des images

class Aligneur:
    """Calcule (et met en cache) les points d'intérêt du fond et les homographies entre images."""

    def __init__(self, images, masques):
        self.images, self.masques = images, masques
        self.orb = cv2.ORB_create(2000)
        self.bf = cv2.BFMatcher(cv2.NORM_HAMMING)
        self._points: dict[int, tuple] = {}
        self._homos: dict[tuple[int, int], np.ndarray | None] = {}

    def points(self, i: int):
        if i not in self._points:
            gris = cv2.cvtColor(np.asarray(self.images[i]), cv2.COLOR_BGR2GRAY)
            zone = cv2.bitwise_not(np.asarray(self.masques[i]))  # on ne garde que le décor
            kp, des = self.orb.detectAndCompute(gris, zone)
            pts = np.float32([k.pt for k in kp]) if kp else np.zeros((0, 2), np.float32)
            self._points[i] = (pts, des)
        return self._points[i]

    def homographie(self, a: int, b: int):
        """Homographie qui envoie l'image a sur l'image b (None si l'alignement est impossible)."""
        if (a, b) in self._homos:
            return self._homos[(a, b)]
        (pa, da), (pb, db) = self.points(a), self.points(b)
        H = None
        if da is not None and db is not None and len(pa) >= 12 and len(pb) >= 12:
            paires = self.bf.knnMatch(da, db, k=2)
            bons = [p[0] for p in paires if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
            if len(bons) >= 12:
                src = pa[[m.queryIdx for m in bons]]
                dst = pb[[m.trainIdx for m in bons]]
                H, inl = cv2.findHomography(src, dst, cv2.RANSAC, 3.0)
                if H is None or inl is None or int(inl.sum()) < 12:
                    H = None
        self._homos[(a, b)] = H
        return H


def _deplacement(H: np.ndarray, W: int, Hh: int) -> float:
    pts = np.float32([[0, 0], [W, 0], [0, Hh], [W, Hh], [W / 2, Hh / 2]]).reshape(-1, 1, 2)
    return float(np.linalg.norm(cv2.perspectiveTransform(pts, H) - pts, axis=2).mean())


def detecter_mode(al: Aligneur, n: int, W: int, H: int) -> str:
    if n < 3:
        return "fixe"
    ecart = min(5, n - 1)
    departs = np.unique(np.linspace(0, n - 1 - ecart, min(12, n - ecart)).round().astype(int))
    deplacements, reussis = [], 0
    for a in departs:
        Hm = al.homographie(int(a), int(a + ecart))
        if Hm is not None:
            reussis += 1
            deplacements.append(_deplacement(Hm, W, H))
    # Peu de points d'accroche (décor uni, dessin animé en aplats) : on suppose un plan fixe.
    if reussis < len(departs) / 2:
        return "fixe"
    return "mobile" if float(np.median(deplacements)) > 1.5 else "fixe"


# --------------------------------------------------------------------------- reconstruction du fond

def plan_vide(images, masques, n: int, H: int, W: int) -> np.ndarray:
    """Caméra fixe : médiane des pixels visibles, puis complément et inpainting des zones jamais vues."""
    idx = np.unique(np.linspace(0, n - 1, min(n, 60)).round().astype(int))
    plan = np.zeros((H, W, 3), np.uint8)
    vide = np.zeros((H, W), bool)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        for y0 in range(0, H, 48):
            bloc = np.asarray(images[idx, y0:y0 + 48], dtype=np.float32)
            cache = np.asarray(masques[idx, y0:y0 + 48]) > 0
            bloc[cache] = np.nan
            med = np.nanmedian(bloc, axis=0)
            v = np.isnan(med[..., 0])
            med[v] = 0
            plan[y0:y0 + 48] = med.astype(np.uint8)
            vide[y0:y0 + 48] = v

    if vide.any():  # zones cachées sur toutes les images échantillonnées : on regarde toutes les images
        somme = np.zeros((H, W, 3), np.float64)
        compte = np.zeros((H, W), np.int32)
        for i in range(n):
            visible = vide & (np.asarray(masques[i]) == 0)
            if visible.any():
                somme[visible] += images[i][visible]
                compte[visible] += 1
        vu = compte > 0
        plan[vu] = (somme[vu] / compte[vu, None]).astype(np.uint8)
        vide &= ~vu

    if vide.any():
        plan = cv2.inpaint(plan, vide.astype(np.uint8) * 255, 7, cv2.INPAINT_TELEA)
    return plan


def remplir_mobile(i: int, images, masques, al: Aligneur, n: int, H: int, W: int) -> np.ndarray:
    """Caméra qui bouge : récupère le décor caché dans les images voisines alignées."""
    img = np.array(images[i])
    trou = np.asarray(masques[i]) > 0
    if not trou.any():
        return img
    reste = trou.copy()
    total = int(trou.sum())
    for d in DECALAGES:
        j = i + d
        if not 0 <= j < n:
            continue
        Hm = al.homographie(j, i)
        if Hm is None:
            continue
        deforme = cv2.warpPerspective(np.asarray(images[j]), Hm, (W, H), flags=cv2.INTER_LINEAR)
        visible = cv2.warpPerspective((np.asarray(masques[j]) == 0).astype(np.uint8), Hm, (W, H),
                                      flags=cv2.INTER_NEAREST, borderValue=0) > 0
        ok = reste & visible
        img[ok] = deforme[ok]
        reste &= ~ok
        if reste.sum() <= total * 0.001:
            break
    if reste.any():
        img = cv2.inpaint(img, reste.astype(np.uint8) * 255, 7, cv2.INPAINT_TELEA)
    return img


# --------------------------------------------------------------------------- point d'entrée

def traiter(dossier: Path, p: dict, progression: Progression) -> dict:
    source = dossier / p["fichier"]
    info = sonder(source)

    debut = max(0.0, float(p.get("debut") or 0))
    if info["duree"] and debut >= info["duree"]:
        raise ValueError(f"Le début ({debut:.1f} s) est après la fin de la vidéo ({info['duree']:.1f} s).")
    restant = (info["duree"] - debut) if info["duree"] else p["duree_max"]
    duree = min(float(p.get("duree") or restant), restant, float(p["duree_max"]))
    W, H = dimensions(info["largeur"], info["hauteur"], int(p.get("largeur") or 960))
    fps = info["fps"]
    n_max = int(math.ceil(duree * fps)) + 3

    tmp_images, tmp_masques, tmp_tous = dossier / "_images.npy", dossier / "_masques.npy", dossier / "_tous.npy"
    encodeurs: list[Encodeur] = []
    images = masques = tous = al = plan = None
    try:
        images = np.lib.format.open_memmap(tmp_images, mode="w+", dtype=np.uint8, shape=(n_max, H, W, 3))
        tous = np.lib.format.open_memmap(tmp_tous, mode="w+", dtype=np.uint8, shape=(n_max, H, W))

        progression(1, "Lecture de la vidéo")
        n = 0
        for img in _lire_images(source, debut, duree, W, H, fps):
            if n >= n_max:
                break
            images[n] = img
            n += 1
        if n == 0:
            raise ValueError("Impossible de lire des images dans cette vidéo.")
        duree = n / fps

        progression(4, "Chargement du modèle de détourage (le premier lancement le télécharge)")
        session = _session(p["type"])
        marge = int(round(float(p.get("marge", 1.5)) / 100 * W))
        noyau = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * marge + 1,) * 2) if marge > 0 else None
        seuil = int(p.get("seuil", 110))
        cibles = p.get("cibles") or []
        fin_detourage = 55 if cibles else 60
        for i in range(n):
            tous[i] = _masque(images[i], session, seuil)
            progression(5 + (fin_detourage - 5) * (i + 1) / n, f"Détourage des personnages : image {i + 1}/{n}")

        if cibles:
            # Seulement les personnages choisis : on les retrouve là où l'utilisateur a cliqué, puis on les suit.
            masques = np.lib.format.open_memmap(tmp_masques, mode="w+", dtype=np.uint8, shape=(n_max, H, W))
            trouves = 0
            for c, cible in enumerate(cibles):
                depart = min(n - 1, max(0, int(round((float(cible["t"]) - debut) * fps))))
                sel0 = _composante(np.asarray(tous[depart]), float(cible["x"]), float(cible["y"]))
                if sel0 is None:
                    continue
                trouves += 1
                progression(55 + 5 * c / len(cibles), f"Suivi du personnage {c + 1}/{len(cibles)}")
                _suivre(tous, n, depart, sel0, W, masques)
            if not trouves:
                raise ValueError("Aucun personnage trouvé aux endroits cliqués. Cliquez bien au centre du personnage, "
                                 "ou essayez un autre type de vidéo.")
        else:
            masques = tous

        couverture = 0.0
        for i in range(n):
            if noyau is not None:
                masques[i] = cv2.dilate(np.asarray(masques[i]), noyau)
                if masques is not tous:
                    tous[i] = cv2.dilate(np.asarray(tous[i]), noyau)
            couverture += float((np.asarray(masques[i]) > 0).mean())
        couverture /= n

        # Le décor est analysé en ignorant tous les personnages, même ceux qu'on garde.
        al = Aligneur(images, tous)
        mode = p.get("mode", "auto")
        if mode == "auto":
            progression(61, "Analyse du mouvement de la caméra")
            mode = detecter_mode(al, n, W, H)

        plan = None
        if mode == "fixe":
            progression(63, "Reconstruction du décor vide")
            plan = plan_vide(images, tous, n, H, W)

        flou = max(3, (marge // 2) * 2 + 1)
        encodeurs = [
            Encodeur(dossier / "fond.mp4", W, H, fps, source, debut, duree),
            Encodeur(dossier / "masque.mp4", W, H, fps),
            Encodeur(dossier / "original.mp4", W, H, fps, source, debut, duree),
        ]
        fond_e, masque_e, original_e = encodeurs
        for i in range(n):
            img = np.asarray(images[i])
            m = np.asarray(masques[i])
            rempli = plan if mode == "fixe" else remplir_mobile(i, images, masques, al, n, H, W)
            if m.any():
                a = cv2.GaussianBlur(m, (flou, flou), 0).astype(np.float32)[..., None] / 255.0
                a = np.maximum(a, (m > 0)[..., None].astype(np.float32))  # le personnage reste entièrement caché
                sortie = (img * (1 - a) + rempli * a).astype(np.uint8)
            else:
                sortie = img
            fond_e.ecrire(sortie)
            masque_e.ecrire(cv2.cvtColor(m, cv2.COLOR_GRAY2BGR))
            original_e.ecrire(img)
            if i == n // 2:
                cv2.imwrite(str(dossier / "apercu.jpg"), sortie, [cv2.IMWRITE_JPEG_QUALITY, 85])
            progression(65 + 34 * (i + 1) / n, f"Restauration du fond : image {i + 1}/{n}")
        for e in encodeurs:
            e.fermer()
        encodeurs = []
    finally:
        for e in encodeurs:
            e.tuer()
        # Sous Windows, un fichier encore ouvert en mémoire ne peut pas être supprimé : on libère d'abord.
        images = masques = tous = al = img = m = rempli = sel0 = None
        gc.collect()
        for f in (tmp_images, tmp_masques, tmp_tous):
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass

    return {
        "mode": mode, "images": n, "largeur": W, "hauteur": H, "fps": round(fps, 3),
        "duree": round(duree, 2), "couverture": round(couverture * 100, 1), "audio": info["audio"],
    }
