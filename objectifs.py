"""Objectifs du jour du chef de chantier, et % d'avancement de chaque étape.

Un module à part, branché sur l'application par init(module) à la fin de app.py.

- Le matin (ou la veille), le chef fixe les objectifs du jour : une phrase, rattachée à une étape, avec une quantité si
  elle se compte (« 40 m² d'agglos au R+1 »). Il peut reprendre en un geste ceux d'hier qui ne sont pas tenus.
- Le soir, il clôt la journée : chaque objectif fait, fait en partie (quel %) ou pas fait (pourquoi), avec une photo
  vérifiée du jour s'il en a une ; il met à jour le % de chaque étape en cours.
- Taux de tenue : moyenne des objectifs de la journée (fait 100, en partie son %, pas fait 0) ; sur 7 et 14 jours.
  Le propriétaire le voit sur le pilotage et la page des objectifs ; alerte si moins de 70 % trois journées de suite.
- Le % d'une étape se donne aussi depuis sa page ; l'IA peut l'estimer à partir des photos (pilotage). Il ne paie rien :
  seule la validation par le propriétaire déclenche un paiement.
"""
import json
from datetime import datetime, timedelta, timezone

from flask import abort, flash, g, redirect, render_template, request, url_for

from services.i18n import L, _

M = None
PG = None
SUB = None

