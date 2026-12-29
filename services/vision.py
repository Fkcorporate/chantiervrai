"""Analyse des images.

1. Toujours actif, en local (Pillow + numpy) : empreinte visuelle de chaque
   photo pour reperer les photos quasi identiques (photo d'ecran, recadrage)
   et mesurer la ressemblance avec les photos deja verifiees du chantier.
2. Avec ANTHROPIC_API_KEY : un modele de vision reconnait l'etape de
   construction visible, dit s'il s'agit du meme chantier que la photo de
   reference, et lit les factures (fournisseur, lignes, quantites, prix).
   Modele : AI_MODEL (claude-sonnet-5-5 par defaut).
"""
import base64
import io
import os
import json
import re

import numpy as np
from PIL import Image, ImageFilter

from . import env, http_json

API = "https://api.anthropic.com/v1/messages"


# --------------------------------------------------------------------------
# Local
# --------------------------------------------------------------------------
CROPS = (1.0, 0.94, 0.88, 0.80)      # cadrages compares : plein cadre, recadrages legers, ecran avec son bord


def _dhash256(img):
    """dHash 16 x 16 (256 bits) sur une image floutee : robuste au moire, au flou et a la dominante de couleur."""
    g = np.asarray(img.convert("L").filter(ImageFilter.GaussianBlur(2)).resize((17, 16), Image.BILINEAR), dtype=np.int16)
    bits = (g[:, 1:] > g[:, :-1]).flatten()
    return "".join("1" if b else "0" for b in bits)


def multi_hash(img):
    """Empreintes du plein cadre et de cadrages centres : un recadrage ou la photo d'un ecran retombe sur l'une d'elles."""
    w, h = img.size
    out = {}
    for c in CROPS:
        dx, dy = int(w * (1 - c) / 2), int(h * (1 - c) / 2)
        out[str(c)] = f"{int(_dhash256(img.crop((dx, dy, w - dx, h - dy))), 2):064x}"
    return out


def multi_distance(a, b):
    """Distance 0-1 entre deux empreintes multiples : la plus faible entre le plein cadre de l'une et un cadrage de l'autre."""
    best = 1.0
    full_a, full_b = int(a["1.0"], 16), int(b["1.0"], 16)
    for c in a:
        best = min(best, bin(full_a ^ int(b[c], 16)).count("1") / 256, bin(int(a[c], 16) ^ full_b).count("1") / 256)
    return best


def features(img):
    """Empreinte visuelle : dHash 64 bits, histogramme de couleurs 64 cases, cadrages centres."""
    g = np.asarray(img.convert("L").resize((9, 8), Image.BILINEAR), dtype=np.int16)
    bits = (g[:, 1:] > g[:, :-1]).flatten()
    dh = 0
    for b in bits:
        dh = (dh << 1) | int(b)
    small = np.asarray(img.convert("RGB").resize((64, 64)), dtype=np.uint8) // 64
    idx = small[..., 0] * 16 + small[..., 1] * 4 + small[..., 2]
    hist = np.bincount(idx.flatten(), minlength=64).astype(float)
    hist /= hist.sum() or 1
    return {"dhash": f"{dh:016x}", "hist": [round(x, 4) for x in hist], "mh": multi_hash(img)}


def nearest(feat, refs):
    """Preuve la plus ressemblante : (distance 0-1, indice dans refs). Empreinte multiple si disponible, sinon dHash 64."""
    best, idx = None, None
    for i, r in enumerate(refs):
        if feat.get("mh") and r.get("mh"):
            d = multi_distance(feat["mh"], r["mh"])
        else:
            d = bin(int(feat["dhash"], 16) ^ int(r["dhash"], 16)).count("1") / 64
        if best is None or d < best:
            best, idx = d, i
    return best, idx


