"""Rotoscopie interactive avec SAM 2 (Segment Anything 2, Meta).

- apercu() : l'utilisateur clique sur une personne dans une image, on renvoie son masque tout de suite ;
- suivre() : on suit chaque personne sélectionnée sur toute la vidéo.

Les images sont traitées par morceaux (MORCEAU images à la fois) pour limiter la mémoire : SAM 2
garde chaque image en 1024×1024 en mémoire. Chaque morceau repart du masque de la dernière image
du morceau précédent.

Format des objets envoyés par la page :
    [{"id": 1, "clics": [{"image": 12, "x": 340.5, "y": 210.0, "positif": true}, ...]}, ...]
(coordonnées en pixels des images de travail).
"""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Callable

import numpy as np

from . import dossier_modeles, peripherique, telecharger

URL = "https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_{}.pt"
CONFIGS = {"tiny": "t", "small": "s", "base_plus": "b+", "large": "l"}
MORCEAU = int(os.environ.get("SAM2_MORCEAU", "100"))

_verrou = threading.Lock()
_image_pred = None
_video_pred = None
_cache_images: "OrderedDict[tuple, dict]" = OrderedDict()


def nom_modele() -> str:
    choix = os.environ.get("SAM2_MODELE", "auto")
    if choix in CONFIGS:
        return choix
    import torch

    return "base_plus" if torch.cuda.is_available() else "tiny"


def _poids() -> tuple[str, str]:
    nom = nom_modele()
    ckpt = telecharger(URL.format(nom), dossier_modeles() / "sam2" / f"sam2.1_hiera_{nom}.pt")
    return f"configs/sam2.1/sam2.1_hiera_{CONFIGS[nom]}.yaml", str(ckpt)


def _compatibilite_torch() -> None:
    """Les versions récentes de PyTorch n'ont plus torch.jit.script, que SAM 2 utilise seulement pour
    compiler sa petite chaîne de redimensionnement d'image : sans lui, on la garde telle quelle."""
    import torch

    if not hasattr(torch.jit, "script"):
        torch.jit.script = lambda module, *args, **kwargs: module


def _predicteur_image():
    global _image_pred
    _compatibilite_torch()
    if _image_pred is None:
        from sam2.build_sam import build_sam2
        from sam2.sam2_image_predictor import SAM2ImagePredictor

        cfg, ckpt = _poids()
        _image_pred = SAM2ImagePredictor(build_sam2(cfg, ckpt, device=str(peripherique())))
    return _image_pred


def _predicteur_video():
    global _video_pred
    _compatibilite_torch()
    if _video_pred is None:
        from sam2.build_sam import build_sam2_video_predictor

        cfg, ckpt = _poids()
        _video_pred = build_sam2_video_predictor(cfg, ckpt, device=str(peripherique()))
    return _video_pred


def _contexte():
    import torch

    if torch.cuda.is_available():
        return torch.autocast("cuda", dtype=torch.bfloat16)
    return torch.inference_mode()


