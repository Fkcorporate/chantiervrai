"""Image du projet : le rendu de la maison finie, l'objectif du chantier.

- Elle s'affiche à côté de la maquette 3D, et en couverture tant qu'aucune photo n'est vérifiée.
- « Aujourd'hui / Demain » : un curseur glisse entre la vraie photo du chantier et l'image du projet.
- Avancement lu sur photo : l'IA dit quelle étape semble atteinte et quelles parties se voient faites ;
  la maquette 3D peut alors montrer « vu sur la photo » à côté de « validé sur photos ».
  C'est une estimation : seules les preuves vérifiées de chaque étape font avancer le chantier et les paiements.
- Quand l'IA est active, l'image du projet est aussi lue comme une photo de façade (niveaux, toit, style, couleurs) :
  le propriétaire peut reprendre ces valeurs dans la maquette d'un geste.
"""
import io
import json
import os
from datetime import datetime, timezone

from flask import abort, flash, g, redirect, render_template, request, url_for
from PIL import Image, UnidentifiedImageError

M = None
MIGRATIONS = {"projects": [("goal_image", "TEXT"), ("goal_at", "TEXT"), ("goal_read", "TEXT")]}
SCHEMA = """
CREATE TABLE IF NOT EXISTS photo_reads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    proof_id INTEGER NOT NULL REFERENCES proofs(id) ON DELETE CASCADE,
    step TEXT,
    done TEXT,
    cur TEXT,
    conf REAL,
    note TEXT,
    by_user INTEGER,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_photo_reads_project ON photo_reads(project_id, id);
"""
MAX_BYTES = 15 * 1024 * 1024
GOAL_DIR = None
READ_ROLES = ("owner", "chef", "inspecteur", "admin")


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


def _day(iso):
    s = str(iso or "")
    return f"{s[8:10]}/{s[5:7]}" if len(s) >= 10 else s


# --------------------------------------------------------------------------
# Lectures
def goal_of(p):
    """L'image du projet d'un chantier, pour les gabarits : {url, page, at} ou None."""
    if not _col(p, "goal_image"):
        return None
    return {"url": url_for("goal_image_file", project_id=p["id"], v=str(_col(p, "goal_at", ""))[:19].replace(":", "")),
            "page": url_for("today_tomorrow", project_id=p["id"]), "at": _col(p, "goal_at")}


def goal_read(p):
    try:
        r = json.loads(_col(p, "goal_read") or "null")
        return r if isinstance(r, dict) else None
    except (TypeError, ValueError):
        return None


def _read_row(r):
    if not r:
        return None
    def lst(v):
        try:
            x = json.loads(v or "[]")
            return x if isinstance(x, list) else []
        except (TypeError, ValueError):
            return []
    return {"id": r["id"], "proof_id": r["proof_id"], "step": r["step"] or "", "done": lst(r["done"]), "cur": lst(r["cur"]),
            "conf": r["conf"] or 0, "note": r["note"] or "", "at": r["created_at"]}


def latest_read(db, pid, proof_id=None):
    if proof_id:
        r = db.execute("SELECT * FROM photo_reads WHERE project_id = ? AND proof_id = ? ORDER BY id DESC LIMIT 1", (pid, proof_id)).fetchone()
    else:
        r = db.execute("SELECT * FROM photo_reads WHERE project_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
    return _read_row(r)


def photos(db, pid, n=10):
    """Les dernières photos vérifiées du chantier (pas les vidéos)."""
    return db.execute("SELECT id, step_id, created_at, ai_step FROM proofs WHERE project_id = ? AND ok = 1 AND "
                      "(kind IS NULL OR kind != 'video') ORDER BY id DESC LIMIT ?", (pid, n)).fetchall()


def verdict(db, pid, step_name):
    """Compare l'étape vue sur la photo avec l'étape en cours du chantier : 'ok', 'avance', 'retard' ou None."""
    if not step_name:
        return None
    rows = db.execute("SELECT name, status FROM steps WHERE project_id = ? ORDER BY position", (pid,)).fetchall()
    names = [M.I18N.render(r["name"], "fr") for r in rows]
    if step_name not in names:
        return None
    seen = names.index(step_name)
    cur = next((i for i, r in enumerate(rows) if r["status"] not in ("paye", "valide", "termine")), len(rows) - 1)
    if seen == cur:
        return {"k": "ok", "seen": rows[seen]["name"], "cur": rows[cur]["name"]}
    return {"k": "avance" if seen > cur else "retard", "seen": rows[seen]["name"], "cur": rows[cur]["name"]}


# --------------------------------------------------------------------------
# Maquette 3D : l'objectif et la dernière lecture de photo
def _decorate(model, p):
    if not model or model.get("type") == "route":
        return model
    try:
        gl = goal_of(p)
        if gl:
            model["goal"] = gl
        rd = latest_read(M.get_db(), p["id"])
        if rd and (rd["done"] or rd["cur"]):
            model["photo"] = {"done": rd["done"], "cur": rd["cur"], "step": rd["step"], "day": _day(rd["at"]),
                              "u": url_for("today_tomorrow", project_id=p["id"], photo=rd["proof_id"])}
    except Exception:
        M.app.logger.exception("image du projet sur la maquette")
    return model


# --------------------------------------------------------------------------
# Pages
def _can_edit():
    return M.M3D.can_shape(g.get("project_role")) if hasattr(M, "M3D") else g.get("project_role") in ("owner", "chef")


def _load(pid):
    return M.load_project(pid, roles=("owner", "chef", "intervenant", "inspecteur", "admin"))


def goal_image_file(project_id):
    p = _load(project_id)
    if not _col(p, "goal_image"):
        abort(404)
    resp = M.send_user_file(GOAL_DIR, p["goal_image"])
    resp.headers["Cache-Control"] = "private, max-age=604800"
    return resp


def _back(pid):
    nxt = request.form.get("next") or ""
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("today_tomorrow", project_id=pid))


