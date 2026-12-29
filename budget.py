"""Budget qui vit : budget de départ figé, budget actuel, réserve pour imprévus et alerte avant dépassement.

- Budget de départ : la somme des étapes du contrat (hors travaux supplémentaires), enregistrée une fois.
- Budget actuel : toutes les étapes d'aujourd'hui, travaux supplémentaires acceptés compris.
- Réserve pour imprévus : une part du budget de départ que le propriétaire met de côté (10 % par défaut).
  Chaque hausse du budget la consomme ; l'alerte part quand elle est presque vide, puis quand elle est dépassée.
"""
from flask import abort, flash, g, redirect, render_template, request, url_for

M = None
MIGRATIONS = {"projects": [("budget_initial", "INTEGER"), ("budget_reserve_pct", "REAL"), ("budget_alert_pct", "REAL"),
                           ("budget_level", "TEXT"), ("budget_set_at", "TEXT")]}
RESERVE_DEFAULT = 10.0
ALERT_DEFAULT = 80.0
LEVELS = ("ok", "warn", "over")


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


def money(n):
    return f"{int(round(n or 0)):,}".replace(",", " ")


def compute(db, p, extra_pending=0):
    """Tous les chiffres du budget d'un chantier. extra_pending : un montant à simuler (« si j'accepte cet avenant »)."""
    steps = db.execute("SELECT id, amount, status FROM steps WHERE project_id = ?", (p["id"],)).fetchall()
    co = db.execute("SELECT id, title, amount, status, step_id, decided_at FROM change_orders WHERE project_id = ? ORDER BY id",
                    (p["id"],)).fetchall()
    co_steps = {c["step_id"] for c in co if c["step_id"]}
    initial = _col(p, "budget_initial", None)
    if initial is None:            # première fois : le contrat de départ, sans les travaux supplémentaires
        initial = sum(s["amount"] or 0 for s in steps if s["id"] not in co_steps)
        db.execute("UPDATE projects SET budget_initial = ?, budget_set_at = ? WHERE id = ?", (initial, M.now_iso(), p["id"]))
        db.commit()
    current = sum(s["amount"] or 0 for s in steps)
    paid = sum(s["amount"] or 0 for s in steps if s["status"] in ("paye", "versement"))
    accepted = [c for c in co if c["status"] == "acceptee"]
    pending = [c for c in co if c["status"] == "proposee"]
    pct = float(_col(p, "budget_reserve_pct", RESERVE_DEFAULT))
    alert = float(_col(p, "budget_alert_pct", ALERT_DEFAULT))
    reserve = round(initial * pct / 100)
    delta = current - initial + extra_pending
    used = max(delta, 0)
    used_pct = round(100 * used / reserve, 1) if reserve else (100.0 if used else 0.0)
    level = "over" if used > reserve else ("warn" if reserve and used_pct >= alert else "ok")
    try:
        other = db.execute("SELECT COALESCE(SUM(amount), 0) FROM fin_costs WHERE project_id = ?", (p["id"],)).fetchone()[0] or 0
    except Exception:
        other = 0
    acc_total = sum(c["amount"] for c in accepted)
    pend_total = sum(c["amount"] for c in pending)
    return {"initial": initial, "current": current + extra_pending, "delta": delta, "delta_pct": round(100 * delta / initial, 1) if initial else 0,
            "reserve": reserve, "reserve_pct": pct, "alert_pct": alert, "used": used, "used_pct": used_pct,
            "left": reserve - used, "level": level, "paid": paid, "to_pay": max(current - paid, 0),
            "accepted": accepted, "accepted_total": acc_total, "other_changes": current - initial - acc_total,
            "pending": pending, "pending_total": pend_total,
            "if_all": None if not pending else _level_if(initial, reserve, alert, current - initial + pend_total),
            "other_costs": other, "project_total": current + extra_pending + other,
            "set_at": _col(p, "budget_set_at", None)}


def _level_if(initial, reserve, alert, delta):
    used = max(delta, 0)
    used_pct = round(100 * used / reserve, 1) if reserve else (100.0 if used else 0.0)
    return {"current": initial + delta, "used_pct": used_pct, "left": reserve - used,
            "level": "over" if used > reserve else ("warn" if reserve and used_pct >= alert else "ok")}


def budget_of(p):
    """Pour les gabarits : le budget du chantier, ou None (route sans étapes, erreur)."""
    try:
        return compute(M.get_db(), p)
    except Exception:
        M.app.logger.exception("budget")
        return None


def impact(p, amount):
    """Pour un avenant proposé : où en serait la réserve si on l'acceptait."""
    try:
        b = compute(M.get_db(), p)
        return _level_if(b["initial"], b["reserve"], b["alert_pct"], b["delta"] + (amount or 0))
    except Exception:
        return None


