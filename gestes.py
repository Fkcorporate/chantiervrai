"""Gestes : entourer un défaut sur la photo, approuver d'un double toucher, faire défiler le chantier jour après jour.

- Entourer le défaut : dans la visionneuse, le propriétaire dessine sur la photo et écrit un mot. L'image annotée est gardée,
  la photo est contestée (mêmes règles : 48 h, étape pas encore payée) et le chef reçoit l'image pour refaire.
- Double toucher : la visionneuse approuve la photo (même route que la pile « À décider »).
- Jour après jour : une page où l'on fait glisser le doigt sur une frise et la photo du même endroit défile.
"""
import io
import json
import os
import secrets

from flask import abort, g, jsonify, render_template, request, url_for

M = None
_ = None
SCHEMA = """
CREATE TABLE IF NOT EXISTS proof_marks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proof_id INTEGER NOT NULL REFERENCES proofs(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    filename TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL
);
"""
MAX_MARK = 6 * 1024 * 1024


def mark_dir():
    d = os.path.join(M.UPLOAD_DIR, "annotations")
    os.makedirs(d, exist_ok=True)
    return d


def annotate(proof_id):
    """POST : image annotée (JPEG ou PNG) + mot. Conteste la photo et prévient le chef."""
    db = M.get_db()
    pr = db.execute("SELECT * FROM proofs WHERE id = ?", (proof_id,)).fetchone()
    if not pr:
        abort(404)
    p = M.load_project(pr["project_id"], roles=("owner",))
    st = db.execute("SELECT * FROM steps WHERE id = ?", (pr["step_id"],)).fetchone()
    if pr["contested_at"]:
        return jsonify(ok=False, error=_("Cette photo est déjà contestée.")), 409
    if not M.CONTEST.open_window(pr["created_at"]) or (st and st["status"] in ("paye", "versement")):
        return jsonify(ok=False, error=_("Le délai de 48 h est passé : la photo est acceptée. Écrivez au chef ou ouvrez un litige si besoin.")), 409
    fl = request.files.get("image")
    note = (request.form.get("note") or "").strip()[:200]
    if not fl:
        return jsonify(ok=False, error=_("Dessinez sur la photo pour montrer le défaut.")), 400
    raw = fl.read(MAX_MARK + 1)
    if len(raw) > MAX_MARK:
        return jsonify(ok=False, error=_("Image trop lourde.")), 413
    try:
        im = M.Image.open(io.BytesIO(raw)).convert("RGB")
        im.thumbnail((1800, 1800))
    except (OSError, ValueError):
        return jsonify(ok=False, error=_("Image illisible.")), 400
    name = f"m{proof_id}_{secrets.token_hex(8)}.jpg"
    im.save(os.path.join(mark_dir(), name), "JPEG", quality=84)
    me = M.current_user()
    why = _("Défaut entouré sur la photo") + (f" : {note}" if note else "")
    db.execute("INSERT INTO proof_marks (proof_id, user_id, filename, note, created_at) VALUES (?,?,?,?,?)",
               (proof_id, me["id"], name, note, M.now_iso()))
    mid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    db.execute("UPDATE proofs SET contested_at = ?, contest_reason = ?, contested_by = ? WHERE id = ?", (M.now_iso(), why, me["id"], proof_id))
    M.log(p["id"], M.L("Défaut signalé sur une photo par %(n)s : %(r)s", n=me["name"], r=note or "—"), db)
    M.notify(p["id"], M.chef_ids(p), M.L("Défaut signalé sur une photo"),
             M.L("Le propriétaire a entouré un défaut sur une photo de « %(s)s »%(r)s. Corrigez et refaites la photo.",
                 s=st["name"] if st else "", r=(" : " + note) if note else ""),
             url_for("step_page", project_id=p["id"], step_id=pr["step_id"]), important=True, db=db)
    db.commit()
    return jsonify(ok=True, mark=url_for("proof_mark", mark_id=mid), msg=_("Défaut envoyé au chef : il doit corriger et refaire la photo."))


def mark_file(mark_id):
    db = M.get_db()
    r = db.execute("SELECT pm.*, pr.project_id FROM proof_marks pm JOIN proofs pr ON pr.id = pm.proof_id WHERE pm.id = ?", (mark_id,)).fetchone()
    if not r:
        abort(404)
    M.load_project(r["project_id"], roles=("owner", "chef", "inspecteur", "admin", "intervenant"))
    return M.send_user_file(mark_dir(), r["filename"])


