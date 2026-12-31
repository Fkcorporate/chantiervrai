"""L'argent du chantier : une seule page pour savoir où en est son argent.

- Ce qui reste à payer, ce qui est versé, ce qui attend la décision du propriétaire.
- Le prochain paiement, avec la photo qui le justifie.
- Le manque d'argent à venir, mois par mois (courbe du solde, barres des entrées et sorties).
- Les paiements présentés comme des reçus : qui, pour quoi, avec quel moyen, avec quelle preuve.
"""
from flask import abort, g, redirect, render_template, url_for

M = None
_ = None
W, H = 330, 150         # taille du graphique


def L(text, **kw):
    return M.L(text, **kw)


def money_short(n):
    """2 950 000 → « 2,95 M » ; 45 000 → « 45 000 » : assez précis pour décider, assez court pour lire d'un coup d'œil."""
    n = n or 0
    neg, n = n < 0, abs(n)
    if n >= 1_000_000:
        v = ("%.2f" % (n / 1_000_000)).rstrip("0").rstrip(".")
        txt = (v.replace(".", ",") if getattr(g, "lang", "fr") != "en" else v) + " M"
    else:
        txt = f"{int(round(n)):,}".replace(",", "\u202f")
    return ("−" if neg else "") + txt


def cash_gap(p):
    """Le pire mois de trésorerie du plan de financement, ou None : pour dire « budget tenu, mais argent prévu insuffisant »."""
    key = "_cash_gap_%s" % p["id"]
    if key in g:
        return g.get(key)
    try:
        _s, _r, _pr, pl, _d = M.fin_state(M.get_db(), p)
        w = (pl or {}).get("worst")
    except Exception:
        w = None
    setattr(g, key, w)
    return w


def _thumb(db, kind, ref_id):
    if kind == "etape":
        r = db.execute("SELECT id FROM proofs WHERE step_id = ? AND ok = 1 AND (kind IS NULL OR kind = 'photo') ORDER BY id DESC LIMIT 1",
                       (ref_id,)).fetchone()
        return url_for("proof_thumb", proof_id=r["id"]) if r else None
    if kind == "commande":
        r = db.execute("SELECT * FROM orders WHERE id = ?", (ref_id,)).fetchone()
        if r and "step_id" in r.keys() and r["step_id"]:
            return _thumb(db, "etape", r["step_id"])
    return None


def _has(db, table):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone())


METHOD_ICON = {"virement": ("B", "#3E7BD8"), "especes": ("F", "#59625D"), "cheque": ("Ch", "#59625D"), "autre": ("•", "#59625D")}
WALLETS = (("WAVE", "Wave", "W", "#1BA3E0"), ("OM", "Orange Money", "OM", "#F26B1D"), ("MTN", "MTN MoMo", "M", "#D9A400"),
           ("MOOV", "Moov Money", "Mv", "#0B5DA8"))


def method_of(rec):
    """Le moyen de paiement, avec le portefeuille mobile reconnu à la référence (WAVE-…, OM-…)."""
    if not rec:
        return None, ("✓", "#1E5A3F")
    if rec["method"] == "mobile_money":
        ref = (rec["reference"] or "").upper()
        for pre, name, ic, col in WALLETS:
            if ref.startswith(pre):
                return name, (ic, col)
        return "Mobile Money", ("MM", "#1E5A3F")
    return _(M.PAY_METHODS.get(rec["method"], rec["method"])), METHOD_ICON.get(rec["method"], ("•", "#59625D"))


def receipts(db, p, dues):
    """Les paiements comme des reçus, du plus récent au plus ancien."""
    out = []
    for d in dues:
        recs = list(d["records"])
        last = recs[-1] if recs else None
        when = (last["paid_on"] if last else None) or d.get("done_at") or ""
        method, ic = method_of(last)
        status = "recu" if d["done"] else ("a_confirmer" if d["declared"] else "a_payer")
        out.append({"due": d, "ref": d["ref"], "kind": d["kind"], "label": d["label"], "amount": d["amount"],
                    "paid": d["paid"] if "paid" in d else d["confirmed"], "status": status, "when": when or "",
                    "month": (when or "")[:7], "method": method, "icon": ic, "records": recs,
                    "thumb": _thumb(db, d["kind"], d["ref_id"]), "url": url_for("pay_order", kind=d["kind"], ref_id=d["ref_id"])})
    out.sort(key=lambda r: (r["status"] == "recu", r["when"]), reverse=False)
    todo = [r for r in out if r["status"] != "recu"]
    done = sorted([r for r in out if r["status"] == "recu"], key=lambda r: r["when"], reverse=True)
    return todo + done


