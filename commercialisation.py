"""Commercialisation d'un programme : plan de vente cliquable, grille des prix, options, rythme de vente.

Branché après promotion.py (init(module, promotion)). Visible seulement pour un promoteur qui a activé la promotion.

- Plan de vente : chaque bâtiment dessiné étage par étage, chaque logement coloré selon son statut
  (disponible, sous option, réservé, vendu, livré). Filtres par type, statut et prix ; un clic ouvre la fiche.
- Grille des prix : prix et prix au m² de chaque logement, modifiables tant qu'il n'est pas réservé ;
  ajustement en % sur une sélection (bâtiment, type, étage) ; chaque changement est gardé dans l'historique.
- Options : un commercial bloque un logement disponible pour un prospect (7 jours par défaut, 30 au plus) ;
  l'option tombe toute seule à l'échéance. La réservation se fait ensuite sur la fiche du logement.
- Chiffres : taux de commercialisation (en nombre et en valeur), reste à vendre, prix moyen au m²,
  rythme de vente sur 90 jours et durée d'écoulement estimée du stock.
"""
import csv
import io
import re
from datetime import datetime, timedelta, timezone

from flask import Response, abort, flash, redirect, render_template, request, url_for

from services.i18n import L, _

M = None
PR = None

OPTION_DAYS = 7
OPTION_MAX = 30
MAX_ADJUST = 30          # % au plus d'un ajustement de prix
SPEED_DAYS = 90

SCHEMA = """
CREATE TABLE IF NOT EXISTS unit_prices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    unit_id INTEGER NOT NULL REFERENCES units(id) ON DELETE CASCADE,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    old_price INTEGER NOT NULL,
    new_price INTEGER NOT NULL,
    reason TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_unit_prices_project ON unit_prices(project_id, created_at);
"""
MIGRATIONS = {"units": [("option_name", "TEXT"), ("option_phone", "TEXT"), ("option_until", "TEXT"),
                        ("option_by", "INTEGER"), ("option_at", "TEXT")]}

STATUS_PLAN = {"disponible": L("Disponible"), "option": L("Sous option"), "reserve": L("Réservé"),
               "vendu": L("Vendu"), "livre": L("Livré")}


def db():
    return M.get_db()


def now_dt():
    return datetime.now(timezone.utc).replace(microsecond=0)


# --------------------------------------------------------------------------
# Étages
# --------------------------------------------------------------------------
def floor_rank(f):
    """« RDC », « 0 », « R+2 », « 2 », « 2e étage » → 0, 0, 2, 2, 2 ; vide → None."""
    if f is None or str(f).strip() == "":
        return None
    s = str(f).strip().lower()
    if s.startswith("rdc") or s in ("0", "r", "rez", "rez-de-chaussée", "rez-de-chaussee"):
        return 0
    if s.startswith("ss") or s.startswith("sous"):
        return -1
    m = re.search(r"-?\d+", s)
    return int(m.group(0)) if m else None


def floor_label(rank):
    if rank is None:
        return "—"
    if rank == 0:
        return _("RDC")
    if rank < 0:
        return _("Sous-sol")
    return f"R+{rank}"


# --------------------------------------------------------------------------
# Options
# --------------------------------------------------------------------------
def expire_options(d, project_id):
    n = d.execute("UPDATE units SET option_name = NULL, option_phone = NULL, option_until = NULL, option_by = NULL, option_at = NULL "
                  "WHERE project_id = ? AND option_until IS NOT NULL AND (option_until < ? OR status != 'disponible')",
                  (project_id, M.now_iso())).rowcount
    return n


def plan_status(u):
    if u["status"] == "disponible" and u["option_until"]:
        return "option"
    return u["status"]