LOW_RATE, LOW_DAYS = 70, 3           # alerte : moins de 70 % trois journées closes de suite
CLOSE_HOUR = 15                      # après 15 h (heure d'Abidjan = UTC), rappel de clore la journée
MAX_GOALS = 12
RESULTS = {"fait": L("Fait"), "partiel": L("En partie"), "non_fait": L("Pas fait")}

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    step_id INTEGER REFERENCES steps(id) ON DELETE SET NULL,
    label TEXT NOT NULL,
    qty REAL,
    unit TEXT,
    result TEXT,
    pct REAL,
    done_qty REAL,
    reason TEXT,
    proof_id INTEGER,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    closed_at TEXT,
    closed_by INTEGER
);
CREATE INDEX IF NOT EXISTS idx_goals_project_day ON daily_goals(project_id, day);
"""


def db():
    return M.get_db()


def today():
    return datetime.now(timezone.utc).date()


def can_plan(p, user=None):
    """Le chef, le conducteur de travaux ; le propriétaire peut aussi en ajouter (ce qu'il attend du jour)."""
    user = user or M.current_user()
    if not user:
        return False
    if user["id"] == p["chef_id"]:
        return True
    role = M.project_role(p, user)
    return role == "owner" or (role == "intervenant" and g.get("member_role") == "conducteur")


def can_close(p, user=None):
    user = user or M.current_user()
    if not user:
        return False
    return user["id"] == p["chef_id"] or (M.project_role(p, user) == "intervenant" and g.get("member_role") == "conducteur")


def goal_score(gl):
    if gl["result"] == "fait":
        return 100.0
    if gl["result"] == "partiel":
        return float(gl["pct"] or 0)
    if gl["result"] == "non_fait":
        return 0.0
    return None


def day_rate(goals):
    sc = [goal_score(x) for x in goals]
    sc = [x for x in sc if x is not None]
    return (sum(sc) / len(sc)) if sc else None


def history(d, pid, days=14):
    """Taux de tenue par journée close, sur les derniers jours (du plus ancien au plus récent)."""
    t = today()
    since = (t - timedelta(days=days - 1)).isoformat()
    rows = d.execute("SELECT * FROM daily_goals WHERE project_id = ? AND day >= ? ORDER BY day, id", (pid, since)).fetchall()
    by = {}
    for r in rows:
        by.setdefault(r["day"], []).append(r)
    out = []
    for k in range(days - 1, -1, -1):
        day = (t - timedelta(days=k)).isoformat()
        gl = by.get(day, [])
        closed = bool(gl) and all(x["closed_at"] for x in gl)
        out.append({"day": day, "n": len(gl), "rate": day_rate(gl) if closed else None, "closed": closed,
                    "done": sum(1 for x in gl if x["result"] == "fait")})
    return out


def summary(d, pid):
    h = history(d, pid, 14)
    closed = [x for x in h if x["rate"] is not None]
    last7 = [x for x in h[-7:] if x["rate"] is not None]
    tday = next((x for x in h if x["day"] == today().isoformat()), None)
    streak = 0
    for x in reversed(closed):
        if x["rate"] < LOW_RATE:
            streak += 1
        else:
            break
    return {"hist": h, "avg7": (sum(x["rate"] for x in last7) / len(last7)) if last7 else None,
            "avg14": (sum(x["rate"] for x in closed) / len(closed)) if closed else None,
            "today": tday, "low_streak": streak, "has_any": any(x["n"] for x in h)}


def goals_page(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "inspecteur", "intervenant", "admin"))
    d = db()
    me = M.current_user()
    day_s = request.args.get("jour") or request.form.get("jour") or today().isoformat()
    try:
        day = datetime.fromisoformat(day_s).date()
    except ValueError:
        day = today()
    back = redirect(url_for("daily_goals", project_id=project_id, jour=day.isoformat()))
    goals = d.execute("SELECT * FROM daily_goals WHERE project_id = ? AND day = ? ORDER BY id", (project_id, day.isoformat())).fetchall()
    closed = bool(goals) and all(x["closed_at"] for x in goals)
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        if action == "add":
            if not can_plan(p) or closed or day < today() - timedelta(days=1) or day > today() + timedelta(days=7):
                abort(403)
            label = (f.get("label") or "").strip()[:200]
            if not label:
                flash(_("Écrivez l'objectif : ce qui doit être fait aujourd'hui."), "error")
                return back
            if len(goals) >= MAX_GOALS:
                flash(_("%(n)s objectifs au plus par jour : gardez l'essentiel.", n=MAX_GOALS), "error")
                return back
            raw = (f.get("step_id") or "").split(":")
            sid = M.to_int(raw[0], None)
            sub = M.to_int(raw[1], None) if len(raw) > 1 else None
            if sid and not d.execute("SELECT 1 FROM steps WHERE id = ? AND project_id = ?", (sid, project_id)).fetchone():
                abort(400)
            if sub and not d.execute("SELECT 1 FROM substeps WHERE id = ? AND step_id = ?", (sub, sid)).fetchone():
                abort(400)
            qty = M.to_float(f.get("qty")) if (f.get("qty") or "").strip() else None
            d.execute("INSERT INTO daily_goals (project_id, day, step_id, substep_id, label, qty, unit, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                      (project_id, day.isoformat(), sid, sub, label, qty if qty and qty > 0 else None,
                       (f.get("unit") or "").strip()[:12] or None, me["id"], M.now_iso()))
            d.commit()
            return back
        if action == "delete":
            gl = d.execute("SELECT * FROM daily_goals WHERE id = ? AND project_id = ?", (M.to_int(f.get("goal_id")), project_id)).fetchone()
            if not gl or gl["closed_at"] or not can_plan(p):
                abort(403)
            d.execute("DELETE FROM daily_goals WHERE id = ?", (gl["id"],))
            d.commit()
            return back
        if action == "carry":
            if not can_plan(p) or closed:
                abort(403)
            prev = d.execute("SELECT * FROM daily_goals WHERE project_id = ? AND day < ? AND closed_at IS NOT NULL AND result IN ('partiel', 'non_fait') "
                             "AND day = (SELECT MAX(day) FROM daily_goals WHERE project_id = ? AND day < ?)",
                             (project_id, day.isoformat(), project_id, day.isoformat())).fetchall()
            have = {x["label"] for x in goals}
            n = 0
            for x in prev:
                if x["label"] in have or len(goals) + n >= MAX_GOALS:
                    continue
                left = None
                if x["qty"]:
                    left = max(0.0, x["qty"] - (x["done_qty"] or (x["qty"] * (x["pct"] or 0) / 100)))
                d.execute("INSERT INTO daily_goals (project_id, day, step_id, label, qty, unit, created_by, created_at) VALUES (?,?,?,?,?,?,?,?)",
                          (project_id, day.isoformat(), x["step_id"], x["label"], round(left, 2) if left else x["qty"], x["unit"], me["id"], M.now_iso()))
                n += 1
            d.commit()
            flash(_("%(n)s objectif(s) repris de la veille.", n=n) if n else _("Rien à reprendre : tout était fait."), "ok")
            return back
        if action == "close":
            if not can_close(p) or not goals or closed or day > today():
                abort(403)
            rows = []
            for gl in goals:          # tout vérifier d'abord : une journée est close en entier ou pas du tout
                res = f.get(f"r{gl['id']}")
                if res not in RESULTS:
                    flash(_("Dites pour chaque objectif s'il est fait, fait en partie ou pas fait."), "error")
                    return back
                pct = 100.0 if res == "fait" else (0.0 if res == "non_fait" else M.to_float(f.get(f"p{gl['id']}")))
                if res == "partiel" and (pct is None or not 0 < pct < 100):
                    flash(_("« %(l)s » : indiquez le %% fait (entre 1 et 99).", l=gl["label"]), "error")
                    return back
                why = (f.get(f"w{gl['id']}") or "").strip()[:300] or None
                if res != "fait" and not why:
                    flash(_("« %(l)s » : dites pourquoi ce n'est pas fini (pluie, matériaux, ouvriers…).", l=gl["label"]), "error")
                    return back
                proof = M.to_int(f.get(f"ph{gl['id']}"), None)
                if proof and not d.execute("SELECT 1 FROM proofs WHERE id = ? AND project_id = ? AND ok = 1", (proof, project_id)).fetchone():
                    proof = None
                rows.append((res, pct, round(gl["qty"] * pct / 100, 2) if gl["qty"] else None, why, proof, gl["id"]))
            byid = {gl["id"]: gl for gl in goals}
            for res, pct, dq, why, proof, gid in rows:
                d.execute("UPDATE daily_goals SET result = ?, pct = ?, done_qty = ?, reason = ?, proof_id = ?, closed_at = ?, closed_by = ? WHERE id = ?",
                          (res, pct, dq, why, proof, M.now_iso(), me["id"], gid))
                SUB.add_goal_qty(d, byid[gid], dq, me["id"])
            # % des étapes en cours : sous-étapes cochées (le total corrigé à la main l'emporte), sinon % saisi
            refused = []
            for st in d.execute("SELECT * FROM steps WHERE project_id = ? AND status IN ('en_cours', 'attente')", (project_id,)).fetchall():
                if SUB.subs_of(d, st["id"]):
                    refused += SUB.apply_updates(d, st, f, me["id"])
                    if SUB.has_progress(d, st["id"]):
                        SUB.recompute(d, st, me["id"])
                    continue
                raw = f.get(f"sp{st['id']}")
                if raw not in (None, ""):
                    v = M.to_float(raw)
                    if v is not None and 0 <= v <= 100 and abs(v - float(st["progress"] or 0)) >= 0.5:
                        PG.set_step_progress(d, st, v, "chef", me["id"])
            rate = day_rate(d.execute("SELECT * FROM daily_goals WHERE project_id = ? AND day = ?", (project_id, day.isoformat())).fetchall())
            M.log(project_id, L("Journée du %(d)s close : objectifs tenus à %(r)s %%", d=day.strftime("%d/%m"), r=round(rate or 0)), d, me["id"])
            M.notify(project_id, M.owners_of(p, d), L("Objectifs du jour"),
                     L("%(d)s : objectifs tenus à %(r)s %%.", d=day.strftime("%d/%m"), r=round(rate or 0)),
                     url_for("daily_goals", project_id=project_id, jour=day.isoformat()), db=d)
            d.commit()
            flash(_("Journée close : objectifs tenus à %(r)s %%.", r=round(rate or 0)), "ok")
            for n in refused:
                flash(_("« %(n)s » : le contrôle du ferraillage doit être conforme avant de couler.", n=n), "error")
            return back
        abort(400)
    steps = d.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (project_id,)).fetchall()
    goal_steps = {gl["step_id"] for gl in goals if gl["step_id"]}
    nxt = next((st["id"] for st in steps if st["status"] == "attente"), None)
    open_steps = [st for st in steps if st["status"] == "en_cours"
                  or (st["status"] == "attente" and (st["id"] in goal_steps or st["id"] == nxt))][:4]
    since = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc).isoformat(timespec="seconds")
    until = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).isoformat(timespec="seconds")
    proofs = d.execute("SELECT id, note, created_at FROM proofs WHERE project_id = ? AND ok = 1 AND created_at >= ? AND created_at < ? ORDER BY id DESC LIMIT 30",
                       (project_id, since, until)).fetchall()
    names = {st["id"]: st["name"] for st in steps}
    subs = SUB.options(d, steps) if can_plan(p) else {}
    all_subs = {st["id"]: SUB.subs_of(d, st["id"]) for st in open_steps}
    subnames = {r["id"]: r["name"] for r in d.execute("SELECT id, name FROM substeps WHERE project_id = ?", (project_id,))}
    first = open_steps[0] if open_steps else None
    def_step = first["id"] if first else None
    def_sub = next((x["id"] for x in subs.get(def_step, [])), None) if first else None
    prev_open = d.execute("SELECT COUNT(*) FROM daily_goals WHERE project_id = ? AND result IN ('partiel', 'non_fait') "
                          "AND day = (SELECT MAX(day) FROM daily_goals WHERE project_id = ? AND day < ?)",
                          (project_id, project_id, day.isoformat())).fetchone()[0]
    return render_template("daily_goals.html", p=p, day=day, today=today(), goals=goals, closed=closed, steps=steps,
                           open_steps=open_steps, proofs=proofs, names=names, sm=summary(d, project_id), rate=day_rate(goals) if closed else None,
                           can_plan=can_plan(p), can_close=can_close(p), RESULTS=RESULTS, prev_open=prev_open, subs=subs, all_subs=all_subs, subnames=subnames, def_step=def_step, def_sub=def_sub,
                           step_pct=PG.step_pct, timedelta=timedelta)