def goal_upload(project_id):
    p = _load(project_id)
    if not _can_edit():
        abort(403)
    f = request.files.get("image")
    if not f or not f.filename:
        flash(_("Choisissez l'image du projet (JPEG, PNG ou PDF)."), "err")
        return _back(project_id)
    raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        flash(_("Image trop lourde (15 Mo maximum)."), "err")
        return _back(project_id)
    if raw[:5] == b"%PDF-":
        # Vue de l'architecte en PDF : on prend la première page comme image du projet
        try:
            from services import plan_export
            img = plan_export.pdf_page_to_image(raw, 0, max_side=2000)
        except Exception:
            img = None
        if img is None:
            flash(_("Ce PDF ne se lit pas. Envoyez la vue de la maison en JPEG, en PNG ou en PDF d'une page."), "err")
            return _back(project_id)
        buf = io.BytesIO(); img.save(buf, "JPEG", quality=90); raw = buf.getvalue()
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except (UnidentifiedImageError, OSError, ValueError):
        flash(_("Ce fichier n'est pas une image lisible. Envoyez un JPEG, un PNG ou un PDF."), "err")
        return _back(project_id)
    name = M.save_image(img, GOAL_DIR, max_side=2000, prefix=f"goal{project_id}_")
    old = _col(p, "goal_image")
    read = None
    if M.VISION.ai_enabled():
        try:
            read = M.VISION.read_facade(raw)
        except Exception:
            M.app.logger.exception("lecture de l'image du projet")
    db = M.get_db()
    db.execute("UPDATE projects SET goal_image = ?, goal_at = ?, goal_read = ? WHERE id = ?",
               (name, _now(), json.dumps(read, ensure_ascii=False) if read else None, project_id))
    M.log(project_id, L("Image du projet ajoutée : l'objectif du chantier"))
    db.commit()
    if old and old != name:
        try:
            os.remove(os.path.join(GOAL_DIR, os.path.basename(old)))
        except OSError:
            pass
    flash(_("Image du projet enregistrée : elle s'affiche maintenant à côté de la maquette et du chantier."), "ok")
    return _back(project_id)


def goal_remove(project_id):
    p = _load(project_id)
    if not _can_edit():
        abort(403)
    old = _col(p, "goal_image")
    db = M.get_db()
    db.execute("UPDATE projects SET goal_image = NULL, goal_at = NULL, goal_read = NULL WHERE id = ?", (project_id,))
    M.log(project_id, L("Image du projet retirée"))
    db.commit()
    if old:
        try:
            os.remove(os.path.join(GOAL_DIR, os.path.basename(old)))
        except OSError:
            pass
    flash(_("Image du projet retirée."), "ok")
    return redirect(url_for("project", project_id=project_id))