# --------------------------------------------------------------------------
# Chiffres
# --------------------------------------------------------------------------
def figures(units):
    total = len(units)
    taken = [u for u in units if u["status"] != "disponible"]
    free = [u for u in units if u["status"] == "disponible"]
    v_total = sum(u["price"] or 0 for u in units)
    v_taken = sum(u["price"] or 0 for u in taken)

    def ppm2(rows):
        s = sum(u["surface"] or 0 for u in rows if u["surface"])
        return round(sum(u["price"] or 0 for u in rows if u["surface"]) / s) if s else None

    since = (now_dt() - timedelta(days=SPEED_DAYS)).isoformat(timespec="seconds")
    recent = sum(1 for u in taken if (u["reserved_at"] or u["sold_at"] or "") >= since)
    per_month = recent / (SPEED_DAYS / 30)
    months = round(len(free) / per_month, 1) if per_month else None
    return {"total": total, "taken": len(taken), "free": len(free),
            "options": sum(1 for u in free if u["option_until"]),
            "pct_n": round(100 * len(taken) / total) if total else 0,
            "pct_v": round(100 * v_taken / v_total) if v_total else 0,
            "v_total": v_total, "v_taken": v_taken, "v_free": v_total - v_taken,
            "ppm2_taken": ppm2(taken), "ppm2_free": ppm2(free),
            "recent": recent, "per_month": round(per_month, 1), "months": months}


def layout(units):
    """Bâtiments → étages (du plus haut au plus bas) → logements. Sans étage : rangées de 4 par ordre de numéro."""
    out = {}
    for u in units:
        out.setdefault(u["building"] or _("Programme"), []).append(u)
    plan = []
    for b, rows in out.items():
        floors = {}
        unknown = [u for u in rows if floor_rank(u["floor"]) is None]
        for u in rows:
            r = floor_rank(u["floor"])
            if r is not None:
                floors.setdefault(r, []).append(u)
        levels = [(floor_label(r), sorted(floors[r], key=lambda x: x["code"])) for r in sorted(floors, reverse=True)]
        if unknown:
            unknown.sort(key=lambda x: x["code"])
            chunks = [unknown[i:i + 4] for i in range(0, len(unknown), 4)]
            levels += [("—", c) for c in reversed(chunks)]
        width = max((len(c) for _l, c in levels), default=1)
        plan.append({"name": b, "levels": levels, "width": width, "n": len(rows),
                     "free": sum(1 for u in rows if u["status"] == "disponible")})
    return plan


def load(project_id):
    p = PR.load_managed(project_id)
    d = db()
    expire_options(d, project_id)
    d.commit()
    units = [dict(u) for u in d.execute("SELECT * FROM units WHERE project_id = ? ORDER BY building, code", (project_id,))]
    for u in units:
        u["plan"] = plan_status(u)
        u["rank"] = floor_rank(u["floor"])
        u["ppm2"] = round(u["price"] / u["surface"]) if u["surface"] and u["price"] else None
    return p, d, units


# --------------------------------------------------------------------------
# Page
# --------------------------------------------------------------------------
def page(project_id):
    p, d, units = load(project_id)
    if request.method == "POST":
        return post(p, d, units)
    if request.args.get("format") == "csv":
        return export_csv(p, units)
    history = d.execute("SELECT h.*, u.code, u.building, us.name AS who FROM unit_prices h JOIN units u ON u.id = h.unit_id "
                        "LEFT JOIN users us ON us.id = h.created_by WHERE h.project_id = ? ORDER BY h.id DESC LIMIT 8",
                        (project_id,)).fetchall()
    kinds = sorted({u["kind"] for u in units if u["kind"]})
    buildings = sorted({u["building"] for u in units if u["building"]})
    floors = sorted({u["rank"] for u in units if u["rank"] is not None})
    return render_template("commercialisation.html", p=p, units=units, plan=layout(units), fg=figures(units),
                           STATUS_PLAN=M.tr(STATUS_PLAN), kinds=kinds, buildings=buildings,
                           floors=[(r, floor_label(r)) for r in floors], history=history,
                           view=request.args.get("vue", "plan"), OPTION_DAYS=OPTION_DAYS, OPTION_MAX=OPTION_MAX,
                           max_price=max((u["price"] or 0 for u in units), default=0))


