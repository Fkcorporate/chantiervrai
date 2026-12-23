"""Plan d'étapes détaillé par familles de travaux, et « Préciser mon projet » à la création du chantier.

Un module à part, branché sur l'application par init(module, pilotage) à la fin de app.py.

Le plan suit l'ordre d'un vrai chantier :
1. Gros œuvre : installation et terrassement, assainissement, fondations (semelles, radier ou pieux), soubassement et vide
   sanitaire, dalle basse, élévation et planchers niveau par niveau, toiture (charpente et tôles ou tuiles, ou dalle
   terrasse étanchée), menuiseries extérieures (hors d'eau, hors d'air).
2. Second œuvre : électricité, plomberie, climatisation, cloisons et faux plafonds, enduits, menuiseries intérieures.
3. Finitions et extérieurs : carrelage et faïence, appareillage, peinture, cour et raccordements (+ clôture, piscine…).
4. Réception : nettoyage, visite, levée des réserves, remise des clés.

La création reste rapide : tout ce qui suit est facultatif, rangé dans « Préciser mon projet ». Chaque étape garde son
corps d'état ; les corps d'état du chantier sont créés tout seuls, avec leur montant et leurs dates.
"""
from flask import g, flash, has_request_context, jsonify, redirect, request, url_for

from services.i18n import L, _

M = None
PG = None

FOUNDATIONS = {"semelles": L("Semelles et longrines (le plus courant)"), "radier": L("Radier (sol peu porteur)"),
               "pieux": L("Pieux (sol très mauvais, bord de lagune)")}
ROOFS = {"tole": L("Charpente et tôles"), "tuile": L("Charpente et tuiles"), "dalle": L("Toit-terrasse (dalle étanchée)")}
HVAC = {"non": L("Pas de climatisation"), "split": L("Climatiseurs individuels (splits)"), "centrale": L("Climatisation centrale")}
EXTRA_OPTIONS = {   # s'ajoutent aux options de ia_chantier (clôture, fosse, forage)
    "piscine": (L("Piscine"), 0.06, 30, ("piscine",)),
    "cour": (L("Cour pavée et allées"), 0.03, 12, ("pavé", "pave", "cour")),
    "jardin": (L("Espaces verts"), 0.015, 7, ("jardin", "gazon", "espaces verts")),
}
MIGRATIONS = {"projects": [("foundation", "TEXT"), ("crawl_space", "INTEGER NOT NULL DEFAULT 0"), ("roof", "TEXT"), ("hvac", "TEXT"),
                           ("rooms", "INTEGER"), ("bathrooms", "INTEGER"), ("soil_study", "TEXT")]}
SOIL = {"faite": L("Faite"), "a_faire": L("À faire avant les fondations"), "non": L("Non prévue")}


def opts_from(form):
    f = form or {}
    return {"foundation": f.get("x_foundation") if f.get("x_foundation") in FOUNDATIONS else "semelles",
            "crawl": str(f.get("x_crawl") or "") in ("1", "on", "true"),
            "roof": f.get("x_roof") if f.get("x_roof") in ROOFS else "tole",
            "hvac": f.get("x_hvac") if f.get("x_hvac") in HVAC else "non",
            "baths": max(0, min(M.to_int(f.get("x_baths"), 2) or 0, 20)) if str(f.get("x_baths") or "").strip() else 2,
            "standing": f.get("standing") if f.get("standing") in ("economique", "standard", "haut") else "standard",
            "soil": f.get("x_soil") == "a_faire"}


