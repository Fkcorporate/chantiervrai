"""Infrastructure routière : construction et bitumage, réhabilitation, reprofilage de routes en terre.

Branché après etapes.py et soustaches.py (init(module, pilotage, etapes, soustaches)).

- Types de projet « Route » à la création : longueur, revêtement, largeur ; plan d'étapes de chaussée
  (préparatoires, terrassements, couches de forme / fondation / base, imprégnation, revêtement, assainissement,
  ouvrages hydrauliques, signalisation, réception) ou de reprofilage.
- Tracé au point kilométrique : l'axe se dessine sur la carte ; les photos sont contrôlées dans un couloir
  autour de l'axe (60 m par défaut) et chaque preuve reçoit son PK.
- Schéma itinéraire : avancement de chaque couche par tronçon (500 m, 1 km ou 2 km). Le chef déclare
  « couche de base faite du PK 3+000 au PK 5+000 » ; le % de l'étape = longueur faite / longueur totale.
- Essais de laboratoire de la route en contrôles obligatoires : compactage (≥ 95 % de l'OPM), épaisseurs,
  dosage du liant, revêtement, ouvrages hydrauliques, fossés.
- Rôles du marché public : maître d'ouvrage, maître d'ouvrage délégué, mission de contrôle, financeur
  (renseignés sur la page Route, affichés aux intervenants).
"""
import json
import math

from flask import abort, flash, g, has_request_context, redirect, render_template, request, url_for

from services.i18n import L, _

M = PG = ET = SUB = None

ROAD_TYPES = {"route_neuve": ("construction", L("Route : construction ou bitumage")),
              "route_rehab": ("rehabilitation", L("Route : réhabilitation")),
              "route_terre": ("reprofilage", L("Route en terre : reprofilage"))}
ROAD_KINDS = {"construction": L("Construction ou bitumage"), "rehabilitation": L("Réhabilitation"), "reprofilage": L("Reprofilage (route en terre)")}
SURFACES = {"bicouche": L("Enduit superficiel bicouche"), "enrobe": L("Enrobé bitumineux"), "monocouche": L("Enduit monocouche")}
SECTION_LENGTHS = (500, 1000, 2000)
CORRIDOR = 60

FAMILIES = [("rp", L("Travaux préparatoires"), L("Installation, amenée du matériel, débroussaillage, décapage")),
            ("rt", L("Terrassements"), L("Déblais, remblais, couche de forme")),
            ("rc", L("Chaussée"), L("Couches de fondation et de base, imprégnation, revêtement")),
            ("ra", L("Assainissement et ouvrages"), L("Fossés, buses, dalots, exutoires")),
            ("rs", L("Signalisation et sécurité"), L("Panneaux, marquage, glissières, bornes kilométriques"))]
TRADES = [("r_prep", L("Travaux préparatoires : installation, débroussaillage, décapage"), L("Préparatoires"), "#8A7A5A", "rp"),
          ("r_terr", L("Terrassements et couche de forme"), L("Terrassements"), "#8A6A3B", "rt"),
          ("r_chau", L("Chaussée : fondation, base, imprégnation, revêtement"), L("Chaussée"), "#2F3A36", "rc"),
          ("r_ass", L("Assainissement et ouvrages hydrauliques"), L("Assainissement"), "#1F6FA8", "ra"),
          ("r_sig", L("Signalisation et équipements de sécurité"), L("Signalisation"), "#C98A12", "rs")]
GUESS = [("r_sig", ("signalisation", "marquage", "glissière", "glissiere", "bornes kilom")),
         ("r_ass", ("fossé", "fosses et", "dalot", "buses", "ouvrages hydrau", "exutoire", "curage")),
         ("r_terr", ("couche de forme", "déblais", "deblais", "remblais")),
         ("r_chau", ("couche de base", "couche de fondation", "imprégnation", "impregnation", "bicouche", "monocouche", "enrobé",
                     "enrobe", "scarification", "rechargement", "purges", "nids-de-poule", "reprofilage", "latérite", "laterite",
                     "accotements", "revêtement de la chaussée", "arrosage et compactage")),
         ("r_prep", ("débroussaillage", "debroussaillage", "décapage", "decapage", "amenée du matériel", "amenee du materiel", "emprises"))]