def post(p, d, units):
    f = request.form
    me = M.current_user()
    action = f.get("action")
    back = url_for("sales_plan", project_id=p["id"], vue=f.get("vue") or "plan")
    byid = {u["id"]: u for u in units}

    if action == "option":
        u = byid.get(M.to_int(f.get("unit_id")))
        if not u:
            abort(404)
        name = (f.get("name") or "").strip()[:80]
        days = max(1, min(OPTION_MAX, M.to_int(f.get("days"), OPTION_DAYS)))
        if u["status"] != "disponible" or u["option_until"]:
            flash(_("Le logement %(u)s n'est plus libre.", u=u["code"]), "error")
        elif not name:
            flash(_("Indiquez le nom du prospect."), "error")
        else:
            until = (now_dt() + timedelta(days=days)).isoformat(timespec="seconds")
            d.execute("UPDATE units SET option_name = ?, option_phone = ?, option_until = ?, option_by = ?, option_at = ? WHERE id = ?",
                      (name, (f.get("phone") or "").strip()[:30] or None, until, me["id"], M.now_iso(), u["id"]))
            M.log(p["id"], L("Option posée sur le logement %(u)s pour %(n)s (%(d)s jours)", u=u["code"], n=name, d=days), d, me["id"])
            d.commit()
            flash(_("Option posée sur %(u)s jusqu'au %(d)s.", u=u["code"], d=f"{until[8:10]}/{until[5:7]}"), "ok")
        return redirect(back)

    if action == "lift":
        u = byid.get(M.to_int(f.get("unit_id")))
        if not u or not u["option_until"]:
            abort(404)
        d.execute("UPDATE units SET option_name = NULL, option_phone = NULL, option_until = NULL, option_by = NULL, option_at = NULL WHERE id = ?",
                  (u["id"],))
        M.log(p["id"], L("Option levée sur le logement %(u)s", u=u["code"]), d, me["id"])
        d.commit()
        flash(_("Option levée : %(u)s est de nouveau disponible.", u=u["code"]), "ok")
        return redirect(back)

    if action == "prices":
        changed = 0
        for u in units:
            raw = f.get(f"p{u['id']}")
            fl = f.get(f"f{u['id']}")
            if fl is not None and (fl.strip() or None) != (u["floor"] or None):
                d.execute("UPDATE units SET floor = ? WHERE id = ?", (fl.strip()[:12] or None, u["id"]))
            if raw is None or u["status"] != "disponible":
                continue
            v = M.to_int(raw.replace(" ", "").replace("\u00a0", "").replace("\u202f", ""))
            if v and v > 0 and v != u["price"]:
                set_price(d, p, u, v, _("Grille des prix"), me["id"])
                changed += 1
        d.commit()
        flash(_("Grille enregistrée : %(n)s prix changé(s).", n=changed), "ok")
        return redirect(url_for("sales_plan", project_id=p["id"], vue="grille"))

    if action == "adjust":
        pct = M.to_float(f.get("pct"))
        if pct is None or pct == 0 or abs(pct) > MAX_ADJUST:
            flash(_("Indiquez une hausse ou une baisse entre -%(m)s et +%(m)s %%.", m=MAX_ADJUST), "error")
            return redirect(url_for("sales_plan", project_id=p["id"], vue="grille"))
        sel = [u for u in units if u["status"] == "disponible"
               and (not f.get("building") or u["building"] == f.get("building"))
               and (not f.get("kind") or u["kind"] == f.get("kind"))
               and (f.get("floor") in (None, "") or str(u["rank"]) == f.get("floor"))]
        step = max(1, M.to_int(f.get("round"), 100_000))
        for u in sel:
            v = int(round(u["price"] * (1 + pct / 100) / step) * step)
            if v > 0 and v != u["price"]:
                set_price(d, p, u, v, _("Ajustement de %(p)s %%", p=f"{pct:+g}"), me["id"])
        M.log(p["id"], L("Prix ajustés de %(p)s %% sur %(n)s logement(s) disponible(s)", p=f"{pct:+g}", n=len(sel)), d, me["id"])
        d.commit()
        flash(_("%(n)s logement(s) disponible(s) ajusté(s) de %(p)s %%.", n=len(sel), p=f"{pct:+g}"), "ok")
        return redirect(url_for("sales_plan", project_id=p["id"], vue="grille"))
    abort(400)


def set_price(d, p, u, v, reason, uid):
    d.execute("INSERT INTO unit_prices (unit_id, project_id, old_price, new_price, reason, created_by, created_at) VALUES (?,?,?,?,?,?,?)",
              (u["id"], p["id"], u["price"], v, str(reason)[:120], uid, M.now_iso()))
    d.execute("UPDATE units SET price = ? WHERE id = ?", (v, u["id"]))


