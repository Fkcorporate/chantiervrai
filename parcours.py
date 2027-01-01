"""Parcours du chantier : le terrain vu du ciel, la preuve en grand, la photo guidée.

- Chaque photo garde la direction de prise (boussole du téléphone, quand il en a une).
- Une photo dont le GPS est trop imprécis est refusée : le point peut tomber sur la parcelle par hasard.
- Le plan du terrain place chaque photo sur la parcelle, avec un cône de direction, et dit quels côtés
  de la maison ont été photographiés pour l'étape.
- La visionneuse montre les preuves de lieu (parcelle, précision, caméra, date) et la photo d'avant au même angle.
- Dans la caméra, le chef voit sa position sur un mini-plan et où se placer pour reprendre le même angle.
"""
import json
import math
import re

from flask import abort, flash, g, redirect, request, url_for

M = None
_ = None
MIGRATIONS = {"proofs": [("heading", "REAL")]}
ACC_MAX = 50            # au-delà (en mètres), la position ne prouve plus que la photo a été prise sur la parcelle
ACC_GOOD = 15
W, H = 390, 560         # taille du plan dans la page
SIDES = ("n", "e", "s", "o")


def L(text, **kw):
    return M.L(text, **kw)


def _side_names():
    return {"n": _("nord"), "e": _("est"), "s": _("sud"), "o": _("ouest")}


# --------------------------------------------------------------------------
# Géométrie : mètres locaux autour du centre du terrain
# --------------------------------------------------------------------------
def _xy(lat, lng, lat0, lng0):
    k = 111320.0
    return (lng - lng0) * k * math.cos(math.radians(lat0)), (lat - lat0) * k


