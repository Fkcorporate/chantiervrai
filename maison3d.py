"""Maison 3D : la construction dessinée à partir du plan des étapes, chaque partie construite seulement quand son étape est validée.

Le serveur ne dessine rien : il décrit la maison (gabarit, niveaux, toit, options) et relie chaque étape du plan aux parties
qu'elle construit (fondations, murs du rez-de-chaussée, dalle haute, toiture…). Le navigateur (static/maison3d.js) en fait
une maquette qu'on tourne au doigt, avec un curseur pour revoir le chantier dans le temps.

Rien n'est inventé : une partie n'apparaît construite que si TOUTES les étapes qui la bâtissent sont validées sur photos.
"""
import math
import re
import unicodedata

BUILDINGS = ("maison", "immeuble", "residence", "ecole", "sante", "administratif")
VALIDATED = ("versement", "paye")
CURRENT = ("en_cours", "declare")


def _norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _level(n, floors):
    """Niveau désigné par le nom d'une étape : 0 pour le rez-de-chaussée, 1 pour le 1er étage… None s'il n'est pas dit."""
    if re.search(r"\b(rez|rdc|r\+0|plain-pied)\b", n):
        return 0
    m = re.search(r"r\+(\d)", n) or re.search(r"\b(\d)(?:er|e|eme|ieme)\s+etage", n) or re.search(r"etage\s*(\d)", n)
    if m:
        return min(int(m.group(1)), floors - 1)
    for i, w in enumerate(("premier", "deuxieme", "troisieme", "quatrieme", "cinquieme"), 1):
        if w in n:
            return min(i, floors - 1)
    if "etage" in n:
        return min(1, floors - 1)
    return None


def parts_of(name, floors, roof, slab_seen):
    """Parties de la maison que construit une étape, d'après son nom. slab_seen compte les dalles hautes déjà rencontrées."""
    n = _norm(name)
    if "piscine" in n:
        return ["piscine"]
    if "cloture" in n or "portail" in n:
        return ["cloture"]
    if any(w in n for w in ("fouille", "reseau", "assainissement enterr")):
        return ["fouilles"]
    if any(w in n for w in ("installation", "implantation", "terrassement", "decapage")):
        return ["site"]
    if any(w in n for w in ("fondation", "semelle", "longrine", "radier", "pieux")):
        return ["fond"]
    if "soubassement" in n or "vide sanitaire" in n:
        return ["soub"]
    if any(w in n for w in ("dalle basse", "dallage", "plancher bas", "dalle sur terre")):
        return ["dalle0"]
    if any(w in n for w in ("charpente", "couverture", "toiture", "etancheite", "toit")):
        return ["toit"]
    if "dalle" in n or "plancher haut" in n:
        lv = _level(n, floors + 1)
        k = (lv if lv and "haute" not in n else None) or (slab_seen[0] + 1)
        slab_seen[0] = max(slab_seen[0], k)
        if k >= floors:
            return ["toit"] if roof == "dalle" else []
        return [f"dalle{k}"]
    if any(w in n for w in ("elevation", "mur", "poteau", "maconnerie", "parpaing", "chainage")):
        lv = _level(n, floors)
        return [f"murs{lv}"] if lv is not None else [f"murs{i}" for i in range(floors)]
    if "menuiseries ext" in n or (("fenetre" in n or "porte" in n) and "interieur" not in n):
        return ["menext"]
    if "enduit" in n or "crepi" in n:
        return ["enduit"]
    if "peinture" in n:
        return ["peinture"]
    if any(w in n for w in ("amenagements ext", "vrd", "cour", "raccordement", "pavage", "allee")):
        return ["ext"]
    if any(w in n for w in ("electric", "plomberie", "cloison", "carrelage", "faience", "sol", "appareillage", "plafond",
                            "menuiseries int", "escalier", "climatisation", "sanitaire")):
        return ["int"]
    if any(w in n for w in ("reception", "remise des cles", "nettoyage", "livraison")):
        return ["fin"]
    return []


def step_state(status):
    return "done" if status in VALIDATED else ("cur" if status in CURRENT else "todo")


def model(p, steps, options=None):
    """Description de la maison pour static/maison3d.js, ou None si le chantier n'est pas un bâtiment."""
    btype = (p["building_type"] if "building_type" in p.keys() else None) or "maison"
    if btype not in BUILDINGS:
        return None
    floors = max(1, min(((p["levels"] if "levels" in p.keys() else None) or 0) + 1, 8))
    roof = (p["roof"] if "roof" in p.keys() else None) or ("dalle" if floors >= 3 or btype != "maison" else "tole")
    surface = (p["surface_floor"] if "surface_floor" in p.keys() else None) or 110 * floors
    area = max(50.0, min(surface / floors, 900.0))
    w = round(math.sqrt(area * 1.35) * 2) / 2
    d = round(area / w * 2) / 2
    slab_seen, out, used = [0], [], set()
    for st in steps:
        keys = parts_of(st["name"], floors, roof, slab_seen)
        used.update(keys)
        out.append({"id": st["id"], "n": st["name"], "k": keys, "s": step_state(st["status"]),
                    "at": (st["paid_at"] or st["declared_at"]) if st["status"] in VALIDATED else None})
    opts = set(options or ())
    return {"type": btype, "floors": floors, "w": w, "d": d, "fh": 3.0, "roof": roof, "surface": round(surface),
            "pool": "piscine" in used or "piscine" in opts, "fence": "cloture" in used or "cloture" in opts, "steps": out}
