"""Chef de chantier : l'écran « Étape envoyée » après avoir déclaré une étape terminée.

Une grande coche, ce qui se passe ensuite pas à pas (vérification par le propriétaire, puis paiement) et la suite :
démarrer l'étape suivante ou revenir à sa journée. Seul le formulaire de la carte « étape en cours » y mène
(champ then=envoyee) ; les autres formulaires et l'API gardent leur comportement.
"""
from datetime import datetime, timedelta

from flask import redirect, render_template, request, url_for

M = None
_ = None


def sent_page(project_id, step_id):
    p = M.load_project(project_id, roles=("chef",))
    st = M.get_step(project_id, step_id)
    if st["status"] not in ("declare", "versement", "paye"):
        return redirect(url_for("project", project_id=project_id))
    db = M.get_db()
    ok = db.execute("SELECT COUNT(*) FROM proofs WHERE step_id = ? AND ok = 1", (step_id,)).fetchone()[0]
    owner = db.execute("SELECT name FROM users WHERE id = ?", (p["owner_id"],)).fetchone()
    first = (owner["name"] if owner else "").split(" ")[0] or _("le propriétaire")
    deadline = None
    days = getattr(M, "AUTO_VALIDATE_DAYS", None)
    if p["auto_validate"] and days and st["declared_at"]:
        try:
            deadline = datetime.fromisoformat(st["declared_at"]) + timedelta(days=days)
        except ValueError:
            deadline = None
    pc = M.app.jinja_env.globals["parallel_ctx"](p)
    nxt = db.execute("SELECT * FROM steps WHERE project_id = ? AND status = 'attente' ORDER BY position LIMIT 1", (project_id,)).fetchone()
    can_start = bool(nxt and pc.get("can_start") and any(x["id"] == nxt["id"] for x in pc.get("startable", [])))
    return render_template("envoyee.html", p=p, st=st, ok=ok, owner_first=first, deadline=deadline, nxt=nxt, can_start=can_start,
                           suivi=p["pay_mode"] == "suivi", sequestre=p["pay_mode"] == "sequestre")


def _wrap_declare(view):
    def wrapped(project_id, step_id):
        resp = view(project_id, step_id)
        if request.form.get("then") == "envoyee" and getattr(resp, "status_code", 200) in (301, 302, 303):
            st = M.get_db().execute("SELECT status FROM steps WHERE id = ? AND project_id = ?", (step_id, project_id)).fetchone()
            if st and st["status"] == "declare":
                M.get_flashed_messages()          # l'écran dit déjà que c'est envoyé
                return redirect(url_for("step_sent", project_id=project_id, step_id=step_id))
        return resp
    wrapped.__name__ = view.__name__
    return wrapped


def init(module):
    global M, _
    M = module
    _ = M._
    app = M.app
    app.add_url_rule("/chantiers/<int:project_id>/etapes/<int:step_id>/envoyee", "step_sent", M.login_required(sent_page))
    app.view_functions["declare_step"] = _wrap_declare(app.view_functions["declare_step"])
