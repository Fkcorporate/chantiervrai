"""Maison 3D : la construction dessinée à partir du plan des étapes, chaque partie construite seulement quand son étape est validée.

Le serveur ne dessine rien : il décrit la maison et relie chaque étape du plan aux parties qu'elle construit
(fondations, murs du rez-de-chaussée, dalle haute, toiture…). Le navigateur (static/maison3d.js) en fait une maquette
qu'on tourne au doigt, avec un curseur pour revoir le chantier dans le temps.

D'où vient la forme de la maison, de la plus fiable à la moins fiable :
1. la maquette de l'architecte (fichier IFC) : nombre de niveaux, hauteurs, pièces et surfaces ;
2. la forme et les cotes saisies (rectangle, en L, en U ; longueur, largeur, hauteur), éventuellement tracées sur la carte
   satellite ou lues par l'IA sur le plan de l'architecte puis vérifiées ;
3. à défaut, un volume plausible tiré de la surface habitable et du nombre de niveaux.

Rien n'est inventé sur l'avancement : une partie n'apparaît construite que si TOUTES les étapes qui la bâtissent sont
validées sur photos.
"""
import json
import math
import re
import unicodedata

from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for

BUILDINGS = ("maison", "immeuble", "residence", "ecole", "sante", "administratif")
VALIDATED = ("versement", "paye")
CURRENT = ("en_cours", "declare")
SHAPES = ("rect", "L", "U")
ROOFS = ("tole", "tuile", "dalle")
MIGRATIONS = {"projects": [("shape", "TEXT"), ("dim_w", "REAL"), ("dim_d", "REAL"), ("floor_h", "REAL"), ("orient", "REAL"),
                           ("fp_lat", "REAL"), ("fp_lng", "REAL"), ("plan_rooms", "TEXT"), ("shape_source", "TEXT"),
                           ("wall_color", "TEXT"), ("roof_color", "TEXT"), ("m3d_style", "TEXT"), ("accent_color", "TEXT")],
              "steps": [("m3d_part", "TEXT")]}       # parties 3D choisies pour l'étape ; vide = d'après son nom, "none" = aucune
PLAN_MAX = 15 * 1024 * 1024
M = None


def _(s, **kw):
    return M._(s, **kw)


def L(s, **kw):
    return M.L(s, **kw)