CHECKS = [
    (("couche de forme", "couche de fondation", "couche de base", "remblais", "rechargement", "reprofilage", "scarification"),
     [("Essai de compactage : densité en place d'au moins 95 % de l'OPM", 1, "essai", 95, "% OPM"),
      ("Contrôle des épaisseurs et du profil en travers", 1, "visuel", None, None)]),
    (("imprégnation", "impregnation"), [("Dosage du liant d'imprégnation contrôlé", 1, "visuel", None, None)]),
    (("bicouche", "monocouche", "enrobé", "enrobe", "revêtement de la chaussée"),
     [("Dosage en liant et en granulats contrôlé", 1, "visuel", None, None),
      ("Épaisseur et uni du revêtement (carottage)", 1, "visuel", None, None)]),
    (("dalot", "buses", "ouvrages hydrau"),
     [("Contrôle du ferraillage avant bétonnage", 1, "visuel", None, None),
      ("Calage et pente des ouvrages hydrauliques", 1, "visuel", None, None)]),
    (("fossé", "curage", "exutoire"), [("Pente et écoulement des fossés", 1, "visuel", None, None)]),
    (("signalisation", "marquage"), [("Signalisation conforme au plan (panneaux, marquage)", 0, "visuel", None, None)]),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS road_progress (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    step_id INTEGER NOT NULL REFERENCES steps(id) ON DELETE CASCADE,
    sec INTEGER NOT NULL,
    pct REAL NOT NULL DEFAULT 0,
    updated_at TEXT,
    updated_by INTEGER REFERENCES users(id),
    UNIQUE(step_id, sec)
);
CREATE INDEX IF NOT EXISTS idx_road_progress_project ON road_progress(project_id);
"""
MIGRATIONS = {"projects": [("road_kind", "TEXT"), ("road_axis", "TEXT"), ("road_length_m", "REAL"), ("road_section_m", "INTEGER"),
                           ("road_corridor", "INTEGER"), ("road_pk0", "REAL NOT NULL DEFAULT 0"), ("road_surface", "TEXT"),
                           ("road_width", "REAL"), ("road_moa", "TEXT"), ("road_moad", "TEXT"), ("road_control", "TEXT"),
                           ("road_funder", "TEXT")]}


def db():
    return M.get_db()


def is_road(p):
    return bool(p and "road_kind" in p.keys() and p["road_kind"])


# --------------------------------------------------------------------------
# Plans d'étapes
# --------------------------------------------------------------------------
def plan(kind="construction", km=5.0, surface="bicouche"):
    """(nom, part du budget, jours, corps d'état). Les durées des couches suivent la longueur."""
    km = max(0.2, min(float(km or 5), 500))
    f = 1 + km / 8          # durée : 5 km ≈ ×1,6 ; 20 km ≈ ×3,5
    rev = {"bicouche": _("Revêtement de la chaussée : enduit bicouche"), "enrobe": _("Revêtement de la chaussée : enrobé bitumineux"),
           "monocouche": _("Revêtement de la chaussée : enduit monocouche")}.get(surface, _("Revêtement de la chaussée : enduit bicouche"))
    rev_w = {"enrobe": 22, "monocouche": 11}.get(surface, 16)
    st = []
    a = lambda n, w, d, t: st.append((n, w, max(3, round(d * f)) if t not in ("reception",) else d, t))
    if kind == "reprofilage":
        a(_("Installation de chantier et amenée du matériel"), 4, 7, "r_prep")
        a(_("Débroussaillage et dégagement des emprises"), 6, 6, "r_prep")
        a(_("Reprofilage de la plateforme (bombement)"), 30, 12, "r_chau")
        a(_("Rechargement en latérite"), 25, 12, "r_chau")
        a(_("Arrosage et compactage"), 10, 8, "r_chau")
        a(_("Curage des fossés et des exutoires"), 12, 8, "r_ass")
        a(_("Pose de buses et petits ouvrages"), 10, 8, "r_ass")
        a(_("Repli et réception des travaux"), 3, 7, "reception")
    elif kind == "rehabilitation":
        a(_("Installation de chantier et amenée du matériel"), 3, 10, "r_prep")
        a(_("Débroussaillage et dégagement des emprises"), 2, 6, "r_prep")
        a(_("Purges et traitement des nids-de-poule"), 8, 10, "r_chau")
        a(_("Scarification et reprise de la couche de base"), 18, 15, "r_chau")
        a(_("Rechargement et renforcement de la couche de base"), 14, 14, "r_chau")
        a(_("Imprégnation"), 3, 4, "r_chau")
        a(rev, rev_w + 4, 10, "r_chau")
        a(_("Reprise des accotements"), 5, 8, "r_chau")
        a(_("Curage et reprise des fossés"), 8, 10, "r_ass")
        a(_("Réhabilitation des ouvrages hydrauliques : buses et dalots"), 10, 15, "r_ass")
        a(_("Signalisation verticale et marquage"), 6, 6, "r_sig")
        a(_("Repli, réception provisoire et levée des réserves"), 1, 10, "reception")
    else:
        a(_("Installation de chantier et amenée du matériel"), 3, 12, "r_prep")
        a(_("Débroussaillage, décapage et dégagement des emprises"), 3, 8, "r_prep")
        a(_("Terrassements : déblais et remblais"), 14, 20, "r_terr")
        a(_("Couche de forme"), 8, 14, "r_terr")
        a(_("Couche de fondation (graveleux latéritique)"), 12, 15, "r_chau")
        a(_("Couche de base (graveleux concassé ou grave-ciment)"), 15, 15, "r_chau")
        a(_("Imprégnation"), 3, 4, "r_chau")
        a(rev, rev_w, 10, "r_chau")
        a(_("Assainissement : fossés et descentes d'eau"), 8, 14, "r_ass")
        a(_("Ouvrages hydrauliques : buses et dalots"), 8, 18, "r_ass")
        a(_("Signalisation verticale et marquage"), 4, 6, "r_sig")
        a(_("Équipements de sécurité : glissières et bornes kilométriques"), 2, 5, "r_sig")
        a(_("Repli, réception provisoire et levée des réserves"), 1, 10, "reception")
    tot = sum(w for _n, w, _d, _t in st)
    return [(n, round(w / tot, 4), d, t) for n, w, d, t in st]


def road_form(form):
    f = form or {}
    bt = f.get("building_type")
    if bt not in ROAD_TYPES:
        return None
    km = M.to_float((f.get("x_road_km") or "").replace(",", "."))
    return {"kind": ROAD_TYPES[bt][0], "km": km if km and 0 < km <= 500 else 5.0,
            "surface": f.get("x_road_surface") if f.get("x_road_surface") in SURFACES else "bicouche"}


# --------------------------------------------------------------------------
# Géométrie : PK le long de l'axe
# --------------------------------------------------------------------------
def _xy(lat, lng, lat0):
    k = 111_320.0
    return (lng * k * math.cos(math.radians(lat0)), lat * k)


def axis_of(p):
    try:
        pts = json.loads(p["road_axis"]) if p["road_axis"] else []
        return [(float(a), float(b)) for a, b in pts][:2000] if len(pts) >= 2 else []
    except (ValueError, TypeError):
        return []


def axis_length(pts):
    if len(pts) < 2:
        return 0.0
    lat0 = pts[0][0]
    xy = [_xy(a, b, lat0) for a, b in pts]
    return sum(math.dist(xy[i], xy[i + 1]) for i in range(len(xy) - 1))


def chainage(pts, lat, lng):
    """(distance depuis le début de l'axe en m, écart à l'axe en m)."""
    lat0 = pts[0][0]
    xy = [_xy(a, b, lat0) for a, b in pts]
    P = _xy(lat, lng, lat0)
    best, acc = (None, None), 0.0
    for i in range(len(xy) - 1):
        (x1, y1), (x2, y2) = xy[i], xy[i + 1]
        dx, dy = x2 - x1, y2 - y1
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((P[0] - x1) * dx + (P[1] - y1) * dy) / L2))
        q = (x1 + t * dx, y1 + t * dy)
        off = math.dist(P, q)
        if best[1] is None or off < best[1]:
            best = (acc + t * math.sqrt(L2), off)
        acc += math.sqrt(L2)
    return best