def check_alert(db, project_id):
    """Après un changement d'étapes ou d'avenants : prévient le propriétaire quand la réserve passe un seuil."""
    p = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not p:
        return
    b = compute(db, p)
    before = _col(p, "budget_level", "ok")
    if b["level"] != before:
        db.execute("UPDATE projects SET budget_level = ? WHERE id = ?", (b["level"], project_id))
        if LEVELS.index(b["level"]) > LEVELS.index(before if before in LEVELS else "ok"):
            if b["level"] == "over":
                title = L("Budget dépassé")
                body = L("Le budget actuel (%(c)s FCFA) dépasse le budget de départ de plus que la réserve pour imprévus : %(d)s FCFA de plus, pour une réserve de %(r)s FCFA.",
                         c=money(b["current"]), d=money(b["delta"]), r=money(b["reserve"]))
            else:
                title = L("Réserve pour imprévus presque utilisée")
                body = L("%(u)s %% de la réserve est déjà utilisée : il reste %(l)s FCFA avant de dépasser le budget prévu.",
                         u=round(b["used_pct"]), l=money(b["left"]))
            M.notify(project_id, M.owners_of(p, db), title, body, url_for("budget_page", project_id=project_id), important=True, db=db)
            M.log(project_id, title, db)
        db.commit()


def page(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "intervenant", "inspecteur", "admin"))
    role = g.get("project_role")
    if role == "intervenant" and not M.member_can("finances"):
        abort(403)
    db = M.get_db()
    if request.method == "POST":
        if role != "owner":
            abort(403)
        f = request.form
        if f.get("action") == "settings":
            pct = M.to_float((f.get("reserve_pct") or "").replace(",", "."))
            al = M.to_float((f.get("alert_pct") or "").replace(",", "."))
            pct = max(0.0, min(pct if pct is not None else RESERVE_DEFAULT, 40.0))
            al = max(50.0, min(al if al is not None else ALERT_DEFAULT, 100.0))
            db.execute("UPDATE projects SET budget_reserve_pct = ?, budget_alert_pct = ? WHERE id = ?", (pct, al, project_id))
            M.log(project_id, L("Réserve pour imprévus réglée à %(p)s %% du budget de départ", p=f"{pct:g}".replace(".", ",")), db)
            db.commit()
            check_alert(db, project_id)
            flash(_("Réglages du budget enregistrés."), "ok")
        elif f.get("action") == "rebase":
            b = compute(db, p)
            db.execute("UPDATE projects SET budget_initial = ?, budget_set_at = ?, budget_level = 'ok' WHERE id = ?",
                       (b["current"], M.now_iso(), project_id))
            M.log(project_id, L("Nouveau budget de départ : %(n)s FCFA (avant : %(o)s FCFA)", n=money(b["current"]), o=money(b["initial"])), db)
            db.commit()
            flash(_("Le budget actuel devient le nouveau budget de départ."), "ok")
        return redirect(url_for("budget_page", project_id=project_id))
    b = compute(db, p)
    return render_template("budget.html", p=p, b=b, role=role)


def init(module):
    global M
    M = module
    app = M.app
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    app.jinja_env.globals["budget_of"] = budget_of
    app.jinja_env.globals["budget_impact"] = impact
    app.add_url_rule("/chantiers/<int:project_id>/budget", "budget_page", M.login_required(page), methods=["GET", "POST"])
    # Le budget de départ est figé à la création du chantier : la somme des étapes du contrat
    orig_create = M.create_project

    def create_project(db, *a, **kw):
        pid = orig_create(db, *a, **kw)
        try:
            tot = db.execute("SELECT COALESCE(SUM(amount), 0) FROM steps WHERE project_id = ?", (pid,)).fetchone()[0]
            db.execute("UPDATE projects SET budget_initial = ?, budget_set_at = ? WHERE id = ?", (tot, M.now_iso(), pid))
        except Exception:
            M.app.logger.exception("budget de départ")
        return pid
    M.create_project = create_project
    # Après chaque changement d'étapes ou d'avenants, le seuil de la réserve est vérifié
    for ep in ("edit_steps", "change_orders_page"):
        orig = app.view_functions.get(ep)
        if not orig:
            continue

        def wrapped(*a, _orig=orig, **kw):
            r = _orig(*a, **kw)
            if request.method == "POST" and kw.get("project_id"):
                try:
                    check_alert(M.get_db(), kw["project_id"])
                except Exception:
                    M.app.logger.exception("alerte budget")
            return r
        wrapped.__name__ = orig.__name__
        app.view_functions[ep] = wrapped
