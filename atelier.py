"""Atelier maquette : dessiner soi-même la maquette 3D de la maison, à la forme exacte du projet.

- Des volumes par niveau (maison, garage, étage en retrait…), posés sur une grille vue de dessus.
- Les ouvertures à leur vraie place : fenêtres, portes, baies vitrées, portes de garage.
- Un calque : le plan (photo ou capture) en transparence derrière la grille, mis à l'échelle sur une longueur connue.
- Une maquette de référence validée par le propriétaire. Après le démarrage des travaux, chaque modification
  est gardée dans l'historique et le propriétaire est prévenu : « ce n'était pas prévu » se vérifie.
Les parties de la maquette restent les mêmes (fondations, murs de chaque niveau, dalles, toiture…) :
l'avancement des étapes continue de s'afficher tout seul.
"""
import io
import json
import os
from datetime import datetime, timezone

from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for
from PIL import Image, UnidentifiedImageError

from services import plan_export as PX

M = None
MIGRATIONS = {"projects": [("m3d_custom", "TEXT"), ("m3d_ref", "TEXT"), ("m3d_ref_at", "TEXT"), ("m3d_ref_by", "INTEGER"),
                           ("calque_image", "TEXT"), ("calque", "TEXT")]}
SCHEMA = """
CREATE TABLE IF NOT EXISTS m3d_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    data TEXT NOT NULL,
    kind TEXT NOT NULL,
    after_start INTEGER NOT NULL DEFAULT 0,
    by_user INTEGER,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_m3d_versions_project ON m3d_versions(project_id, id);
"""
KINDS = ("maison", "garage", "annexe")
ROOFS = ("dalle", "tole", "tuile")
OPEN_KINDS = ("fen", "porte", "baie", "garage")
SIDES = ("s", "n", "e", "w")
MAX_BLOCKS, MAX_OPENINGS, MAX_LEVELS = 16, 300, 8
CALQUE_DIR = None
MAX_BYTES = 15 * 1024 * 1024


def _(s, **kw):
    return M._(s, **kw)


def L(s, **kw):
    return M.L(s, **kw)


def _col(p, k, default=None):
    try:
        v = p[k]
    except (KeyError, IndexError):
        return default
    return default if v is None else v


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _f(v, lo, hi, nd=2):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    if v != v or v < lo or v > hi:
        return None
    return round(v, nd)


# --------------------------------------------------------------------------
# Lecture et contrôle des données
def clean(data):
    """Contrôle ce qu'envoie l'atelier ; renvoie (données propres, erreur)."""
    if not isinstance(data, dict):
        return None, _("Maquette illisible.")
    blocks, ids = [], set()
    for b in (data.get("blocks") or [])[:MAX_BLOCKS + 1]:
        if not isinstance(b, dict):
            continue
        bid = str(b.get("id") or "")[:12]
        x, z, w, d = _f(b.get("x"), -200, 200), _f(b.get("z"), -200, 200), _f(b.get("w"), 1, 80), _f(b.get("d"), 1, 80)
        f0, nf = b.get("f0", 0), b.get("nf", 1)
        if not bid or bid in ids or None in (x, z, w, d) or not isinstance(f0, int) or not isinstance(nf, int):
            return None, _("Un volume de la maquette est incomplet.")
        if not (0 <= f0 < MAX_LEVELS and 1 <= nf <= MAX_LEVELS and f0 + nf <= MAX_LEVELS):
            return None, _("Un volume a un nombre de niveaux impossible.")
        ids.add(bid)
        blocks.append({"id": bid, "x": x, "z": z, "w": w, "d": d, "f0": f0, "nf": nf,
                       "roof": b.get("roof") if b.get("roof") in ROOFS else "dalle",
                       "kind": b.get("kind") if b.get("kind") in KINDS else "maison"})
    if not blocks:
        return None, _("Ajoutez au moins un volume.")
    if len(blocks) > MAX_BLOCKS:
        return None, _("Pas plus de %(n)s volumes.", n=MAX_BLOCKS)
    if not any(b["f0"] == 0 for b in blocks):
        return None, _("Au moins un volume doit poser sur le terrain (rez-de-chaussée).")
    by = {b["id"]: b for b in blocks}
    ops = []
    for q in (data.get("openings") or [])[:MAX_OPENINGS + 1]:
        if not isinstance(q, dict) or q.get("b") not in by or q.get("side") not in SIDES or q.get("k") not in OPEN_KINDS:
            continue
        b, f = by[q["b"]], q.get("f", 0)
        if not isinstance(f, int) or not (b["f0"] <= f < b["f0"] + b["nf"]):
            continue
        ln = b["w"] if q["side"] in ("s", "n") else b["d"]
        u, w = _f(q.get("u"), 0, ln), _f(q.get("w"), 0.4, min(ln, 12))
        if u is None or w is None:
            continue
        ops.append({"b": q["b"], "side": q["side"], "f": f, "u": u, "w": w, "k": q["k"]})
    if len(ops) > MAX_OPENINGS:
        return None, _("Trop d'ouvertures.")
    return {"v": 1, "blocks": blocks, "openings": ops}, None