# --------------------------------------------------------------------------
# Copie partielle d'une ancienne photo : points caracteristiques (ORB), puis comparaison des pixels
# --------------------------------------------------------------------------
# L'empreinte (dHash) ne tolere qu'environ 2 % d'ecart d'echelle : un recadrage pris n'importe ou dans une
# ancienne photo lui echappe. Ici on retrouve la nouvelle photo DANS l'ancienne, quelle que soit sa position,
# sa taille ou sa rotation (homographie), puis on compare les pixels une fois superposes :
#   - copie (recadrage, photo d'ecran) : le contenu est le meme, au bruit pres -> correlation tres forte ;
#   - vraie nouvelle photo du meme endroit : autre point de vue (parallaxe), autre lumiere, chantier avance
#     -> la geometrie colle en partie, mais les pixels different.
ORB_SIDE = 800              # cote max des images comparees (px)
ORB_MIN_INLIERS = 25        # points concordants minimum pour croire a une superposition
TILE_BLUR = 3.0             # flou avant comparaison : efface le moire d'une photo d'ecran
TILE_NCC = 0.80             # correlation minimale pour qu'un carreau concorde
COPY_TILES = 0.70           # part des carreaux superposes qui concordent au-dessus de laquelle c'est une copie
# Reglage mesure sur 270 cas (recette/outils.py) : 89 % des copies signalees, 5 % des vraies photos du meme endroit
# signalees a tort (surtout le lendemain, sous le meme angle). Le controle signale, il ne refuse jamais.


def _gray(img):
    import cv2
    g = np.asarray(img.convert("L"))
    s = ORB_SIDE / max(g.shape)
    if s < 1:
        g = cv2.resize(g, (int(g.shape[1] * s), int(g.shape[0] * s)), interpolation=cv2.INTER_AREA)
    return g


def orb_signature(img):
    """Image reduite et points caracteristiques, a calculer une fois par image."""
    import cv2
    g = _gray(img)
    orb = cv2.ORB_create(nfeatures=1500)
    kp, des = orb.detectAndCompute(g, None)
    return {"g": g, "kp": kp, "des": des}


def copy_score(new, old):
    """Mesure si `new` est une copie (eventuellement partielle, tournee, photographiee sur un ecran) de `old`.
    new, old : resultats de orb_signature. Retourne dict(inliers, ncc, part) ou None si rien ne se superpose."""
    import cv2
    if new["des"] is None or old["des"] is None or len(new["kp"]) < 10 or len(old["kp"]) < 10:
        return None
    m = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(new["des"], old["des"], k=2)
    good = [a for a, b in (p for p in m if len(p) == 2) if a.distance < 0.75 * b.distance]
    if len(good) < 12:
        return None
    src = np.float32([new["kp"][x.queryIdx].pt for x in good]).reshape(-1, 1, 2)
    dst = np.float32([old["kp"][x.trainIdx].pt for x in good]).reshape(-1, 1, 2)
    H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 4.0)
    if H is None:
        return None
    inliers = int(mask.sum())
    if inliers < ORB_MIN_INLIERS:
        return {"inliers": inliers, "ratio": 0.0, "tiles": 0.0, "n_tiles": 0, "part": 0.0}
    gn, go = new["g"], old["g"]
    warped = cv2.warpPerspective(gn, H, (go.shape[1], go.shape[0]))
    cover = cv2.warpPerspective(np.full(gn.shape, 255, np.uint8), H, (go.shape[1], go.shape[0]))
    cover = cv2.erode(cover, np.ones((9, 9), np.uint8)) > 0          # on ecarte les bords de la superposition
    part = float(cover.mean())                                         # part de l'ancienne photo recouverte
    a_img = cv2.GaussianBlur(warped, (0, 0), TILE_BLUR).astype(np.float32)
    b_img = cv2.GaussianBlur(go, (0, 0), TILE_BLUR).astype(np.float32)
    # Comparaison par carreaux : une copie concorde partout, une vraie nouvelle photo differe par endroits
    # (objets decales par la parallaxe, chantier avance, ombres). Seuls les carreaux qui ont du relief comptent.
    T = max(24, min(go.shape) // 12)
    agree = total = 0
    for y in range(0, go.shape[0] - T + 1, T):
        for x in range(0, go.shape[1] - T + 1, T):
            c = cover[y:y + T, x:x + T]
            if c.mean() < 0.98:
                continue
            a = a_img[y:y + T, x:x + T]; b = b_img[y:y + T, x:x + T]
            if b.std() < 6:
                continue                                                # carreau uni (ciel, mur lisse) : sans valeur
            a = a - a.mean(); b = b - b.mean()
            ncc = float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) or 1))
            total += 1
            agree += ncc >= TILE_NCC
    tiles = round(agree / total, 3) if total >= 6 else 0.0
    return {"inliers": inliers, "ratio": round(inliers / len(good), 3), "tiles": tiles, "n_tiles": total, "part": round(part, 3)}