def step_progress(project_id, step_id):
    """Le chef (ou le propriétaire) donne le % fait d'une étape en cours, depuis la page de l'étape."""
    p = M.load_project(project_id, roles=("owner", "chef", "intervenant"))
    d = db()
    st = d.execute("SELECT * FROM steps WHERE id = ? AND project_id = ?", (step_id, project_id)).fetchone()
    if not st:
        abort(404)
    me = M.current_user()
    if not (can_close(p) or M.project_role(p) == "owner"):
        abort(403)
    if st["status"] not in ("en_cours", "attente"):
        flash(_("Cette étape est déclarée ou validée : son avancement ne se change plus."), "error")
        return redirect(url_for("step_page", project_id=project_id, step_id=step_id))
    v = M.to_float(request.form.get("pct"))
    if SUB.has_progress(d, st["id"]):
        flash(_("Cette étape se suit par sous-étapes : cochez ce qui est fait, le % se calcule tout seul."), "error")
    elif v is None or not 0 <= v <= 100:
        flash(_("Indiquez un pourcentage entre 0 et 100."), "error")
    else:
        PG.set_step_progress(d, st, v, "chef" if me["id"] == p["chef_id"] else "proprio", me["id"])
        M.log(project_id, L("« %(s)s » : avancement %(v)s %%", s=st["name"], v=round(v)), d, me["id"])
        d.commit()
        flash(_("Avancement enregistré : %(v)s %%.", v=round(v)), "ok")
    return redirect(url_for("step_page", project_id=project_id, step_id=step_id) + "#avancement")