def point_at(pts, s):
    """Coordonnées du point situé à s mètres du début de l'axe."""
    lat0 = pts[0][0]
    acc = 0.0
    for i in range(len(pts) - 1):
        a, b = _xy(*pts[i], lat0), _xy(*pts[i + 1], lat0)
        seg = math.dist(a, b)
        if acc + seg >= s or i == len(pts) - 2:
            t = 0 if seg == 0 else max(0.0, min(1.0, (s - acc) / seg))
            return (pts[i][0] + t * (pts[i + 1][0] - pts[i][0]), pts[i][1] + t * (pts[i + 1][1] - pts[i][1]))
        acc += seg
    return pts[-1]


def pk(m, p=None):
    m = (m or 0) + (p["road_pk0"] if p is not None and p["road_pk0"] else 0)
    m = max(0, int(round(m)))
    return f"{m // 1000}+{m % 1000:03d}"


def parse_pk(s):
    """« 3+250 » → 3 250 m ; « 3,25 » ou « 3 » → km ; « 3250 » (1000 ou plus) → mètres."""
    s = (s or "").strip().replace(" ", "").lower().replace("pk", "")
    if not s:
        return None
    if "+" in s:
        a, b = s.split("+", 1)
        return (M.to_int(a, 0) or 0) * 1000 + (M.to_int(b, 0) or 0)
    v = M.to_float(s.replace(",", "."))
    if v is None or v < 0:
        return None
    return int(round(v * 1000)) if ("." in s or "," in s or v < 1000) else int(v)