def plan(levels, foundation="semelles", crawl=False, roof="tole", hvac="non", baths=2, standing="standard", soil=False):
    """Étapes types : (nom, part du budget, jours, corps d'état). Les parts font 100 %."""
    levels = max(0, min(int(levels or 0), 10))
    fin = {"economique": 0.85, "standard": 1.0, "haut": 1.3}[standing]
    st = []
    a = st.append
    if soil:
        a((_("Étude de sol (géotechnique)"), 0.6, 10, "terrassement"))
    a((_("Installation de chantier, implantation et terrassement"), 2.5, 10, "terrassement"))
    a((_("Fouilles et réseaux d'assainissement enterrés"), 2.5, 10, "terrassement"))
    a(({"semelles": _("Fondations : semelles et longrines"), "radier": _("Fondations : radier"),
        "pieux": _("Fondations : pieux et longrines")}[foundation], {"semelles": 11, "radier": 13, "pieux": 16}[foundation],
       {"semelles": 25, "radier": 25, "pieux": 30}[foundation], "fondations"))
    a((_("Soubassement et vide sanitaire") if crawl else _("Soubassement"), 8 if crawl else 6, 22 if crawl else 15, "fondations"))
    a((_("Dalle basse"), 5, 12, "fondations"))
    slabs = levels + (1 if roof == "dalle" else 0)
    struct = 26 + (4 if roof == "dalle" else 0)
    share = struct / (levels + 1 + slabs)
    for k in range(levels + 1):
        a((_("Élévation des murs et poteaux") + (f" ({M.floor_name(k)})" if levels else ""), share, 30, "structure"))
        if k < levels:
            a((_("Dalle haute") + (f" ({M.floor_name(k + 1)})" if levels > 1 else ""), share, 25, "structure"))
    if roof == "dalle":
        a((_("Dalle de toiture (toit-terrasse)"), share, 25, "structure"))
        a((_("Étanchéité du toit-terrasse"), 4, 10, "toiture"))
    else:
        a((_("Charpente, couverture en tôles et zinguerie") if roof == "tole" else _("Charpente, couverture en tuiles et zinguerie"),
           8 if roof == "tole" else 10, 20 if roof == "tole" else 25, "toiture"))
    a((_("Menuiseries extérieures : portes et fenêtres"), 6 * fin, 15, "menuiserie_ext"))
    a((_("Électricité : gaines, câblage et tableau"), 5, 20, "electricite"))
    a((_("Plomberie : alimentation et évacuations"), 4 + 0.6 * max(0, baths - 2), 15, "plomberie"))
    if hvac == "split":
        a((_("Climatisation : liaisons et splits"), 3, 7, "cvc"))
    elif hvac == "centrale":
        a((_("Climatisation centrale et ventilation"), 6, 15, "cvc"))
    a((_("Cloisons, isolation et faux plafonds"), 4 * fin, 15, "cloisons"))
    a((_("Enduits intérieurs et extérieurs"), 5, 20, "revetements"))
    a((_("Menuiseries intérieures, escalier et garde-corps") if levels else _("Menuiseries intérieures et serrurerie"), 4 * fin, 12, "menuiserie_int"))
    a((_("Carrelage, faïence et sols"), 6 * fin, 20, "revetements"))
    a((_("Appareillage : prises, luminaires, sanitaires posés"), 2 * fin, 7, "electricite"))
    a((_("Peinture intérieure et extérieure"), 4 * fin, 15, "revetements"))
    a((_("Aménagements extérieurs : cour, VRD, raccordements"), 3, 12, "exterieurs"))
    a((_("Nettoyage, réception, levée des réserves et remise des clés"), 1, 10, "reception"))
    total = sum(w for _n, w, _d, _t in st)
    order = {"go": 0, "so": 1, "fin": 2, "rec": 3}
    st.sort(key=lambda x: order.get(PG.FAMILY_OF.get(x[3], "so"), 1))      # tri stable : l'ordre du chantier dans chaque famille
    return [(n, round(w / total, 4), d, t) for n, w, d, t in st]


def step_plan(levels, **kw):
    """Remplace app.step_plan : même forme (nom, part, jours), plan détaillé ; lit « Préciser mon projet » s'il est envoyé."""
    o = opts_from(request.form) if has_request_context() and request.method == "POST" else {}
    o.update(kw)
    return [(n, w, d) for n, w, d, _t in plan(levels, **o)]


def trade_for(name, levels=1, form=None):
    o = opts_from(form) if form is not None else {}
    for n, _w, _d, t in plan(levels, **o):
        if n == name:
            return t
    return PG.trade_of({"name": name, "trade": None})


