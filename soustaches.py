"""Sous-étapes : chaque étape se découpe en tâches pondérées (fouilles, ferraillage, coulage…).

- Modèle standard selon le type d'étape (corps d'état + mots du nom), que le chef peut modifier.
- Chaque sous-étape a un poids et, au besoin, une quantité prévue (m³, m², ml, u) : le % de l'étape se calcule tout seul.
- Un coulage ne se coche pas tant que le contrôle du ferraillage de l'étape n'est pas conforme.
- Les objectifs du jour peuvent viser une sous-étape : leurs quantités s'ajoutent à la clôture de la journée.
- Le paiement reste à l'étape ; le propriétaire voit le détail replié.
"""
from flask import request, redirect, url_for, flash, abort
from services.i18n import L, _

M = PG = OBJ = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS substeps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    step_id INTEGER NOT NULL REFERENCES steps(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1,
    unit TEXT,
    qty_planned REAL,
    qty_done REAL NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    gate TEXT,
    updated_at TEXT,
    updated_by INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS idx_substeps_step ON substeps(step_id, position);
"""

UNITS = ("m³", "m²", "ml", "u")
MAX_SUBS = 12

# (mots du nom de l'étape, corps d'état, [(nom, poids, unité, verrou)]) — le premier qui correspond gagne.
# verrou : le contrôle de l'étape dont le nom contient ce mot doit être conforme avant de cocher la sous-étape.
T = lambda *rows: [r + (None,) * (4 - len(r)) for r in rows]
TEMPLATES = [
    (("installation", "implantation"), None, T(
        ("Installation et clôture de chantier", 15), ("Implantation et piquetage", 15),
        ("Décapage et terrassement", 45, "m³"), ("Évacuation des terres", 25, "m³"))),
    (("fouilles et réseaux", "assainissement"), None, T(
        ("Fouilles en tranchée", 35, "ml"), ("Pose des canalisations", 35, "ml"), ("Regards et fosse", 15, "u"), ("Remblai", 15))),
    (("radier",), None, T(
        ("Fouille et compactage", 15, "m³"), ("Béton de propreté", 10, "m²"), ("Ferraillage du radier", 30),
        ("Coulage du radier", 35, "m³", "ferraillage"), ("Cure du béton", 10))),
    (("pieux",), None, T(
        ("Forage des pieux", 30, "u"), ("Cages d'armatures", 20, "u"), ("Bétonnage des pieux", 30, "m³", "ferraillage"),
        ("Recépage et longrines", 20))),
    (("fondation", "semelle"), None, T(
        ("Implantation et fouilles", 15, "m³"), ("Béton de propreté", 10, "m²"), ("Ferraillage", 25), ("Coffrage", 15),
        ("Coulage du béton", 25, "m³", "ferraillage"), ("Décoffrage et remblai", 10))),
    (("soubassement",), None, T(
        ("Maçonnerie de soubassement", 40, "m²"), ("Chaînage bas", 25), ("Remblai et compactage", 20, "m³"),
        ("Traitement anti-termites", 15))),
    (("dalle basse",), None, T(
        ("Hérisson et compactage", 20, "m²"), ("Film et treillis soudé", 25, "m²"), ("Coulage de la dalle", 40, "m³", "ferraillage"),
        ("Cure du béton", 15))),
    (("dalle",), None, T(
        ("Coffrage et étaiement", 20, "m²"), ("Poutrelles et hourdis", 20, "m²"), ("Ferraillage", 20),
        ("Coulage de la dalle", 30, "m³", "ferraillage"), ("Cure et décoffrage", 10))),
    (("élévation", "elevation"), None, T(
        ("Ferraillage des poteaux", 15, "u"), ("Coulage des poteaux", 20, "u", "ferraillage"), ("Murs en agglos", 45, "m²"),
        ("Chaînages et linteaux", 20, "ml"))),
    (("étanchéité", "etancheite"), None, T(
        ("Forme de pente", 25, "m²"), ("Pose de l'étanchéité", 45, "m²"), ("Relevés et acrotères", 15, "ml"), ("Essai à l'eau", 15))),
    (("enduit",), None, T(("Enduits intérieurs", 50, "m²"), ("Enduits extérieurs", 50, "m²"))),
    (("carrelage",), None, T(("Chape", 25, "m²"), ("Carrelage des sols", 45, "m²"), ("Faïence", 20, "m²"), ("Plinthes", 10, "ml"))),
    (("peinture",), None, T(("Préparation et impression", 30, "m²"), ("Peinture intérieure", 40, "m²"), ("Peinture extérieure", 30, "m²"))),
    (("appareillage",), None, T(("Prises et interrupteurs", 40, "u"), ("Luminaires", 30, "u"), ("Sanitaires posés", 30, "u"))),
    (("piscine",), None, T(("Terrassement du bassin", 20, "m³"), ("Ferraillage et coulage", 35), ("Étanchéité et carrelage", 25, "m²"),
                            ("Filtration et mise en eau", 20))),
    ((), "terrassement", T(("Implantation", 20), ("Terrassement", 60, "m³"), ("Évacuation des terres", 20, "m³"))),
    ((), "toiture", T(("Charpente", 35), ("Couverture", 40, "m²"), ("Zinguerie et gouttières", 15, "ml"), ("Contrôle d'étanchéité", 10))),
    ((), "menuiserie_ext", T(("Précadres", 25, "u"), ("Fenêtres", 35, "u"), ("Portes extérieures", 30, "u"), ("Réglages et joints", 10))),
    ((), "electricite", T(("Saignées et gaines", 30, "ml"), ("Câblage", 30), ("Tableau électrique", 20), ("Essais", 20))),
    ((), "plomberie", T(("Alimentations", 35, "ml"), ("Évacuations", 35, "ml"), ("Réservoir et surpresseur", 15), ("Essai de pression", 15))),
    ((), "cvc", T(("Liaisons frigorifiques", 40, "ml"), ("Pose des unités", 40, "u"), ("Mise en service", 20))),
    ((), "cloisons", T(("Cloisons", 40, "m²"), ("Isolation", 25, "m²"), ("Faux plafonds", 35, "m²"))),
    ((), "menuiserie_int", T(("Portes intérieures", 50, "u"), ("Escalier et garde-corps", 30), ("Serrurerie", 20))),
    ((), "exterieurs", T(("Clôture et portail", 30, "ml"), ("Cour et allées", 40, "m²"), ("Raccordements eau et électricité", 30))),
    ((), "reception", T(("Nettoyage et repli du chantier", 20), ("Visite de réception", 20), ("Procès-verbal de réception (avec ou sans réserves)", 15),
                        ("Levée des réserves", 30), ("Remise des clés", 15))),
]
DEFAULT = T(("Préparation", 20), ("Exécution", 60), ("Finitions et nettoyage", 20))


def db():
    return M.get_db()


def template_for(st):
    n = (st["name"] or "").lower()
    trade = PG.trade_of(st)
    for words, tr, rows in TEMPLATES:
        if words and any(w in n for w in words):
            return rows
        if tr and not words and tr == trade:
            return rows
    return DEFAULT


def subs_of(d, step_id):
    return d.execute("SELECT * FROM substeps WHERE step_id = ? ORDER BY position, id", (step_id,)).fetchall()


def ensure(d, st):
    """Crée les sous-étapes standard d'une étape qui n'en a pas encore (sans toucher à son %)."""
    rows = subs_of(d, st["id"])
    if rows:
        return rows
    for i, (name, w, unit, gate) in enumerate(template_for(st)):
        d.execute("INSERT INTO substeps (project_id, step_id, position, name, weight, unit, gate) VALUES (?,?,?,?,?,?,?)",
                  (st["project_id"], st["id"], i, name, w, unit, gate))
    return subs_of(d, st["id"])


def frac(s):
    if s["done"]:
        return 1.0
    if s["qty_planned"]:
        return max(0.0, min(1.0, float(s["qty_done"] or 0) / float(s["qty_planned"])))
    return 0.0


def pct_of(rows):
    tw = sum(float(s["weight"] or 0) for s in rows)
    return round(sum(float(s["weight"] or 0) * frac(s) for s in rows) / tw * 100, 1) if tw else 0.0


def started(rows):
    return any(s["done"] or (s["qty_done"] or 0) > 0 for s in rows)


def has_progress(d, step_id):
    return started(subs_of(d, step_id))


def gate_ok(d, st, s):
    """Le contrôle visé (ex. ferraillage) doit être conforme s'il existe pour l'étape."""
    if not s["gate"]:
        return True
    chk = d.execute("SELECT status FROM step_checks WHERE step_id = ? AND lower(name) LIKE ?", (st["id"], f"%{s['gate']}%")).fetchall()
    return not chk or all(c["status"] == "conforme" for c in chk)


def recompute(d, st, uid):
    rows = subs_of(d, st["id"])
    if rows and st["status"] in ("en_cours", "attente"):
        PG.set_step_progress(d, st, pct_of(rows), "sous_etapes", uid)


def apply_updates(d, st, form, uid):
    """Champs du formulaire : d<id> (case terminée), q<id> (quantité faite), q0<id> (valeur affichée). Renvoie les refus."""
    refused = []
    for s in subs_of(d, st["id"]):
        sid = s["id"]
        if f"q0{sid}" not in form and f"d0{sid}" not in form:
            continue
        done = 1 if form.get(f"d{sid}") else 0
        qd = s["qty_done"] or 0
        raw = (form.get(f"q{sid}") or "").strip()
        if raw != (form.get(f"q0{sid}") or "").strip():
            v = M.to_float(raw)
            if v is not None and v >= 0:
                qd = min(v, float(s["qty_planned"]) * 1.5) if s["qty_planned"] else v
        if s["qty_planned"] and qd >= float(s["qty_planned"]):
            done = 1
        if (done or qd > (s["qty_done"] or 0)) and not s["done"] and not gate_ok(d, st, s):
            refused.append(s["name"])
            continue
        if done != s["done"] or abs(qd - (s["qty_done"] or 0)) > 1e-9:
            d.execute("UPDATE substeps SET done = ?, qty_done = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                      (done, qd, M.now_iso(), uid, sid))
    return refused


def add_goal_qty(d, goal, done_qty, uid):
    """Clôture du jour : la quantité faite d'un objectif lié à une sous-étape s'y ajoute (même unité ou unité vide)."""
    if not goal["substep_id"] or not done_qty:
        return
    s = d.execute("SELECT * FROM substeps WHERE id = ?", (goal["substep_id"],)).fetchone()
    if not s or s["done"] or not s["qty_planned"]:
        return
    if goal["unit"] and s["unit"] and goal["unit"].strip().lower() != s["unit"].lower():
        return
    st = d.execute("SELECT * FROM steps WHERE id = ?", (s["step_id"],)).fetchone()
    if not gate_ok(d, st, s):
        return
    qd = float(s["qty_done"] or 0) + float(done_qty)
    d.execute("UPDATE substeps SET qty_done = ?, done = ?, updated_at = ?, updated_by = ? WHERE id = ?",
              (qd, 1 if qd >= float(s["qty_planned"]) else 0, M.now_iso(), uid, s["id"]))


def can_edit(p):
    return OBJ.can_close(p)


def block(p, st):
    d = db()
    rows = ensure(d, st) if st["status"] in ("en_cours", "attente") else subs_of(d, st["id"])
    d.commit()
    if not rows:
        return None
    items = []
    for s in rows:
        items.append({"s": s, "pct": round(frac(s) * 100), "locked": not s["done"] and not gate_ok(d, st, s)})
    tw = sum(float(s["weight"] or 0) for s in rows) or 1
    return {"rows": items, "pct": pct_of(rows), "started": started(rows), "tw": tw,
            "done": sum(1 for s in rows if s["done"]), "n": len(rows),
            "editable": can_edit(p) and st["status"] in ("en_cours", "attente"), "UNITS": UNITS}


def page(project_id, step_id):
    p = M.load_project(project_id, roles=("owner", "chef", "intervenant"))
    d = db()
    st = d.execute("SELECT * FROM steps WHERE id = ? AND project_id = ?", (step_id, project_id)).fetchone()
    if not st:
        abort(404)
    back = redirect(url_for("step_page", project_id=project_id, step_id=step_id) + "#sous-etapes")
    if not can_edit(p):
        abort(403)
    if st["status"] not in ("en_cours", "attente"):
        flash(_("Cette étape est déclarée ou validée : son avancement ne se change plus."), "error")
        return back
    me = M.current_user()
    f = request.form
    action = f.get("action", "update")
    ensure(d, st)
    if action == "update":
        refused = apply_updates(d, st, f, me["id"])
        recompute(d, st, me["id"])
        st2 = d.execute("SELECT * FROM steps WHERE id = ?", (st["id"],)).fetchone()
        M.log(project_id, L("« %(s)s » : sous-étapes mises à jour, %(v)s %%", s=st["name"], v=round(st2["progress"] or 0)), d, me["id"])
        d.commit()
        for n in refused:
            flash(_("« %(n)s » : le contrôle du ferraillage doit être conforme avant de couler.", n=n), "error")
        if not refused:
            flash(_("Sous-étapes enregistrées : l'étape est à %(v)s %%.", v=round(st2["progress"] or 0)), "ok")
        return back
    if action == "add":
        name = (f.get("name") or "").strip()[:120]
        if not name:
            flash(_("Donnez un nom à la sous-étape."), "error")
            return back
        if len(subs_of(d, st["id"])) >= MAX_SUBS:
            flash(_("%(n)s sous-étapes au plus par étape.", n=MAX_SUBS), "error")
            return back
        w = M.to_float(f.get("weight")) or 10
        unit = f.get("unit") if f.get("unit") in UNITS else None
        q = M.to_float(f.get("qty")) if unit else None
        pos = (d.execute("SELECT MAX(position) FROM substeps WHERE step_id = ?", (st["id"],)).fetchone()[0] or 0) + 1
        d.execute("INSERT INTO substeps (project_id, step_id, position, name, weight, unit, qty_planned) VALUES (?,?,?,?,?,?,?)",
                  (project_id, st["id"], pos, name, max(1.0, min(100.0, w)), unit, q if q and q > 0 else None))
        recompute(d, st, me["id"]) if has_progress(d, st["id"]) else None
        d.commit()
        return back
    if action == "plan":
        for s in subs_of(d, st["id"]):
            q = (f.get(f"qp{s['id']}") or "").strip()
            w = M.to_float(f.get(f"w{s['id']}"))
            v = M.to_float(q) if q else None
            d.execute("UPDATE substeps SET qty_planned = ?, weight = ? WHERE id = ?",
                      (v if v and v > 0 and s["unit"] else None, max(1.0, min(100.0, w)) if w else s["weight"], s["id"]))
        recompute(d, st, me["id"]) if has_progress(d, st["id"]) else None
        d.commit()
        flash(_("Quantités prévues enregistrées."), "ok")
        return back
    if action == "delete":
        s = d.execute("SELECT * FROM substeps WHERE id = ? AND step_id = ?", (M.to_int(f.get("sub_id")), st["id"])).fetchone()
        if not s:
            abort(404)
        if len(subs_of(d, st["id"])) <= 1:
            flash(_("Gardez au moins une sous-étape."), "error")
            return back
        d.execute("DELETE FROM substeps WHERE id = ?", (s["id"],))
        d.execute("UPDATE daily_goals SET substep_id = NULL WHERE substep_id = ?", (s["id"],))
        recompute(d, st, me["id"]) if has_progress(d, st["id"]) else None
        d.commit()
        return back
    abort(400)


def options(d, steps):
    """Pour les objectifs du jour : sous-étapes des étapes ouvertes, par étape."""
    out = {}
    for st in steps:
        if st["status"] in ("en_cours", "attente"):
            out[st["id"]] = [s for s in ensure(d, st) if not s["done"]]
    d.commit()
    return out


def init(module, pilotage, objectifs):
    global M, PG, OBJ
    M, PG, OBJ = module, pilotage, objectifs
    M.SCHEMA += SCHEMA
    M.MIGRATIONS.setdefault("daily_goals", []).append(("substep_id", "INTEGER"))
    app = M.app
    app.add_url_rule("/chantiers/<int:project_id>/etapes/<int:step_id>/sous-etapes", "substeps_update",
                     M.login_required(page), methods=["POST"])
    app.jinja_env.globals.update(substeps_block=block)
    objectifs.SUB = module_ref()
    base = PG.set_step_progress

    def set_step_progress(d, st, pct, src, user_id=None):
        # Une étape suivie par sous-étapes : l'IA et les saisies globales ne remplacent pas le calcul
        if src not in ("sous_etapes",) and has_progress(d, st["id"]):
            return
        return base(d, st, pct, src, user_id)
    PG.set_step_progress = set_step_progress


def module_ref():
    import sys
    return sys.modules[__name__]


def demo(d, ago):
    """Villa R+1 : l'élévation des murs suivie par sous-étapes (≈ 35 %), objectifs du jour liés."""
    p = d.execute("SELECT * FROM projects WHERE name LIKE 'Villa R+1%'").fetchone()
    if not p:
        return
    st = d.execute("SELECT * FROM steps WHERE project_id = ? AND status IN ('en_cours', 'attente') ORDER BY position LIMIT 1",
                   (p["id"],)).fetchone()
    if not st:
        return
    rows = ensure(d, st)
    # 12 poteaux sont coulés : le ferraillage a été contrôlé conforme avant
    d.execute("UPDATE step_checks SET status = 'conforme', checked_at = COALESCE(checked_at, ?) WHERE step_id = ? AND lower(name) LIKE '%ferraillage%'",
              (ago(4), st["id"]))
    plan = {"Ferraillage des poteaux": (16, 16), "Coulage des poteaux": (16, 12), "Murs en agglos": (180, 30), "Chaînages et linteaux": (96, 0)}
    for s in rows:
        if s["name"] in plan:
            q, done = plan[s["name"]]
            d.execute("UPDATE substeps SET qty_planned = ?, qty_done = ?, done = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                      (q, done, 1 if done >= q else 0, ago(1), p["chef_id"], s["id"]))
    base_pct = pct_of(subs_of(d, st["id"]))
    d.execute("UPDATE steps SET progress = ?, progress_src = 'sous_etapes', progress_at = ?, progress_by = ? WHERE id = ?",
              (base_pct, ago(1), p["chef_id"], st["id"]))
    murs = next((s for s in subs_of(d, st["id"]) if s["name"] == "Murs en agglos"), None)
    if murs:
        d.execute("UPDATE daily_goals SET substep_id = ? WHERE project_id = ? AND step_id = ? AND unit = 'm²'", (murs["id"], p["id"], st["id"]))