def length_of(p):
    pts = axis_of(p)
    return round(axis_length(pts)) if pts else round(p["road_length_m"] or 0)


def sections(p):
    L_ = length_of(p)
    sl = p["road_section_m"] or 1000
    if L_ <= 0:
        return []
    n = max(1, math.ceil(L_ / sl))
    return [(i, i * sl, min((i + 1) * sl, L_)) for i in range(n)]


# --------------------------------------------------------------------------
# Avancement par tronçon
# --------------------------------------------------------------------------
def matrix(d, p):
    secs = sections(p)
    steps = d.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (p["id"],)).fetchall()
    prog = {}
    for r in d.execute("SELECT step_id, sec, pct FROM road_progress WHERE project_id = ?", (p["id"],)):
        prog[(r["step_id"], r["sec"])] = r["pct"]
    rows = []
    linear = [st for st in steps if PG.trade_of(st) in ("r_terr", "r_chau", "r_ass", "r_sig")]
    for st in steps:
        cells = []
        done_full = st["status"] in PG.VALIDATED
        for i, a, b in secs:
            v = 100.0 if done_full else prog.get((st["id"], i), 0.0)
            cells.append({"sec": i, "pct": v})
        rows.append({"st": st, "cells": cells, "linear": st in linear, "pct": PG.step_pct(st)})
    return secs, rows


def step_pct_from(d, p, st):
    secs = sections(p)
    if not secs:
        return None
    L_ = secs[-1][2]
    prog = {r["sec"]: r["pct"] for r in d.execute("SELECT sec, pct FROM road_progress WHERE step_id = ?", (st["id"],))}
    return round(sum((b - a) * prog.get(i, 0) for i, a, b in secs) / L_, 1)