def chart(pl):
    """Les mois autour d'aujourd'hui : barres d'entrées (vert) et de sorties (orange), courbe du solde."""
    months = pl.get("months") or []
    if len(months) < 2:
        return None
    ci = next((i for i, m in enumerate(months) if m.get("current")), 0)
    a = max(0, min(ci - 1, len(months) - 7))
    win = months[a:a + 7]
    peak = max([abs(m["in"]) for m in win] + [abs(m["out"]) for m in win] + [abs(m["balance"]) for m in win] + [1])
    mid = H * 0.5
    k = (H * 0.42) / peak
    step = W / len(win)
    bars, pts, low = [], [], None
    for i, m in enumerate(win):
        x = i * step + step / 2
        if m["in"]:
            bars.append({"x": round(x - 13, 1), "y": round(mid - m["in"] * k, 1), "h": round(max(m["in"] * k, 2), 1), "c": "in"})
        if m["out"]:
            bars.append({"x": round(x + 1, 1), "y": round(mid, 1), "h": round(max(m["out"] * k, 2), 1), "c": "out"})
        y = round(mid - m["balance"] * k, 1)
        pts.append((round(x, 1), y))
        if m["balance"] < 0 and (low is None or m["balance"] < low["balance"]):
            low = {"balance": m["balance"], "x": round(x, 1), "y": y, "month": m["month"]}
    path = "M" + " L".join("%s %s" % p_ for p_ in pts)
    labels = [{"x": round(i * step + step / 2, 1), "m": m["month"], "cur": bool(m.get("current"))} for i, m in enumerate(win)]
    return {"w": W, "h": H, "mid": round(mid, 1), "bars": bars, "path": path, "pts": pts, "low": low, "labels": labels}


def page(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "intervenant", "admin"))
    if g.project_role == "chef":
        return redirect(url_for("purchases_page", project_id=project_id))
    if g.project_role == "intervenant" and not M.member_can("finances"):
        abort(403)
    db = M.get_db()
    b = M.BUDGET.budget_of(p) if hasattr(M, "BUDGET") else None
    dues = M.project_payments(db, p)
    for d in dues:
        d["direct"] = bool(d["done"] and not d["confirmed"] and not d["declared"])
        d["paid"] = d["amount"] if d["direct"] else d["confirmed"]
    paid_total = sum(d["paid"] for d in dues)
    try:
        _s, _r, _pr, pl, _d = M.fin_state(db, p)
    except Exception:
        M.app.logger.exception("argent : plan de financement")
        pl = {}
    dec = M.PARCOURS.decision(p) if hasattr(M, "PARCOURS") else None
    dec_thumb = _thumb(db, "etape", dec["step"]["id"]) if dec else None
    pur = db.execute("SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS s FROM purchase_requests WHERE project_id = ? AND status = 'demande'",
                     (project_id,)).fetchone()
    srcs = pl.get("sources") or []
    rc = receipts(db, p, dues)
    names = {d["payee_id"]: M.user_name(db, d["payee_id"]) for d in dues}
    lang = g.lang
    return render_template("argent.html", p=p, b=b, fp=pl, ch=chart(pl), dec=dec, dec_thumb=dec_thumb, pur=pur, srcs=srcs,
                           paid_total=paid_total, n_paid=sum(1 for d in dues if d["done"]), rc=rc[:4], names=names, role=g.project_role,
                           month_label=lambda k: M.FIN.month_label(k, lang))


def init(module):
    global M, _
    M = module
    _ = M._
    app = M.app
    app.add_url_rule("/chantiers/<int:project_id>/argent", "argent_page", M.login_required(page))
    app.jinja_env.globals.update(argent_chart=chart, argent_receipts=lambda p, dues: receipts(M.get_db(), p, dues),
                                 month_name=lambda k: M.FIN.month_label(k, g.lang), ms=money_short, cash_gap=cash_gap)