def rank_candidates(feat, refs, top=12):
    """Preselection pour copy_score : indices des `top` empreintes les plus proches, au meilleur de deux classements
    (forme : dHash des cadrages centres ; couleurs : histogramme). Mesure : l'originale d'une copie partielle, d'une
    photo d'ecran de travers ou avec son bord est dans les 10 premieres sur 120 photos d'un meme chantier, 90 fois sur 90."""
    if not refs:
        return []
    hf = np.array(feat["hist"])
    shape, color = [], []
    for r in refs:
        best = 1.0
        for ca in feat["mh"].values():
            for cb in (r.get("mh") or {}).values():
                best = min(best, bin(int(ca, 16) ^ int(cb, 16)).count("1") / 256)
        shape.append(best)
        color.append(1 - float(np.minimum(hf, np.array(r["hist"])).sum()))
    rank = lambda d: np.argsort(np.argsort(np.array(d)))
    score = np.minimum(rank(shape), rank(color))
    return [int(i) for i in np.argsort(score, kind="stable")[:top]]


def is_copy(score):
    return bool(score) and score["inliers"] >= ORB_MIN_INLIERS and score.get("tiles", 0) >= COPY_TILES


def compare(feat, refs):
    """Compare une empreinte aux empreintes de reference.
    Retourne (distance dHash minimale, ressemblance couleur maximale 0-1)."""
    best_d, best_s = None, None
    a = int(feat["dhash"], 16)
    ha = np.array(feat["hist"])
    for r in refs:
        d = bin(a ^ int(r["dhash"], 16)).count("1")
        s = float(np.minimum(ha, np.array(r["hist"])).sum())
        best_d = d if best_d is None else min(best_d, d)
        best_s = s if best_s is None else max(best_s, s)
    return best_d, best_s


def change_ratio(img_a, img_b, threshold=40):
    """Part des pixels qui ont change entre deux images (0-1), apres alignement de taille."""
    size = (256, 256)
    a = np.asarray(img_a.convert("L").resize(size), dtype=np.int16)
    b = np.asarray(img_b.convert("L").resize(size), dtype=np.int16)
    # normalisation de luminosite pour ne pas compter les differences d'eclairage
    a = (a - a.mean()) / (a.std() or 1) * 50
    b = (b - b.mean()) / (b.std() or 1) * 50
    return float((np.abs(a - b) > threshold).mean())


def change_map(img_a, img_b, threshold=40):
    """Image des changements : pixels modifies en orange sur l'image recente."""
    size = (512, 512)
    base = img_b.convert("RGB").resize(size)
    a = np.asarray(img_a.convert("L").resize(size), dtype=np.int16)
    b = np.asarray(img_b.convert("L").resize(size), dtype=np.int16)
    a = (a - a.mean()) / (a.std() or 1) * 50
    b = (b - b.mean()) / (b.std() or 1) * 50
    mask = np.abs(a - b) > threshold
    out = np.asarray(base).copy()
    out[mask] = (0.4 * out[mask] + 0.6 * np.array([217, 95, 31])).astype(np.uint8)
    return Image.fromarray(out)


# --------------------------------------------------------------------------
# Modele de vision (optionnel)
# --------------------------------------------------------------------------
def ai_enabled():
    return bool(env("ANTHROPIC_API_KEY"))


def _jpeg_b64(img, max_side=1024):
    im = img.convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()


def _call(content, max_tokens=900):
    code, body = http_json(API, {
        "model": env("AI_MODEL", "claude-sonnet-5-5"), "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": content}],
    }, headers={"x-api-key": env("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01"}, timeout=60)
    if code != 200 or not isinstance(body, dict):
        raise RuntimeError(f"API vision : {code} {str(body)[:200]}")
    text = "".join(b.get("text", "") for b in body.get("content", []) if b.get("type") == "text")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError("Réponse de l'IA illisible")
    return json.loads(m.group(0))