def custom_of(p):
    try:
        d = json.loads(_col(p, "m3d_custom") or "null")
    except (TypeError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("blocks") else None


def calque_of(p):
    try:
        c = json.loads(_col(p, "calque") or "null")
    except (TypeError, ValueError):
        c = None
    c = c if isinstance(c, dict) else {}
    if not _col(p, "calque_image"):
        return None
    return {"url": url_for("atelier_calque_file", project_id=p["id"], v=str(_col(p, "calque_image"))[-12:]),
            "scale": _f(c.get("scale"), 0.00001, 5, 6) or 0.02, "x": _f(c.get("x"), -500, 500) or 0, "z": _f(c.get("z"), -500, 500) or 0,
            "rot": _f(c.get("rot"), -180, 180) or 0, "alpha": _f(c.get("alpha"), 0, 1) if c.get("alpha") is not None else 0.5}


def extent(data):
    bl = data["blocks"]
    x0, z0 = min(b["x"] for b in bl), min(b["z"] for b in bl)
    x1, z1 = max(b["x"] + b["w"] for b in bl), max(b["z"] + b["d"] for b in bl)
    F = max(b["f0"] + b["nf"] for b in bl)
    tall = next(b for b in bl if b["f0"] + b["nf"] == F)
    return x0, z0, round(x1 - x0, 2), round(z1 - z0, 2), F, tall["roof"]


def apply_to_model(m, p):
    """Remplace la forme automatique par les volumes dessinés dans l'atelier (mêmes parties, même avancement)."""
    data = custom_of(p)
    if not m or m.get("type") == "route" or not data:
        return m
    x0, z0, w, d, F, roof = extent(data)
    blocks = [dict(b, x=round(b["x"] - x0, 2), z=round(b["z"] - z0, 2)) for b in data["blocks"]]
    m.update({"custom": {"blocks": blocks, "openings": data["openings"]}, "w": max(w, 1), "d": max(d, 1), "floors": F,
              "roof": roof, "shape": "custom", "source": "atelier"})
    m["ref"] = ref_state(p)
    return m


def ref_state(p):
    """'none' : jamais validée ; 'ok' : la maquette est celle validée ; 'changed' : modifiée depuis la validation."""
    if not _col(p, "m3d_ref"):
        return "none"
    try:
        return "ok" if json.loads(p["m3d_ref"]) == custom_of(p) else "changed"
    except (TypeError, ValueError):
        return "changed"


def started(db, pid):
    return db.execute("SELECT 1 FROM steps WHERE project_id = ? AND status != 'attente' LIMIT 1", (pid,)).fetchone() is not None


# --------------------------------------------------------------------------
# Pages
def _load(pid):
    return M.load_project(pid, roles=("owner", "chef", "intervenant", "inspecteur", "admin"))


def _can_edit():
    return M.M3D.can_shape(g.get("project_role")) or g.get("project_role") == "admin"


def atelier_page(project_id):
    p = _load(project_id)
    db = M.get_db()
    hm = M.M3D.house_model(p)
    if not hm or hm.get("type") == "route":
        flash(_("L'atelier maquette est prévu pour les bâtiments."), "err")
        return redirect(url_for("project", project_id=project_id))
    data = custom_of(p)
    hist = db.execute("SELECT v.id, v.kind, v.after_start, v.created_at, u.name FROM m3d_versions v LEFT JOIN users u ON u.id = v.by_user "
                      "WHERE v.project_id = ? ORDER BY v.id DESC LIMIT 12", (project_id,)).fetchall()
    gl = M.IMAGEP.goal_of(p) if hasattr(M, "IMAGEP") else None
    return render_template("atelier.html", p=p, hm=hm, data=data, calque=calque_of(p), ref=ref_state(p), hist=hist, goal=gl,
                           can_edit=_can_edit(), is_owner=g.get("project_role") in ("owner", "admin"), started=started(db, project_id),
                           ref_at=_col(p, "m3d_ref_at"))


def _json_body():
    """L'atelier envoie la maquette en JSON dans un champ de formulaire (le jeton de sécurité passe à côté)."""
    try:
        d = json.loads(request.form.get("payload") or "{}")
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


def atelier_save(project_id):
    p = _load(project_id)
    if not _can_edit():
        abort(403)
    body = _json_body()
    data, err = clean(body.get("data"))
    if err:
        return jsonify(ok=False, error=err), 400
    db = M.get_db()
    old = custom_of(p)
    x0, z0, w, d, F, roof = extent(data)
    db.execute("UPDATE projects SET m3d_custom = ?, levels = ?, dim_w = ?, dim_d = ?, roof = ?, shape_source = 'atelier' WHERE id = ?",
               (json.dumps(data, separators=(",", ":")), F - 1, max(w, d), min(w, d), roof, project_id))
    cq = body.get("calque")
    if isinstance(cq, dict) and _col(p, "calque_image"):
        db.execute("UPDATE projects SET calque = ? WHERE id = ?", (json.dumps({
            "scale": _f(cq.get("scale"), 0.00001, 5, 6), "x": _f(cq.get("x"), -500, 500), "z": _f(cq.get("z"), -500, 500),
            "rot": _f(cq.get("rot"), -180, 180), "alpha": _f(cq.get("alpha"), 0, 1)}), project_id))
    changed = old != data
    after = started(db, project_id) and bool(_col(p, "m3d_ref"))
    if changed:
        db.execute("INSERT INTO m3d_versions (project_id, data, kind, after_start, by_user, created_at) VALUES (?,?,?,?,?,?)",
                   (project_id, json.dumps(data, separators=(",", ":")), "save", 1 if after else 0, M.current_user()["id"], _now()))
        if after:
            M.log(project_id, L("Maquette modifiée après le démarrage des travaux"))
            me = M.current_user()["id"]
            to = [u for u in M.owners_of(p, db) if u != me]
            if to:
                M.notify(project_id, to, L("La maquette de votre maison a été modifiée"),
                         L("%(n)s a modifié la maquette après le démarrage des travaux. Vérifiez et validez-la si elle vous convient.",
                           n=M.current_user()["name"]), url_for("atelier_page", project_id=project_id), important=True, db=db)
    db.commit()
    p = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    return jsonify(ok=True, ref=ref_state(p), changed=changed)


def atelier_validate(project_id):
    p = _load(project_id)
    if g.get("project_role") not in ("owner", "admin"):
        abort(403)
    data = custom_of(p)
    if not data:
        abort(400)
    db = M.get_db()
    raw = json.dumps(data, separators=(",", ":"))
    db.execute("UPDATE projects SET m3d_ref = ?, m3d_ref_at = ?, m3d_ref_by = ? WHERE id = ?", (raw, _now(), M.current_user()["id"], project_id))
    db.execute("INSERT INTO m3d_versions (project_id, data, kind, after_start, by_user, created_at) VALUES (?,?,?,?,?,?)",
               (project_id, raw, "ref", 1 if started(db, project_id) else 0, M.current_user()["id"], _now()))
    M.log(project_id, L("Maquette de référence validée par le propriétaire"))
    db.commit()
    flash(_("Maquette validée : c'est la référence du chantier. Une modification ultérieure sera gardée dans l'historique."), "ok")
    return redirect(url_for("atelier_page", project_id=project_id))


def atelier_reset(project_id):
    """Revenir à la forme automatique (page « Forme »). La maquette dessinée reste dans l'historique."""
    p = _load(project_id)
    if not _can_edit():
        abort(403)
    db = M.get_db()
    db.execute("UPDATE projects SET m3d_custom = NULL, shape_source = 'saisie' WHERE id = ?", (project_id,))
    M.log(project_id, L("Maquette sur mesure retirée : retour à la forme automatique"))
    db.commit()
    flash(_("La maquette suit de nouveau la forme automatique. Votre dessin reste dans l'historique."), "ok")
    return redirect(url_for("house_shape", project_id=project_id))


def atelier_restore(project_id, vid):
    p = _load(project_id)
    if not _can_edit():
        abort(403)
    db = M.get_db()
    v = db.execute("SELECT data FROM m3d_versions WHERE id = ? AND project_id = ?", (vid, project_id)).fetchone()
    if not v:
        abort(404)
    data, err = clean(json.loads(v["data"]))
    if err:
        abort(400)
    x0, z0, w, d, F, roof = extent(data)
    db.execute("UPDATE projects SET m3d_custom = ?, levels = ?, dim_w = ?, dim_d = ?, roof = ?, shape_source = 'atelier' WHERE id = ?",
               (json.dumps(data, separators=(",", ":")), F - 1, max(w, d), min(w, d), roof, project_id))
    after = started(db, project_id) and bool(_col(p, "m3d_ref"))
    db.execute("INSERT INTO m3d_versions (project_id, data, kind, after_start, by_user, created_at) VALUES (?,?,?,?,?,?)",
               (project_id, json.dumps(data, separators=(",", ":")), "restore", 1 if after else 0, M.current_user()["id"], _now()))
    M.log(project_id, L("Maquette : retour à une version précédente"))
    db.commit()
    flash(_("Version reprise."), "ok")
    return redirect(url_for("atelier_page", project_id=project_id))


def atelier_calque(project_id):
    p = _load(project_id)
    if not _can_edit():
        abort(403)
    f = request.files.get("image")
    raw = f.read(MAX_BYTES + 1) if f else b""
    if not raw or len(raw) > MAX_BYTES:
        return jsonify(ok=False, error=_("Image absente ou trop lourde (15 Mo maximum).")), 400
    img = None
    if raw[:5] == b"%PDF-":                  # plan de l'architecte en PDF : on prend la page choisie (la première par défaut)
        try:
            img = PX.pdf_page_to_image(raw, page=max(0, (M.to_int(request.form.get("page"), 1) or 1) - 1))
        except Exception:
            M.app.logger.warning("plan PDF illisible pour le calque")
            img = None
        if img is None:
            return jsonify(ok=False, error=_("Ce PDF n'a pas pu être lu. Envoyez une capture du plan (JPEG ou PNG).")), 400
    else:
        try:
            img = Image.open(io.BytesIO(raw))
            img.load()
        except (UnidentifiedImageError, OSError, ValueError):
            return jsonify(ok=False, error=_("Envoyez le plan en PDF, ou une photo ou une capture (JPEG ou PNG).")), 400
    name = M.save_image(img, CALQUE_DIR, max_side=2400, prefix=f"calque{project_id}_")
    old = _col(p, "calque_image")
    w, h = Image.open(os.path.join(CALQUE_DIR, name)).size
    db = M.get_db()
    hm = M.M3D.house_model(p) or {}
    scale = round(max(hm.get("w") or 12, 6) * 1.2 / max(w, 1), 5)        # première mise à l'échelle : le plan couvre la maison
    db.execute("UPDATE projects SET calque_image = ?, calque = ? WHERE id = ?",
               (name, json.dumps({"scale": scale, "x": -1, "z": -1, "rot": 0, "alpha": 0.5}), project_id))
    db.commit()
    if old and old != name:
        try:
            os.remove(os.path.join(CALQUE_DIR, os.path.basename(old)))
        except OSError:
            pass
    p = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    return jsonify(ok=True, calque=calque_of(p), size=[w, h])


def atelier_calque_remove(project_id):
    p = _load(project_id)
    if not _can_edit():
        abort(403)
    old = _col(p, "calque_image")
    db = M.get_db()
    db.execute("UPDATE projects SET calque_image = NULL, calque = NULL WHERE id = ?", (project_id,))
    db.commit()
    if old:
        try:
            os.remove(os.path.join(CALQUE_DIR, os.path.basename(old)))
        except OSError:
            pass
    return jsonify(ok=True)


def atelier_calque_file(project_id):
    p = _load(project_id)
    if not _col(p, "calque_image"):
        abort(404)
    resp = M.send_user_file(CALQUE_DIR, p["calque_image"])
    resp.headers["Cache-Control"] = "private, max-age=604800"
    return resp


def auto_custom(hm):
    """Même point de départ que l'atelier (maison3d.js, autoCustom) : les ailes et fenêtres de la maquette automatique."""
    W, D, F, sh = float(hm.get("w") or 10), float(hm.get("d") or 8), int(hm.get("floors") or 1), hm.get("shape") or "rect"
    if sh == "L":
        dm = max(4, D * 0.55)
        wings = [{"x": 0, "z": D - dm, "w": W, "d": dm, "main": 1}, {"x": 0, "z": 0, "w": max(3.5, W * 0.42), "d": D - dm}]
    elif sh == "U":
        du, ww = max(4, D * 0.5), max(3.2, W * 0.3)
        wings = [{"x": 0, "z": D - du, "w": W, "d": du, "main": 1}, {"x": 0, "z": 0, "w": ww, "d": D - du}, {"x": W - ww, "z": 0, "w": ww, "d": D - du}]
    else:
        wings = [{"x": 0, "z": 0, "w": W, "d": D, "main": 1}]
    blocks, ops = [], []
    for i, g in enumerate(wings):
        bid = f"b{i + 1}"
        blocks.append({"id": bid, "x": round(g["x"], 2), "z": round(g["z"], 2), "w": round(g["w"], 2), "d": round(g["d"], 2), "f0": 0, "nf": F,
                       "roof": hm.get("roof") if hm.get("roof") in ROOFS else "tole", "kind": "maison"})
        for side, ln, main in (("s", g["w"], g.get("main")), ("n", g["w"], False), ("e", g["d"], False), ("w", g["d"], False)):
            if (not g.get("main") and side == "n") or ln < 2.6:
                continue
            nwin = max(1, round(ln / 3.2))
            sg = ln / nwin
            wd = min(1.6, sg * 0.5)
            for f in range(F):
                for k in range(nwin):
                    door = bool(main) and f == 0 and k == nwin // 2
                    ops.append({"b": bid, "side": side, "f": f, "u": round((k + 0.5) * sg, 2), "w": 1.0 if door else round(wd, 2),
                                "k": "porte" if door else "fen"})
    return {"v": 1, "blocks": blocks, "openings": ops}


def _export_data(p):
    data = custom_of(p)
    if data:
        return data
    hm = M.M3D.house_model(p)
    if not hm or hm.get("type") == "route":
        abort(404)
    return auto_custom(hm)


def _slug(p):
    import re as _re
    import unicodedata
    s = unicodedata.normalize("NFKD", p["name"] or "maquette").encode("ascii", "ignore").decode()
    return (_re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower() or "maquette")[:50]


def atelier_export(project_id, fmt):
    """Fichiers pour l'architecte : plan DXF, maquette IFC, PDF « Programme de la maison », ou les trois en ZIP."""
    from flask import Response
    p = _load(project_id)
    if fmt not in ("dxf", "ifc", "pdf", "zip"):
        abort(404)
    data = _export_data(p)
    fh = float(_col(p, "floor_h", 0) or 3.0)
    meta = {"project": p["name"], "address": _col(p, "address", ""), "fh": fh, "filename": f"{_slug(p)}.ifc"}
    view = None
    if request.method == "POST":                   # vue 3D envoyée par l'atelier, pour la couverture du PDF
        raw = request.form.get("view") or ""
        if raw.startswith("data:image/png;base64,") and len(raw) < 6_000_000:
            import base64
            try:
                view = io.BytesIO(base64.b64decode(raw.split(",", 1)[1]))
                Image.open(view).verify()
                view.seek(0)
            except Exception:
                view = None
    goal = None
    if _col(p, "goal_image") and hasattr(M, "IMAGEP"):
        gp = os.path.join(M.IMAGEP.GOAL_DIR, os.path.basename(p["goal_image"]))
        goal = gp if os.path.exists(gp) else None
    slug = _slug(p)
    if fmt == "dxf":
        body, mime, name = PX.to_dxf(data, meta), "application/dxf", f"{slug}-plans.dxf"
    elif fmt == "ifc":
        body, mime, name = PX.to_ifc(data, meta), "application/x-step", f"{slug}-maquette.ifc"
    elif fmt == "pdf":
        body, mime, name = PX.to_pdf(data, meta, goal, view), "application/pdf", f"{slug}-programme.pdf"
    else:
        import zipfile
        zb = io.BytesIO()
        with zipfile.ZipFile(zb, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{slug}-plans.dxf", PX.to_dxf(data, meta))
            z.writestr(f"{slug}-maquette.ifc", PX.to_ifc(data, meta))
            z.writestr(f"{slug}-programme.pdf", PX.to_pdf(data, meta, goal, view))
            z.writestr("LISEZ-MOI.txt", ("Dossier pour l'architecte, exporté de Fondarox le " + datetime.now().strftime("%d/%m/%Y") + ".\r\n\r\n"
                       "- " + slug + "-plans.dxf : plan coté de chaque niveau (AutoCAD, BricsCAD, LibreCAD...), un calque par niveau, en mètres.\r\n"
                       "- " + slug + "-maquette.ifc : maquette 3D au format IFC4 (Revit, ArchiCAD, BIMvision, SketchUp avec l'extension IFC...).\r\n"
                       "- " + slug + "-programme.pdf : résumé, plans cotés et liste des ouvertures, lisible par tous.\r\n\r\n"
                       + PX.DISCLAIMER + "\r\n\r\nQuand vos plans sont faits, renvoyez la maquette en IFC : Fondarox l'importe et suit le chantier dessus.\r\n").encode("utf-8"))
        body, mime, name = zb.getvalue(), "application/zip", f"{slug}-dossier-architecte.zip"
    M.log(project_id, L("Maquette exportée pour l'architecte (%(f)s)", f=fmt.upper()))
    M.get_db().commit()
    return Response(body, mimetype=mime, headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


def init(module):
    global M, CALQUE_DIR
    M = module
    app = M.app
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    M.SCHEMA += SCHEMA
    CALQUE_DIR = os.path.join(M.UPLOAD_DIR, "calque")
    os.makedirs(CALQUE_DIR, exist_ok=True)
    lr = M.login_required
    app.add_url_rule("/chantiers/<int:project_id>/atelier", "atelier_page", lr(atelier_page))
    app.add_url_rule("/chantiers/<int:project_id>/atelier/enregistrer", "atelier_save", lr(atelier_save), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/atelier/valider", "atelier_validate", lr(atelier_validate), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/atelier/forme-automatique", "atelier_reset", lr(atelier_reset), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/atelier/versions/<int:vid>", "atelier_restore", lr(atelier_restore), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/atelier/calque", "atelier_calque", lr(atelier_calque), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/atelier/calque/retirer", "atelier_calque_remove", lr(atelier_calque_remove), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/atelier/calque/fichier", "atelier_calque_file", lr(atelier_calque_file))
    app.add_url_rule("/chantiers/<int:project_id>/atelier/export.<fmt>", "atelier_export", lr(atelier_export), methods=["GET", "POST"])
    orig = M.M3D.house_model

    def house_model(p, steps=None):
        return apply_to_model(orig(p, steps), p)
    M.M3D.house_model = house_model
    M.house_model = house_model
    app.jinja_env.globals["house_model"] = house_model
