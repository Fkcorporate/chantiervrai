"""Le propriétaire garde la main sans tout approuver.

- Les étapes : approbation obligatoire, comme avant (c'est là que part l'argent).
- Les photos et les objectifs du jour : acceptés d'office. Pendant 48 h, le propriétaire peut les contester en un geste,
  avec un motif ; le chef est prévenu, la photo ou l'objectif porte la mention « Contesté », et l'avis avant paiement
  le rappelle. Passé 48 h, ils sont « acceptés automatiquement ».
- Photo obligatoire : un objectif de travaux déclaré fait ou fait en partie, ou une sous-étape qui avance, doit être
  prouvé par une photo vérifiée du jour (les objectifs sans rien à photographier, comme « commander » ou « réunion »,
  en sont dispensés).
"""
import re
from datetime import datetime, timedelta, timezone

from flask import abort, flash, g, redirect, render_template, request, url_for

M = None
_ = None
WINDOW_H = 48
MIGRATIONS = {"proofs": [("contested_at", "TEXT"), ("contest_reason", "TEXT"), ("contested_by", "INTEGER")],
              "daily_goals": [("contested_at", "TEXT"), ("contest_reason", "TEXT"), ("contested_by", "INTEGER")]}
# Objectifs sans rien à photographier : commandes, rendez-vous, démarches
NO_PHOTO = re.compile(r"\b(command|réunion|reunion|rendez|rdv|appel|téléphon|telephon|payer|paiement|devis|facture|démarche|demarche|"
                      r"administratif|permis|mairie|banque|réserver|reserver|organiser|planifier)", re.I)


def enforce():
    return M.app.config.get("PROOF_ENFORCE", not M.app.config.get("TESTING"))


def needs_photo(label):
    return not NO_PHOTO.search(label or "")


def _age_h(iso):
    try:
        t = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - t).total_seconds() / 3600


def open_window(iso):
    a = _age_h(iso)
    return a is not None and a < WINDOW_H


def state(iso, contested_at):
    """'contestee', 'ouverte' (contestable encore), 'acceptee' (acceptée d'office)."""
    if contested_at:
        return "contestee"
    return "ouverte" if open_window(iso) else "acceptee"


def photos_today(d, project_id, step_id=None):
    day = datetime.now(timezone.utc).date().isoformat()
    q = "SELECT id, step_id FROM proofs WHERE project_id = ? AND ok = 1 AND substr(created_at, 1, 10) = ?"
    args = [project_id, day]
    if step_id:
        q += " AND step_id = ?"
        args.append(step_id)
    return d.execute(q + " ORDER BY id DESC", args).fetchall()


def contested_count(step_id):
    return M.get_db().execute("SELECT COUNT(*) FROM proofs WHERE step_id = ? AND ok = 1 AND contested_at IS NOT NULL",
                              (step_id,)).fetchone()[0]


# ------------------------------------------------------------------ contester une photo
def contest_photo(proof_id):
    db = M.get_db()
    pr = db.execute("SELECT * FROM proofs WHERE id = ?", (proof_id,)).fetchone()
    if not pr:
        abort(404)
    p = M.load_project(pr["project_id"], roles=("owner", "chef", "inspecteur", "admin", "intervenant"))
    owner = g.project_role == "owner"
    st = db.execute("SELECT * FROM steps WHERE id = ?", (pr["step_id"],)).fetchone()
    if request.method == "POST":
        if not owner:
            abort(403)
        if pr["contested_at"]:
            flash(_("Cette photo est déjà contestée."), "error")
        elif not open_window(pr["created_at"]) or (st and st["status"] in ("paye", "versement")):
            flash(_("Le délai de 48 h est passé : la photo est acceptée. Écrivez au chef ou ouvrez un litige si besoin."), "error")
        else:
            why = (request.form.get("reason") or "").strip()[:300]
            if not why:
                flash(_("Dites ce qui ne va pas : le chef pourra refaire la photo."), "error")
                return redirect(url_for("contest_photo", proof_id=proof_id))
            me = M.current_user()
            db.execute("UPDATE proofs SET contested_at = ?, contest_reason = ?, contested_by = ? WHERE id = ?", (M.now_iso(), why, me["id"], proof_id))
            M.log(p["id"], M.L("Photo contestée par %(n)s : %(r)s", n=me["name"], r=why), db)
            M.notify(p["id"], M.chef_ids(p), M.L("Photo contestée"),
                     M.L("Le propriétaire conteste une photo de « %(s)s » : %(r)s. Refaites-la.", s=st["name"] if st else "", r=why),
                     url_for("step_page", project_id=p["id"], step_id=pr["step_id"]), important=True, db=db)
            db.commit()
            flash(_("Photo contestée. Le chef est prévenu et doit la refaire."), "ok")
        return redirect(url_for("step_page", project_id=p["id"], step_id=pr["step_id"]))
    return render_template("contester.html", p=p, pr=pr, st=st, owner=owner, kind="photo",
                           state=state(pr["created_at"], pr["contested_at"]))