def step_block(p, st):
    """Ce que montre le bloc « Avancement de l'étape » sur sa page."""
    d = db()
    rows = PG.steps_view(d, p)
    r = next((x for x in rows if x["st"]["id"] == st["id"]), None)
    if not r:
        return None
    who = M.user_name(d, st["progress_by"]) if "progress_by" in st.keys() and st["progress_by"] else None
    goals = d.execute("SELECT * FROM daily_goals WHERE step_id = ? ORDER BY day DESC, id DESC LIMIT 5", (st["id"],)).fetchall()
    me = M.current_user()
    return dict(r, who=who, goals=goals, can_edit=st["status"] in ("en_cours", "attente") and (can_close(p) or M.project_role(p) == "owner"),
                is_owner=M.project_role(p) == "owner", me=me)


def todo(d, p, user):
    if not user or user["id"] != p["chef_id"]:
        return []
    if not d.execute("SELECT 1 FROM steps WHERE project_id = ? AND status = 'en_cours'", (p["id"],)).fetchone():
        return []
    t = today().isoformat()
    gl = d.execute("SELECT * FROM daily_goals WHERE project_id = ? AND day = ?", (p["id"], t)).fetchall()
    url = url_for("daily_goals", project_id=p["id"])
    if not gl:
        return [{"kind": "objectifs", "title": _("Fixer les objectifs du jour"), "sub": _("Ce que l'équipe doit finir aujourd'hui"),
                 "url": url, "cta": _("Fixer"), "urgent": False}]
    if not all(x["closed_at"] for x in gl) and datetime.now(timezone.utc).hour >= CLOSE_HOUR:
        return [{"kind": "objectifs", "title": _("Clore la journée"), "sub": _("%(n)s objectif(s) : fait, en partie ou pas fait", n=len(gl)),
                 "url": url + "#clore", "cta": _("Clore"), "urgent": False}]
    return []


