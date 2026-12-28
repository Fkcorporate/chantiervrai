"""Promotion immobilière : logements, ventes et appels de fonds, espace acquéreur.

Un module à part, branché sur l'application par init(module) à la fin de app.py (comme qualite.py).
Il ne s'affiche que pour une entreprise qui l'active (page Entreprise) : les particuliers, les chefs et les autres
professionnels ne le voient jamais.

- Logements : chaque programme a ses logements (bâtiment, numéro, type, surface, prix), vendus ou non.
  Le stade d'un logement est celui du programme ; ses réserves de fin de travaux sont suivies une par une.
- Ventes et appels de fonds : un échéancier type par programme (réservation, fondations, gros œuvre, hors d'eau,
  achèvement, remise des clés), chaque appel lié à une étape. Quand l'étape est validée sur preuves, l'appel part
  tout seul à chaque acquéreur ; l'acquéreur déclare son paiement, le promoteur le confirme ; retards et relances.
- Espace acquéreur : invité par un lien, l'acheteur ne voit que son logement : avancement, photos vérifiées du
  programme, ce qu'il doit payer, ses réserves. Rien sur les autres acquéreurs, les sous-traitants ou l'argent du chantier.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from flask import abort, flash, g, has_request_context, redirect, render_template, request, session, url_for

from services.i18n import L, _

M = None
ENT = None

DUE_DAYS = 15            # délai de paiement d'un appel de fonds
UNIT_STATUS = {"disponible": L("Disponible"), "reserve": L("Réservé"), "vendu": L("Vendu"), "livre": L("Livré")}
CALL_STATUS = {"appele": L("À payer"), "declare": L("Paiement déclaré"), "paye": L("Payé")}
KINDS = ("Studio", "T2", "T3", "T4", "T5", "Villa duplex", "Villa basse", "Bureau", "Commerce")
SALE_TRIGGER = "vente"   # appel dû à la réservation
KEYS_TRIGGER = "cles"    # appel dû à la remise des clés

SCHEMA = """
CREATE TABLE IF NOT EXISTS units (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    building TEXT NOT NULL DEFAULT '',
    code TEXT NOT NULL,
    kind TEXT,
    floor TEXT,
    surface REAL,
    price INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'disponible',
    buyer_user_id INTEGER REFERENCES users(id),
    buyer_name TEXT,
    buyer_email TEXT,
    buyer_phone TEXT,
    buyer_city TEXT,
    invite_hash TEXT,
    invited_at TEXT,
    reserved_at TEXT,
    sold_at TEXT,
    keys_at TEXT,
    note TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS unit_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    label TEXT NOT NULL,
    pct REAL NOT NULL,
    trigger TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fund_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    unit_id INTEGER NOT NULL REFERENCES units(id) ON DELETE CASCADE,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    schedule_id INTEGER NOT NULL REFERENCES unit_schedules(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    pct REAL NOT NULL,
    amount INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'appele',
    called_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    declared_at TEXT,
    declared_ref TEXT,
    paid_at TEXT,
    pay_ref TEXT,
    reminded_at TEXT,
    note TEXT,
    UNIQUE (unit_id, schedule_id)
);
CREATE TABLE IF NOT EXISTS unit_reserves (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    unit_id INTEGER NOT NULL REFERENCES units(id) ON DELETE CASCADE,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ouverte',
    created_by INTEGER,
    created_at TEXT NOT NULL,
    lifted_at TEXT,
    lifted_by INTEGER
);
CREATE INDEX IF NOT EXISTS idx_units_project ON units(project_id);
CREATE INDEX IF NOT EXISTS idx_units_buyer ON units(buyer_user_id);
CREATE INDEX IF NOT EXISTS idx_calls_project ON fund_calls(project_id);
"""
MIGRATIONS = {"organizations": [("promotion", "INTEGER NOT NULL DEFAULT 0")]}


def now():
    return M.now_iso()


def db():
    return M.get_db()


def money(v):
    return M.fcfa_txt(v or 0)


# --------------------------------------------------------------------------
# Qui voit quoi
# --------------------------------------------------------------------------
def org_enabled(org_id):
    if not org_id:
        return False
    r = db().execute("SELECT promotion FROM organizations WHERE id = ?", (org_id,)).fetchone()
    return bool(r and r["promotion"])


def enabled(p):
    keys = p.keys() if hasattr(p, "keys") else ()
    return "org_id" in keys and org_enabled(p["org_id"])


def can_manage(p):
    """Direction, conducteurs et finance du promoteur : ceux qui ont le chantier en propriétaire (ou l'admin)."""
    role = g.get("project_role") or M.project_role(p)
    return role in ("owner", "admin") and g.get("member_role") != "lecteur"


def load_managed(project_id):
    p = M.load_project(project_id, roles=("owner", "admin"))
    if not enabled(p):
        abort(404)
    if g.get("member_role") == "lecteur" and request.method == "POST":
        abort(403)
    return p


def my_units(user):
    if not user:
        return []
    return db().execute("SELECT u.*, p.name AS project_name FROM units u JOIN projects p ON p.id = u.project_id "
                        "WHERE u.buyer_user_id = ? ORDER BY u.id", (user["id"],)).fetchall()


def buyer_only(user):
    """Un acquéreur qui n'a aucun chantier à lui : son application, c'est son logement."""
    if not user or user["role"] != "proprio":
        return False
    if not db().execute("SELECT 1 FROM units WHERE buyer_user_id = ? LIMIT 1", (user["id"],)).fetchone():
        return False
    return not M.user_projects(user)


def buyer_only_cached(user):
    from flask import g as _g
    if not user:
        return False
    k = ("buyer_only", user["id"])
    c = _g.setdefault("_buyer_only", {})
    if k not in c:
        c[k] = buyer_only(user)
    return c[k]


# --------------------------------------------------------------------------
# Échéancier type et appels de fonds
# --------------------------------------------------------------------------
DEFAULT_SCHEDULE = [(L("Réservation"), 20, SALE_TRIGGER), (L("Fondations achevées"), 15, "fond"), (L("Gros œuvre"), 25, "milieu"),
                    (L("Hors d'eau (toiture)"), 20, "toit"), (L("Achèvement des travaux"), 15, "fin"), (L("Remise des clés"), 5, KEYS_TRIGGER)]


def default_schedule(p, d=None):
    """Échéancier conseillé, accroché aux étapes du programme (modifiable)."""
    d = d or db()
    steps = d.execute("SELECT id, name FROM steps WHERE project_id = ? ORDER BY position", (p["id"],)).fetchall()
    if not steps:
        return
    find = lambda word: next((s["id"] for s in steps if word in s["name"].lower()), None)
    last = steps[-1]["id"]
    roof = find("toit")
    if roof == last and len(steps) > 1:
        roof = steps[-2]["id"]
    pick = {"fond": find("fondation") or steps[0]["id"], "milieu": steps[len(steps) // 2]["id"], "toit": roof or steps[max(0, len(steps) - 2)]["id"],
            "fin": last}
    for i, (label, pct, trig) in enumerate(DEFAULT_SCHEDULE):
        t = trig if trig in (SALE_TRIGGER, KEYS_TRIGGER) else f"etape:{pick[trig]}"
        d.execute("INSERT INTO unit_schedules (project_id, position, label, pct, trigger) VALUES (?,?,?,?,?)",
                  (p["id"], i, label.render(I18N_LANG()), pct, t))


def I18N_LANG():
    return M.I18N.current_lang() if has_request_context() else M.I18N.DEFAULT


def schedule_of(p):
    d = db()
    rows = d.execute("SELECT * FROM unit_schedules WHERE project_id = ? ORDER BY position", (p["id"],)).fetchall()
    if not rows:
        default_schedule(p)
        d.commit()
        rows = d.execute("SELECT * FROM unit_schedules WHERE project_id = ? ORDER BY position", (p["id"],)).fetchall()
    return rows


def step_done(st):
    return st and st["status"] in ("versement", "paye")


def triggered(d, unit, item):
    """L'appel est-il dû, et depuis quand ? (date ou None)"""
    t = item["trigger"]
    if unit["status"] not in ("reserve", "vendu", "livre"):
        return None
    if t == SALE_TRIGGER:
        return unit["reserved_at"] or unit["sold_at"] or now()
    if t == KEYS_TRIGGER:
        return unit["keys_at"] if unit["status"] == "livre" else None
    if t.startswith("etape:"):
        st = d.execute("SELECT * FROM steps WHERE id = ?", (int(t.split(":")[1]),)).fetchone()
        if step_done(st):
            return now()
    return None


def sync(d, p, notify_buyers=True):
    """Crée les appels de fonds devenus dus (idempotent). Renvoie les appels créés."""
    made = []
    sched = d.execute("SELECT * FROM unit_schedules WHERE project_id = ? ORDER BY position", (p["id"],)).fetchall()
    if not sched:
        return made
    for u in d.execute("SELECT * FROM units WHERE project_id = ? AND status IN ('reserve', 'vendu', 'livre')", (p["id"],)).fetchall():
        for it in sched:
            if d.execute("SELECT 1 FROM fund_calls WHERE unit_id = ? AND schedule_id = ?", (u["id"], it["id"])).fetchone():
                continue
            when = triggered(d, u, it)
            if not when:
                continue
            amount = int(round(u["price"] * it["pct"] / 100))
            due = (datetime.fromisoformat(when) + timedelta(days=DUE_DAYS)).isoformat(timespec="seconds")
            cid = d.execute("INSERT INTO fund_calls (unit_id, project_id, schedule_id, label, pct, amount, status, called_at, due_at) "
                            "VALUES (?,?,?,?,?,?,?,?,?)", (u["id"], p["id"], it["id"], it["label"], it["pct"], amount, "appele", when, due)).lastrowid
            made.append(cid)
            if notify_buyers and u["buyer_user_id"]:
                M.notify(p["id"], [u["buyer_user_id"]], L("Appel de fonds : %(l)s", l=it["label"]),
                         L("Logement %(u)s : %(a)s FCFA à régler avant le %(d)s. L'étape est validée sur photos vérifiées.",
                           u=u["code"], a=money(amount), d=due[:10]), url_for("buyer_unit", unit_id=u["id"]) + "#paiements",
                         important=True, db=d)
    return made


def late(call):
    return call["status"] == "appele" and call["due_at"] < now()


def unit_money(d, unit_id):
    r = d.execute("SELECT COALESCE(SUM(amount), 0) AS called, COALESCE(SUM(CASE WHEN status = 'paye' THEN amount END), 0) AS paid, "
                  "COALESCE(SUM(CASE WHEN status = 'appele' AND due_at < ? THEN amount END), 0) AS late FROM fund_calls WHERE unit_id = ?",
                  (now(), unit_id)).fetchone()
    return dict(r)


def stage(p):
    """Où en est le programme (donc chaque logement) : étape en cours et pourcentage validé."""
    d = db()
    steps = d.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (p["id"],)).fetchall()
    total = sum(s["amount"] for s in steps) or 1
    done = sum(s["amount"] for s in steps if step_done(s))
    cur = next((s for s in steps if not step_done(s)), None)
    return {"pct": round(100 * done / total), "current": cur, "steps": steps, "finished": cur is None}


# --------------------------------------------------------------------------
# Pages du promoteur
# --------------------------------------------------------------------------
def units_page(project_id):
    p = load_managed(project_id)
    d = db()
    if request.method == "POST":
        f = request.form
        building = f.get("building", "").strip()[:20]
        prefix = f.get("prefix", "").strip()[:8]
        a, b = M.to_int(f.get("from"), 1), M.to_int(f.get("to"), 1)
        price = M.to_int(f.get("price"))
        kind = f.get("kind") if f.get("kind") in KINDS else None
        surface = M.to_float(f.get("surface")) or None
        if not 1 <= a <= b or b - a > 199 or price <= 0:
            flash(_("Indiquez les numéros (de … à …, 200 au plus) et le prix de vente."), "error")
        else:
            n = 0
            for k in range(a, b + 1):
                code = f"{prefix}{k:02d}"
                if d.execute("SELECT 1 FROM units WHERE project_id = ? AND building = ? AND code = ?", (project_id, building, code)).fetchone():
                    continue
                d.execute("INSERT INTO units (project_id, building, code, kind, surface, price, created_at) VALUES (?,?,?,?,?,?,?)",
                          (project_id, building, code, kind, surface, price, now()))
                n += 1
            M.log(project_id, L("%(n)s logement(s) ajouté(s) au programme", n=n), d, M.current_user()["id"])
            d.commit()
            flash(_("%(n)s logement(s) ajouté(s).", n=n), "ok")
        return redirect(url_for("units_page", project_id=project_id))
    schedule_of(p)
    sync(d, p)
    d.commit()
    units = [dict(u) for u in d.execute("SELECT * FROM units WHERE project_id = ? ORDER BY building, code", (project_id,))]
    open_res = {r["unit_id"]: r["n"] for r in d.execute("SELECT unit_id, COUNT(*) AS n FROM unit_reserves WHERE project_id = ? "
                                                        "AND status = 'ouverte' GROUP BY unit_id", (project_id,))}
    for u in units:
        u["money"] = unit_money(d, u["id"])
        u["reserves"] = open_res.get(u["id"], 0)
    buildings = {}
    for u in units:
        buildings.setdefault(u["building"] or _("Programme"), []).append(u)
    kpi = sales_kpi(d, [project_id])
    return render_template("promo_units.html", p=p, buildings=buildings, kpi=kpi, st=stage(p), KINDS=KINDS,
                           UNIT_STATUS=M.tr(UNIT_STATUS), n_units=len(units))


def sales_kpi(d, project_ids):
    if not project_ids:
        return {"units": 0, "sold": 0, "reserved": 0, "free": 0, "delivered": 0, "revenue": 0, "called": 0, "paid": 0, "late": 0, "late_n": 0, "declared": 0}
    q = ",".join("?" * len(project_ids))
    u = d.execute(f"SELECT COUNT(*) AS n, SUM(status = 'vendu') AS sold, SUM(status = 'reserve') AS reserved, SUM(status = 'disponible') AS free, "
                  f"SUM(status = 'livre') AS delivered, COALESCE(SUM(CASE WHEN status != 'disponible' THEN price END), 0) AS revenue "
                  f"FROM units WHERE project_id IN ({q})", project_ids).fetchone()
    c = d.execute(f"SELECT COALESCE(SUM(amount), 0) AS called, COALESCE(SUM(CASE WHEN status = 'paye' THEN amount END), 0) AS paid, "
                  f"COALESCE(SUM(CASE WHEN status = 'appele' AND due_at < ? THEN amount END), 0) AS late, "
                  f"SUM(CASE WHEN status = 'appele' AND due_at < ? THEN 1 ELSE 0 END) AS late_n, SUM(status = 'declare') AS declared "
                  f"FROM fund_calls WHERE project_id IN ({q})", [now(), now()] + list(project_ids)).fetchone()
    return {"units": u["n"] or 0, "sold": (u["sold"] or 0) + (u["delivered"] or 0), "reserved": u["reserved"] or 0, "free": u["free"] or 0,
            "delivered": u["delivered"] or 0, "revenue": u["revenue"] or 0, "called": c["called"], "paid": c["paid"], "late": c["late"],
            "late_n": c["late_n"] or 0, "declared": c["declared"] or 0}


def unit_page(project_id, unit_id):
    p = load_managed(project_id)
    d = db()
    u = d.execute("SELECT * FROM units WHERE id = ? AND project_id = ?", (unit_id, project_id)).fetchone()
    if not u:
        abort(404)
    me = M.current_user()
    back = redirect(url_for("unit_page", project_id=project_id, unit_id=unit_id))
    if request.method == "POST":
        f = request.form
        a = f.get("action")
        if a == "vendre":
            name = f.get("buyer_name", "").strip()[:120]
            email = f.get("buyer_email", "").strip().lower()[:160]
            if not name:
                flash(_("Indiquez le nom de l'acquéreur."), "error")
                return back
            status = "vendu" if f.get("status") == "vendu" else "reserve"
            price = M.to_int(f.get("price"), u["price"]) or u["price"]
            d.execute("UPDATE units SET status = ?, buyer_name = ?, buyer_email = ?, buyer_phone = ?, buyer_city = ?, price = ?, "
                      "reserved_at = COALESCE(reserved_at, ?), sold_at = CASE WHEN ? = 'vendu' THEN COALESCE(sold_at, ?) ELSE sold_at END "
                      "WHERE id = ?", (status, name, email or None, f.get("buyer_phone", "").strip()[:40] or None,
                                       f.get("buyer_city", "").strip()[:80] or None, price, now(), status, now(), unit_id))
            M.log(project_id, L("Logement %(u)s %(s)s à %(n)s (%(a)s FCFA)", u=u["code"], s=UNIT_STATUS[status], n=name, a=money(price)), d, me["id"])
            d.commit()
            sync(d, p)
            d.commit()
            flash(_("Logement %(u)s : %(s)s. Le premier appel de fonds est prêt.", u=u["code"], s=_(UNIT_STATUS[status]).lower()), "ok")
        elif a == "signer" and u["status"] == "reserve":
            d.execute("UPDATE units SET status = 'vendu', sold_at = ? WHERE id = ?", (now(), unit_id))
            M.log(project_id, L("Vente du logement %(u)s signée", u=u["code"]), d, me["id"])
            d.commit()
            flash(_("Vente signée."), "ok")
        elif a == "inviter":
            if not u["buyer_name"]:
                abort(400)
            token = secrets.token_urlsafe(24)
            d.execute("UPDATE units SET invite_hash = ?, invited_at = ? WHERE id = ?", (hashlib.sha256(token.encode()).hexdigest(), now(), unit_id))
            d.commit()
            link = ENT.abs_url(url_for("buyer_invite", token=token))
            session["promo_link"] = {"unit": unit_id, "link": link}
            if u["buyer_email"]:
                ENT.mail(u["buyer_email"], M.I18N.DEFAULT, "acquereur", L("Suivez la construction de votre logement %(u)s", u=u["code"]),
                         L("Votre logement, en direct"),
                         L("%(o)s vous ouvre un espace pour suivre la construction de votre logement %(u)s du programme « %(p)s » : "
                           "avancement, photos vérifiées sur le chantier, appels de fonds et paiements.", o=org_name(p), u=u["code"], p=p["name"]),
                         L("Voir mon logement"), link)
                flash(_("Invitation envoyée à %(e)s. Vous pouvez aussi partager le lien.", e=u["buyer_email"]), "ok")
            else:
                flash(_("Lien d'invitation créé : partagez-le par WhatsApp ou SMS."), "ok")
        elif a in ("payer", "confirmer", "rejeter", "relancer"):
            c = d.execute("SELECT * FROM fund_calls WHERE id = ? AND unit_id = ?", (M.to_int(f.get("call_id")), unit_id)).fetchone()
            if not c:
                abort(404)
            if a in ("payer", "confirmer") and c["status"] in ("appele", "declare"):
                ref = f.get("pay_ref", "").strip()[:80] or c["declared_ref"]
                d.execute("UPDATE fund_calls SET status = 'paye', paid_at = ?, pay_ref = ? WHERE id = ?", (now(), ref, c["id"]))
                M.log(project_id, L("Appel de fonds « %(l)s » du logement %(u)s encaissé : %(a)s FCFA", l=c["label"], u=u["code"], a=money(c["amount"])), d, me["id"])
                if u["buyer_user_id"]:
                    M.notify(project_id, [u["buyer_user_id"]], L("Paiement reçu"),
                             L("%(l)s : %(a)s FCFA bien reçus pour le logement %(u)s. Merci.", l=c["label"], a=money(c["amount"]), u=u["code"]),
                             url_for("buyer_unit", unit_id=unit_id) + "#paiements", db=d)
                M.emit_event(d, project_id, "appel_fonds.paye", {"logement": u["code"], "appel": c["label"], "montant": c["amount"], "reference": ref})
                flash(_("Paiement enregistré."), "ok")
            elif a == "rejeter" and c["status"] == "declare":
                note = f.get("note", "").strip()[:300]
                if not note:
                    flash(_("Dites à l'acquéreur ce qui ne va pas."), "error")
                    return back
                d.execute("UPDATE fund_calls SET status = 'appele', note = ? WHERE id = ?", (note, c["id"]))
                if u["buyer_user_id"]:
                    M.notify(project_id, [u["buyer_user_id"]], L("Paiement non retrouvé"), L("%(l)s : %(m)s", l=c["label"], m=note),
                             url_for("buyer_unit", unit_id=unit_id) + "#paiements", important=True, db=d)
                flash(_("L'acquéreur est prévenu."), "ok")
            elif a == "relancer" and c["status"] == "appele":
                d.execute("UPDATE fund_calls SET reminded_at = ? WHERE id = ?", (now(), c["id"]))
                if u["buyer_user_id"]:
                    M.notify(project_id, [u["buyer_user_id"]], L("Rappel : appel de fonds à régler"),
                             L("Logement %(u)s, %(l)s : %(a)s FCFA, à régler depuis le %(d)s.", u=u["code"], l=c["label"], a=money(c["amount"]), d=c["due_at"][:10]),
                             url_for("buyer_unit", unit_id=unit_id) + "#paiements", important=True, db=d)
                elif u["buyer_email"]:
                    ENT.mail(u["buyer_email"], M.I18N.DEFAULT, "rappel", L("Rappel : appel de fonds %(l)s", l=c["label"]), L("Appel de fonds à régler"),
                             L("Logement %(u)s, %(l)s : %(a)s FCFA, à régler depuis le %(d)s.", u=u["code"], l=c["label"], a=money(c["amount"]), d=c["due_at"][:10]))
                M.log(project_id, L("Relance de l'acquéreur du logement %(u)s pour « %(l)s »", u=u["code"], l=c["label"]), d, me["id"])
                flash(_("Relance envoyée."), "ok")
            d.commit()
        elif a == "reserve":
            label = f.get("label", "").strip()[:200]
            if label:
                d.execute("INSERT INTO unit_reserves (unit_id, project_id, label, created_by, created_at) VALUES (?,?,?,?,?)",
                          (unit_id, project_id, label, me["id"], now()))
                if u["buyer_user_id"]:
                    M.notify(project_id, [u["buyer_user_id"]], L("Réserve notée sur votre logement"), label,
                             url_for("buyer_unit", unit_id=unit_id) + "#reserves", db=d)
                d.commit()
                flash(_("Réserve ajoutée."), "ok")
        elif a == "lever":
            r = d.execute("SELECT * FROM unit_reserves WHERE id = ? AND unit_id = ?", (M.to_int(f.get("reserve_id")), unit_id)).fetchone()
            if r and r["status"] == "ouverte":
                d.execute("UPDATE unit_reserves SET status = 'levee', lifted_at = ?, lifted_by = ? WHERE id = ?", (now(), me["id"], r["id"]))
                if u["buyer_user_id"]:
                    M.notify(project_id, [u["buyer_user_id"]], L("Réserve levée"), r["label"], url_for("buyer_unit", unit_id=unit_id) + "#reserves", db=d)
                d.commit()
                flash(_("Réserve levée."), "ok")
        elif a == "cles" and u["status"] in ("vendu", "reserve"):
            d.execute("UPDATE units SET status = 'livre', keys_at = ? WHERE id = ?", (now(), unit_id))
            n_open = d.execute("SELECT COUNT(*) FROM unit_reserves WHERE unit_id = ? AND status = 'ouverte'", (unit_id,)).fetchone()[0]
            M.log(project_id, L("Clés du logement %(u)s remises", u=u["code"]) + (L(" avec %(n)s réserve(s)", n=n_open) if n_open else ""), d, me["id"])
            d.commit()
            sync(d, p)
            d.commit()
            flash(_("Clés remises. Le dernier appel de fonds est parti."), "ok")
        return back
    sync(d, p)
    d.commit()
    u = d.execute("SELECT * FROM units WHERE id = ?", (unit_id,)).fetchone()
    calls = [dict(c, late=late(c)) for c in d.execute("SELECT * FROM fund_calls WHERE unit_id = ? ORDER BY called_at, id", (unit_id,))]
    sched = schedule_of(p)
    called_ids = {c["schedule_id"] for c in calls}
    upcoming = [dict(s) for s in sched if s["id"] not in called_ids]
    reserves = d.execute("SELECT * FROM unit_reserves WHERE unit_id = ? ORDER BY status DESC, id", (unit_id,)).fetchall()
    link = session.pop("promo_link", None)
    link = link["link"] if link and link.get("unit") == unit_id else None
    return render_template("promo_unit.html", p=p, u=u, calls=calls, upcoming=upcoming, reserves=reserves, st=stage(p),
                           money=unit_money(d, unit_id), invite_link=link, UNIT_STATUS=M.tr(UNIT_STATUS), CALL_STATUS=M.tr(CALL_STATUS),
                           trigger_label=trigger_label, photos=latest_photos(p, 6))


def trigger_label(p, t):
    if t == SALE_TRIGGER:
        return _("À la réservation")
    if t == KEYS_TRIGGER:
        return _("À la remise des clés")
    if t.startswith("etape:"):
        st = db().execute("SELECT name FROM steps WHERE id = ?", (int(t.split(":")[1]),)).fetchone()
        return _("Étape validée : %(s)s", s=st["name"]) if st else "?"
    return t


def sales_page(project_id):
    p = load_managed(project_id)
    d = db()
    if request.method == "POST":
        f = request.form
        labels, pcts, trigs = f.getlist("label"), f.getlist("pct"), f.getlist("trigger")
        rows = [(lb.strip()[:80], M.to_float(pc) or 0, tg)
                for lb, pc, tg in zip(labels, pcts, trigs) if lb.strip()]
        total = round(sum(r[1] for r in rows), 2)
        if abs(total - 100) > 0.01:
            flash(_("Les pourcentages font %(t)s %% : il faut 100 %%.", t=M.fmt_qty(total)), "error")
        elif d.execute("SELECT 1 FROM fund_calls WHERE project_id = ? LIMIT 1", (project_id,)).fetchone():
            flash(_("Des appels de fonds sont déjà partis : l'échéancier ne peut plus changer pour ce programme."), "error")
        else:
            d.execute("DELETE FROM unit_schedules WHERE project_id = ?", (project_id,))
            for i, (lb, pc, tg) in enumerate(rows):
                d.execute("INSERT INTO unit_schedules (project_id, position, label, pct, trigger) VALUES (?,?,?,?,?)", (project_id, i, lb, pc, tg))
            M.log(project_id, L("Échéancier des appels de fonds modifié"), d, M.current_user()["id"])
            d.commit()
            flash(_("Échéancier enregistré."), "ok")
        return redirect(url_for("sales_page", project_id=project_id))
    sched = schedule_of(p)
    sync(d, p)
    d.commit()
    calls = [dict(c, late=late(c)) for c in d.execute(
        "SELECT c.*, u.code, u.building, u.buyer_name FROM fund_calls c JOIN units u ON u.id = c.unit_id WHERE c.project_id = ? "
        "ORDER BY c.due_at", (project_id,))]
    watch = [c for c in calls if c["status"] == "declare" or c["late"]]
    pending = [c for c in calls if c["status"] == "appele" and not c["late"]]
    steps = d.execute("SELECT id, name FROM steps WHERE project_id = ? ORDER BY position", (project_id,)).fetchall()
    locked = bool(calls)
    return render_template("promo_sales.html", p=p, sched=sched, steps=steps, watch=watch, pending=pending, kpi=sales_kpi(d, [project_id]),
                           locked=locked, trigger_label=trigger_label, CALL_STATUS=M.tr(CALL_STATUS), SALE=SALE_TRIGGER, KEYS=KEYS_TRIGGER,
                           total_pct=sum(s["pct"] for s in sched))


def org_name(p):
    r = db().execute("SELECT name FROM organizations WHERE id = ?", (p["org_id"],)).fetchone() if p["org_id"] else None
    return r["name"] if r else ""


def latest_photos(p, n=9):
    return db().execute("SELECT pr.id, pr.created_at, s.name AS step_name FROM proofs pr LEFT JOIN steps s ON s.id = pr.step_id "
                        "WHERE pr.project_id = ? AND pr.ok = 1 AND COALESCE(pr.kind, 'photo') = 'photo' ORDER BY pr.id DESC LIMIT ?",
                        (p["id"], n)).fetchall()


# --------------------------------------------------------------------------
# Espace acquéreur
# --------------------------------------------------------------------------
def buyer_invite(token):
    h = hashlib.sha256(token.encode()).hexdigest()
    u = db().execute("SELECT * FROM units WHERE invite_hash = ?", (h,)).fetchone()
    if not u:
        flash(_("Ce lien n'est plus valable. Demandez-en un nouveau au promoteur."), "error")
        return redirect(url_for("login"))
    me = M.current_user()
    if me:
        attach(me, u)
        return redirect(url_for("buyer_unit", unit_id=u["id"]))
    session["unit_token"] = token
    exists = u["buyer_email"] and db().execute("SELECT 1 FROM users WHERE email = ? AND deleted = 0", (u["buyer_email"],)).fetchone()
    if exists:
        flash(_("Connectez-vous : votre logement s'ajoute à votre compte."), "ok")
        return redirect(url_for("login", email=u["buyer_email"]))
    flash(_("Créez votre compte en une minute pour suivre votre logement %(u)s.", u=u["code"]), "ok")
    args = {"role": "proprio"}
    if u["buyer_email"]:
        args["email"] = u["buyer_email"]
    return redirect(url_for("register", **args))


def attach(user, u):
    d = db()
    d.execute("UPDATE units SET buyer_user_id = ?, invite_hash = NULL WHERE id = ?", (user["id"], u["id"]))
    M.log(u["project_id"], L("L'acquéreur du logement %(u)s a ouvert son espace", u=u["code"]), d, user["id"])
    d.execute("UPDATE users SET tour_done = 1 WHERE id = ?", (user["id"],))
    d.commit()


def buyer_unit(unit_id):
    me = M.current_user()
    d = db()
    u = d.execute("SELECT * FROM units WHERE id = ?", (unit_id,)).fetchone()
    if not u or u["buyer_user_id"] != me["id"]:
        abort(404)
    p = d.execute("SELECT * FROM projects WHERE id = ?", (u["project_id"],)).fetchone()
    if request.method == "POST":
        c = d.execute("SELECT * FROM fund_calls WHERE id = ? AND unit_id = ?", (M.to_int(request.form.get("call_id")), unit_id)).fetchone()
        ref = request.form.get("ref", "").strip()[:80]
        if c and c["status"] == "appele":
            if not ref:
                flash(_("Indiquez la référence du paiement (Mobile Money, virement)."), "error")
            else:
                d.execute("UPDATE fund_calls SET status = 'declare', declared_at = ?, declared_ref = ?, note = NULL WHERE id = ?", (now(), ref, c["id"]))
                M.notify(p["id"], M.owners_of(p, d), L("Paiement déclaré par un acquéreur"),
                         L("Logement %(u)s, %(l)s : %(a)s FCFA, réf. %(r)s. À confirmer.", u=u["code"], l=c["label"], a=money(c["amount"]), r=ref),
                         url_for("unit_page", project_id=p["id"], unit_id=unit_id) + "#appels", important=True, db=d)
                M.log(p["id"], L("L'acquéreur du logement %(u)s déclare avoir payé « %(l)s » (réf. %(r)s)", u=u["code"], l=c["label"], r=ref), d, me["id"])
                d.commit()
                flash(_("Merci. Le promoteur confirme dès qu'il voit le paiement."), "ok")
        return redirect(url_for("buyer_unit", unit_id=unit_id) + "#paiements")
    sync(d, p, notify_buyers=True)
    d.commit()
    calls = [dict(c, late=late(c)) for c in d.execute("SELECT * FROM fund_calls WHERE unit_id = ? ORDER BY called_at, id", (unit_id,))]
    sched = d.execute("SELECT * FROM unit_schedules WHERE project_id = ? ORDER BY position", (p["id"],)).fetchall()
    called = {c["schedule_id"] for c in calls}
    upcoming = [dict(s, amount=int(round(u["price"] * s["pct"] / 100))) for s in sched if s["id"] not in called]
    reserves = d.execute("SELECT * FROM unit_reserves WHERE unit_id = ? ORDER BY status DESC, id", (unit_id,)).fetchall()
    org = d.execute("SELECT * FROM organizations WHERE id = ?", (p["org_id"],)).fetchone() if p["org_id"] else None
    return render_template("buyer_unit.html", p=p, u=u, st=stage(p), calls=calls, upcoming=upcoming, reserves=reserves,
                           money=unit_money(d, unit_id), photos=latest_photos(p, 9), org=org, CALL_STATUS=M.tr(CALL_STATUS),
                           trigger_label=trigger_label, units=my_units(me))


def buyer_home():
    units = my_units(M.current_user())
    if len(units) == 1:
        return redirect(url_for("buyer_unit", unit_id=units[0]["id"]))
    if not units:
        return redirect(url_for("home"))
    return render_template("buyer_units.html", units=units)


def buyer_photo(unit_id, proof_id):
    """Photo vérifiée du programme, vue par l'acquéreur (seulement les photos acceptées de son programme)."""
    me = M.current_user()
    d = db()
    u = d.execute("SELECT * FROM units WHERE id = ? AND buyer_user_id = ?", (unit_id, me["id"])).fetchone()
    pr = d.execute("SELECT * FROM proofs WHERE id = ?", (proof_id,)).fetchone()
    if not u or not pr or pr["project_id"] != u["project_id"] or not pr["ok"]:
        abort(404)
    name = pr["thumb"] if request.args.get("v") and pr["thumb"] else pr["filename"]
    return M.send_user_file(M.UPLOAD_DIR, name)


# --------------------------------------------------------------------------
# Branchements
# --------------------------------------------------------------------------
def todo(d, p, user):
    if not enabled(p) or not user or M.project_role(p, user) not in ("owner", "admin"):
        return []
    out = []
    dec = d.execute("SELECT c.*, u.code FROM fund_calls c JOIN units u ON u.id = c.unit_id WHERE c.project_id = ? AND c.status = 'declare'",
                    (p["id"],)).fetchall()
    for c in dec:
        out.append({"kind": "vente", "title": _("Paiement d'acquéreur à confirmer : logement %(u)s", u=c["code"]),
                    "sub": _("%(l)s · %(a)s FCFA · réf. %(r)s", l=c["label"], a=M.compact(c["amount"]), r=c["declared_ref"]),
                    "url": url_for("unit_page", project_id=p["id"], unit_id=c["unit_id"]) + "#appels", "cta": _("Confirmer"), "urgent": False})
    k = sales_kpi(d, [p["id"]])
    if k["late_n"]:
        out.append({"kind": "vente", "title": _("%(n)s appel(s) de fonds en retard", n=k["late_n"]),
                    "sub": _("%(a)s FCFA attendus des acquéreurs", a=M.compact(k["late"])),
                    "url": url_for("sales_page", project_id=p["id"]), "cta": _("Relancer"), "urgent": True})
    return out


def accounting_rows(d, project_id):
    rows = []
    for c in d.execute("SELECT c.*, u.code FROM fund_calls c JOIN units u ON u.id = c.unit_id WHERE c.project_id = ? AND c.status = 'paye' "
                       "ORDER BY c.paid_at", (project_id,)):
        rows.append(((c["paid_at"] or "")[:10], "ventes", _("Appel de fonds %(l)s : logement %(u)s", l=c["label"], u=c["code"]), c["code"],
                     c["amount"], c["pay_ref"] or f"AF-{c['id']}", "paye"))
    return rows


def org_ctx(org_id):
    """Chiffres de vente sur la page Entreprise (tous programmes)."""
    if not org_enabled(org_id):
        return None
    d = db()
    pids = [r[0] for r in d.execute("SELECT id FROM projects WHERE org_id = ?", (org_id,))]
    for pid in pids:
        p = d.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
        if d.execute("SELECT 1 FROM unit_schedules WHERE project_id = ?", (pid,)).fetchone():
            sync(d, p)
    d.commit()
    return sales_kpi(d, pids)


def org_toggle():
    u = M.current_user()
    org, role = ENT.org_of(u)
    if not org or role not in ("admin", "direction"):
        abort(403)
    on = 1 if request.form.get("on") == "1" else 0
    d = db()
    d.execute("UPDATE organizations SET promotion = ? WHERE id = ?", (on, org["id"]))
    d.commit()
    flash(_("Module Promotion immobilière activé : logements, ventes et appels de fonds, espace acquéreur.") if on
          else _("Module Promotion immobilière désactivé."), "ok")
    return redirect(url_for("org_page"))


def init(module):
    global M, ENT
    M = module
    import entreprise as _ENT
    ENT = _ENT
    app = M.app
    M.SCHEMA += SCHEMA
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    lr = M.login_required
    app.add_url_rule("/chantiers/<int:project_id>/logements", "units_page", lr(units_page), methods=["GET", "POST"])
    app.add_url_rule("/chantiers/<int:project_id>/logements/<int:unit_id>", "unit_page", lr(unit_page), methods=["GET", "POST"])
    app.add_url_rule("/chantiers/<int:project_id>/ventes", "sales_page", lr(sales_page), methods=["GET", "POST"])
    app.add_url_rule("/acquereur/<token>", "buyer_invite", buyer_invite)
    app.add_url_rule("/mon-logement", "buyer_home", lr(buyer_home))
    app.add_url_rule("/mon-logement/<int:unit_id>", "buyer_unit", lr(buyer_unit), methods=["GET", "POST"])
    app.add_url_rule("/mon-logement/<int:unit_id>/photo/<int:proof_id>", "buyer_photo", lr(buyer_photo))
    app.add_url_rule("/entreprise/promotion", "promo_toggle", lr(org_toggle), methods=["POST"])
    app.jinja_env.globals.update(promo_org=org_ctx, promo_enabled=enabled)
    app.jinja_env.globals["buyer_only"] = buyer_only_cached

    # appel de fonds automatique quand une étape est validée sur preuves
    base_emit = M.emit_event

    def emit_event(d, project_id, event, data):
        base_emit(d, project_id, event, data)
        if event == "etape.validee":
            p = d.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            if p and enabled(p) and d.execute("SELECT 1 FROM unit_schedules WHERE project_id = ?", (project_id,)).fetchone():
                sync(d, p)
    M.emit_event = emit_event

    # menu « Plus » du programme : logements, ventes
    base_fn = M.project_functions

    def project_functions(p, role=None, advanced=None, features=None):
        G = base_fn(p, role, advanced, features)
        role = role or g.get("project_role") or M.project_role(p)
        if role in ("owner", "admin") and enabled(p):
            items = [{"label": _("Logements"), "desc": _("Logements du programme, acquéreurs, réserves"), "url": url_for("units_page", project_id=p["id"]),
                      "ic": "home", "module": "entreprise"},
                     {"label": _("Ventes et appels de fonds"), "desc": _("Échéancier, appels partis à chaque étape, retards"),
                      "url": url_for("sales_page", project_id=p["id"]), "ic": "wallet", "module": "entreprise"}]
            G.insert(0, {"key": "promotion", "title": _("Promotion immobilière"), "items": items})
        return G
    M.project_functions = project_functions

    base_todo = M.quality_todo
    M.quality_todo = lambda d, p, user: base_todo(d, p, user) + todo(d, p, user)
    base_acc = M.extra_accounting_rows
    M.extra_accounting_rows = lambda d, pid: base_acc(d, pid) + accounting_rows(d, pid)

    # l'acquéreur voit les photos vérifiées de son programme, rien d'autre
    base_access = M.proof_access

    def proof_access(pr):
        me = M.current_user()
        if me and pr["ok"] and db().execute("SELECT 1 FROM units WHERE project_id = ? AND buyer_user_id = ?", (pr["project_id"], me["id"])).fetchone() \
                and not M.user_projects(me):
            return
        return base_access(pr)
    M.proof_access = proof_access

    # un acquéreur arrive sur son logement ; son menu se réduit à l'essentiel
    @app.before_request
    def _buyer_home():
        if request.endpoint == "home":
            u = M.current_user()
            if u and buyer_only(u):
                return redirect(url_for("buyer_home"))
    base_nav = M.app_nav

    def app_nav(me):
        if buyer_only(me):
            mk = lambda key, label, url, icon, eps: dict(key=key, label=label, url=url, icon=icon, eps=eps)
            mine = mk("home", _("Mon logement"), url_for("buyer_home"), "home", ("buyer_home", "buyer_unit", "home"))
            help_ = mk("help", _("Aide"), url_for("help_page"), "help", ("help_page",))
            alerts = mk("alerts", _("Alertes"), url_for("notifications"), "bell", ("notifications",))
            acc = mk("account", _("Mon compte"), url_for("account"), "user", ("account", "security"))
            return {"primary": [mine, help_], "more": [acc], "side": [mine, help_, alerts, acc]}
        return base_nav(me)
    M.app_nav = app_nav
    # pas d'« actions rapides » (photo, dépense…) pour un acquéreur : il regarde, il paie, c'est tout
    base_qa = M.quick_actions
    M.quick_actions = lambda me: [] if buyer_only(me) else base_qa(me)
    M.app.jinja_env.globals["quick_actions"] = M.quick_actions

    # l'invitation d'acquéreur survit à la création du compte ou à la connexion, puis s'applique
    base_session = M.start_session

    def start_session(user):
        token = session.get("unit_token")
        base_session(user)
        if token:
            u = db().execute("SELECT * FROM units WHERE invite_hash = ?", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
            if u:
                attach(user, u)
    M.start_session = start_session


def demo(db_, user, owner_id, ago):
    """Résidence Les Palmiers : 12 logements, 7 vendus, 2 réservés, un appel en retard, un paiement à confirmer.
    Une acquéreuse de la diaspora a son espace (acquereur@demo.fondarox.ci)."""
    d = db_
    p = d.execute("SELECT * FROM projects WHERE name LIKE 'Résidence Les Palmiers%'").fetchone()
    if not p or not p["org_id"]:
        return
    d.execute("UPDATE organizations SET promotion = 1 WHERE id = ?", (p["org_id"],))
    buyer_id = user("Mariam Diabaté", "acquereur@demo.fondarox.ci", "proprio", "+33 6 12 34 56 78")
    buyers = [("Mariam Diabaté", "Paris", buyer_id), ("Yao Kouassi", "Abidjan", None), ("Fatou Traoré", "Montréal", None),
              ("Jean-Marc Ahoua", "Abidjan", None), ("Clarisse Koné", "Lyon", None), ("Serge N'Guessan", "Bouaké", None),
              ("Aïcha Bamba", "Abidjan", None), ("Didier Kacou", "Bruxelles", None), ("Nadia Ouattara", "Abidjan", None)]
    i = 0
    for b, kind, price in (("A", "T3", 28_000_000), ("B", "T4", 36_000_000)):
        for k in range(1, 7):
            code = f"{b}{k:02d}"
            st, name = "disponible", None
            if i < 7:
                st = "vendu"
            elif i < 9:
                st = "reserve"
            buyer = buyers[i] if i < 9 else (None, None, None)
            d.execute("INSERT INTO units (project_id, building, code, kind, surface, price, status, buyer_user_id, buyer_name, buyer_city, "
                      "buyer_email, reserved_at, sold_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (p["id"], _demo_building(b), code, kind, 78 if kind == "T3" else 104, price, st, buyer[2], buyer[0], buyer[1],
                       "acquereur@demo.fondarox.ci" if buyer[2] else None,
                       ago(150 - 8 * i) if st != "disponible" else None, ago(140 - 8 * i) if st == "vendu" else None, ago(160)))
            i += 1
    # échéancier par défaut, puis appels dus à ce jour (réservation + étapes déjà validées)
    with M.app.test_request_context("/"):
        default_schedule(p, d)
        sync(d, p, notify_buyers=False)
    calls = d.execute("SELECT c.*, u.code FROM fund_calls c JOIN units u ON u.id = c.unit_id WHERE c.project_id = ? ORDER BY c.id", (p["id"],)).fetchall()
    for c in calls:
        u = d.execute("SELECT * FROM units WHERE id = ?", (c["unit_id"],)).fetchone()
        it = d.execute("SELECT * FROM unit_schedules WHERE id = ?", (c["schedule_id"],)).fetchone()
        called = u["reserved_at"] if it["trigger"] == SALE_TRIGGER else ago(118)
        due = (datetime.fromisoformat(called) + timedelta(days=DUE_DAYS)).isoformat(timespec="seconds")
        status, paid, ref = "paye", (datetime.fromisoformat(called) + timedelta(days=6)).isoformat(timespec="seconds"), f"VIR-{c['id']:04d}"
        if c["code"] == "A04" and it["trigger"] != SALE_TRIGGER:            # en retard : appelé il y a 25 jours, rien reçu
            called, status, paid, ref = ago(25), "appele", None, None
            due = (datetime.fromisoformat(called) + timedelta(days=DUE_DAYS)).isoformat(timespec="seconds")
        elif c["code"] == "A01" and it["trigger"] != SALE_TRIGGER:          # Awa vient de déclarer son paiement
            called, status, paid, ref = ago(9), "declare", None, None
            due = (datetime.fromisoformat(called) + timedelta(days=DUE_DAYS)).isoformat(timespec="seconds")
        d.execute("UPDATE fund_calls SET called_at = ?, due_at = ?, status = ?, paid_at = ?, pay_ref = ?, declared_at = ?, declared_ref = ? WHERE id = ?",
                  (called, due, status, paid, ref, ago(1) if status == "declare" else None, "WAVE-88213407" if status == "declare" else None, c["id"]))
    d.execute("INSERT INTO unit_reserves (unit_id, project_id, label, created_by, created_at) SELECT id, project_id, ?, ?, ? FROM units "
              "WHERE project_id = ? AND code = 'B02'", ("Éclat sur le carrelage de la cuisine", owner_id, ago(3), p["id"]))


def _demo_building(b):
    return f"Bâtiment {b}"
