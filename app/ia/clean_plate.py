"""Clean plate avec ProPainter (S-Lab, NTU) : reconstruit le décor derrière les personnes effacées
en propageant les pixels visibles dans les images voisines (flot optique) puis en complétant le reste
avec un transformer vidéo.

Adapté de inference_propainter.py du dépôt officiel, pour travailler en mémoire, par morceaux
(mémoire bornée) et avec une barre de progression. Le calcul se fait à une résolution réduite
(LARGEUR_CPU sans carte graphique) puis seule la zone effacée est remise à l'échelle et recollée
sur l'image d'origine : le reste de l'image garde sa pleine qualité.
"""
from __future__ import annotations

import os
import sys
import threading
from typing import Callable, Iterator

import cv2
import numpy as np

from . import dossier_modeles, dossier_propainter, peripherique, telecharger

URL = "https://github.com/sczhou/ProPainter/releases/download/v0.1.0/{}"
LARGEUR_CPU = int(os.environ.get("PROPAINTER_LARGEUR_CPU", "640"))
LARGEUR_GPU = int(os.environ.get("PROPAINTER_LARGEUR_GPU", "1280"))
MORCEAU = int(os.environ.get("PROPAINTER_MORCEAU", "80"))  # images traitées ensemble
CHEVAUCHEMENT = 10

# Réglages d'origine de ProPainter
RAFT_ITER = 20
SOUS_VIDEO = 80
VOISINS = 10
PAS_REF = 10
DILATATION = 4

_verrou = threading.Lock()
_modeles = None

# Empreintes des poids officiels (release v0.1.0) : on refuse tout fichier différent.
SHA256 = {
    "raft-things.pth": "fcfa4125d6418f4de95d84aec20a3c5f4e205101715a79f193243c186ac9a7e1",
    "recurrent_flow_completion.pth": "22939a1a7900da878dbe1ccd011d646b1bfb30b8290039d8ff0e0c2fefbfd283",
    "ProPainter.pth": "12c070c4b48f374c91d8a2a17851140b85c159621080989f9e191bbc18bd6591",
}


def _verifier(chemin, empreinte: str) -> None:
    import hashlib

    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    if h.hexdigest() != empreinte:
        chemin.unlink(missing_ok=True)
        raise RuntimeError(f"Le fichier {chemin.name} téléchargé est corrompu ; relancez pour le retélécharger.")


def _convertir(chemin: str) -> str:
    """ProPainter.pth est enregistré dans l'ancien format de PyTorch, que torch.load refuse désormais
    par défaut. Après vérification de son empreinte (ci-dessus), on le convertit une fois au format actuel."""
    import torch
    from pathlib import Path

    sortie = Path(chemin).with_name("ProPainter_converti.pth")
    if not sortie.exists():
        etat = torch.load(chemin, map_location="cpu", weights_only=False)  # fichier officiel vérifié
        tmp = sortie.with_suffix(".part")
        torch.save(etat, tmp)
        os.replace(tmp, sortie)
    return str(sortie)


def _charger():
    global _modeles
    if _modeles is not None:
        return _modeles
    import torch

    racine = dossier_propainter()
    if not (racine / "model" / "propainter.py").exists():
        raise RuntimeError(f"ProPainter n'est pas installé (dossier attendu : {racine}).")
    if str(racine) not in sys.path:
        sys.path.insert(0, str(racine))
    from model.modules.flow_comp_raft import RAFT_bi
    from model.propainter import InpaintGenerator
    from model.recurrent_flow_completion import RecurrentFlowCompleteNet

    dossier = dossier_modeles() / "propainter"
    poids = {}
    for nom, empreinte in SHA256.items():
        chemin = telecharger(URL.format(nom), dossier / nom)
        _verifier(chemin, empreinte)
        poids[nom] = str(chemin)
    poids["ProPainter.pth"] = _convertir(poids["ProPainter.pth"])
    dev = peripherique()
    if dev.type == "cpu":
        torch.set_num_threads(os.cpu_count() or 4)
    raft = RAFT_bi(poids["raft-things.pth"], dev)
    flot = RecurrentFlowCompleteNet(poids["recurrent_flow_completion.pth"])
    for p in flot.parameters():
        p.requires_grad = False
    flot.to(dev).eval()
    modele = InpaintGenerator(model_path=poids["ProPainter.pth"]).to(dev).eval()
    _modeles = (raft, flot, modele, dev)
    return _modeles