def plan_propose_view():
    """Proposition de plan (ia_chantier) + le corps d'état de chaque étape, pour les ranger à la création."""
    form = request.get_json(silent=True) or request.form
    r = M.IACH.propose(form)
    lv = M.to_int(form.get("levels"), 1) or 0
    for s in r["steps"]:
        s["trade"] = trade_for(s["name"], lv, form)
        s["trade_label"] = str(PG.TRADE[s["trade"]][1])
        s["family"] = PG.FAMILY_OF.get(s["trade"], "so")
        s["subs"] = sub_names(s["name"], s["trade"])
    return jsonify(r)


def sub_names(name, trade):
    """Sous-étapes standard d'une étape, pour les montrer dès la création."""
    try:
        return [n for n, *_r in M.SOUSTACHES.template_for({"name": name, "trade": trade})]
    except Exception:
        return []


def default_plan():
    """Plan détaillé proposé dès l'ouverture du formulaire (R+1, montants à remplir)."""
    with_ctx = []
    for n, _w, d, t in plan(1):
        with_ctx.append((n, 0, d, t, str(PG.TRADE[t][1]), PG.FAMILY_OF.get(t, "so"), sub_names(n, t)))
    return with_ctx


def after_create(d, pid):
    """Formulaire de création : corps d'état des étapes, corps d'état du chantier, précisions, bureau de contrôle."""
    f = request.form
    trades = []
    for i in range(40):
        if f.get(f"step_name_{i}", "").strip():
            t = f.get(f"step_trade_{i}")
            trades.append(t if t in PG.TRADE else None)
    steps = d.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (pid,)).fetchall()
    for st, t in zip(steps, trades):
        d.execute("UPDATE steps SET trade = ? WHERE id = ?", (t or PG.trade_of({"name": st["name"], "trade": None}), st["id"]))
    p = d.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    me = M.current_user()
    o = opts_from(f)
    end = (f.get("x_end") or "").strip()[:10]
    try:
        end = M.date.fromisoformat(end).isoformat() if end else None
    except ValueError:
        end = None
    d.execute("UPDATE projects SET foundation = ?, crawl_space = ?, roof = ?, hvac = ?, rooms = ?, bathrooms = ?, "
              "contract_end = COALESCE(?, contract_end), permit_ref = COALESCE(?, permit_ref) WHERE id = ?",
              (o["foundation"] if f.get("x_foundation") else None, 1 if o["crawl"] else 0, o["roof"] if f.get("x_roof") else None,
               o["hvac"] if f.get("x_hvac") else None, M.to_int(f.get("x_rooms"), None) if (f.get("x_rooms") or "").strip() else None,
               o["baths"] if (f.get("x_baths") or "").strip() else None, end, (f.get("x_permit") or "").strip()[:80] or None, pid))
    area = lambda k: (lambda v: v if v and 0 < v < 1e7 else None)(M.to_float((f.get(k) or "").replace(" ", "")))
    d.execute("UPDATE projects SET surface_land = COALESCE(?, surface_land), "
              "land_title = COALESCE(?, land_title), soil_study = ? WHERE id = ?",
              (area("x_land"), (f.get("x_title") or "").strip()[:80] or None,
               f.get("x_soil") if f.get("x_soil") in SOIL else None, pid))
    email = (f.get("x_control") or "").strip().lower()
    if email:
        invite_control(d, p, email, me)
    email = (f.get("x_architect") or "").strip().lower()
    if email:
        invite_architect(d, p, email, me)