def bearing(lat1, lng1, lat2, lng2):
    """Cap en degrés (0 = nord, 90 = est) pour aller du point 1 au point 2."""
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lng2 - lng1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def _side(deg):
    return SIDES[int(((deg + 45) % 360) // 90)]


def pos(r):
    """Position retenue pour une preuve : celle du fichier, sinon celle du téléphone."""
    if r["photo_lat"] is not None:
        return r["photo_lat"], r["photo_lng"]
    if r["device_lat"] is not None:
        return r["device_lat"], r["device_lng"]
    return None


def site(p):
    """Le terrain : centre, contour (parcelle dessinée ou cercle) en mètres locaux."""
    pts = M.GEO.parse(p["parcel"]) if p["parcel"] else None
    if pts:
        c = M.GEO.centroid(pts)
        lat0, lng0 = c[0], c[1]
        poly = [_xy(a, b, lat0, lng0) for a, b in pts]
        kind = "parcel"
    elif p["lat"] is not None:
        lat0, lng0 = p["lat"], p["lng"]
        r = p["radius"] or 50
        poly = [(r * math.sin(t), r * math.cos(t)) for t in [i * math.pi / 12 for i in range(24)]]
        kind = "circle"
    else:
        return None
    return {"lat": lat0, "lng": lng0, "poly": poly, "kind": kind}


def _inside(poly, x, y):
    ins = False
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i], poly[i - 1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-9) + x1:
            ins = not ins
    return ins


def site_json(p):
    """Pour la caméra du chef : le contour en coordonnées GPS et le centre."""
    s = site(p)
    if not s:
        return None
    pts = M.GEO.parse(p["parcel"]) if p["parcel"] else None
    if not pts:
        k = 111320.0
        pts = [(s["lat"] + y / k, s["lng"] + x / (k * math.cos(math.radians(s["lat"])))) for x, y in s["poly"]]
    return {"c": [round(s["lat"], 7), round(s["lng"], 7)], "poly": [[round(a, 7), round(b, 7)] for a, b in pts],
            "acc_max": ACC_MAX, "acc_good": ACC_GOOD}


# --------------------------------------------------------------------------
# Le terrain vu du ciel
# --------------------------------------------------------------------------
def _fmt_dist(m):
    return (M.fmt_qty(round(m / 1000, 1)) + " km") if m >= 1000 else ("%d m" % round(m))


def _proofs(db, pid):
    return db.execute(
        "SELECT pr.id, pr.step_id, pr.photo_lat, pr.photo_lng, pr.device_lat, pr.device_lng, pr.device_acc, pr.distance, pr.ok, "
        "pr.shot, pr.capture, pr.created_at, pr.photo_taken, pr.heading, pr.reasons, u.name AS author, s.name AS step_name, "
        "s.position AS step_pos FROM proofs pr JOIN steps s ON s.id = pr.step_id LEFT JOIN users u ON u.id = pr.user_id "
        "WHERE pr.project_id = ? AND (pr.kind IS NULL OR pr.kind = 'photo') ORDER BY pr.id", (pid,)).fetchall()


def terrain(p, focus=None):
    """Tout ce qu'il faut pour le plan : contour, points, cônes, côtés couverts par étape (calculé une fois par page)."""
    from flask import g
    memo = g.setdefault("_terrain", {})
    key = (p["id"], focus)
    if key not in memo:
        memo[key] = _terrain(p, focus)
    return memo[key]


def _terrain(p, focus=None):
    s = site(p)
    db = M.get_db()
    rows = _proofs(db, p["id"])
    steps = db.execute("SELECT id, name, status, position FROM steps WHERE project_id = ? ORDER BY position, id", (p["id"],)).fetchall()
    if not s:
        return None
    xs = [x for x, _y in s["poly"]]
    ys = [y for _x, y in s["poly"]]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 30) * 1.75
    sc = min(W, H * 0.82) / span
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    oy = H * 0.46

    def view(x, y):
        return round(W / 2 + (x - cx) * sc, 1), round(oy - (y - cy) * sc, 1)

    poly = " ".join("%s,%s" % view(x, y) for x, y in s["poly"])
    hx, hy = view(0, 0)
    num, pins, by_step = {}, [], {}
    for r in rows:
        ps = pos(r)
        if not ps:
            continue
        x, y = _xy(ps[0], ps[1], s["lat"], s["lng"])
        vx, vy = view(x, y)
        out = not (14 <= vx <= W - 14 and 70 <= vy <= H - 40)
        dvx, dvy = min(max(vx, 22), W - 22), min(max(vy, 120), H - 110)
        num[r["step_id"]] = num.get(r["step_id"], 0) + (1 if r["ok"] else 0)
        ins = _inside(s["poly"], x, y)
        dist = math.hypot(x, y)
        head = r["heading"]
        if head is None and r["ok"]:          # pas de boussole : on suppose qu'il visait la maison
            head = bearing(ps[0], ps[1], s["lat"], s["lng"]) if dist > 2 else None
        pin = {"id": r["id"], "step": r["step_id"], "n": num[r["step_id"]] if r["ok"] else "!", "ok": bool(r["ok"]),
               "x": dvx, "y": dvy, "lx": min(max(dvx, 50), W - 50), "out": out, "inside": ins, "dist": round(dist), "dist_txt": _fmt_dist(dist),
               "head": round(head) if head is not None else None, "guessed": r["heading"] is None,
               "side": _side(bearing(s["lat"], s["lng"], ps[0], ps[1])) if dist > 2 else None}
        pins.append(pin)
        by_step.setdefault(r["step_id"], []).append(pin)
    out_steps = []
    sn = _side_names()
    shots_for = M.app.jinja_env.globals.get("shots_for")
    full = {r["id"]: r for r in db.execute("SELECT * FROM steps WHERE project_id = ?", (p["id"],)).fetchall()}
    rows_by = {}
    for r in rows:
        rows_by.setdefault(r["step_id"], []).append(r)
    pin_of = {q["id"]: q for q in pins}
    for st in steps:
        sp = by_step.get(st["id"], [])
        cov = sorted({q["side"] for q in sp if q["ok"] and q["side"]}, key=SIDES.index)
        miss = [k for k in SIDES if k not in cov]
        shs = shots_for(full[st["id"]]) if shots_for else None
        lab = {it["k"]: it["label"] for it in (shs["items"] if shs else [])}
        photos = []
        for r in rows_by.get(st["id"], []):
            q = pin_of.get(r["id"])
            photos.append({"id": r["id"], "ok": bool(r["ok"]), "n": q["n"] if q else ("" if r["ok"] else "!"),
                           "label": lab.get(r["shot"]) or (_("Photo vérifiée") if r["ok"] else _("Photo refusée")),
                           "at": M.format_d(r["created_at"]), "author": r["author"],
                           "out": bool(q and not q["inside"]), "dist_txt": q["dist_txt"] if q else None,
                           "thumb": url_for("proof_thumb", proof_id=r["id"]), "url": url_for("proof_photo", proof_id=r["id"])})
        todo = [it for it in (shs["items"] if shs else []) if not it["done"]] if st["status"] in ("en_cours", "declare") else []
        out_steps.append({"id": st["id"], "name": st["name"], "status": st["status"],
                          "ok": sum(1 for q in sp if q["ok"]), "bad": sum(1 for q in sp if not q["ok"]),
                          "cov": cov, "miss": miss, "miss_txt": [sn[k] for k in miss], "photos": photos, "todo": todo,
                          "shots": shs})
    if focus is None:
        cur = [x for x in out_steps if x["status"] == "declare"] or [x for x in out_steps if x["status"] == "en_cours"] \
            or [x for x in out_steps if x["ok"]]
        focus = cur[0]["id"] if cur else (out_steps[0]["id"] if out_steps else None)
    area = M.GEO.area_m2(M.GEO.parse(p["parcel"])) if p["parcel"] and M.GEO.parse(p["parcel"]) else None
    lapse = [url_for("proof_photo", proof_id=r["id"]) for r in rows if r["ok"]]
    sat = None
    try:
        sat = satellite(s["lat"], s["lng"], (cx - W / 2 / sc, cy - (H - oy) / sc, cx + W / 2 / sc, cy + oy / sc), sc)
    except Exception:
        sat = None
    if sat:
        for t in sat["tiles"]:
            ax, ay = view(*t["nw"])
            bx, by = view(*t["se"])
            t.update(x=ax, y=ay, w=round(bx - ax + .6, 1), h=round(by - ay + .6, 1))
    return {"sat": sat, "lapse": lapse, "w": W, "h": H, "poly": poly, "house": (hx, hy), "pins": pins, "steps": out_steps, "focus": focus,
            "area": round(area) if area else None, "kind": s["kind"], "scale": sc,
            "bar_m": 10 if span < 120 else 50, "bar_px": round((10 if span < 120 else 50) * sc)}