# ------------------------------------------------------------------ contester un objectif du jour
def contest_goal(project_id, goal_id):
    p = M.load_project(project_id, roles=("owner",))
    db = M.get_db()
    gl = db.execute("SELECT * FROM daily_goals WHERE id = ? AND project_id = ?", (goal_id, project_id)).fetchone()
    if not gl or not gl["closed_at"]:
        abort(404)
    back = redirect(url_for("daily_goals", project_id=project_id, jour=gl["day"]))
    if gl["contested_at"]:
        flash(_("Cet objectif est déjà contesté."), "error")
        return back
    if not open_window(gl["closed_at"]):
        flash(_("Le délai de 48 h est passé : l'objectif est accepté."), "error")
        return back
    why = (request.form.get("reason") or "").strip()[:300]
    if not why:
        flash(_("Dites ce qui ne va pas : le chef pourra corriger."), "error")
        return back
    me = M.current_user()
    db.execute("UPDATE daily_goals SET contested_at = ?, contest_reason = ?, contested_by = ? WHERE id = ?", (M.now_iso(), why, me["id"], goal_id))
    M.log(project_id, M.L("Objectif contesté par %(n)s : %(l)s", n=me["name"], l=gl["label"]), db)
    M.notify(project_id, M.chef_ids(p), M.L("Objectif contesté"),
             M.L("Le propriétaire conteste « %(l)s » : %(r)s", l=gl["label"], r=why), url_for("daily_goals", project_id=project_id, jour=gl["day"]),
             important=True, db=db)
    db.commit()
    flash(_("Objectif contesté. Le chef est prévenu."), "ok")
    return back


# ------------------------------------------------------------------ photo obligatoire
def _wrap_goals(view):
    """Clore la journée : un objectif de travaux fait ou fait en partie doit être prouvé par une photo vérifiée du jour.
    Si le chef n'en a pas choisi mais en a pris une aujourd'hui, la plus récente (de l'étape, sinon du chantier) est jointe."""
    def wrapped(project_id):
        if request.method == "POST" and request.form.get("action") == "close" and enforce():
            d = M.get_db()
            day = request.form.get("jour") or datetime.now(timezone.utc).date().isoformat()
            goals = d.execute("SELECT * FROM daily_goals WHERE project_id = ? AND day = ?", (project_id, day)).fetchall()
            form = request.form.copy()
            for gl in goals:
                if form.get(f"r{gl['id']}") in ("fait", "partiel") and needs_photo(gl["label"]) and not form.get(f"ph{gl['id']}"):
                    ph = photos_today(d, project_id, gl["step_id"]) or photos_today(d, project_id)
                    if not ph:
                        flash(_("« %(l)s » : prenez d'abord la photo qui le prouve, puis closez la journée.", l=gl["label"]), "error")
                        return redirect(url_for("project", project_id=project_id) + "#shots")
                    form[f"ph{gl['id']}"] = str(ph[0]["id"])
            request.form = form
        return view(project_id=project_id)
    wrapped.__name__ = view.__name__
    return wrapped


def _wrap_apply(fn):
    """Une sous-étape qui avance doit être prouvée par une photo vérifiée du jour sur cette étape."""
    def wrapped(d, st, form, uid):
        if enforce() and not photos_today(d, st["project_id"], st["id"]):
            moving = []
            for s in M.SOUSTACHES.subs_of(d, st["id"]):
                sid = s["id"]
                if f"q0{sid}" not in form and f"d0{sid}" not in form:
                    continue
                done = 1 if form.get(f"d{sid}") else 0
                raw = (form.get(f"q{sid}") or "").strip()
                grew = raw != (form.get(f"q0{sid}") or "").strip() and (M.to_float(raw) or 0) > (s["qty_done"] or 0)
                if (done and not s["done"]) or grew:
                    moving.append(s["name"])
            if moving:
                g.photo_refused = getattr(g, "photo_refused", []) + moving
                form = {k: v for k, v in form.items() if not any(k in (f"d{s['id']}", f"q{s['id']}") for s in M.SOUSTACHES.subs_of(d, st["id"])
                                                                if s["name"] in moving)}
                for s in M.SOUSTACHES.subs_of(d, st["id"]):     # garder l'état affiché des sous-étapes refusées
                    if s["name"] in moving:
                        form[f"d{s['id']}"] = "1" if s["done"] else ""
                        form[f"q{s['id']}"] = form.get(f"q0{s['id']}", "")
        return fn(d, st, form, uid)
    return wrapped


def _flash_refused(resp):
    for n in getattr(g, "photo_refused", []) or []:
        flash(_("« %(n)s » : envoyez d'abord une photo du jour de cette étape, puis mettez l'avancement à jour.", n=n), "error")
    g.photo_refused = []
    return resp


def init(module):
    global M, _
    M = module
    _ = M._
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    app = M.app
    app.add_url_rule("/preuves/<int:proof_id>/contester", "contest_photo", M.login_required(contest_photo), methods=["GET", "POST"])
    app.add_url_rule("/chantiers/<int:project_id>/objectifs/<int:goal_id>/contester", "contest_goal", M.login_required(contest_goal), methods=["POST"])
    app.view_functions["daily_goals"] = _wrap_goals(app.view_functions["daily_goals"])
    if hasattr(M, "SOUSTACHES"):
        M.SOUSTACHES.apply_updates = _wrap_apply(M.SOUSTACHES.apply_updates)
    app.after_request(_flash_refused)
    app.jinja_env.globals.update(contest_state=state, needs_photo=needs_photo, contested_count=contested_count, CONTEST_H=WINDOW_H)