def declare(d, p, st, m_from, m_to, pct, uid):
    secs = sections(p)
    lo, hi = sorted((m_from, m_to))
    touched = 0
    for i, a, b in secs:
        ov = min(hi, b) - max(lo, a)
        if ov <= 0:
            continue
        cover = ov / (b - a)
        old = d.execute("SELECT pct FROM road_progress WHERE step_id = ? AND sec = ?", (st["id"], i)).fetchone()
        # un tronçon couvert en partie : sa part faite s'ajoute à ce qui l'était déjà
        new = pct if cover >= 0.999 else min(100.0, (old["pct"] if old else 0) + pct * cover)
        d.execute("INSERT INTO road_progress (project_id, step_id, sec, pct, updated_at, updated_by) VALUES (?,?,?,?,?,?) "
                  "ON CONFLICT(step_id, sec) DO UPDATE SET pct = excluded.pct, updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                  (p["id"], st["id"], i, round(new, 1), M.now_iso(), uid))
        touched += 1
    if touched:
        PG.set_step_progress(d, st, step_pct_from(d, p, st), "troncons", uid)
    return touched


def has_sections(d, step_id):
    return d.execute("SELECT 1 FROM road_progress WHERE step_id = ? LIMIT 1", (step_id,)).fetchone() is not None


# --------------------------------------------------------------------------
# Page Route
# --------------------------------------------------------------------------
def can_edit(p):
    """Tracé : propriétaire, chef, conducteur, contrôle."""
    return g.get("project_role") in ("owner", "chef") or (g.get("member_role") in ("conducteur", "controleur", "ingenieur"))


def can_declare(p):
    """Avancement des couches : le chantier (chef, conducteur) et la mission de contrôle ; le propriétaire valide les étapes."""
    return g.get("project_role") == "chef" or (g.get("member_role") in ("conducteur", "controleur", "ingenieur"))


def page(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "inspecteur", "intervenant", "admin"))
    if not is_road(p):
        abort(404)
    d = db()
    if request.method == "POST":
        return post(p, d)
    secs, rows = matrix(d, p)
    pts = axis_of(p)
    proofs = []
    if pts:
        for r in d.execute("SELECT id, COALESCE(photo_lat, device_lat) AS lat, COALESCE(photo_lng, device_lng) AS lng, created_at, step_id, ok "
                           "FROM proofs WHERE project_id = ? AND COALESCE(photo_lat, device_lat) IS NOT NULL ORDER BY id DESC LIMIT 60", (project_id,)):
            s, off = chainage(pts, r["lat"], r["lng"])
            proofs.append({"id": r["id"], "lat": r["lat"], "lng": r["lng"], "pk": pk(s, p), "off": round(off), "at": r["created_at"],
                           "ok": r["ok"], "in": off <= (p["road_corridor"] or CORRIDOR)})
    # couleur de chaque tronçon : la dernière couche linéaire faite à 100 %
    lin = [r for r in rows if r["linear"] and PG.trade_of(r["st"]) in ("r_terr", "r_chau")]
    sec_state = []
    for k, (i, a, b) in enumerate(secs):
        last = None
        for r in lin:
            if r["cells"][k]["pct"] >= 99.9:
                last = r
        going = any(0 < r["cells"][k]["pct"] < 99.9 for r in lin)
        sec_state.append({"i": i, "a": a, "b": b, "last": PG.trade_of(last["st"]) if last else None,
                          "label": last["st"]["name"] if last else (_("en cours") if going else _("pas commencé")),
                          "coords": [point_at(pts, a), *[q for q in pts if a < chainage(pts, *q)[0] < b], point_at(pts, b)] if pts else []})
    fams = PG.steps_families(p)
    return render_template("route.html", p=p, secs=secs, rows=rows, pts=pts, proofs=proofs, sec_state=sec_state, fams=fams,
                           length=length_of(p), pk=pk, can_edit=can_edit(p), can_declare=can_declare(p), is_owner=g.get("project_role") == "owner",
                           ROAD_KINDS=M.tr(ROAD_KINDS), SURFACES=M.tr(SURFACES), SECTION_LENGTHS=SECTION_LENGTHS,
                           TRADE_COLORS={k: c for k, _n, _s, c, _f in TRADES})