def invite_control(d, p, email, me):
    """Bureau de contrôle donné à la création : ajouté s'il a un compte vérifié du métier, invité par e-mail sinon."""
    if "@" not in email or "." not in email.split("@")[-1]:
        flash(_("Adresse du bureau de contrôle invalide : ajoutez-le plus tard dans le dossier du chantier."), "error")
        return
    u = d.execute("SELECT * FROM users WHERE email = ? AND deleted = 0", (email,)).fetchone()
    if u is None:
        M.ENT.invite_project_member(p, email, "controleur", me)
        flash(_("Invitation envoyée au bureau de contrôle (%(e)s).", e=email), "ok")
    elif u["verified"] and (u["role"] == "inspecteur" or (u["role"] == "pro" and u["profession"] == "bureau_controle")):
        d.execute("INSERT INTO project_members (project_id, user_id, role, created_at) VALUES (?,?,?,?)", (p["id"], u["id"], "controleur", M.now_iso()))
        M.notify(p["id"], [u["id"]], L("Vous suivez un nouveau chantier"),
                 L("%(name)s vous a ajouté au chantier « %(name2)s » : %(role)s.", name=me["name"], name2=p["name"], role=L("Bureau de contrôle")),
                 M.url_for("project", project_id=p["id"]), db=d)
    else:
        flash(_("Ce compte n'est pas un bureau de contrôle vérifié : ajoutez-le plus tard dans le dossier du chantier."), "error")


def invite_architect(d, p, email, me):
    """Architecte donné à la création : ajouté s'il a un compte d'architecte, invité par e-mail sinon (accès plans et maquette)."""
    if "@" not in email or "." not in email.split("@")[-1]:
        flash(_("Adresse de l'architecte invalide : ajoutez-le plus tard dans Intervenants."), "error")
        return
    u = d.execute("SELECT * FROM users WHERE email = ? AND deleted = 0", (email,)).fetchone()
    if u is None:
        M.ENT.invite_project_member(p, email, "architecte", me)
        flash(_("Invitation envoyée à l'architecte (%(e)s).", e=email), "ok")
    elif u["role"] == "pro" and u["profession"] == "architecte":
        d.execute("INSERT INTO project_members (project_id, user_id, role, created_at) VALUES (?,?,?,?)", (p["id"], u["id"], "architecte", M.now_iso()))
        M.notify(p["id"], [u["id"]], L("Vous suivez un nouveau chantier"),
                 L("%(name)s vous a ajouté au chantier « %(name2)s » : %(role)s.", name=me["name"], name2=p["name"], role=L("Architecte")),
                 M.url_for("project", project_id=p["id"]), db=d)
    else:
        flash(_("Ce compte n'est pas un compte d'architecte : ajoutez-le plus tard dans Intervenants."), "error")


def save_sheet(project_id):
    """Fiche du projet (propriétaire) : caractéristiques techniques enregistrées en même temps que le reste."""
    f = request.form
    if "x_tech" not in f:
        return
    d = M.get_db()
    pick = lambda k, ref: f.get(k) if f.get(k) in ref else None
    num = lambda k, hi: (lambda v: max(0, min(v, hi)) if v is not None else None)(M.to_int(f.get(k), None))
    d.execute("UPDATE projects SET soil_study = ?, foundation = ?, crawl_space = ?, roof = ?, hvac = ?, rooms = ?, bathrooms = ? WHERE id = ?",
              (pick("x_soil", SOIL), pick("x_foundation", FOUNDATIONS), 1 if f.get("x_crawl") else 0, pick("x_roof", ROOFS),
               pick("x_hvac", HVAC), num("x_rooms", 60), num("x_baths", 30), project_id))
    d.commit()


def can_upgrade(d, p):
    """Un chantier créé avec l'ancien plan court, où rien n'a encore été fait ni payé, peut passer au plan détaillé."""
    if not p or ("road_kind" in p.keys() and p["road_kind"]):
        return False
    steps = d.execute("SELECT * FROM steps WHERE project_id = ?", (p["id"],)).fetchall()
    if not steps or len(steps) > 12 or all(st["trade"] for st in steps) and len(steps) >= 14:
        return False
    if any(st["status"] not in ("attente", "en_cours") or (st["progress"] or 0) > 0 for st in steps):
        return False
    if d.execute("SELECT 1 FROM proofs WHERE project_id = ? LIMIT 1", (p["id"],)).fetchone():
        return False
    if d.execute("SELECT 1 FROM payment_records WHERE project_id = ? LIMIT 1", (p["id"],)).fetchone():
        return False
    return True