def alerts(d, p, s):
    sm = summary(d, p["id"])
    if sm["low_streak"] >= LOW_DAYS:
        last = [x for x in sm["hist"] if x["rate"] is not None][-LOW_DAYS:]
        avg = sum(x["rate"] for x in last) / len(last)
        return [(_("Objectifs du chef tenus à %(r)s %% ces %(n)s dernières journées", r=round(avg), n=LOW_DAYS),
                 url_for("daily_goals", project_id=p["id"]), _("Demandez-lui ce qui bloque : matériaux, ouvriers, pluie, argent."))]
    return []


def init(module, pilotage):
    global M, PG
    M, PG = module, pilotage
    app = M.app
    M.SCHEMA += SCHEMA
    lr = M.login_required
    app.add_url_rule("/chantiers/<int:project_id>/objectifs", "daily_goals", lr(goals_page), methods=["GET", "POST"])
    app.add_url_rule("/chantiers/<int:project_id>/etapes/<int:step_id>/avancement", "step_progress", lr(step_progress), methods=["POST"])
    app.jinja_env.globals.update(step_block=step_block, goals_summary=lambda p: summary(db(), p["id"]))
    base_todo = M.quality_todo
    M.quality_todo = lambda d, p, user: base_todo(d, p, user) + todo(d, p, user)
    base_alerts = M.extra_alerts
    M.extra_alerts = lambda d, p, s: base_alerts(d, p, s) + alerts(d, p, s)
    base_fn = M.project_functions

    def project_functions(p, role=None, advanced=None, features=None):
        G = base_fn(p, role, advanced, features)
        grp = next((x for x in G if x.get("key") == "pilotage"), None)
        r = role or g.get("project_role") or M.project_role(p)
        shown = r != "owner"   # le propriétaire les voit sur la carte d'avancement et la page Pilotage
        if grp is not None and shown:
            grp["items"].insert(1, {"label": _("Objectifs du jour"), "desc": _("Prévus le matin, réalisés le soir, taux de tenue"),
                                    "url": url_for("daily_goals", project_id=p["id"]), "ic": "check"})
        return G
    M.project_functions = project_functions