def _indices_ref(milieu, voisins, longueur, pas, nb):
    ref = []
    if nb == -1:
        return [i for i in range(0, longueur, pas) if i not in voisins]
    debut = max(0, milieu - pas * (nb // 2))
    fin = min(longueur, milieu + pas * (nb // 2))
    for i in range(debut, fin, pas):
        if i not in voisins:
            if len(ref) > nb:
                break
            ref.append(i)
    return ref


def _inpainting(images_rgb: list[np.ndarray], masques: list[np.ndarray],
                progression: Callable[[float], None]) -> list[np.ndarray]:
    """Cœur de ProPainter sur un morceau : images RGB (h, w, 3) et masques 0/1, h et w multiples de 8."""
    import scipy.ndimage
    import torch

    raft, flot, modele, dev = _charger()
    demi = dev.type == "cuda"
    h, w = images_rgb[0].shape[:2]
    t = len(images_rgb)

    m = [scipy.ndimage.binary_dilation(x > 0, iterations=DILATATION).astype(np.float32) for x in masques]
    images = torch.from_numpy(np.stack(images_rgb)).permute(0, 3, 1, 2).float().div(255).unsqueeze(0) * 2 - 1
    masques_t = torch.from_numpy(np.stack(m))[:, None].unsqueeze(0)
    images, masques_flot, masques_d = images.to(dev), masques_t.to(dev), masques_t.to(dev)

    with torch.no_grad():
        # 1. flot optique (RAFT), par petits groupes
        court = 12 if w <= 640 else 8 if w <= 720 else 4 if w <= 1280 else 2
        if t > court:
            ff, fb = [], []
            for f in range(0, t, court):
                fin = min(t, f + court)
                a, b = raft(images[:, f:fin] if f == 0 else images[:, f - 1:fin], iters=RAFT_ITER)
                ff.append(a)
                fb.append(b)
                progression(0.35 * fin / t)
            flots = (torch.cat(ff, 1), torch.cat(fb, 1))
        else:
            flots = raft(images, iters=RAFT_ITER)
        progression(0.35)

        if demi:
            images, masques_flot, masques_d = images.half(), masques_flot.half(), masques_d.half()
            flots = (flots[0].half(), flots[1].half())
            flot.half()
            modele.half()

        # 2. complétion du flot dans les zones masquées
        pred, _ = flot.forward_bidirect_flow(flots, masques_flot)
        pred = flot.combine_flow(flots, pred, masques_flot)
        progression(0.45)

        # 3. propagation des pixels visibles
        masquees = images * (1 - masques_d)
        prop, masques_maj = modele.img_propagation(masquees, pred, masques_d, "nearest")
        b = 1
        maj = images * (1 - masques_d) + prop.view(b, t, 3, h, w) * masques_d
        masques_maj = masques_maj.view(b, t, 1, h, w)
        progression(0.55)

        # 4. transformer pour les zones jamais visibles
        sortie: list[np.ndarray | None] = [None] * t
        pas = VOISINS // 2
        nb_ref = SOUS_VIDEO // PAS_REF if t > SOUS_VIDEO else -1
        departs = list(range(0, t, pas))
        for k, f in enumerate(departs):
            voisins = list(range(max(0, f - pas), min(t, f + pas + 1)))
            refs = _indices_ref(f, voisins, t, PAS_REF, nb_ref)
            ids = voisins + refs
            res = modele(maj[:, ids], (pred[0][:, voisins[:-1]], pred[1][:, voisins[:-1]]),
                         masques_d[:, ids], masques_maj[:, ids], len(voisins))
            res = ((res.view(-1, 3, h, w).float() + 1) / 2).clamp(0, 1).cpu().permute(0, 2, 3, 1).numpy() * 255
            for j, idx in enumerate(voisins):
                bm = m[idx][..., None]
                img = res[j] * bm + images_rgb[idx] * (1 - bm)
                sortie[idx] = img if sortie[idx] is None else (sortie[idx] * 0.5 + img * 0.5)
            progression(0.55 + 0.45 * (k + 1) / len(departs))
    if dev.type == "cuda":
        torch.cuda.empty_cache()
    return [s.astype(np.uint8) for s in sortie]


def nettoyer(images, masques, n: int, progression: Callable[[float, str], None]) -> Iterator[np.ndarray]:
    """Génère, dans l'ordre, les images BGR (taille d'origine) dont la zone masquée est reconstruite.

    images : (n, H, W, 3) BGR ; masques : (n, H, W) 0/255, déjà élargis de la marge voulue.
    """
    import torch

    with _verrou:
        progression(0, "Chargement de ProPainter (le premier lancement télécharge les modèles)")
        _charger()
    H, W = images.shape[1:3]
    lmax = LARGEUR_GPU if torch.cuda.is_available() else LARGEUR_CPU
    f = min(1.0, lmax / W)
    w, h = max(8, int(W * f) // 8 * 8), max(8, int(H * f) // 8 * 8)

    # Découpage en morceaux qui se chevauchent ; fondu enchaîné sur le chevauchement.
    morceaux = []
    debut = 0
    while debut < n:
        fin = min(n, debut + MORCEAU)
        if n - fin < CHEVAUCHEMENT and fin < n:  # évite un dernier morceau minuscule
            fin = n
        morceaux.append((debut, fin))
        if fin >= n:
            break
        debut = fin - CHEVAUCHEMENT

    en_attente: dict[int, np.ndarray] = {}
    prochain = 0
    for k, (debut, fin) in enumerate(morceaux):
        if not any(np.asarray(masques[i]).any() for i in range(debut, fin)):
            resultats = [cv2.cvtColor(cv2.resize(np.asarray(images[i]), (w, h), interpolation=cv2.INTER_AREA),
                                      cv2.COLOR_BGR2RGB) for i in range(debut, fin)]
        else:
            rgb = [cv2.cvtColor(cv2.resize(np.asarray(images[i]), (w, h), interpolation=cv2.INTER_AREA),
                                cv2.COLOR_BGR2RGB) for i in range(debut, fin)]
            ms = [cv2.resize(np.asarray(masques[i]), (w, h), interpolation=cv2.INTER_NEAREST) for i in range(debut, fin)]

            def prog(x, k=k):
                pct = 100 * (k + x) / len(morceaux)
                progression(pct, f"Clean plate IA (ProPainter) : morceau {k + 1}/{len(morceaux)}")

            with _verrou:
                resultats = _inpainting(rgb, ms, prog)

        for j, i in enumerate(range(debut, fin)):
            original = np.asarray(images[i])
            m = np.asarray(masques[i])
            if not m.any():
                plein = original
            else:
                remplissage = cv2.resize(cv2.cvtColor(resultats[j], cv2.COLOR_RGB2BGR), (W, H), interpolation=cv2.INTER_CUBIC)
                # on ne recolle que la zone effacée (un peu élargie), avec un bord progressif
                zone = cv2.dilate(m, np.ones((5, 5), np.uint8), iterations=max(1, int(DILATATION / f)))
                a = cv2.GaussianBlur(zone, (0, 0), 2 + 1 / f).astype(np.float32)[..., None] / 255
                a = np.maximum(a, (m > 0)[..., None].astype(np.float32))
                plein = (original * (1 - a) + remplissage * a).astype(np.uint8)
            if i in en_attente:  # chevauchement : fondu entre les deux morceaux
                poids = (i - debut + 1) / (CHEVAUCHEMENT + 1)
                plein = (en_attente[i] * (1 - poids) + plein * poids).astype(np.uint8)
            en_attente[i] = plein

        limite = fin if k == len(morceaux) - 1 else fin - CHEVAUCHEMENT
        while prochain < limite:
            yield en_attente.pop(prochain)
            prochain += 1