def analyse_photo(img, ref_img, step_names, current_step):
    content = []
    if ref_img is not None:
        content += [{"type": "text", "text": "Photo de référence du chantier (déjà vérifiée) :"},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _jpeg_b64(ref_img)}}]
    content += [{"type": "text", "text": "Nouvelle photo envoyée par le chef de chantier :"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _jpeg_b64(img)}}]
    content.append({"type": "text", "text": (
        "Tu contrôles un chantier de construction pour un propriétaire qui vit à l'étranger.\n"
        f"Étapes prévues, dans l'ordre : {', '.join(step_names)}.\n"
        f"Étape déclarée en cours : {current_step}.\n"
        "Réponds uniquement par un objet JSON avec ces clés :\n"
        '"chantier" (true si la nouvelle photo montre bien un chantier de construction),\n'
        '"meme_chantier" (true, false, ou null s\'il n\'y a pas de photo de référence),\n'
        '"etape" (le nom exact de l\'étape la plus avancée visible, choisi dans la liste),\n'
        '"confiance" (nombre entre 0 et 1),\n'
        '"description" (une phrase en français simple, pour un propriétaire qui n\'est pas du métier : ce qu\'on voit, '
        "et tout signe de fraude possible comme une photo d'écran ou un autre bâtiment),\n"
        '"photo" ("bonne" si on voit clairement le travail de l\'étape, "a_reprendre" si un défaut visible ou un '
        'élément important n\'est pas montré, "insuffisante" si la photo ne permet pas de juger),\n'
        '"conseil" (une phrase courte, en français simple, adressée au chef de chantier : quoi reprendre sur place ou '
        "quoi photographier de plus près ; vide si rien. Ne dis jamais que l'ouvrage est conforme ou solide).")})
    r = _call(content)
    return {
        "construction": bool(r.get("chantier", True)),
        "same_site": r.get("meme_chantier"),
        "step": str(r.get("etape") or "")[:80],
        "confidence": float(r.get("confiance") or 0),
        "description": str(r.get("description") or "")[:400],
        "photo": str(r.get("photo") or "")[:20],
        "conseil": str(r.get("conseil") or "")[:300],
    }


def read_invoice(raw, media_type):
    if media_type == "application/pdf":
        block = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                "data": base64.b64encode(raw).decode()}}
    else:
        block = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": _jpeg_b64(Image.open(io.BytesIO(raw)), 1600)}}
    r = _call([block, {"type": "text", "text": (
        "Lis cette facture de matériaux de construction. Réponds uniquement par un objet JSON :\n"
        '{"fournisseur": str, "numero": str, "date": "AAAA-MM-JJ", "total": nombre en FCFA,\n'
        ' "lignes": [{"materiau": str, "unite": str, "quantite": nombre, "prix_unitaire": nombre}]}\n'
        "Utilise null pour ce qui est illisible.")}], max_tokens=2000)
    lines = []
    for ln in r.get("lignes") or []:
        try:
            lines.append({"material": str(ln.get("materiau") or "")[:80], "unit": str(ln.get("unite") or "")[:20],
                          "qty": float(ln.get("quantite") or 0), "unit_price": float(ln.get("prix_unitaire") or 0)})
        except (TypeError, ValueError):
            continue
    return {"supplier": str(r.get("fournisseur") or "")[:120], "number": str(r.get("numero") or "")[:60],
            "date": str(r.get("date") or "")[:10], "total": float(r.get("total") or 0), "lines": lines}