# --------------------------------------------------------------------------
# Fond satellite du plan : Google (si la clé GOOGLE_MAPS_TILES_KEY est posée), sinon Esri, comme la carte du terrain
# --------------------------------------------------------------------------
def _tile_xy(lat, lng, z):
    n = 2 ** z
    x = (lng + 180) / 360 * n
    y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def _tile_ll(x, y, z):
    n = 2 ** z
    lng = x / n * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lat, lng


def satellite(lat0, lng0, view_box, sc):
    """Tuiles à poser sous le plan : [{href, x, y, w, h}], plus le crédit à afficher. view_box = (x0, y0, x1, y1) en mètres locaux."""
    if not hasattr(M, "VUES"):
        return None
    src = M.VUES.sat_tiles()
    url, zmax, credit = src
    k = 111320.0
    cosl = math.cos(math.radians(lat0))
    want = 156543.03 * cosl * sc * 2          # 2 pixels d'image par pixel d'écran (écrans de téléphone)
    z = max(14, min(zmax, int(round(math.log2(max(want, 1))))))
    x0, y0, x1, y1 = view_box

    def ll(x, y):
        return lat0 + y / k, lng0 + x / (k * cosl)

    nw, se = ll(x0, y1), ll(x1, y0)
    tx0, ty0 = _tile_xy(nw[0], nw[1], z)
    tx1, ty1 = _tile_xy(se[0], se[1], z)
    out = []
    for tx in range(int(tx0), int(tx1) + 1):
        for ty in range(int(ty0), int(ty1) + 1):
            if len(out) > 40:
                break
            a, b = _tile_ll(tx, ty, z), _tile_ll(tx + 1, ty + 1, z)
            out.append({"href": url.replace("{z}", str(z)).replace("{x}", str(tx)).replace("{y}", str(ty)),
                        "nw": ((a[1] - lng0) * k * cosl, (a[0] - lat0) * k), "se": ((b[1] - lng0) * k * cosl, (b[0] - lat0) * k)})
    return {"tiles": out, "credit": credit, "z": z}


