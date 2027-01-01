"""Entretien routier : synthèse pour la direction (directeur général du fonds, maître d'ouvrage, lecture seule).

Une page par année et par programme, à montrer au conseil d'administration ou au ministère :
- les chiffres de l'année : réseau entretenu, argent engagé, certifié et payé, coût moyen au kilomètre ;
- la tenue des délais : contrôle des interventions, paiement des PME, urgences ;
- ce que le contrôle a protégé : travaux refusés, pénalités, retenues d'urgence, preuves douteuses repérées ;
- le détail par région et par PME, et les travaux certifiés mois par mois ;
- le calcul du gain : ce que l'outil fait économiser, à partir des taux mesurés dans l'outil (modifiables).
Réservée aux rôles qui voient le budget. Imprimable (bouton Imprimer, mise en page A4).
"""
from datetime import date, datetime

from flask import abort, render_template, request

M = E = EM = None
BUDGET_ROLES = ("gestionnaire", "moad", "lecture")
DOUBT_FLAGS = ("photo_refusee", "photo_hors_troncon", "sans_photo_apres", "depassement_bordereau", "appareil_autre_pme",
               "photo_retouchee", "avant_apres_minutes", "avant_apres_identiques", "photo_position_ecart")   # « envoi_differe » n'est pas un doute


_ = None