# --------------------------------------------------------------------------
# Floutage des visages
# --------------------------------------------------------------------------
def blur_faces(img):
    """Pixelise les visages detectes. Retourne (image, nombre de visages, detection_disponible).
    Necessite opencv-python-headless ; sans lui, l'image est rendue telle quelle."""
    try:
        import cv2
    except ImportError:
        return img, 0, False
    rgb = np.asarray(img.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    found, loaded = [], 0
    folder = getattr(getattr(cv2, "data", None), "haarcascades", "")
    for name in ("haarcascade_frontalface_default.xml", "haarcascade_profileface.xml"):
        if not os.path.exists(os.path.join(folder, name)):
            continue
        casc = cv2.CascadeClassifier(os.path.join(folder, name))
        if not casc.empty():
            loaded += 1
            found += list(casc.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24)))
    if not loaded:
        return img, 0, False
    out = rgb.copy()
    h, w = out.shape[:2]
    for (x, y, fw, fh) in found:
        m = int(max(fw, fh) * 0.25)
        x0, y0, x1, y1 = max(x - m, 0), max(y - m, 0), min(x + fw + m, w), min(y + fh + m, h)
        zone = out[y0:y1, x0:x1]
        small = cv2.resize(zone, (max(1, (x1 - x0) // 14), max(1, (y1 - y0) // 14)), interpolation=cv2.INTER_LINEAR)
        out[y0:y1, x0:x1] = cv2.resize(small, (x1 - x0, y1 - y0), interpolation=cv2.INTER_NEAREST)
    return Image.fromarray(out), len(found), True


def read_plan(raw, media_type):
    """Lit un plan d'architecte (image ou PDF) : pieces, surfaces, longueurs de murs, ouvertures.
    Ne lit que ce qui est ecrit sur le plan ; rien sur la structure porteuse."""
    if media_type == "application/pdf":
        block = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                "data": base64.b64encode(raw).decode()}}
    else:
        block = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": _jpeg_b64(Image.open(io.BytesIO(raw)), 1600)}}
    r = _call([block, {"type": "text", "text": (
        "Voici un plan d'architecte (plan de niveau). Lis uniquement ce qui est écrit ou mesurable sur le plan : "
        "cotes, surfaces indiquées, échelle. N'invente rien : mets null quand ce n'est pas lisible. "
        "Ne donne aucune information sur la structure porteuse (poteaux, ferraillage, fondations).\n"
        "Réponds uniquement par un objet JSON avec ces clés :\n"
        '"echelle" (texte, ex. "1/100", ou null), "niveaux" (nombre de niveaux représentés),\n'
        '"pieces" (liste d\'objets {"nom": texte, "surface_m2": nombre ou null}),\n'
        '"surface_totale_m2" (surface habitable totale), "longueur_murs_exterieurs_m", "longueur_murs_interieurs_m",\n'
        '"hauteur_sous_plafond_m" (si indiquée, sinon null), "portes" (nombre), "fenetres" (nombre),\n'
        '"confiance" (0 à 1), "remarques" (une phrase en français : ce qui est incertain).')}], max_tokens=1500)

    def num(x):
        try:
            v = float(x)
            return v if v >= 0 else None
        except (TypeError, ValueError):
            return None
    rooms = [{"name": str(p.get("nom") or "")[:60], "area": num(p.get("surface_m2"))}
             for p in (r.get("pieces") or [])[:60] if isinstance(p, dict)]
    return {"scale": (str(r["echelle"])[:20] if r.get("echelle") else None), "levels": int(num(r.get("niveaux")) or 1),
            "rooms": rooms, "floor_area": num(r.get("surface_totale_m2")) or (round(sum(x["area"] or 0 for x in rooms), 2) or None),
            "ext_walls": num(r.get("longueur_murs_exterieurs_m")), "int_walls": num(r.get("longueur_murs_interieurs_m")),
            "height": num(r.get("hauteur_sous_plafond_m")), "doors": int(num(r.get("portes")) or 0),
            "windows": int(num(r.get("fenetres")) or 0), "confidence": num(r.get("confiance")),
            "remarks": str(r.get("remarques") or "")[:400], "source": "ia"}


def compare_panos(img_before, img_after, zone_name):
    """Compare deux photos 360 de la meme zone : ce qui a avance, ce qui a change, ce qui semble anormal."""
    def pano(img):
        im = img.convert("RGB").resize((1600, 800))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
        return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": base64.b64encode(buf.getvalue()).decode()}}
    r = _call([{"type": "text", "text": f"Photo 360° équirectangulaire de la zone « {zone_name} », visite précédente :"},
               pano(img_before), {"type": "text", "text": "Même zone, visite récente :"}, pano(img_after),
               {"type": "text", "text": (
                   "Tu aides un propriétaire à suivre son chantier. Compare les deux visites. Ne déduis rien sur la solidité "
                   "de la structure. Réponds uniquement par un objet JSON : "
                   '"progres" (une phrase en français : ce qui a été réalisé entre les deux visites), '
                   '"changements" (liste de 5 éléments au plus, courts), '
                   '"a_verifier" (liste de 3 éléments au plus : ce qui mérite une vérification sur place, ou liste vide), '
                   '"meme_lieu" (true ou false : les deux photos montrent-elles le même endroit ?).')}], max_tokens=700)
    return {"progress": str(r.get("progres") or "")[:300],
            "changes": [str(x)[:120] for x in (r.get("changements") or [])[:5]],
            "check": [str(x)[:120] for x in (r.get("a_verifier") or [])[:3]],
            "same_place": r.get("meme_lieu")}


def read_house_plan(raw, media_type):
    """Lit un plan d'architecte (PDF ou photo) et en tire la forme de la maison et ses pièces, à faire vérifier.
    (Pour la maquette 3D ; à ne pas confondre avec read_plan, qui sert à la page Lecture de plan.)
    Retour : {shape, length, width, levels, floor_height, roof, floors: [[{name, area}…], …], note}."""
    if media_type == "application/pdf":
        block = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                "data": base64.b64encode(raw).decode()}}
    else:
        block = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": _jpeg_b64(Image.open(io.BytesIO(raw)), 1800)}}
    r = _call([block, {"type": "text", "text": (
        "Voici le plan d'une maison ou d'un petit immeuble (plan de niveau, façade ou plan de masse). "
        "Lis les cotes et les noms des pièces. Réponds uniquement par un objet JSON :\n"
        '{"forme": "rectangle" | "L" | "U", "longueur_m": nombre (plus grande dimension hors tout), '
        '"largeur_m": nombre (profondeur hors tout), "niveaux": nombre de niveaux au-dessus du sol (1 pour un plain-pied), '
        '"hauteur_sous_plafond_m": nombre ou null, "toit": "tole" | "tuile" | "dalle" | null, '
        '"pieces": [[{"nom": str, "surface_m2": nombre ou null}, ...] pour le rez-de-chaussée, [...] pour le 1er étage, ...], '
        '"remarque": une phrase en français simple sur ce qui est incertain}.\n'
        "Si une cote n'est pas lisible, estime-la d'après les autres et dis-le dans la remarque. N'invente pas de pièces.")}],
        max_tokens=1400)
    shape = {"rectangle": "rect", "l": "L", "u": "U"}.get(str(r.get("forme") or "").strip().lower(), "rect")

    def num(v, lo, hi):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        return round(v, 2) if lo <= v <= hi else None
    floors = []
    for lv in (r.get("pieces") or [])[:8]:
        if isinstance(lv, list):
            floors.append([{"name": str(x.get("nom") or "?")[:40], "area": num(x.get("surface_m2"), 1, 400)}
                           for x in lv[:20] if isinstance(x, dict)])
    return {"shape": shape, "length": num(r.get("longueur_m"), 4, 120), "width": num(r.get("largeur_m"), 4, 120),
            "levels": max(1, min(int(num(r.get("niveaux"), 1, 8) or 1), 8)), "floor_height": num(r.get("hauteur_sous_plafond_m"), 2.2, 6),
            "roof": r.get("toit") if r.get("toit") in ("tole", "tuile", "dalle") else None, "floors": floors,
            "note": str(r.get("remarque") or "")[:300]}


