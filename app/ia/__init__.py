"""Outils d'IA optionnels : SAM 2 (sélection et suivi des personnes) et ProPainter (clean plate).

Ils demandent PyTorch. S'ils ne sont pas installés, le site fonctionne quand même avec les
méthodes automatiques (rembg + reconstruction rapide).
"""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import urllib.request
from functools import lru_cache
from pathlib import Path

ICI = Path(__file__).resolve().parent
RACINE = ICI.parent.parent


def dossier_modeles() -> Path:
    base = Path(os.environ.get("DATA_DIR", RACINE / "data")).resolve()
    d = Path(os.environ.get("MODELES_DIR", base / "modeles"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def dossier_propainter() -> Path:
    return Path(os.environ.get("PROPAINTER_DIR", RACINE / "ext" / "ProPainter")).resolve()


_verrou_dl = threading.Lock()


def telecharger(url: str, destination: Path) -> Path:
    """Télécharge un fichier de poids une seule fois (écriture atomique)."""
    with _verrou_dl:
        if destination.exists() and destination.stat().st_size > 0:
            return destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=destination.parent, suffix=".part")
        os.close(fd)
        try:
            with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
            os.replace(tmp, destination)
        except Exception as exc:
            Path(tmp).unlink(missing_ok=True)
            raise RuntimeError(
                f"Impossible de télécharger le modèle {destination.name} depuis {url.split('/')[2]} : {exc}. "
                "Vérifiez la connexion internet du serveur."
            ) from exc
    return destination


@lru_cache(maxsize=1)
def capacites() -> dict:
    res = {"torch": False, "gpu": False, "sam2": False, "propainter": False}
    try:
        import torch

        res["torch"] = True
        res["gpu"] = bool(torch.cuda.is_available())
    except Exception:
        return res
    try:
        import sam2  # noqa: F401

        res["sam2"] = True
    except Exception:
        pass
    res["propainter"] = (dossier_propainter() / "model" / "propainter.py").exists()
    return res


def peripherique():
    import torch

    return torch.device("cuda" if torch.cuda.is_available() else "cpu")