def goal_apply(project_id):
    """Reprend dans la maquette 3D ce que l'IA a lu sur l'image du projet : style, niveaux, toit, forme, couleurs."""
    p = _load(project_id)
    if not _can_edit():
        abort(403)
    r = goal_read(p)
    if not r:
        abort(400)
    f = {k: _col(p, k) for k in ("dim_w", "dim_d", "floor_h", "orient", "fp_lat", "fp_lng")}   # les cotes déjà saisies restent
    f.update({"shape": r.get("shape") or _col(p, "shape", "rect"), "levels": max(0, int(r.get("levels") or 1) - 1),
              "roof": r.get("roof"), "m3d_style": r.get("style") or "classique",
              "wall_color": r.get("wall_color") or "", "roof_color": r.get("roof_color") or "", "accent_color": r.get("accent_color") or ""})
    db = M.get_db()
    M.M3D.save_shape(db, project_id, f, "photo_ia")
    M.log(project_id, L("Maquette 3D reprise de l'image du projet"))
    db.commit()
    flash(_("La maquette 3D reprend maintenant l'image du projet. Vérifiez les cotes dans « Forme »."), "ok")
    return redirect(url_for("project", project_id=project_id) + "#m3d")


def read_progress(project_id, proof_id):
    """L'IA lit l'avancement sur une photo vérifiée du chantier. Rien ne change dans les étapes ni les paiements."""
    p = _load(project_id)
    if g.get("project_role") not in READ_ROLES:
        abort(403)
    db = M.get_db()
    pr = db.execute("SELECT * FROM proofs WHERE id = ? AND project_id = ? AND ok = 1", (proof_id, project_id)).fetchone()
    if pr is None or (pr["kind"] == "video" and not pr["thumb"]):
        abort(404)
    back = url_for("today_tomorrow", project_id=project_id, photo=proof_id) + "#adn-read"
    if not M.VISION.ai_enabled():
        flash(_("La lecture des photos par l'IA n'est pas activée sur ce serveur."), "err")
        return redirect(back)
    hm = M.M3D.house_model(p)
    if not hm or hm.get("type") == "route":
        flash(_("La lecture de l'avancement sur photo est prévue pour les bâtiments."), "err")
        return redirect(back)
    floors = hm["floors"]
    keys = [k for k in M.M3D.part_options(floors) if (k != "piscine" or hm.get("pool")) and (k != "cloture" or hm.get("fence"))]
    parts = [(k, M.I18N.render(M.M3D.part_label(k), "fr") if hasattr(M.I18N, "render") else M.M3D.part_label(k)) for k in keys]
    steps = [M.I18N.render(s["name"], "fr") for s in db.execute("SELECT name FROM steps WHERE project_id = ? ORDER BY position", (project_id,))]
    try:
        img = Image.open(os.path.join(M.UPLOAD_DIR, pr["filename"] if pr["kind"] != "video" else pr["thumb"]))
        goal = Image.open(os.path.join(GOAL_DIR, p["goal_image"])) if _col(p, "goal_image") else None
        r = M.VISION.read_progress(img, goal, steps, parts)
    except Exception:
        M.app.logger.exception("lecture de l'avancement sur photo")
        flash(_("La photo n'a pas pu être lue. Réessayez plus tard, ou choisissez une photo plus large du bâtiment."), "err")
        return redirect(back)
    db.execute("INSERT INTO photo_reads (project_id, proof_id, step, done, cur, conf, note, by_user, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
               (project_id, proof_id, r["step"], json.dumps(r["done"]), json.dumps(r["cur"]), r["confidence"], r["description"],
                M.current_user()["id"], _now()))
    M.log(project_id, L("Avancement lu sur une photo par l'IA : %(e)s", e=r["step"] or "?"))
    db.commit()
    flash(_("Photo lue : l'estimation s'affiche ci-dessous et sur la maquette 3D."), "ok")
    return redirect(back)


def today_tomorrow(project_id):
    """Aujourd'hui / Demain : la vraie photo du chantier à côté de l'image du projet, et l'avancement lu sur la photo."""
    p = _load(project_id)
    db = M.get_db()
    p = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    pics = photos(db, project_id)
    sel = None
    want = M.to_int(request.args.get("photo"), None) if hasattr(M, "to_int") else None
    if want:
        sel = next((x for x in pics if x["id"] == want), None)
        if sel is None:
            row = db.execute("SELECT id, step_id, created_at, ai_step FROM proofs WHERE id = ? AND project_id = ? AND ok = 1 AND "
                             "(kind IS NULL OR kind != 'video')", (want, project_id)).fetchone()
            sel = row
    if sel is None and pics:
        sel = pics[0]
    rd = latest_read(db, project_id, sel["id"]) if sel else None
    vd = verdict(db, project_id, rd["step"]) if rd else None
    up_vd = verdict(db, project_id, sel["ai_step"]) if sel and sel["ai_step"] and not rd else None
    hm = M.M3D.house_model(p)
    labels = {k: M.M3D.part_label(k) for k in (rd["done"] + rd["cur"])} if rd else {}
    return render_template("aujourdhui_demain.html", p=p, goal=goal_of(p), gread=goal_read(p), pics=pics, sel=sel, rd=rd, vd=vd,
                           up_vd=up_vd, labels=labels, can_edit=_can_edit(), can_read=g.get("project_role") in READ_ROLES,
                           ai=M.VISION.ai_enabled(), building=bool(hm and hm.get("type") != "route"))