def _hex(c):
    c = str(c or "").strip()
    return c.upper() if re.fullmatch(r"#[0-9a-fA-F]{6}", c) else None


def read_facade(raw):
    """Photo de la façade d'une maison (existante ou modèle aimé) : niveaux, toit, forme, couleurs, à faire vérifier.
    Même retour que read_house_plan, avec wall_color et roof_color ; les cotes restent vides sauf si elles se lisent."""
    block = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": _jpeg_b64(Image.open(io.BytesIO(raw)), 1600)}}
    r = _call([block, {"type": "text", "text": (
        "Voici la photo de la façade d'une maison ou d'un petit immeuble, prise depuis la rue ou le jardin. "
        "Décris seulement ce qui se voit, pour dessiner une maquette simple. Réponds uniquement par un objet JSON :\n"
        '{"niveaux": nombre de niveaux au-dessus du sol (1 pour un plain-pied), '
        '"toit": "tole" | "tuile" | "dalle" (toit-terrasse) | null, '
        '"forme": "rectangle" | "L" | "U" (vue d\'en haut, d\'après ce qu\'on devine ; rectangle si on ne sait pas), '
        '"largeur_facade_m": nombre ou null (seulement si une échelle évidente permet de l\'estimer : porte, voiture), '
        '"couleur_murs": couleur dominante des murs en hexadécimal "#RRGGBB", '
        '"couleur_toit": couleur du toit en hexadécimal "#RRGGBB" ou null, '
        '"fenetres_par_niveau": nombre, '
        '"style": "moderne" (toit-terrasse, volumes cubiques, grandes baies vitrées, auvent ou bardage) | "classique", '
        '"couleur_accent": couleur des habillages sombres ou du bardage en hexadécimal "#RRGGBB" ou null, '
        '"remarque": une phrase en français simple sur ce qui est incertain}.\n'
        "N'invente pas de mesures : mets null quand on ne peut pas savoir.")}], max_tokens=600)
    shape = {"rectangle": "rect", "l": "L", "u": "U"}.get(str(r.get("forme") or "").strip().lower(), "rect")
    try:
        lv = max(1, min(int(float(r.get("niveaux") or 1)), 8))
    except (TypeError, ValueError):
        lv = 1
    try:
        fw = float(r.get("largeur_facade_m"))
        fw = round(fw, 1) if 4 <= fw <= 80 else None
    except (TypeError, ValueError):
        fw = None
    return {"shape": shape, "length": fw, "width": None, "levels": lv, "floor_height": None,
            "roof": "dalle" if str(r.get("style") or "").strip().lower() == "moderne" else (r.get("toit") if r.get("toit") in ("tole", "tuile", "dalle") else None),
            "floors": [], "wall_color": _hex(r.get("couleur_murs")), "roof_color": _hex(r.get("couleur_toit")),
            "style": "moderne" if str(r.get("style") or "").strip().lower() == "moderne" else "classique",
            "accent_color": _hex(r.get("couleur_accent")),
            "note": str(r.get("remarque") or "")[:300]}