def post(p, d):
    f = request.form
    me = M.current_user()
    action = f.get("action")
    back = redirect(url_for("road_page", project_id=p["id"]) + (f.get("anchor") or ""))
    if action == "axis":
        if not can_edit(p):
            abort(403)
        try:
            pts = [(round(float(a), 7), round(float(b), 7)) for a, b in json.loads(f.get("axis") or "[]")][:2000]
        except (ValueError, TypeError):
            abort(400)
        if pts and len(pts) < 2:
            flash(_("Placez au moins deux points pour dessiner l'axe."), "error")
            return back
        if pts and max(M.haversine(a, b, p["lat"], p["lng"]) for a, b in pts) > 300_000:
            flash(_("Le tracé est à plus de 300 km du chantier : vérifiez son emplacement."), "error")
            return back
        Lm = axis_length(pts) if pts else None
        d.execute("UPDATE projects SET road_axis = ?, road_length_m = COALESCE(?, road_length_m) WHERE id = ?",
                  (json.dumps(pts) if pts else None, round(Lm) if Lm else None, p["id"]))
        M.log(p["id"], L("Tracé de la route enregistré : %(k)s km", k=f"{(Lm or 0) / 1000:.2f}".replace(".", ",")), d, me["id"])
        d.commit()
        flash(_("Tracé enregistré : %(k)s km. Les photos sont maintenant contrôlées le long de la route.", k=f"{(Lm or 0) / 1000:.2f}".replace(".", ",")), "ok")
        return back
    if action == "settings":
        if g.get("project_role") != "owner":
            abort(403)
        km = M.to_float((f.get("length_km") or "").replace(",", "."))
        sl = M.to_int(f.get("section_m"), 1000)
        cor = M.to_int(f.get("corridor"), CORRIDOR)
        pk0 = parse_pk(f.get("pk0")) or 0
        d.execute("UPDATE projects SET road_length_m = ?, road_section_m = ?, road_corridor = ?, road_pk0 = ?, road_surface = ?, road_width = ?, "
                  "road_moa = ?, road_moad = ?, road_control = ?, road_funder = ? WHERE id = ?",
                  (round(km * 1000) if km and 0 < km <= 500 and not axis_of(p) else p["road_length_m"],
                   sl if sl in SECTION_LENGTHS else 1000, max(20, min(cor or CORRIDOR, 300)), pk0,
                   f.get("surface") if f.get("surface") in SURFACES else p["road_surface"],
                   M.to_float((f.get("width") or "").replace(",", ".")), *[(f.get(k) or "").strip()[:120] or None for k in ("moa", "moad", "control", "funder")],
                   p["id"]))
        d.commit()
        flash(_("Réglages de la route enregistrés."), "ok")
        return back
    if action == "declare":
        if not can_declare(p):
            abort(403)
        st = d.execute("SELECT * FROM steps WHERE id = ? AND project_id = ?", (M.to_int(f.get("step_id")), p["id"])).fetchone()
        if not st:
            abort(404)
        if st["status"] not in ("attente", "en_cours"):
            flash(_("Cette étape est déclarée ou validée : son avancement ne se change plus."), "error")
            return back
        a, b = parse_pk(f.get("pk_from")), parse_pk(f.get("pk_to"))
        pct = M.to_float(f.get("pct"))
        off = p["road_pk0"] or 0
        if a is None or b is None or a == b:
            flash(_("Indiquez le PK de début et le PK de fin, par exemple 3+000 et 5+000."), "error")
            return back
        if pct is None or not 0 <= pct <= 100:
            flash(_("Indiquez un avancement entre 0 et 100 %."), "error")
            return back
        n = declare(d, p, st, a - off, b - off, pct, me["id"])
        if not n:
            flash(_("Ces PK sont en dehors de la route (PK %(a)s à %(b)s).", a=pk(0, p), b=pk(length_of(p), p)), "error")
            return back
        M.log(p["id"], L("%(s)s : %(v)s %% du PK %(a)s au PK %(b)s", s=st["name"], v=round(pct), a=pk(min(a, b)), b=pk(max(a, b))), d, me["id"])
        d.commit()
        st2 = d.execute("SELECT progress FROM steps WHERE id = ?", (st["id"],)).fetchone()
        flash(_("Avancement enregistré : « %(s)s » à %(v)s %% sur toute la route.", s=st["name"], v=round(st2["progress"] or 0)), "ok")
        return back
    abort(400)