def _dt(v):
    try:
        return datetime.fromisoformat((v or "").replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _days(a, b):
    a, b = _dt(a), _dt(b)
    return (b - a).total_seconds() / 86400 if a and b and b >= a else None


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _in_year(v, year):
    return bool(v) and v[:4] == str(year)


def data(d, user, year, pf=None):
    ms = E.memberships(d, user)
    progs = [p for p in d.execute("SELECT * FROM road_programs ORDER BY year DESC, id DESC")
             if p["id"] in ms and ms[p["id"]][0] in BUDGET_ROLES and (not pf or p["id"] == pf)]
    contracts, segs = [], {}
    for p in progs:
        for c in E.visible_contracts(d, p["id"], ms[p["id"]][1]):
            contracts.append(c)
        for s in d.execute("SELECT * FROM road_segments WHERE program_id = ?", (p["id"],)):
            segs[s["id"]] = s
    cids = [c["id"] for c in contracts] or [0]
    q = ",".join("?" * len(cids))
    works = d.execute(f"SELECT w.*, b.price, c.region AS c_region, c.pme FROM maint_works w JOIN maint_bq b ON b.id = w.bq_id "
                      f"JOIN road_contracts c ON c.id = w.contract_id WHERE w.contract_id IN ({q})", cids).fetchall()
    decs = d.execute(f"SELECT * FROM maint_decomptes WHERE contract_id IN ({q})", cids).fetchall()
    pids = [p["id"] for p in progs] or [0]
    incs = d.execute(f"SELECT * FROM maint_incidents WHERE program_id IN ({','.join('?' * len(pids))})", pids).fetchall()
    cby = {c["id"]: c for c in contracts}

    val = lambda w: (w["qty"] or 0) * (w["price"] or 0)
    wy = [w for w in works if _in_year(w["created_at"], year)]
    cert = [w for w in works if w["status"] == "controle" and _in_year(w["controlled_at"], year)]
    rej = [w for w in works if w["status"] == "rejete" and _in_year(w["controlled_at"], year)]
    judged_value = sum(val(w) for w in cert) + sum(val(w) for w in rej)
    doubt = [w for w in wy if set((w["flags"] or "").split(",")) & set(DOUBT_FLAGS)]
    dy = [x for x in decs if _in_year(x["created_at"], year)]
    paid = [x for x in decs if x["status"] == "paye" and _in_year(x["paid_at"], year)]
    iy = [i for i in incs if _in_year(i["created_at"], year)]

    sla_rows = []
    for i in iy:
        s = EM.sla(i, cby.get(i["contract_id"]))
        if s:
            sla_rows.append((i, s))
    judged = [(i, s) for i, s in sla_rows if not s["open"] or s["fix_late"]]

    km_total = sum(E.seg_len_km(s) for s in segs.values() if s["contract_id"])
    km_done = sum(E.seg_len_km(segs[sid]) for sid in {w["segment_id"] for w in cert} if sid in segs)
    certified = sum(val(w) for w in cert)
    k = {
        "year": year, "progs": progs, "contracts": len(contracts),
        "budget": sum(p["budget"] for p in progs if not p["year"] or p["year"] == year) or sum(p["budget"] for p in progs),
        "engaged": sum(EM.figures(d, c)["amount"] for c in contracts),
        "certified": certified, "paid": sum(x["net"] for x in paid),
        "km_total": km_total, "km_done": km_done, "cost_km": certified / km_done if km_done else None,
        "works": len(wy), "cert_n": len(cert), "rej_n": len(rej),
        "control_days": _avg(_days(w["created_at"], w["controlled_at"]) for w in cert + rej),
        "pending_control": sum(1 for w in works if w["status"] == "declare"),
        "pay_days": _avg(_days(x["validated_at"], x["paid_at"]) for x in paid),
        "chain_days": _avg(_days(x["created_at"], x["paid_at"]) for x in paid),
        "unpaid": sum(x["net"] for x in decs if x["status"] == "valide"),
        "unpaid_late": sum(1 for x in decs if x["status"] == "valide" and (E.days_since(x["validated_at"]) or 0) > 30),
        "inc_n": len(iy), "inc_ok": sum(1 for i, s in judged if not s["fix_late"]), "inc_judged": len(judged),
        "inc_open_late": sum(1 for i, s in sla_rows if s["open"] and s["fix_late"]),
        "inc_hours": _avg(s["fixed_h"] for i, s in sla_rows if s["fixed_h"] is not None),
        # ce que le contrôle a protégé
        "rej_value": sum(val(w) for w in rej),
        "rej_rate": sum(val(w) for w in rej) / judged_value if judged_value else None,
        "penalties": sum(x["penalties"] or 0 for x in dy),
        "sla_amount": sum((x["sla_amount"] if "sla_amount" in x.keys() else 0) or 0 for x in dy),
        "doubt_n": len(doubt), "doubt_value": sum(val(w) for w in doubt),
    }
    k["protected"] = k["rej_value"] + k["penalties"] + k["sla_amount"]

    regions = {}
    for c in contracts:
        r = regions.setdefault(c["region"] or "—", {"region": c["region"] or "—", "contracts": 0, "engaged": 0, "certified": 0, "km": 0.0,
                                                   "km_done": 0.0, "rej": 0, "late_inc": 0})
        r["contracts"] += 1; r["engaged"] += EM.figures(d, c)["amount"]
    for s in segs.values():
        if s["contract_id"] in cby:
            regions[cby[s["contract_id"]]["region"] or "—"]["km"] += E.seg_len_km(s)
    for sid in {w["segment_id"] for w in cert}:
        s = segs.get(sid)
        if s and s["contract_id"] in cby:
            regions[cby[s["contract_id"]]["region"] or "—"]["km_done"] += E.seg_len_km(s)
    for w in cert:
        regions[w["c_region"] or "—"]["certified"] += val(w)
    for w in rej:
        regions[w["c_region"] or "—"]["rej"] += val(w)
    for i, s in sla_rows:
        c = cby.get(i["contract_id"])
        if c and s["fix_late"]:
            regions[c["region"] or "—"]["late_inc"] += 1
    for r in regions.values():
        r["cost_km"] = r["certified"] / r["km_done"] if r["km_done"] else None

    months = [0] * 12
    for w in cert:
        months[int(w["controlled_at"][5:7]) - 1] += val(w)
    upto = 12 if year < date.today().year else date.today().month
    return {"k": k, "regions": sorted(regions.values(), key=lambda r: -r["engaged"]), "pmes": E.pme_scores(d, contracts),
            "months": months[:upto], "mmax": max(months[:upto] or [0]) or 1, "ms": ms}


def page():
    user = M.current_user()
    d = M.get_db()
    year = M.to_int(request.args.get("annee"), None) or date.today().year
    pf = M.to_int(request.args.get("programme"), None)
    D = data(d, user, year, pf)
    if not request.args.get("annee") and not D["k"].get("certified") and not D["k"].get("rej_n"):
        # début janvier : l'année qui commence est encore vide, on montre l'année écoulée
        D1 = data(d, user, year - 1, pf)
        if D1["k"].get("certified") or D1["k"].get("rej_n"):
            year, D = year - 1, D1
    if not any(r in BUDGET_ROLES for r, _cs in D["ms"].values()):
        abort(403)
    years = sorted({p["year"] for p in d.execute("SELECT year FROM road_programs") if p["year"]} | {date.today().year}, reverse=True)
    progs = [p for p in d.execute("SELECT * FROM road_programs ORDER BY year DESC, id DESC") if p["id"] in D["ms"] and D["ms"][p["id"]][0] in BUDGET_ROLES]
    t = date.today()
    return render_template("reseau_direction.html", D=D, K=D["k"], year=year, years=years, pf=pf, all_progs=progs,
                           today_fr=f"{t.day:02d}/{t.month:02d}/{t.year}")


def init(module, entretien, marche):
    global M, E, EM, _
    M, E, EM = module, entretien, marche
    _ = M._
    M.app.add_url_rule("/reseau/direction", "road_direction", M.login_required(page))
    M.app.jinja_env.globals["er_sees_direction"] = lambda ms: any(r in BUDGET_ROLES for r, _cs in (ms or {}).values())
