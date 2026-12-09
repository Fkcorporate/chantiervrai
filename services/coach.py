"""Coach du chef de chantier : un avis immédiat sur chaque photo envoyée, pour corriger sur place.

Deux niveaux, du plus sûr au moins sûr :
1. La photo elle-même (sans IA, instantané) : trop sombre, surexposée, floue. Seuils prudents : on ne signale que
   ce qui est nettement mauvais, pour ne pas décourager le chef avec de fausses alertes.
2. L'avis de l'IA (en arrière-plan, avec l'analyse de la preuve) : ce qu'il faut reprendre ou montrer de plus près.
   Jamais « conforme » ni « solide » : un conseil, marqué comme avis de l'IA.
"""
import numpy as np

DARK = 45          # luminance moyenne (0-255) en dessous : photo trop sombre
BRIGHT = 235       # au-dessus : photo brûlée
BLUR = 18.0        # netteté (variance du laplacien sur 512 px) en dessous : photo floue
LEVELS = ("bon", "a_revoir", "incertain")


def _gray(img, side=512):
    im = img.convert("L")
    im.thumbnail((side, side))
    return np.asarray(im, dtype=np.float32)


def sharpness(img):
    g = _gray(img)
    if g.shape[0] < 3 or g.shape[1] < 3:
        return 0.0
    lap = (-4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:])
    return float(lap.var())


def photo_issues(img):
    """Défauts nets de la photo : liste de codes parmi sombre, brulee, floue."""
    if img is None:
        return []
    g = _gray(img)
    mean = float(g.mean())
    out = []
    if mean < DARK:
        out.append("sombre")
    elif mean > BRIGHT:
        out.append("brulee")
    if sharpness(img) < BLUR and "sombre" not in out:
        out.append("floue")
    return out


def level_from_ai(value):
    """Réponse de l'IA -> niveau du coach."""
    v = (value or "").strip().lower()
    return {"bonne": "bon", "bon": "bon", "a_reprendre": "a_revoir", "à reprendre": "a_revoir",
            "a_revoir": "a_revoir", "insuffisante": "incertain", "incertain": "incertain"}.get(v)