# --------------------------------------------------------------------------
# Branchements
# --------------------------------------------------------------------------
def init(module, pilotage, etapes, soustaches):
    global M, PG, ET, SUB
    M, PG, ET, SUB = module, pilotage, etapes, soustaches
    M.SCHEMA += SCHEMA
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    app = M.app
    # types de projet, familles, corps d'état, mots-clés
    for k, (_kind, label) in ROAD_TYPES.items():
        M.BUILDING_TYPES[k] = label
    i = next(k for k, (key, *_r) in enumerate(PG.FAMILIES) if key == "rec")
    PG.FAMILIES[i:i] = FAMILIES
    PG.FAMILY.update({k: (n, d_) for k, n, d_ in FAMILIES})
    PG.TRADES[-1:-1] = TRADES
    PG.TRADE.update({k: (n, s, c) for k, n, s, c, _f in TRADES})
    PG.FAMILY_OF.update({k: f for k, _n, _s, _c, f in TRADES})
    PG.GUESS[0:0] = GUESS
    # contrôles : les mots du bâtiment ne doivent pas attraper les couches de chaussée
    lib = []
    for words, checks, *unless in M.CHECK_LIBRARY:
        extra = ()
        if any(w in words for w in ("fondation", "terrassement")):
            extra = ("couche de fondation", "déblais", "deblais", "remblais")
        if "assainissement" in words:
            extra = ("fossé", "fosses et")
        if "finition" in words:
            extra = ("bicouche", "monocouche", "enrobé", "revêtement de la chaussée")
        lib.append((words, checks, tuple(unless[0] if unless else ()) + extra))
    M.CHECK_LIBRARY[:] = CHECKS + lib

    # plan proposé à la création
    base_step_plan = M.step_plan

    def step_plan(levels, **kw):
        rf = road_form(request.form) if has_request_context() and request.method == "POST" else None
        if rf:
            return [(n, w, d_) for n, w, d_, _t in plan(**rf)]
        return base_step_plan(levels, **kw)
    M.step_plan = step_plan
    base_trade_for = ET.trade_for

    def trade_for(name, levels=1, form=None):
        rf = road_form(form) if form is not None else None
        if rf:
            for n, _w, _d, t in plan(**rf):
                if n == name:
                    return t
        return base_trade_for(name, levels, form)
    ET.trade_for = trade_for

    orig = M.create_project

    def create_project(db_, *a, **kw):
        pid = orig(db_, *a, **kw)
        if has_request_context() and request.method == "POST" and request.endpoint == "new_project":
            rf = road_form(request.form)
            if rf:
                db_.execute("UPDATE projects SET road_kind = ?, road_length_m = ?, road_surface = ?, road_width = ?, road_section_m = 1000, "
                            "road_corridor = ? WHERE id = ?",
                            (rf["kind"], round(rf["km"] * 1000), rf["surface"] if rf["kind"] != "reprofilage" else None,
                             M.to_float((request.form.get("x_road_width") or "").replace(",", ".")), CORRIDOR, pid))
        return pid
    M.create_project = create_project

    # photos : couloir autour de l'axe au lieu du cercle
    base_site_distance = M.site_distance

    def site_distance(p, lat, lng):
        if is_road(p):
            pts = axis_of(p)
            if pts:
                _s, off = chainage(pts, lat, lng)
                return round(off), p["road_corridor"] or CORRIDOR, True
        return base_site_distance(p, lat, lng)
    M.site_distance = site_distance

    # sous-étapes : une route se suit par tronçon, pas par sous-étape
    base_block, base_options = SUB.block, SUB.options

    def block(p, st):
        return None if is_road(p) else base_block(p, st)

    def options(d, steps):
        if steps and is_road(d.execute("SELECT * FROM projects WHERE id = ?", (steps[0]["project_id"],)).fetchone()):
            return {}
        return base_options(d, steps)
    SUB.block, SUB.options = block, options
    app.jinja_env.globals.update(substeps_block=block)
    base_set = PG.set_step_progress

    def set_step_progress(d, st, pct, src, user_id=None):
        # une étape suivie par tronçon : ni l'IA ni une saisie globale ne remplacent le calcul
        if src != "troncons" and has_sections(d, st["id"]):
            return
        return base_set(d, st, pct, src, user_id)
    PG.set_step_progress = set_step_progress

    app.add_url_rule("/chantiers/<int:project_id>/route", "road_page", M.login_required(page), methods=["GET", "POST"])
    base_fn = M.project_functions

    def project_functions(p, role=None, advanced=None, features=None):
        G = base_fn(p, role, advanced, features)
        # un promoteur trouve la promotion juste après le pilotage, pas au fond du menu
        promo = next((grp for grp in G if grp.get("key") == "promotion"), None)
        if promo is not None:
            G.remove(promo)
            G.insert(1 if G and G[0].get("key") == "pilotage" else 0, promo)
        if is_road(p):
            for grp in G:
                if grp.get("key") == "pilotage":
                    grp["items"].insert(0, {"label": _("Route : tracé et avancement au PK"),
                                            "desc": _("Axe sur la carte, schéma itinéraire par tronçon, photos au PK"),
                                            "url": url_for("road_page", project_id=p["id"]), "ic": "map"})
                    break
        return G
    M.project_functions = project_functions
    app.jinja_env.globals.update(is_road=is_road, ROAD_TYPES={k: v[1] for k, v in ROAD_TYPES.items()}, ROAD_SURFACES=SURFACES)