def read_progress(img, goal_img, step_names, parts):
    """Avancement lu sur une photo du chantier : l'étape qui semble atteinte et les parties visibles faites ou en cours.
    parts : liste de (clé, libellé) des parties de la maquette, dans l'ordre du chantier. Une estimation à faire vérifier."""
    content = []
    if goal_img is not None:
        content += [{"type": "text", "text": "Image du projet terminé (rendu de l'architecte, pour savoir à quoi la maison doit ressembler) :"},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _jpeg_b64(goal_img)}}]
    content += [{"type": "text", "text": "Photo du chantier aujourd'hui :"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _jpeg_b64(img, 1400)}}]
    keys = [k for k, _ in parts]
    content.append({"type": "text", "text": (
        "Tu aides un propriétaire qui vit loin de son chantier à comprendre où en est sa maison.\n"
        f"Étapes prévues, dans l'ordre : {', '.join(step_names)}.\n"
        "Parties de la maquette, dans l'ordre (clé : libellé) : " + " ; ".join(f"{k} : {lab}" for k, lab in parts) + ".\n"
        "Regarde la photo du chantier et réponds uniquement par un objet JSON :\n"
        '{"etape": nom exact de l\'étape la plus avancée qu\'on voit, choisi dans la liste,\n'
        ' "faites": [clés des parties qu\'on voit terminées], "en_cours": [clés des parties qu\'on voit commencées mais pas finies],\n'
        ' "description": une ou deux phrases en français simple, sans jargon : ce qui est fait et ce qui reste avant l\'étape suivante,\n'
        ' "confiance": nombre entre 0 et 1}.\n'
        "Ne mets dans « faites » que ce qui se voit vraiment. Une partie cachée par l'angle de la photo n'est ni faite ni en cours. "
        "Ne dis jamais que l'ouvrage est conforme ou solide : tu estimes un avancement, tu ne contrôles pas la qualité.")})
    r = _call(content, max_tokens=700)
    def keep(v):
        return [k for k in (v if isinstance(v, list) else []) if isinstance(k, str) and k in keys]
    done = keep(r.get("faites"))
    cur = [k for k in keep(r.get("en_cours")) if k not in done]
    try:
        conf = max(0.0, min(float(r.get("confiance") or 0), 1.0))
    except (TypeError, ValueError):
        conf = 0.0
    step = str(r.get("etape") or "")[:80]
    return {"step": step if step in step_names else "", "done": done, "cur": cur, "confidence": conf,
            "description": str(r.get("description") or "")[:500]}