def init(module):
    global M, GOAL_DIR
    M = module
    app = M.app
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    M.SCHEMA += SCHEMA
    GOAL_DIR = os.path.join(M.UPLOAD_DIR, "objectif")
    os.makedirs(GOAL_DIR, exist_ok=True)
    lr = M.login_required
    app.add_url_rule("/chantiers/<int:project_id>/image-projet/fichier", "goal_image_file", lr(goal_image_file))
    app.add_url_rule("/chantiers/<int:project_id>/image-projet", "goal_upload", lr(goal_upload), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/image-projet/supprimer", "goal_remove", lr(goal_remove), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/image-projet/appliquer", "goal_apply", lr(goal_apply), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/aujourdhui-demain", "today_tomorrow", lr(today_tomorrow))
    app.add_url_rule("/chantiers/<int:project_id>/photos/<int:proof_id>/lire-avancement", "read_progress", lr(read_progress), methods=["POST"])
    orig = M.M3D.house_model

    def house_model(p, steps=None):
        return _decorate(orig(p, steps), p)
    M.M3D.house_model = house_model
    M.house_model = house_model
    app.jinja_env.globals["house_model"] = house_model
    app.jinja_env.globals["goal_of"] = goal_of
    app.jinja_env.globals["goal_card"] = lambda p: _card(p)


def _card(p):
    """Pour la carte de l'accueil du chantier : l'objectif, la dernière photo vérifiée, la dernière lecture."""
    db = M.get_db()
    gl = goal_of(p)
    pics = photos(db, p["id"], 1)
    rd = latest_read(db, p["id"])
    return {"goal": gl, "photo": pics[0] if pics else None, "read": rd, "vd": verdict(db, p["id"], rd["step"]) if rd else None,
            "can_edit": _can_edit()}


def demo(db, ago):
    """Démonstration : l'image du projet de la villa de Bingerville (un rendu dessiné par Fondarox, fictif),
    et l'avancement lu sur sa dernière photo vérifiée."""
    import shutil
    row = db.execute("SELECT p.id FROM projects p JOIN users u ON u.id = p.owner_id WHERE u.email = 'aminata@demo.fondarox.ci' "
                     "AND p.name = 'Villa R+1 à Bingerville'").fetchone()
    src = os.path.join(M.app.static_folder, "demo", "objectif-villa.jpg")
    if not row or not os.path.exists(src):
        return
    pid = row[0]
    name = f"goal{pid}_demo.jpg"
    shutil.copyfile(src, os.path.join(GOAL_DIR, name))
    read = {"shape": "rect", "length": None, "width": None, "levels": 2, "roof": "dalle", "style": "moderne",
            "wall_color": "#F3F2EE", "roof_color": None, "accent_color": "#4B505B", "floors": [], "note": ""}
    db.execute("UPDATE projects SET goal_image = ?, goal_at = ?, goal_read = ? WHERE id = ?", (name, ago(60), json.dumps(read), pid))
    pr = db.execute("SELECT id FROM proofs WHERE project_id = ? AND ok = 1 AND (kind IS NULL OR kind != 'video') ORDER BY id DESC LIMIT 1",
                    (pid,)).fetchone()
    if pr:
        own = db.execute("SELECT owner_id FROM projects WHERE id = ?", (pid,)).fetchone()[0]
        db.execute("INSERT INTO photo_reads (project_id, proof_id, step, done, cur, conf, note, by_user, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                   (pid, pr[0], "Dalle basse", json.dumps(["site", "fond", "soub"]), json.dumps(["dalle0"]), 0.78,
                    "Les fondations et le soubassement sont faits. La dalle basse est coulée sur la moitié du bâtiment ; "
                    "il reste l'autre moitié avant de monter les murs du rez-de-chaussée.", own, ago(1)))