def _norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower().replace("œ", "oe").replace("æ", "ae"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _col(p, k, default=None):
    try:
        v = p[k]
    except (KeyError, IndexError):
        return default
    return default if v is None else v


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
    # plan simple en grandes étapes : une étape construit plusieurs parties, dans l'ordre du chantier
    if "gros oeuvre" in n or "gros-oeuvre" in n or "structure" == n.strip():
        out = ["fond", "soub", "dalle0"]
        for f in range(floors):
            out.append(f"murs{f}")
            if f < floors - 1:
                out.append(f"dalle{f + 1}")
        slab_seen[0] = max(slab_seen[0], floors - 1)
        return out + ["toit"]
    if "second oeuvre" in n or "second-oeuvre" in n:
        return ["menext", "enduit", "int"]
    if "finitions et equipements" in n or n.strip() in ("finitions", "finitions et exterieurs"):
        return ["peinture", "ext"]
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
        if "finition" in n:      # « Toiture et finitions » : le toit (sauf s'il est déjà la dalle haute), puis fenêtres, enduits, peinture
            return ([] if roof == "dalle" and slab_seen[0] >= floors else ["toit"]) + ["menext", "enduit", "peinture"]
        return ["toit"]
    if "dalle" in n or "plancher haut" in n:
        lv = _level(n, floors + 1)
        k = (lv if lv and "haute" not in n else None) or (slab_seen[0] + 1)
        slab_seen[0] = max(slab_seen[0], k)
        if k >= floors:
            if roof == "dalle":
                return ["toit"]
            # étage sous toit en tôle, dalles déjà comptées avec les murs : la dalle haute reste celle du dernier plancher
            return [f"dalle{floors - 1}"] if floors > 1 and "haute" in n else []
        return [f"dalle{k}"]
    if any(w in n for w in ("elevation", "mur", "poteau", "maconnerie", "parpaing", "chainage")):
        lv = _level(n, floors)
        if lv is not None:
            return [f"murs{lv}"]
        # murs sans niveau précisé : les niveaux montent dans l'ordre réel, chacun posé sur sa dalle
        out = []
        for i in range(floors):
            out.append(f"murs{i}")
            if i < floors - 1:
                out.append(f"dalle{i + 1}")
        slab_seen[0] = max(slab_seen[0], floors - 1)
        return out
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


def ifc_info(summary):
    """Ce que la maquette de l'architecte apprend à la 3D : niveaux au-dessus du sol, hauteur d'étage, pièces par niveau."""
    if not summary:
        return None
    sts = [s for s in summary.get("storeys", []) if s.get("elevation") is None or s["elevation"] > -0.5]
    if not sts:
        return None
    elev = [s["elevation"] for s in sts if s.get("elevation") is not None]
    gaps = sorted(b - a for a, b in zip(elev, elev[1:]) if 2.2 <= b - a <= 6)
    fh = gaps[len(gaps) // 2] if gaps else None
    rooms = [[{"name": x["name"], "area": x.get("area")} for x in s.get("spaces", [])] for s in sts]
    roofs = summary.get("totals", {}).get("Toiture", 0)
    # un dernier « niveau » sans pièces au-dessus des autres est souvent la toiture : on ne le compte pas comme un étage
    # (sans murs ni pièces, c'est le niveau de la toiture, même quand la maquette ne décrit aucune pièce)
    if len(sts) > 1 and not rooms[-1] and not sts[-1].get("counts", {}).get("Murs"):
        sts, rooms = sts[:-1], rooms[:-1]
    return {"floors": max(1, min(len(sts), 8)), "fh": fh, "rooms": rooms if any(rooms) else None, "has_roof": bool(roofs)}


def model(p, steps, options=None, ifc=None):
    """Description de la maison pour static/maison3d.js, ou None si le chantier n'est pas un bâtiment."""
    btype = _col(p, "building_type", "maison")
    if btype not in BUILDINGS:
        return None
    floors = max(1, min(int(_col(p, "levels", 0) or 0) + 1, 8))
    fh = float(_col(p, "floor_h", 0) or 0) or 3.0
    rooms, source = None, _col(p, "shape_source", None)
    if ifc:
        floors = ifc["floors"]
        fh = ifc["fh"] or fh
        rooms = ifc["rooms"]
        source = "ifc"
    style = "moderne" if _col(p, "m3d_style", None) == "moderne" else None
    roof = "dalle" if style else (_col(p, "roof", None) or ("dalle" if floors >= 3 or btype != "maison" else "tole"))
    surface = float(_col(p, "surface_floor", 0) or 0) or 110 * floors
    shape = _col(p, "shape", "rect") if _col(p, "shape", "rect") in SHAPES else "rect"
    w, d = float(_col(p, "dim_w", 0) or 0), float(_col(p, "dim_d", 0) or 0)
    if not (w and d):
        area = max(50.0, min(surface / floors, 900.0)) / {"rect": 1, "L": 0.775, "U": 0.73}[shape]
        w = round(math.sqrt(area * 1.35) * 2) / 2
        d = round(area / w * 2) / 2
        if not source:
            source = "auto"
    if not rooms and _col(p, "plan_rooms", None):
        try:
            rooms = json.loads(p["plan_rooms"])
        except (ValueError, TypeError):
            rooms = None
    slab_seen, out, used = [0], [], set()
    valid = set(part_options(floors))
    for st in steps:
        keys = parts_of(st["name"], floors, roof, slab_seen)
        chosen = _col(st, "m3d_part", None)
        if chosen == "none":
            keys = []
        elif chosen:
            keys = [k for k in chosen.split(",") if k in valid] or keys
        used.update(keys)
        state = step_state(st["status"])
        item = {"id": st["id"], "n": st["name"], "k": keys, "s": state,
                "at": (st["paid_at"] or st["declared_at"]) if st["status"] in VALIDATED else None}
        if state == "cur":
            item["p"] = round(PCT(st), 1)
        item.update(_step_links(p, st, state))
        out.append(item)
    opts = set(options or ())
    return {"type": btype, "floors": floors, "w": round(w, 2), "d": round(d, 2), "fh": round(fh, 2), "roof": roof,
            "shape": shape, "orient": float(_col(p, "orient", 0) or 0), "surface": round(surface),
            "beds": _col(p, "rooms", None), "baths": _col(p, "bathrooms", None), "rooms": rooms, "source": source or "auto",
            "pool": "piscine" in used or "piscine" in opts, "fence": "cloture" in used or "cloture" in opts,
            "wc": _col(p, "wall_color", None), "rc": _col(p, "roof_color", None), "ac": _col(p, "accent_color", None),
            "style": style, "steps": out}


# --------------------------------------------------------------------------
# Branchement dans l'application
# --------------------------------------------------------------------------
def latest_ifc(db, pid):
    r = db.execute("SELECT summary, version FROM bim_models WHERE project_id = ? ORDER BY version DESC LIMIT 1", (pid,)).fetchone()
    if not r:
        return None
    try:
        info = ifc_info(json.loads(r["summary"]))
    except (ValueError, TypeError, KeyError):
        return None
    if info:
        info["version"] = r["version"]
    return info


# --------------------------------------------------------------------------
# Routes : la chaussée couche par couche, tronçon par tronçon
# --------------------------------------------------------------------------
ROAD_LAYERS = (   # (clé, mots du nom de l'étape) : le premier qui correspond l'emporte
    ("recep", ("repli", "réception provisoire")),
    ("inst", ("installation de chantier", "amenée du matériel")),
    ("prep", ("débroussaillage", "décapage", "emprises")),
    ("renf", ("rechargement et renforcement",)),
    ("lat", ("rechargement en latérite", "latérite")),
    ("forme", ("couche de forme",)),
    ("terr", ("déblais", "remblais", "terrassement")),
    ("purge", ("purges", "nids-de-poule")),
    ("fond", ("couche de fondation",)),
    ("base", ("couche de base", "scarification")),
    ("profil", ("reprofilage",)),
    ("compact", ("arrosage et compactage", "compactage")),
    ("impr", ("imprégnation", "impregnation")),
    ("rev", ("revêtement", "enrobé", "bicouche", "monocouche")),
    ("acc", ("accotements",)),
    ("fosse", ("fossé", "curage", "descentes d'eau", "exutoire")),
    ("ouv", ("buses", "dalots", "ouvrages")),
    ("sig", ("signalisation", "marquage")),
    ("secu", ("glissières", "bornes")),
)


def road_layer(name):
    n = (name or "").lower()
    for key, words in ROAD_LAYERS:
        if any(w in n for w in words):
            return key
    return None


def _simplify(xy, n=140):
    """Au plus n points régulièrement espacés le long de l'axe."""
    if len(xy) <= n:
        return xy
    acc = [0.0]
    for i in range(1, len(xy)):
        acc.append(acc[-1] + math.dist(xy[i - 1], xy[i]))
    out, j = [], 0
    for k in range(n):
        s = acc[-1] * k / (n - 1)
        while j < len(acc) - 2 and acc[j + 1] < s:
            j += 1
        seg = acc[j + 1] - acc[j] or 1
        t = (s - acc[j]) / seg
        out.append((xy[j][0] + t * (xy[j + 1][0] - xy[j][0]), xy[j][1] + t * (xy[j + 1][1] - xy[j][1])))
    return out


def road_model(p, db=None):
    """Route pour static/maison3d.js : tracé, tronçons et avancement de chaque couche par tronçon."""
    import routes as R
    db = db or M.get_db()
    secs, rows = R.matrix(db, p)
    if not secs:
        return None
    Lm = secs[-1][2]
    pts = R.axis_of(p)
    axis = None
    if pts:
        lat0 = pts[0][0]
        xy = [R._xy(a, b, lat0) for a, b in pts]
        x0, y0 = xy[0]
        axis = [[round(x - x0, 1), round(-(y - y0), 1)] for x, y in _simplify(xy)]     # z vers le sud : le nord en haut de l'écran
    layers, steps = {}, []
    for r in rows:
        st = r["st"]
        key = road_layer(st["name"])
        state = step_state(st["status"])
        at = (st["paid_at"] or st["declared_at"]) if st["status"] in VALIDATED else None
        steps.append({"id": st["id"], "n": st["name"], "s": state, "at": at, "k": [key] if key else []})
        if not key or key == "recep":
            continue
        has = R.has_sections(db, st["id"])
        uni = PCT(st)
        v = [round(c["pct"], 1) for c in r["cells"]] if (has or st["status"] in VALIDATED) else [round(uni, 1)] * len(secs)
        lay = layers.get(key)
        if lay:      # deux étapes sur la même couche : on garde le moins avancé, l'état le plus « chaud »
            lay["v"] = [min(a, b) for a, b in zip(lay["v"], v)]
            lay["ids"].append(st["id"])
            lay["s"] = "cur" if "cur" in (lay["s"], state) else ("todo" if "todo" in (lay["s"], state) else "done")
        else:
            layers[key] = {"v": v, "s": state, "n": st["name"], "ids": [st["id"]]}
    pk0 = float(p["road_pk0"] or 0)
    return {"type": "route", "pid": p["id"], "kind": p["road_kind"] or "construction", "surface": p["road_surface"] or "bicouche",
            "L": round(Lm), "pk0": pk0, "width": float(p["road_width"] or 7), "axis": axis,
            "secs": [[a, b] for _i, a, b in secs], "layers": layers, "steps": steps, "source": "route"}


def part_options(floors):
    """Parties de la maquette, dans l'ordre d'un chantier."""
    out = ["site", "fouilles", "fond", "soub", "dalle0"]
    for f in range(floors):
        out.append(f"murs{f}")
        if f < floors - 1:
            out.append(f"dalle{f + 1}")
    return out + ["toit", "menext", "enduit", "peinture", "int", "ext", "piscine", "cloture", "fin"]


def part_label(k):
    if k.startswith("murs"):
        f = int(k[4:])
        return _("Murs du rez-de-chaussée") if f == 0 else _("Murs de l'étage %(n)s", n=f)
    if k.startswith("dalle") and k != "dalle0":
        return _("Dalle haute du niveau %(n)s", n=int(k[5:]))
    names = {"site": _("Terrain et implantation"), "fouilles": _("Fouilles et réseaux enterrés"), "fond": _("Fondations"),
             "soub": _("Soubassement"), "dalle0": _("Dalle basse"), "toit": _("Toiture"), "menext": _("Portes et fenêtres"),
             "enduit": _("Enduits"), "peinture": _("Peinture"), "ext": _("Abords et cour"), "int": _("Travaux intérieurs"),
             "piscine": _("Piscine"), "cloture": _("Clôture et portail"), "fin": _("Réception")}
    return names.get(k, k)


def _step_links(p, st, state):
    """Lien vers l'étape et miniatures de ses photos vérifiées, pour la bulle qui s'ouvre quand on touche une partie."""
    try:
        from flask import has_request_context
        if not has_request_context():
            return {}
        out = {"u": url_for("step_page", project_id=p["id"], step_id=st["id"])}
        if state != "todo":
            rows = M.get_db().execute("SELECT id FROM proofs WHERE project_id = ? AND step_id = ? AND ok = 1 ORDER BY id DESC LIMIT 3",
                                      (p["id"], st["id"])).fetchall()
            out["ph"] = [url_for("proof_thumb", proof_id=r["id"]) for r in rows]
        return out
    except Exception:
        return {}


def step_parts(p, st):
    """Pour la page d'une étape : les parties de la maquette qu'elle construit, proposées d'après son nom ou choisies."""
    btype = _col(p, "building_type", "maison")
    if btype not in BUILDINGS or _col(p, "road_kind", None):
        return None
    floors = max(1, min(int(_col(p, "levels", 0) or 0) + 1, 8))
    style = "moderne" if _col(p, "m3d_style", None) == "moderne" else None
    roof = "dalle" if style else (_col(p, "roof", None) or ("dalle" if floors >= 3 or btype != "maison" else "tole"))
    db = M.get_db()
    seen = [0]
    auto = []
    for s2 in db.execute("SELECT id, name FROM steps WHERE project_id = ? ORDER BY position", (p["id"],)):
        k = parts_of(s2["name"], floors, roof, seen)
        if s2["id"] == st["id"]:
            auto = k
            break
    chosen = _col(st, "m3d_part", None)
    opts = part_options(floors)
    keys = [] if chosen == "none" else ([k for k in (chosen or "").split(",") if k in opts] or auto)
    return {"auto": auto, "keys": keys, "custom": bool(chosen), "none": chosen == "none",
            "options": [(k, part_label(k)) for k in opts], "labels": [part_label(k) for k in keys]}


def step_part_save(project_id, step_id):
    p = M.load_project(project_id, roles=("owner", "chef", "intervenant", "inspecteur", "admin"))
    if not can_shape(g.get("project_role")):
        abort(403)
    db = M.get_db()
    st = db.execute("SELECT * FROM steps WHERE id = ? AND project_id = ?", (step_id, project_id)).fetchone()
    if not st:
        abort(404)
    floors = max(1, min(int(_col(p, "levels", 0) or 0) + 1, 8))
    if request.form.get("mode") == "auto":
        val = None
    else:
        keys = [k for k in request.form.getlist("part") if k in part_options(floors)]
        val = ",".join(keys) if keys else "none"
    db.execute("UPDATE steps SET m3d_part = ? WHERE id = ?", (val, step_id))
    M.log(project_id, M.L("Maquette 3D : parties de l'étape « %(s)s » mises à jour", s=st["name"]), db, M.current_user()["id"])
    db.commit()
    flash(_("Maquette 3D mise à jour pour cette étape."), "ok")
    return redirect(url_for("step_page", project_id=project_id, step_id=step_id, _anchor="m3d-part"))


def PCT(st):
    try:
        import pilotage
        return pilotage.step_pct(st)
    except Exception:
        return 100.0 if st["status"] in VALIDATED else float(st["progress"] or 0) if "progress" in st.keys() else 0.0


def house_model(p, steps=None):
    """Modèle de la maquette 3D d'un chantier : bâtiment, route, ou None (grand projet sans forme à dessiner)."""
    try:
        db = M.get_db()
        if "road_kind" in p.keys() and p["road_kind"]:
            return road_model(p, db)
        if steps is None:
            steps = db.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position",
                               (p["id"],)).fetchall()
        ifc = latest_ifc(db, p["id"])
        m = model(p, steps, ifc=ifc)
        if m and ifc:
            m["ifc_version"] = ifc.get("version")
        return m
    except Exception:          # une maquette ne doit jamais empêcher d'ouvrir le chantier
        M.app.logger.exception("maquette 3D")
        return None


def can_shape(role):
    return role in ("owner", "chef") or (role in ("intervenant", "inspecteur") and M.member_can("maquette"))


def _num(v, lo, hi):
    try:
        v = float(str(v).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None
    return round(v, 2) if lo <= v <= hi else None


def save_shape(db, pid, f, source):
    shape = f.get("shape") if f.get("shape") in SHAPES else "rect"
    vals = {"shape": shape, "dim_w": _num(f.get("dim_w"), 3, 150), "dim_d": _num(f.get("dim_d"), 3, 150),
            "floor_h": _num(f.get("floor_h"), 2.2, 6), "orient": _num(f.get("orient"), -360, 360),
            "fp_lat": _num(f.get("fp_lat"), -90, 90), "fp_lng": _num(f.get("fp_lng"), -180, 180)}
    if vals["dim_w"] and vals["dim_d"] and vals["dim_d"] > vals["dim_w"]:
        vals["dim_w"], vals["dim_d"] = vals["dim_d"], vals["dim_w"]
        if vals["orient"] is not None:
            vals["orient"] = (vals["orient"] + 90) % 360
    sets = ", ".join(f"{k} = ?" for k in vals) + ", shape_source = ?"
    args = list(vals.values()) + [source]
    if f.get("m3d_style") in ("moderne", "classique"):
        sets += ", m3d_style = ?"
        args.append(f["m3d_style"] if f["m3d_style"] == "moderne" else None)
    for ck in ("wall_color", "roof_color", "accent_color"):           # couleurs lues sur une photo de façade
        if ck in f:
            v = str(f.get(ck) or "").strip()
            sets += f", {ck} = ?"
            args.append(v.upper() if re.fullmatch(r"#[0-9a-fA-F]{6}", v) else None)
    if f.get("roof") in ROOFS:
        sets += ", roof = ?"
        args.append(f["roof"])
    lv = f.get("levels")
    if lv not in (None, "") and M.to_int(lv, None) is not None:
        sets += ", levels = ?"
        args.append(max(0, min(M.to_int(lv, 0), 7)))
    rooms = f.get("plan_rooms")
    if rooms:
        try:
            parsed = json.loads(rooms)
            if isinstance(parsed, list):
                sets += ", plan_rooms = ?"
                args.append(json.dumps([[{"name": str(x.get("name") or "?")[:40], "area": _num(x.get("area"), 1, 400)}
                                         for x in lv_[:20] if isinstance(x, dict)] for lv_ in parsed[:8] if isinstance(lv_, list)],
                                       ensure_ascii=False))
        except (ValueError, TypeError, AttributeError):
            pass
    db.execute(f"UPDATE projects SET {sets} WHERE id = ?", args + [pid])


def shape_page(project_id):
    """Forme de la maison : saisie des cotes, tracé sur la carte satellite, lecture du plan par l'IA, maquette de l'architecte."""
    p = M.load_project(project_id, roles=("owner", "chef", "intervenant", "inspecteur", "admin"))
    if not can_shape(g.project_role):
        abort(403)
    db = M.get_db()
    if request.method == "POST":
        save_shape(db, project_id, request.form, request.form.get("source") if request.form.get("source") in ("saisie", "carte", "plan_ia", "photo_ia") else "saisie")
        M.log(project_id, L("Forme de la maison mise à jour pour la maquette 3D"))
        db.commit()
        flash(_("Forme enregistrée : la maquette 3D suit maintenant ces cotes."), "ok")
        return redirect(url_for("project", project_id=project_id) + "#m3d")
    p = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    return render_template("forme.html", p=p, hm=house_model(p), ifc=latest_ifc(db, project_id),
                           ai=M.VISION.ai_enabled(), can_bim=M.bim_can_edit(g.project_role) if hasattr(M, "bim_can_edit") else False)


def _read_upload():
    """Lit le fichier envoyé (plan ou photo de façade) avec l'IA. Retourne (réponse JSON, code)."""
    if not M.VISION.ai_enabled():
        return jsonify(ok=False, error=_("La lecture des plans par l'IA n'est pas activée sur ce serveur.")), 400
    kind = "photo" if request.form.get("kind") == "photo" else "plan"
    f = request.files.get("plan") or request.files.get("file")
    if not f or not f.filename:
        return jsonify(ok=False, error=_("Choisissez la photo de la façade.") if kind == "photo" else _("Choisissez le plan (PDF ou photo).")), 400
    raw = f.read(PLAN_MAX + 1)
    if len(raw) > PLAN_MAX:
        return jsonify(ok=False, error=_("Fichier trop lourd (15 Mo maximum).")), 400
    pdf = raw[:4] == b"%PDF"
    if kind == "photo" and pdf:
        return jsonify(ok=False, error=_("Pour la façade, envoyez une photo (JPEG ou PNG), pas un PDF.")), 400
    try:
        r = M.VISION.read_facade(raw) if kind == "photo" else M.VISION.read_house_plan(raw, "application/pdf" if pdf else "image/jpeg")
    except Exception:
        M.app.logger.exception("lecture de plan ou de façade")
        return jsonify(ok=False, error=_("La photo n'a pas pu être lue. Essayez une photo plus nette, de face.") if kind == "photo"
                       else _("Le plan n'a pas pu être lu. Essayez une image plus nette, ou saisissez les cotes.")), 502
    r["kind"] = kind
    return jsonify(ok=True, plan=r), 200


def plan_read(project_id):
    """Lecture d'un plan d'architecte ou d'une photo de façade par l'IA : renvoie des valeurs à vérifier, rien n'est enregistré ici."""
    M.load_project(project_id, roles=("owner", "chef", "intervenant", "inspecteur", "admin"))
    if not can_shape(g.project_role):
        abort(403)
    return _read_upload()


def new_plan_read():
    """La même lecture, dans le formulaire de création : la maquette est juste dès le départ."""
    me = M.current_user()
    if not me or me["role"] not in ("proprio", "pro") and not me["is_admin"]:
        abort(403)
    return _read_upload()


def init(module):
    global M
    M = module
    app = M.app
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    app.jinja_env.globals["house_model"] = house_model
    M.house_model = house_model
    app.add_url_rule("/chantiers/<int:project_id>/forme", "house_shape", M.login_required(shape_page), methods=["GET", "POST"])
    app.add_url_rule("/chantiers/<int:project_id>/forme/plan", "house_plan_read", M.login_required(plan_read), methods=["POST"])
    app.add_url_rule("/chantiers/nouveau/lire-plan", "new_plan_read", M.login_required(new_plan_read), methods=["POST"])
    app.jinja_env.globals["can_shape"] = lambda: can_shape(g.get("project_role"))
    app.jinja_env.globals["step_parts"] = step_parts
    app.add_url_rule("/chantiers/<int:project_id>/etapes/<int:step_id>/maquette", "step_part_save",
                     M.login_required(step_part_save), methods=["POST"])
    orig = M.create_project

    def create_project(db, *a, **kw):
        pid = orig(db, *a, **kw)
        try:
            from flask import has_request_context
            if has_request_context() and request.method == "POST" and request.endpoint == "new_project" and \
                    (request.form.get("shape") in ("L", "U") or request.form.get("dim_w") or request.form.get("floor_h")
                     or request.form.get("plan_rooms") or request.form.get("wall_color") or request.form.get("shape_source")
                     or request.form.get("m3d_style") == "moderne"):
                f = {k: request.form.get(k) for k in ("shape", "dim_w", "dim_d", "floor_h", "plan_rooms", "wall_color", "roof_color",
                                                      "accent_color", "m3d_style")}
                src = request.form.get("shape_source")
                save_shape(db, pid, f, src if src in ("plan_ia", "photo_ia") else "saisie")
        except Exception:
            M.app.logger.exception("forme à la création")
        return pid
    M.create_project = create_project