def _points(clics: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    pts = np.array([[c["x"], c["y"]] for c in clics], dtype=np.float32)
    lab = np.array([1 if c.get("positif", True) else 0 for c in clics], dtype=np.int32)
    return pts, lab


def _clics_par_image(objets: list[dict]) -> dict[int, dict[int, list]]:
    res: dict[int, dict[int, list]] = {}
    for o in objets:
        for c in o.get("clics", []):
            res.setdefault(int(c["image"]), {}).setdefault(int(o["id"]), []).append(c)
    return res


# --------------------------------------------------------------------------- aperçu (une image)

def apercu(dossier_images: Path, image: int, objets: list[dict]) -> np.ndarray:
    """Carte des étiquettes (H, W) uint8 : 0 = fond, sinon l'id de l'objet."""
    import cv2
    import torch

    chemin = dossier_images / f"{image:05d}.jpg"
    rgb = cv2.cvtColor(cv2.imread(str(chemin)), cv2.COLOR_BGR2RGB)
    etiquettes = np.zeros(rgb.shape[:2], np.uint8)
    clics = _clics_par_image(objets).get(image, {})
    if not clics:
        return etiquettes

    with _verrou, torch.inference_mode():
        pred = _predicteur_image()
        cle = (str(dossier_images), image)
        if cle in _cache_images:
            etat = _cache_images.pop(cle)
            pred._features, pred._orig_hw, pred._is_image_set = etat["f"], etat["hw"], True
        else:
            pred.set_image(rgb)
            etat = {"f": pred._features, "hw": pred._orig_hw}
        _cache_images[cle] = etat
        while len(_cache_images) > 6:
            _cache_images.popitem(last=False)

        for obj_id, cs in sorted(clics.items()):
            pts, lab = _points(cs)
            masques, scores, _ = pred.predict(point_coords=pts, point_labels=lab, multimask_output=False)
            etiquettes[masques[0] > 0] = obj_id
    return etiquettes


# --------------------------------------------------------------------------- suivi (toute la vidéo)

def _morceau_temporaire(dossier_images: Path, debut: int, fin: int) -> Path:
    """Dossier de liens 0.jpg, 1.jpg… vers les images debut..fin-1 (format attendu par SAM 2)."""
    tmp = Path(tempfile.mkdtemp(prefix="sam2_", dir=dossier_images.parent))
    for k, i in enumerate(range(debut, fin)):
        os.symlink(dossier_images / f"{i:05d}.jpg", tmp / f"{k}.jpg")
    return tmp


def _passe(pred, dossier_images: Path, n: int, depart: int, inverse: bool,
           graines: dict[int, np.ndarray], clics: dict[int, dict[int, list]],
           resultat: Callable[[int, dict[int, np.ndarray]], None], avance: Callable[[], None]) -> None:
    """Suit les objets à partir de l'image `depart`, vers la fin (ou le début si inverse)."""
    position = depart
    while True:
        if inverse:
            debut, fin = max(0, position - MORCEAU + 1), position + 1
            local_depart = position - debut
        else:
            debut, fin = position, min(n, position + MORCEAU)
            local_depart = 0
        tmp = _morceau_temporaire(dossier_images, debut, fin)
        try:
            etat = pred.init_state(video_path=str(tmp), offload_video_to_cpu=True, offload_state_to_cpu=True)
            for obj_id, m in graines.items():
                pred.add_new_mask(etat, local_depart, obj_id, m)
            if not inverse:  # les clics de correction ne servent qu'en avançant
                for i in range(debut, fin):
                    for obj_id, cs in clics.get(i, {}).items():
                        pts, lab = _points(cs)
                        pred.add_new_points_or_box(etat, i - debut, obj_id, points=pts, labels=lab)
            if not etat["obj_ids"]:
                return
            derniers: dict[int, np.ndarray] = {}
            for k, ids, logits in pred.propagate_in_video(etat, start_frame_idx=local_depart, reverse=inverse):
                masques = {int(o): (logits[j, 0] > 0).cpu().numpy() for j, o in enumerate(ids)}
                resultat(debut + k, masques)
                avance()
                derniers = masques
            pred.reset_state(etat)
            del etat
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

        graines = {o: m for o, m in derniers.items() if m.any()}
        if inverse:
            if debut == 0 or not graines:
                return
            position = debut
        else:
            if fin >= n:
                return
            position = fin - 1


def suivre(dossier_images: Path, n: int, objets: list[dict],
           progression: Callable[[float, str], None]) -> np.ndarray:
    """Renvoie les masques (n, H, W) uint8 0/255 : union de tous les objets suivis."""
    import cv2

    clics = _clics_par_image(objets)
    if not clics:
        raise ValueError("Cliquez d'abord sur au moins une personne à enlever.")
    premiere = {int(o["id"]): min(int(c["image"]) for c in o["clics"]) for o in objets if o.get("clics")}
    a0 = min(premiere.values())
    h, w = cv2.imread(str(dossier_images / "00000.jpg")).shape[:2]
    union = np.zeros((n, h, w), np.uint8)
    graines_arriere: dict[int, dict[int, np.ndarray]] = {}
    besoin = {f: [o for o, p in premiere.items() if p == f] for f in set(premiere.values())}

    # nombre d'images à suivre en tout (pour la barre de progression)
    total = (n - a0) + sum(f for f in besoin)
    fait = [0]

    def avance():
        fait[0] += 1
        progression(min(99.0, 100 * fait[0] / max(1, total)), f"Suivi des personnes : {fait[0]}/{total} images")

    def ajouter(i: int, masques: dict[int, np.ndarray]):
        for m in masques.values():
            union[i][m] = 255

    def garder(i: int, masques: dict[int, np.ndarray]):
        ajouter(i, masques)
        for obj_id, m in masques.items():
            if i in besoin and obj_id in besoin[i]:
                graines_arriere.setdefault(i, {})[obj_id] = m

    with _verrou, _contexte():
        pred = _predicteur_video()
        progression(0, "Suivi des personnes vers la fin de la vidéo")
        _passe(pred, dossier_images, n, a0, False, {}, clics, garder, avance)
        for f in sorted(besoin, reverse=True):  # puis vers le début, depuis la 1re image de chaque personne
            graines = {o: m for o, m in graines_arriere.get(f, {}).items() if m.any()}
            if f > 0 and graines:
                progression(100 * fait[0] / max(1, total), "Suivi des personnes vers le début de la vidéo")
                _passe(pred, dossier_images, n, f, True, graines, {}, ajouter, avance)
    return union