def upgrade_view(project_id):
    p = M.load_project(project_id, roles=("owner",))
    d = M.get_db()
    if not can_upgrade(d, p):
        flash(_("Ce chantier a déjà commencé : son plan ne se remplace plus. Ajoutez ou renommez les étapes une par une."), "error")
        return redirect(url_for("project", project_id=project_id, onglet="etapes"))
    old = d.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (project_id,)).fetchall()
    total = sum(st["amount"] or 0 for st in old)
    new = plan(p["levels"] or 0, foundation=p["foundation"] or "semelles", crawl=bool(p["crawl_space"]), roof=p["roof"] or "tole",
               hvac=p["hvac"] or "non", baths=p["bathrooms"] if p["bathrooms"] is not None else 2, soil=p["soil_study"] == "a_faire")
    d.execute("UPDATE daily_goals SET step_id = NULL, substep_id = NULL WHERE project_id = ?", (project_id,))
    d.execute("DELETE FROM steps WHERE project_id = ?", (project_id,))
    # corps d'état rangés depuis l'ancien plan, sans bordereau ni attachement : ils se refont tout seuls
    d.execute("DELETE FROM lots WHERE project_id = ? AND COALESCE(company, '') = '' AND user_id IS NULL AND paid = 0 "
              "AND id NOT IN (SELECT lot_id FROM bq_items) AND id NOT IN (SELECT lot_id FROM work_attachments)",
              (project_id,))
    left = total
    for i, (n, w, days, t) in enumerate(new):
        a = left if i == len(new) - 1 else int(round(total * w / 10000) * 10000)
        left -= a
        d.execute("INSERT INTO steps (project_id, position, name, amount, status, planned_days, started_at, trade) VALUES (?,?,?,?,?,?,?,?)",
                  (project_id, i, n, a, "en_cours" if i == 0 else "attente", days, M.now_iso() if i == 0 else None, t))
    M.seed_checks(d, project_id)
    me = M.current_user()
    M.log(project_id, L("Plan détaillé : %(a)s étapes remplacées par %(b)s, budget gardé", a=len(old), b=len(new)), d, me["id"])
    d.commit()
    flash(_("Plan détaillé en place : %(k)s étapes rangées par famille, même budget total.", k=len(new)), "ok")
    return redirect(url_for("project", project_id=project_id, onglet="etapes"))


def init(module, pilotage):
    global M, PG
    M, PG = module, pilotage
    app = M.app
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    M.step_plan = step_plan
    M.IACH.OPTIONS.update(EXTRA_OPTIONS)
    app.jinja_env.globals.update(X_SOIL=SOIL)
    M.default_plan = default_plan
    app.add_url_rule("/chantiers/<int:project_id>/plan-detaille", "plan_upgrade", M.login_required(upgrade_view), methods=["POST"])
    app.jinja_env.globals.update(can_upgrade_plan=lambda p: can_upgrade(M.get_db(), p))
    base_sheet = app.view_functions["project_sheet"]

    def project_sheet(project_id):
        r = base_sheet(project_id)
        if request.method == "POST" and g.get("project_role") == "owner":
            save_sheet(project_id)
        return r
    app.view_functions["project_sheet"] = project_sheet
    app.jinja_env.globals["PLAN_OPTIONS"] = {k: v[0] for k, v in M.IACH.OPTIONS.items()}
    app.view_functions["plan_propose"] = M.role_required("proprio", "pro")(plan_propose_view)
    orig = M.create_project

    def create_project(db, *a, **kw):
        pid = orig(db, *a, **kw)
        if has_request_context() and request.method == "POST" and request.endpoint == "new_project":
            after_create(db, pid)
        return pid
    M.create_project = create_project
    app.jinja_env.globals.update(X_FOUNDATIONS=FOUNDATIONS, X_ROOFS=ROOFS, X_HVAC=HVAC)