def demo(d, ago, owner_id, chef_id):
    """Réhabilitation de 12 km : axe dessiné, couches avancées par tronçon, rôles du marché public."""
    from datetime import date, timedelta
    km = 12.4
    steps = [(n, round(2_450_000_000 * w), dd) for n, w, dd, _t in plan("rehabilitation", km, "bicouche")]
    pid = M.create_project(d, owner_id, "Réhabilitation de la route Bingerville – Anyama", "Bingerville → Anyama", 5.3650, -3.9000, 300,
                           steps, (date.today() - timedelta(days=95)).isoformat(), kind="public", pay_mode="suivi")
    # axe : quelques points entre Bingerville et Anyama
    raw = [(5.3555, -3.8885), (5.3760, -3.9070), (5.3980, -3.9265), (5.4190, -3.9480), (5.4420, -3.9700), (5.4645, -3.9905), (5.4870, -4.0110)]
    k = km * 1000 / axis_length(raw)
    axis = [(round(raw[0][0] + (a - raw[0][0]) * k, 6), round(raw[0][1] + (b - raw[0][1]) * k, 6)) for a, b in raw]
    Lm = axis_length(axis)
    d.execute("UPDATE projects SET chef_id = ?, road_kind = 'rehabilitation', road_axis = ?, road_length_m = ?, road_section_m = 1000, "
              "road_corridor = 60, road_surface = 'bicouche', road_width = 7, building_type = 'route_rehab', "
              "road_moa = ?, road_moad = ?, road_control = ?, road_funder = ?, description = ? WHERE id = ?",
              (chef_id, json.dumps(axis), round(Lm), "Ministère chargé de l'Équipement routier (démo)", "Agence routière (démo)",
               "Bureau d'études et de contrôle (démo)", "Fonds routier (démo)",
               "Reprise de la chaussée revêtue sur 12 km, curage des fossés, reprise des dalots, signalisation.", pid))
    p = d.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    st = d.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (pid,)).fetchall()
    for s in st:
        d.execute("UPDATE steps SET trade = ? WHERE id = ?", (PG.trade_of({"name": s["name"], "trade": None}), s["id"]))
    for s in st[:2]:
        d.execute("UPDATE steps SET status = 'paye', started_at = ?, declared_at = ?, paid_at = ?, progress = 100 WHERE id = ?",
                  (ago(95), ago(80), ago(78), s["id"]))
    secs = sections(p)
    n = len(secs)
    done = {2: n - 2, 3: 8, 4: 5}          # purges : presque tout, scarification : 8 km, rechargement : 5 km
    for k, upto in done.items():
        s = st[k]
        d.execute("UPDATE steps SET status = 'en_cours', started_at = ? WHERE id = ?", (ago(70 - 10 * (k - 2)), s["id"]))
        for i, a, b in secs:
            v = 100 if i < upto else (40 if i == upto else 0)
            if v:
                d.execute("INSERT INTO road_progress (project_id, step_id, sec, pct, updated_at, updated_by) VALUES (?,?,?,?,?,?)",
                          (pid, s["id"], i, v, ago(max(1, 30 - i)), chef_id))
        s2 = d.execute("SELECT * FROM steps WHERE id = ?", (s["id"],)).fetchone()
        d.execute("UPDATE steps SET progress = ?, progress_src = 'troncons', progress_at = ?, progress_by = ? WHERE id = ?",
                  (step_pct_from(d, p, s2), ago(1), chef_id, s["id"]))
    curage = next(s for s in st if "fossés" in s["name"])
    for i in range(4):
        d.execute("INSERT INTO road_progress (project_id, step_id, sec, pct, updated_at, updated_by) VALUES (?,?,?,?,?,?)",
                  (pid, curage["id"], i, 100, ago(10), chef_id))
    s2 = d.execute("SELECT * FROM steps WHERE id = ?", (curage["id"],)).fetchone()
    d.execute("UPDATE steps SET status = 'en_cours', started_at = ?, progress = ?, progress_src = 'troncons' WHERE id = ?",
              (ago(20), step_pct_from(d, p, s2), curage["id"]))
    # photos du chef le long de la route, avec leur PK
    import secrets
    from services import demo as DEMO
    for k, (m, off) in enumerate(((800, 8), (2600, 15), (4300, 22), (5100, 12), (7600, 9), (9200, 140))):
        lat, lng = point_at(axis, m)
        lat += off / 111_320
        name = M.save_image(DEMO.site_photo(k, 300 + k), M.UPLOAD_DIR)
        stp = st[4] if m < 5000 else st[3]
        d.execute("INSERT INTO proofs (project_id, step_id, user_id, filename, sha256, created_at, distance, ok, reasons, kind, source, ai_status, "
                  "capture, is_published, public_file, photo_lat, photo_lng) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (pid, stp["id"], chef_id, name, secrets.token_hex(32), ago(12 - k), off, 1 if off <= 60 else 0,
                   "" if off <= 60 else "Hors du couloir de la route", "photo", "chef", "off", "app", 0, None, lat, lng))
    M.seed_checks(d, pid)
    return pid