def demo(d, ago):
    """Villa R+1 : étapes rangées par corps d'état, % de l'étape en cours, 12 journées d'objectifs du chef."""
    p = d.execute("SELECT * FROM projects WHERE name LIKE 'Villa R+1%'").fetchone()
    if not p:
        return
    PG.group_steps(d, p, p["owner_id"])
    cur = d.execute("SELECT * FROM steps WHERE project_id = ? AND status = 'en_cours' ORDER BY position LIMIT 1", (p["id"],)).fetchone()
    decl = d.execute("SELECT * FROM steps WHERE project_id = ? AND status = 'declare' ORDER BY position LIMIT 1", (p["id"],)).fetchone()
    nxt = d.execute("SELECT * FROM steps WHERE project_id = ? AND status = 'attente' ORDER BY position LIMIT 1", (p["id"],)).fetchone()
    target = cur or nxt
    if target:
        d.execute("UPDATE steps SET progress = 35, progress_src = 'chef', progress_at = ?, progress_by = ? WHERE id = ?", (ago(1), p["chef_id"], target["id"]))
    st_id = (target or decl or {"id": None})["id"]
    t = today()
    plan = [  # (jours en arrière, [(objectif, qté, unité, résultat, %, raison)])
        (12, [("Ferrailler les poteaux de l'angle nord", None, None, "fait", 100, None), ("Coffrer la poutre de la façade", 12, "ml", "fait", 100, None)]),
        (11, [("Couler les poteaux de l'angle nord", 1.8, "m³", "fait", 100, None), ("Monter les agglos du séjour", 30, "m²", "partiel", 60, "Agglos livrés à 14 h")]),
        (10, [("Finir les agglos du séjour", 12, "m²", "fait", 100, None), ("Chaînage du séjour", 18, "ml", "fait", 100, None)]),
        (9, [("Agglos des chambres 1 et 2", 45, "m²", "fait", 100, None)]),
        (8, [("Agglos de la cuisine", 25, "m²", "partiel", 50, "Pluie l'après-midi"), ("Réception du fer de 10", None, None, "fait", 100, None)]),
        (7, [("Finir les agglos de la cuisine", 13, "m²", "fait", 100, None), ("Coffrage des linteaux", 8, "u", "fait", 100, None)]),
        (5, [("Couler les linteaux", 8, "u", "fait", 100, None), ("Préparer le coffrage de la dalle basse", None, None, "fait", 100, None)]),
        (4, [("Hérisson et film de la dalle basse", 85, "m²", "fait", 100, None), ("Treillis soudé posé", 85, "m²", "partiel", 70, "Ouvriers absents le matin")]),
        (3, [("Finir le treillis soudé", 26, "m²", "fait", 100, None), ("Couler la dalle basse", 9, "m³", "fait", 100, None)]),
        (2, [("Arroser la dalle (cure)", None, None, "fait", 100, None), ("Nettoyer le chantier", None, None, "fait", 100, None)]),
        (1, [("Implanter les murs de l'étage", None, None, "fait", 100, None), ("Commander les agglos de l'étage", 900, "u", "non_fait", 0, "Quincaillerie en rupture")]),
        (0, [("Recevoir les agglos de l'étage", 900, "u", None, None, None), ("Monter les agglos de la chambre 3", 30, "m²", None, None, None),
             ("Photographier la dalle sèche", None, None, None, None, None)]),
    ]
    for back, goals in plan:
        day = (t - timedelta(days=back)).isoformat()
        for label, qty, unit, res, pct, why in goals:
            d.execute("INSERT INTO daily_goals (project_id, day, step_id, label, qty, unit, result, pct, done_qty, reason, created_by, created_at, "
                      "closed_at, closed_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (p["id"], day, st_id, label, qty, unit, res, pct, (qty * pct / 100) if qty and pct is not None else None, why,
                       p["chef_id"], ago(back), ago(back) if res else None, p["chef_id"] if res else None))
    d.commit()