def cone(pin, r=46):
    """Chemin SVG du cône de prise de vue (60°) devant le point."""
    if pin["head"] is None:
        return ""
    a = math.radians(pin["head"])
    pts = []
    for d in (-30, 30):
        t = a + math.radians(d)
        pts.append((round(pin["x"] + r * math.sin(t), 1), round(pin["y"] - r * math.cos(t), 1)))
    return "M%s %s L%s %s L%s %s Z" % (pin["x"], pin["y"], pts[0][0], pts[0][1], pts[1][0], pts[1][1])


# --------------------------------------------------------------------------
# Preuve en grand : ce que la visionneuse affiche pour une photo
# --------------------------------------------------------------------------
def trust(pr_id):
    db = M.get_db()
    rows = g.setdefault("_trust_rows", {})             # toutes les photos du chantier et leurs lectures, lues une fois par page
    if pr_id not in rows:
        pj = db.execute("SELECT project_id FROM proofs WHERE id = ?", (pr_id,)).fetchone()
        if pj is not None:
            for x in db.execute("SELECT pr.*, s.name AS step_name FROM proofs pr JOIN steps s ON s.id = pr.step_id WHERE pr.project_id = ?", (pj[0],)):
                rows[x["id"]] = x
            notes = g.setdefault("_trust_notes", {})
            for x in db.execute("SELECT proof_id, note FROM photo_reads WHERE proof_id IN (SELECT id FROM proofs WHERE project_id = ?) ORDER BY id", (pj[0],)):
                notes[x["proof_id"]] = x["note"]
    r = rows.get(pr_id)
    if not r:
        return "{}"
    cache = g.setdefault("_trust_site", {})            # une page de preuves : le chantier et sa parcelle lus une seule fois
    if r["project_id"] not in cache:
        p0 = db.execute("SELECT * FROM projects WHERE id = ?", (r["project_id"],)).fetchone()
        cache[r["project_id"]] = (p0, site(p0))
    p, s = cache[r["project_id"]]
    out = {"ok": bool(r["ok"])}
    ps = pos(r)
    if s and ps:
        x, y = _xy(ps[0], ps[1], s["lat"], s["lng"])
        ins = _inside(s["poly"], x, y)
        out.update({"in": ins, "edge": (not ins) and bool(r["ok"]), "d": round(math.hypot(x, y)), "dt": _fmt_dist(math.hypot(x, y))})
        xs, ys = [a for a, _b in s["poly"]], [b for _a, b in s["poly"]]
        span = max(max(xs) - min(xs), max(ys) - min(ys), 20) * 1.5
        k = 64 / span

        def v(a, b):
            return [round(38 + a * k, 1), round(38 - b * k, 1)]
        head = r["heading"]
        if head is None and r["ok"] and math.hypot(x, y) > 2:
            head = bearing(ps[0], ps[1], s["lat"], s["lng"])
        pt = v(x, y)
        out["map"] = {"poly": " ".join("%s,%s" % tuple(v(a, b)) for a, b in s["poly"]),
                      "pt": [min(max(pt[0], 6), 70), min(max(pt[1], 6), 70)], "h": round(head) if head is not None else None}
    if r["device_acc"] is not None:
        out["acc"] = round(r["device_acc"])
    out["app"] = r["capture"] == "app"
    out["at"] = M.format_dt_short(r["photo_taken"] or r["created_at"])
    if r["shot"]:
        prev = db.execute("SELECT id, created_at FROM proofs WHERE project_id = ? AND shot = ? AND ok = 1 AND id < ? "
                          "AND step_id != ? ORDER BY id DESC LIMIT 1", (r["project_id"], r["shot"], r["id"], r["step_id"])).fetchone()
        if prev:
            out["prev"] = url_for("proof_photo", proof_id=prev["id"])
            out["prev_at"] = M.format_d(prev["created_at"])
    note = g.get("_trust_notes", {}).get(r["id"])
    if note:
        out["ai"] = note
    try:
        if r["contested_at"]:
            out["contested"] = r["contest_reason"] or ""
        elif g.get("project_role") == "owner" and hasattr(M, "CONTEST") and M.CONTEST.open_window(r["created_at"]):
            out["contest"] = url_for("contest_photo", proof_id=r["id"])
    except (IndexError, KeyError):
        pass
    return json.dumps(out, ensure_ascii=False)