def last_mark(proof_id):
    r = M.get_db().execute("SELECT id, note FROM proof_marks WHERE proof_id = ? ORDER BY id DESC LIMIT 1", (proof_id,)).fetchone()
    return r


# ------------------------------------------------------------------ jour après jour
def timeline(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "inspecteur", "admin", "intervenant"))
    db = M.get_db()
    sid = request.args.get("etape", type=int)
    steps = db.execute("SELECT s.id, s.name, COUNT(pr.id) AS n FROM steps s JOIN proofs pr ON pr.step_id = s.id AND pr.ok = 1 "
                       "AND (pr.kind IS NULL OR pr.kind = 'photo') WHERE s.project_id = ? GROUP BY s.id ORDER BY s.position", (project_id,)).fetchall()
    q = ("SELECT pr.id, pr.created_at, pr.photo_taken, pr.shot, s.name AS step FROM proofs pr JOIN steps s ON s.id = pr.step_id "
         "WHERE pr.project_id = ? AND pr.ok = 1 AND (pr.kind IS NULL OR pr.kind = 'photo')")
    args = [project_id]
    if sid:
        q += " AND pr.step_id = ?"
        args.append(sid)
    rows = db.execute(q + " ORDER BY COALESCE(pr.photo_taken, pr.created_at), pr.id LIMIT 400", args).fetchall()
    first = rows[0]["created_at"] if rows else None
    frames = []
    for r in rows:
        at = r["photo_taken"] or r["created_at"]
        day = None
        try:
            from datetime import datetime
            day = (datetime.fromisoformat(at[:19]) - datetime.fromisoformat(first[:19])).days + 1
        except (TypeError, ValueError):
            pass
        frames.append({"id": r["id"], "src": url_for("proof_photo", proof_id=r["id"]), "th": url_for("proof_thumb", proof_id=r["id"]),
                       "d": M.format_d(at), "t": M.format_dt_short(at), "step": r["step"], "day": day})
    return render_template("defiler.html", p=p, frames=frames, steps=steps, sid=sid)


def _trust_plus(orig):
    """La fiche de la photo dans la visionneuse : approuver d'un double toucher, entourer un défaut, voir le défaut entouré."""
    def wrapped(pr_id):
        raw = orig(pr_id)
        if '"contest' not in raw:          # ni contestable ni contestée : rien à ajouter (la plupart des photos)
            return raw
        try:
            out = json.loads(raw)
        except ValueError:
            return raw
        try:
            db = M.get_db()
            cache = g.setdefault("_trustp", {})
            if pr_id not in cache:               # une requête par chantier et par page, pas une par photo
                pj = db.execute("SELECT project_id FROM proofs WHERE id = ?", (pr_id,)).fetchone()
                if pj is not None:
                    for x in db.execute("SELECT id, created_at, contested_at, owner_ok_at FROM proofs WHERE project_id = ?", (pj[0],)):
                        cache[x["id"]] = x
            r = cache.get(pr_id)
            if r is not None:
                if r["contested_at"]:
                    mk = last_mark(pr_id)
                    if mk:
                        out["mark"] = url_for("proof_mark", mark_id=mk["id"])
                elif out.get("contest"):           # propriétaire, fenêtre de 48 h ouverte
                    out["mark_to"] = url_for("annotate_photo", proof_id=pr_id)
                    if r["owner_ok_at"]:
                        out["okd"] = True
                    else:
                        out["ok_url"] = url_for("decide_photo_ok", proof_id=pr_id)
        except Exception:
            pass
        return json.dumps(out, ensure_ascii=False)
    return wrapped


def init(module):
    global M, _
    M = module
    _ = M._
    M.SCHEMA += SCHEMA
    app = M.app
    app.add_url_rule("/preuves/<int:proof_id>/annoter", "annotate_photo", M.login_required(annotate), methods=["POST"])
    app.add_url_rule("/annotations/<int:mark_id>", "proof_mark", M.login_required(mark_file))
    app.add_url_rule("/chantiers/<int:project_id>/jour-apres-jour", "timeline_page", M.login_required(timeline))
    app.jinja_env.globals["proof_trust"] = _trust_plus(app.jinja_env.globals["proof_trust"])
    app.jinja_env.globals["proof_mark_of"] = last_mark