def export_csv(p, units):
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow([_("Bâtiment"), _("Logement"), _("Type"), _("Étage"), _("Surface (m²)"), _("Prix (FCFA)"), _("Prix au m²"),
                _("Statut"), _("Acquéreur ou prospect"), _("Option jusqu'au")])
    st = M.tr(STATUS_PLAN)
    for u in units:
        w.writerow([u["building"], u["code"], u["kind"] or "", u["floor"] or "", u["surface"] or "", u["price"], u["ppm2"] or "",
                    st.get(u["plan"], u["plan"]), u["buyer_name"] or u["option_name"] or "", (u["option_until"] or "")[:10]])
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", p["name"]).strip("-")[:40] or "programme"
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="grille-prix-{name}.csv"'})


# --------------------------------------------------------------------------
def todo(d, p, user):
    if not PR.enabled(p) or not user:
        return []
    soon = (now_dt() + timedelta(days=2)).isoformat(timespec="seconds")
    rows = d.execute("SELECT code, option_name FROM units WHERE project_id = ? AND status = 'disponible' AND option_until IS NOT NULL "
                     "AND option_until <= ? AND option_by = ?", (p["id"], soon, user["id"])).fetchall()
    return [{"kind": "vente", "title": _("Option sur %(u)s (%(n)s) : elle tombe sous 48 h", u=r["code"], n=r["option_name"]),
             "sub": _("Rappelez le prospect pour réserver, ou levez l'option."),
             "url": url_for("sales_plan", project_id=p["id"]), "cta": _("Voir"), "urgent": False} for r in rows]


def init(module, promotion):
    global M, PR
    M, PR = module, promotion
    M.SCHEMA += SCHEMA
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    M.app.add_url_rule("/chantiers/<int:project_id>/commercialisation", "sales_plan", M.login_required(page), methods=["GET", "POST"])

    base_fn = M.project_functions

    def project_functions(p, role=None, advanced=None, features=None):
        G = base_fn(p, role, advanced, features)
        for grp in G:
            if grp.get("key") == "promotion":
                grp["items"].insert(1, {"label": _("Commercialisation"), "desc": _("Plan de vente, grille des prix, options, rythme de vente"),
                                        "url": url_for("sales_plan", project_id=p["id"]), "ic": "grid", "module": "entreprise"})
        return G
    M.project_functions = project_functions
    base_todo = M.quality_todo
    M.quality_todo = lambda d, p, user: base_todo(d, p, user) + todo(d, p, user)
    M.app.jinja_env.globals.update(floor_label=floor_label)


def demo(d, ago):
    """Les Palmiers : étages R+0 à R+2, deux options en cours, deux changements de prix."""
    p = d.execute("SELECT * FROM projects WHERE name LIKE 'Résidence Les Palmiers%'").fetchone()
    if not p:
        return
    units = d.execute("SELECT * FROM units WHERE project_id = ? ORDER BY building, code", (p["id"],)).fetchall()
    for u in units:
        k = int(re.sub(r"\D", "", u["code"]) or 1)
        d.execute("UPDATE units SET floor = ? WHERE id = ?", ("RDC" if k <= 2 else f"R+{(k - 1) // 2}", u["id"]))
    promo = d.execute("SELECT id FROM users WHERE email = 'promoteur@demo.fondarox.ci'").fetchone()
    by = promo["id"] if promo else p["owner_id"]
    free = [u for u in units if u["status"] == "disponible"]
    if free:
        d.execute("UPDATE units SET option_name = ?, option_phone = ?, option_until = ?, option_by = ?, option_at = ? WHERE id = ?",
                  ("Ibrahim Sanogo", "+225 07 48 22 19 03", ago(-5), by, ago(2), free[0]["id"]))
    if len(free) > 1:
        d.execute("UPDATE units SET option_name = ?, option_phone = ?, option_until = ?, option_by = ?, option_at = ? WHERE id = ?",
                  ("Rokia Coulibaly (Paris)", "+33 7 81 45 22 10", ago(-1), by, ago(6), free[1]["id"]))
    for u in free[-2:]:
        new = u["price"] + 1_500_000
        d.execute("INSERT INTO unit_prices (unit_id, project_id, old_price, new_price, reason, created_by, created_at) VALUES (?,?,?,?,?,?,?)",
                  (u["id"], p["id"], u["price"], new, "Ajustement de +4 %", by, ago(12)))
        d.execute("UPDATE units SET price = ? WHERE id = ?", (new, u["id"]))