# --------------------------------------------------------------------------
# Accueil du propriétaire : les étapes en vignettes et la décision en une phrase
# --------------------------------------------------------------------------
def stories(p):
    db = M.get_db()
    out = []
    for i, st in enumerate(db.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position, id", (p["id"],)).fetchall()):
        th = db.execute("SELECT id FROM proofs WHERE step_id = ? AND ok = 1 AND (kind IS NULL OR kind = 'photo') ORDER BY id DESC LIMIT 1",
                        (st["id"],)).fetchone()
        lab = {"paye": _("payée"), "versement": _("paiement en cours"), "declare": _("à valider"), "en_cours": _("en cours")}.get(st["status"], _("à venir"))
        out.append({"i": i + 1, "id": st["id"], "name": st["name"], "status": st["status"], "label": lab,
                    "thumb": url_for("proof_thumb", proof_id=th["id"]) if th else None,
                    "url": url_for("step_page", project_id=p["id"], step_id=st["id"])})
    return out


def decision(p):
    """La décision qui attend le propriétaire, racontée en une phrase et en 4 temps datés."""
    db = M.get_db()
    st = db.execute("SELECT * FROM steps WHERE project_id = ? AND status = 'declare' ORDER BY position, id LIMIT 1", (p["id"],)).fetchone()
    if not st:
        return None
    pr = db.execute("SELECT COUNT(*) AS n, MAX(created_at) AS last, MIN(device_acc) AS acc FROM proofs WHERE step_id = ? AND ok = 1",
                    (st["id"],)).fetchone()
    chef = db.execute("SELECT name FROM users WHERE id = ?", (p["chef_id"],)).fetchone() if p["chef_id"] else None
    who = chef["name"].split()[0] if chef else _("Le chef")
    since = st["declared_at"] if "declared_at" in st.keys() else None
    return {"step": st, "who": who, "since": since, "n": pr["n"], "last": pr["last"],
            "amount": st["amount"], "url": url_for("step_page", project_id=p["id"], step_id=st["id"])}


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
def ask_side(project_id):
    """Le propriétaire demande au chef la photo d'un côté qui manque."""
    p = M.load_project(project_id, roles=("owner",))
    M.check_csrf()
    side = request.form.get("side", "")
    st = M.get_db().execute("SELECT * FROM steps WHERE id = ? AND project_id = ?", (M.to_int(request.form.get("step_id"), 0), project_id)).fetchone()
    if side not in SIDES or not st:
        abort(400)
    sn = _side_names()
    if p["chef_id"]:
        M.notify(project_id, [p["chef_id"]], L("Photo demandée : côté %(c)s", c=sn[side]),
                 L("Le propriétaire demande une photo du côté %(c)s de la maison pour l'étape « %(e)s ».", c=sn[side], e=st["name"]),
                 path=url_for("project", project_id=project_id, _anchor="shots"), important=True)
    M.log(project_id, L("Photo du côté %(c)s demandée au chef (%(e)s)", c=sn[side], e=st["name"]))
    flash(_("C'est demandé : le chef est prévenu."), "ok")
    return redirect(url_for("project", project_id=project_id, onglet="preuves", _anchor="terrain"))


def _wrap_upload(view):
    """La direction de prise (boussole) est notée sur la preuve envoyée."""
    def upload(project_id):
        h = M.to_float(request.form.get("heading"))
        db = M.get_db()
        before = db.execute("SELECT COALESCE(MAX(id), 0) FROM proofs WHERE project_id = ?", (project_id,)).fetchone()[0]
        resp = view(project_id)
        if h is not None and 0 <= h < 360:
            db = M.get_db()
            db.execute("UPDATE proofs SET heading = ? WHERE project_id = ? AND id > ? AND user_id = ?",
                       (round(h, 1), project_id, before, M.current_user()["id"]))
            db.commit()
        return resp
    return upload


def _wrap_check_place(fn):
    """GPS trop imprécis : la position ne prouve pas que la photo a été prise sur le terrain."""
    def check_place(p, m, form):
        refused, distance = fn(p, m, form)
        acc = M.to_float(form.get("acc"))
        if m["lat"] is None and acc is not None and acc > ACC_MAX:
            refused.append(L("Position GPS trop imprécise (%(a)s m, il faut moins de %(m)s m) : attendez quelques secondes "
                             "à découvert, puis reprenez la photo", a=round(acc), m=ACC_MAX))
        return refused, distance
    return check_place


def _shots_with_target(fn):
    """Pour chaque prise attendue : où se tenait le chef la dernière fois pour la même prise (reprendre le même angle)."""
    def shots_for(step):
        res = fn(step)
        if not res or not step:
            return res
        db = M.get_db()
        for it in res["items"]:
            r = db.execute("SELECT photo_lat, photo_lng, device_lat, device_lng, heading FROM proofs WHERE project_id = ? AND shot = ? "
                           "AND ok = 1 AND step_id != ? ORDER BY id DESC LIMIT 1", (step["project_id"], it["k"], step["id"])).fetchone()
            ps = pos(r) if r else None
            it["target"] = {"lat": round(ps[0], 7), "lng": round(ps[1], 7), "h": r["heading"]} if ps else None
        return res
    return shots_for


def demo(db):
    """Démo : les photos de la villa sont placées autour de la maison, chacune tournée vers elle."""
    p = db.execute("SELECT * FROM projects WHERE name = 'Villa R+1 à Bingerville'").fetchone()
    if not p:
        return
    s = site(p)
    if not s:
        return
    k = 111320.0
    spots = {"ensemble": (-3, -17, 8), "ferraillage": (-20, 4, 80), "beton": (19, 8, 250), "angle": (17, -15, 320),
             "remblai": (-18, -14, 50)}
    for r in db.execute("SELECT id, shot FROM proofs WHERE project_id = ? AND ok = 1", (p["id"],)).fetchall():
        sp = spots.get(r["shot"])
        if not sp:
            continue
        x, y, h = sp
        lat = s["lat"] + y / k
        lng = s["lng"] + x / (k * math.cos(math.radians(s["lat"])))
        db.execute("UPDATE proofs SET device_lat = ?, device_lng = ?, heading = ?, device_acc = 5 WHERE id = ?", (lat, lng, h, r["id"]))
    bad = db.execute("SELECT id FROM proofs WHERE project_id = ? AND ok = 0 ORDER BY id DESC LIMIT 1", (p["id"],)).fetchone()
    if bad:     # la photo refusée : prise à une centaine de mètres, hors de la parcelle
        db.execute("UPDATE proofs SET device_lat = ?, device_lng = ? WHERE id = ?",
                   (s["lat"] + 70 / k, s["lng"] + 75 / (k * math.cos(math.radians(s["lat"]))), bad["id"]))
    db.commit()


def init(module):
    global M, _
    M = module
    _ = M._
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    app = M.app
    app.view_functions["upload_proof"] = _wrap_upload(app.view_functions["upload_proof"])
    M.check_place = _wrap_check_place(M.check_place)
    st = _shots_with_target(app.jinja_env.globals["shots_for"])
    app.jinja_env.globals["shots_for"] = st
    if hasattr(M, "SHOTS"):
        M.SHOTS.shots_for_targeted = st
    app.add_url_rule("/chantiers/<int:project_id>/terrain/demander", "terrain_ask", ask_side, methods=["POST"])
    app.jinja_env.globals.update(terrain_of=terrain, terrain_cone=cone, proof_trust=trust, parcours_stories=stories,
                                 parcours_decision=decision, site_json=site_json, ACC_MAX=ACC_MAX)
