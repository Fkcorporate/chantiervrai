"""Mode simple : l'écran d'accueil du chantier réduit à l'essentiel pour le propriétaire et le chef de chantier.

- Chef : l'étape en cours, la prochaine photo déjà choisie, trois gros boutons (photo, « J'ai fini l'étape »,
  message vocal). Matériaux, ouvriers, journal passent dans « Plus ».
- Propriétaire : l'avancement, la dernière photo vérifiée et une seule décision. Ce qui protège l'argent
  (contrôles manquants, inspection) reste affiché en clair, avec le paiement bloqué.
- Par défaut pour les comptes propriétaire et chef ; « Complet » d'un toucher, choix retenu sur le compte.
  « Voir tout le chantier » ouvre la vue complète pour une visite sans changer le réglage.
- 🔊 lit l'écran à voix haute (synthèse vocale du téléphone, rien n'est envoyé).
"""
from flask import flash, g, jsonify, redirect, request, url_for

M = None
_ = None

MIGRATIONS = {"users": [("ux_mode", "TEXT"), ("ux_voice", "INTEGER NOT NULL DEFAULT 1")]}
SIMPLE_ROLES = ("proprio", "chef")


def mode_of(user):
    """« simple » ou « complet ». Sans choix enregistré : simple pour les propriétaires et chefs, complet sinon."""
    if not user:
        return "complet"
    keys = user.keys() if hasattr(user, "keys") else []
    v = user["ux_mode"] if "ux_mode" in keys else None
    if v in ("simple", "complet"):
        return v
    return "simple" if user["role"] in SIMPLE_ROLES else "complet"


def voice_on(user):
    keys = user.keys() if user is not None and hasattr(user, "keys") else []
    return bool(user["ux_voice"]) if "ux_voice" in keys else True


def _project_page():
    return request.endpoint == "project" and g.get("project_role") in ("owner", "chef")


def simple_on():
    """L'accueil du chantier s'affiche-t-il en mode simple pour cette requête ?"""
    if not _project_page():
        return False
    if request.args.get("onglet", "accueil") != "accueil" or request.args.get("vue") == "complet":
        return False
    return mode_of(M.current_user()) == "simple"


def simple_offer():
    """Sur l'accueil complet d'un propriétaire ou d'un chef : un lien pour revenir au mode simple."""
    if not _project_page() or request.args.get("onglet", "accueil") != "accueil":
        return False
    me = M.current_user()
    return bool(me) and me["role"] in SIMPLE_ROLES and not simple_on()


def owner_view(p):
    """Ce que montre l'écran simple du propriétaire : avancement, dernière photo vérifiée, une seule décision."""
    db = M.get_db()
    s = M.project_stats(p["id"], db)
    cover = db.execute(
        "SELECT pr.id, pr.created_at, st.name AS step_name, u.name AS author FROM proofs pr "
        "LEFT JOIN steps st ON st.id = pr.step_id LEFT JOIN users u ON u.id = pr.user_id "
        "WHERE pr.project_id = ? AND pr.ok = 1 AND (pr.kind IS NULL OR pr.kind != 'video' OR pr.thumb IS NOT NULL) "
        "ORDER BY pr.id DESC LIMIT 1", (p["id"],)).fetchone()
    chef = db.execute("SELECT name, phone FROM users WHERE id = ?", (p["chef_id"],)).fetchone() if p["chef_id"] else None
    last = db.execute("SELECT created_at FROM proofs WHERE project_id = ? AND source = 'chef' ORDER BY id DESC LIMIT 1",
                      (p["id"],)).fetchone()
    v = {"s": s, "pct": s["verified_pct"], "cover": cover, "chef": chef, "last_visit": last["created_at"] if last else None,
         "state": "ok", "step": None, "checks": [], "blocking": [], "insp": False, "nproofs": 0, "n_other": 0,
         "next": None, "next_date": None, "ask": ""}
    decl = next((x for x in s["steps"] if x["status"] == "declare"), None)
    if decl:
        M.seed_checks(db, p["id"])
        checks = M.step_checks(db, decl["id"])
        blocking = M.blocking_checks(db, decl["id"])
        insp = bool(M.inspection_missing(db, p, decl))
        v.update(step=decl, checks=[c for c in checks if c["required"] or c["status"] == "conforme"],
                 blocking=blocking, insp=insp, state="warn" if blocking or insp else "decide",
                 nproofs=db.execute("SELECT COUNT(*) FROM proofs WHERE step_id = ? AND ok = 1", (decl["id"],)).fetchone()[0])
        if v["state"] == "warn":
            miss = [M.I18N.render(c["name"]) for c in blocking]
            if insp:
                miss.append(_("l'inspection indépendante"))
            v["ask"] = _("Pour « %(s)s », il manque encore : %(m)s. Merci de compléter avant que je paie.",
                         s=M.I18N.render(decl["name"]), m=", ".join(miss[:4]))
        return v
    n = M.pending_decisions(p["id"])
    if n:
        v.update(state="other", n_other=n)
        return v
    cur = s["current"] or next((x for x in s["steps"] if x["status"] not in M.VALIDATED + ("declare",)), None)
    if cur:
        sched = M.PRED.step_schedule(p, s["steps"])
        v.update(next=cur, next_date=sched.get(cur["id"]))
    else:
        v["state"] = "done"
    return v


def set_mode():
    me = M.current_user()
    f = request.form
    db = M.get_db()
    if f.get("mode") in ("simple", "complet"):
        db.execute("UPDATE users SET ux_mode = ? WHERE id = ?", (f["mode"], me["id"]))
    if "voix" in f:
        db.execute("UPDATE users SET ux_voice = ? WHERE id = ?", (1 if f.get("voix") in ("1", "on", "true") else 0, me["id"]))
    db.commit()
    if request.headers.get("X-Requested-With") == "fetch" or request.accept_mimetypes.best == "application/json":
        return jsonify(ok=True)
    nxt = f.get("next") or ""
    if not nxt.startswith("/") or nxt.startswith("//"):
        nxt = url_for("home")
    if f.get("mode") == "complet":
        flash(_("Mode complet activé. Vous pouvez revenir au mode simple à tout moment."), "success")
    return redirect(nxt)


def init(module):
    global M, _
    M = module
    _ = M._
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    app = M.app
    app.add_url_rule("/affichage", "ux_mode", M.login_required(set_mode), methods=["POST"])
    app.jinja_env.globals.update(ux_simple_on=simple_on, ux_simple_offer=simple_offer, ux_owner=owner_view,
                                 ux_mode_of=mode_of, ux_voice_on=voice_on)
