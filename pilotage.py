"""Pilotage par corps d'état : avancement réel et prévu, attachements et décomptes, avenants plafonnés, provisions,
estimation quotidienne par photo, réunions de chantier.

Un module à part, branché sur l'application par init(module) à la fin de app.py (comme avance.py).

Le chantier est découpé en corps d'état (VRD, gros œuvre, électricité, plomberie, revêtements, menuiserie…) : ce sont
les lots. Chaque lot a son marché (le bordereau : postes, unité, quantité, prix unitaire), ses sommes à valoir
(provisions), ses dates prévues et l'entreprise ou le chef qui l'exécute.

- Avancement réel : quantités des attachements validés × prix, rapportées au marché du lot ; pondéré par les marchés
  pour le chantier entier. Prévu : courbe en S entre le début et la fin prévus de chaque lot. L'écart se lit au jour,
  à la semaine, au mois.
- Estimation du jour : l'IA regarde les photos vérifiées du jour et estime le pourcentage fait par corps d'état. Le chef
  peut aussi donner son estimation. Elle ne paie rien : seul l'attachement validé compte pour l'argent.
- Attachement (quantités cumulées faites) → décompte (cumul − déjà payé − retenue de garantie = net à payer).
  Circuit : l'entreprise ou le chef établit et soumet, le bureau de contrôle certifie, le propriétaire valide.
  Validé, il est définitif : plus personne ne le modifie, sauf le propriétaire qui peut le rouvrir tant que rien n'a
  été payé. Le paiement passe par le bon à payer, au chef ou à l'entreprise du lot.
- Avenants : leur total ne dépasse pas un plafond (20 % du marché initial par défaut, réglable, 100 % au plus).
- Réunions de chantier périodiques : ordre du jour préparé (avancement, retards, décomptes, avenants, actions
  ouvertes), présents, décisions et actions avec responsable et échéance ; compte rendu envoyé aux intervenants.
- Une étape validée par le propriétaire est définitive ; lui seul peut la rouvrir tant que rien n'est payé.
"""
import json
import os
import re
from datetime import date, datetime, timedelta, timezone

from flask import abort, flash, g, redirect, render_template, request, url_for

from services.i18n import L, _

M = None

FAMILIES = [("go", L("Gros œuvre"), L("Structure porteuse : terrassement, fondations, élévation, jusqu'au hors d'eau, hors d'air")),
            ("so", L("Second œuvre"), L("Lots techniques (électricité, plomberie, ventilation), cloisons, isolation, menuiseries intérieures")),
            ("fin", L("Finitions et extérieurs"), L("Revêtements, peinture, cour, clôture, VRD, espaces verts")),
            ("rec", L("Réception et repli"), L("Visite de réception, procès-verbal, levée des réserves, nettoyage, remise des clés"))]
FAMILY = {k: (n, d) for k, n, d in FAMILIES}
# clé, nom complet, nom court, couleur, famille. Les clés « gros_oeuvre », « menuiserie », « vrd » restent valables
# (lots créés avant le découpage en familles) ; STANDARD est la liste proposée aux nouveaux chantiers.
TRADES = [
    ("terrassement", L("Terrassement et assainissement : fouilles, évacuations, canalisations"), L("Terrassement"), "#8A6A3B", "go"),
    ("fondations", L("Fondations et soubassement : semelles ou pieux, vide sanitaire ou dalle"), L("Fondations"), "#6B5B3E", "go"),
    ("structure", L("Élévation et structure : poteaux, poutres, chaînages, murs, planchers"), L("Structure"), "#0F6E45", "go"),
    ("gros_oeuvre", L("Gros œuvre (maçonnerie)"), L("Gros œuvre"), "#0F6E45", "go"),
    ("toiture", L("Charpente, couverture, zinguerie, étanchéité"), L("Toiture"), "#4E6B2E", "go"),
    ("menuiserie_ext", L("Menuiseries extérieures : portes et fenêtres"), L("Menuiseries ext."), "#A0522D", "go"),
    ("menuiserie", L("Menuiserie (portes, fenêtres)"), L("Menuiserie"), "#A0522D", "go"),
    ("electricite", L("Électricité"), L("Électricité"), "#C98A12", "so"),
    ("plomberie", L("Plomberie et sanitaires"), L("Plomberie"), "#1F6FA8", "so"),
    ("cvc", L("Ventilation et climatisation"), L("Climatisation"), "#3D8BC4", "so"),
    ("cloisons", L("Cloisons, isolation, doublages, faux plafonds"), L("Cloisons"), "#7A6FA8", "so"),
    ("menuiserie_int", L("Menuiseries intérieures, escaliers, garde-corps, serrurerie"), L("Menuiseries int."), "#8C5A3C", "so"),
    ("revetements", L("Revêtements : carrelage, sols, enduits, peinture, faïence"), L("Revêtements"), "#9A4E8C", "fin"),
    ("exterieurs", L("Aménagements extérieurs : cour, clôture, VRD, espaces verts"), L("Extérieurs"), "#5E7D3A", "fin"),
    ("vrd", L("Voirie et réseaux divers"), L("VRD"), "#6B5B3E", "fin"),
    ("reception", L("Repli et réception : nettoyage, visite de réception, réserves, remise des clés"), L("Réception"), "#C9A46A", "rec"),
    ("autre", L("Autres travaux"), L("Autres"), "#5B625E", "so"),
]
STANDARD = ["terrassement", "fondations", "structure", "toiture", "menuiserie_ext", "electricite", "plomberie", "cvc", "cloisons",
            "menuiserie_int", "revetements", "exterieurs", "reception"]
TRADE = {k: (name, short, color) for k, name, short, color, _f in TRADES}
FAMILY_OF = {k: f for k, _n, _s, _c, f in TRADES}
# premier mot trouvé dans le nom de l'étape ou du lot → corps d'état (les plus précis d'abord)
GUESS = [("reception", ("réception", "reception", "remise des clés", "remise des cles", "nettoyage", "repli", "levée des réserves")),
         ("menuiserie_int", ("menuiseries intérieures", "menuiseries interieures", "menuiserie intérieure", "serrurerie", "garde-corps", "escalier")),
         ("menuiserie_ext", ("menuiseries extérieures", "menuiseries exterieures", "fenêtre", "fenetre")),
         ("cvc", ("climatis", "ventilation", "clim ", "split")),
         ("cloisons", ("cloison", "isolation", "doublage", "faux plafond", "faux-plafond", "plâtre", "platre")),
         ("electricite", ("électri", "electri", "câblage", "cablage", "courant", "appareillage")),
         ("plomberie", ("plomb", "sanitaire", "évacuation", "evacuation", "alimentation en eau")),
         ("revetements", ("revêt", "revet", "carrel", "peint", "enduit", "faïence", "faience", "sol ")),
         ("exterieurs", ("extérieur", "exterieur", "clôture", "cloture", "cour ", "jardin", "espaces verts", "piscine", "forage", "voirie", "pavé", "pave")),
         ("vrd", ("vrd", "réseaux divers", "reseaux divers")),
         ("toiture", ("toiture", "toit", "charpente", "couverture", "zinguerie", "étanchéité", "etancheite", "tôle", "tole", "tuile")),
         ("terrassement", ("terrassement", "fouille", "assainissement", "fosse", "installation de chantier", "implantation", "décapage")),
         ("fondations", ("fondation", "semelle", "pieu", "radier", "soubassement", "vide sanitaire", "longrine")),
         ("structure", ("élévation", "elevation", "dalle", "plancher", "poteau", "poutre", "chaînage", "chainage", "mur", "structure", "béton", "beton")),
         ("gros_oeuvre", ("gros œuvre", "gros oeuvre", "maçon", "macon")),
         ("menuiserie", ("menuis", "porte", "alu", "bois"))]
MONTHS = [L("janv."), L("févr."), L("mars"), L("avr."), L("mai"), L("juin"), L("juil."), L("août"), L("sept."), L("oct."), L("nov."), L("déc.")]
UNITS = ["m²", "m³", "ml", "u", "kg", "t", "ens", "forfait", "jour"]
CAP_DEFAULT, CAP_MAX = 20, 100        # plafond du total des avenants, en % du marché initial
MEETING_DAYS = 7                      # réunion de chantier : une fois par semaine par défaut
ATT_STATUS = {"brouillon": L("En préparation"), "soumis": L("À certifier"), "certifie": L("Certifié, à valider"),
              "valide": L("Validé, à payer"), "paye": L("Payé")}
ATT_TONE = {"brouillon": "", "soumis": "amber", "certifie": "amber", "valide": "blue", "paye": "green"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS bq_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    lot_id INTEGER NOT NULL REFERENCES lots(id) ON DELETE CASCADE,
    code TEXT,
    label TEXT NOT NULL,
    unit TEXT NOT NULL,
    qty REAL NOT NULL,
    price INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'travaux',
    position INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS work_attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    lot_id INTEGER NOT NULL REFERENCES lots(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    period_end TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'brouillon',
    note TEXT,
    review_note TEXT,
    gross INTEGER NOT NULL DEFAULT 0,
    previous INTEGER NOT NULL DEFAULT 0,
    period INTEGER NOT NULL DEFAULT 0,
    retention INTEGER NOT NULL DEFAULT 0,
    net INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    submitted_at TEXT,
    certified_by INTEGER REFERENCES users(id),
    certified_at TEXT,
    validated_by INTEGER REFERENCES users(id),
    validated_at TEXT,
    paid_at TEXT
);
CREATE TABLE IF NOT EXISTS work_attachment_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attachment_id INTEGER NOT NULL REFERENCES work_attachments(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES bq_items(id) ON DELETE CASCADE,
    qty REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS progress_estimates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    lot_id INTEGER NOT NULL REFERENCES lots(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    pct REAL NOT NULL,
    source TEXT NOT NULL,
    note TEXT,
    proof_ids TEXT,
    user_id INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (lot_id, day, source)
);
CREATE TABLE IF NOT EXISTS site_meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    held_on TEXT NOT NULL,
    place TEXT,
    status TEXT NOT NULL DEFAULT 'prevue',
    attendees TEXT,
    notes TEXT,
    snapshot TEXT,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    closed_at TEXT
);
CREATE TABLE IF NOT EXISTS meeting_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    meeting_id INTEGER NOT NULL REFERENCES site_meetings(id) ON DELETE CASCADE,
    lot_id INTEGER,
    label TEXT NOT NULL,
    who TEXT,
    due TEXT,
    done_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bq_lot ON bq_items(lot_id);
CREATE INDEX IF NOT EXISTS idx_watt_lot ON work_attachments(lot_id);
CREATE INDEX IF NOT EXISTS idx_est_project ON progress_estimates(project_id, day);
"""
MIGRATIONS = {
    "lots": [("trade", "TEXT")],
    "steps": [("trade", "TEXT"), ("lot_id", "INTEGER"), ("progress", "REAL NOT NULL DEFAULT 0"), ("progress_src", "TEXT"),
              ("progress_at", "TEXT"), ("progress_by", "INTEGER")],
    "projects": [("co_cap_pct", f"REAL NOT NULL DEFAULT {CAP_DEFAULT}"), ("meeting_days", f"INTEGER NOT NULL DEFAULT {MEETING_DAYS}")],
}


def db():
    return M.get_db()


def today():
    return datetime.now(timezone.utc).date()


def d_(s):
    """Date ISO (avec ou sans heure) → date ; None si vide ou illisible."""
    if not s:
        return None
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def money(n):
    return f"{int(round(n or 0)):,}".replace(",", " ")


def qf(x):
    """Quantité à la française : 939,6 ; 1 252,8 ; 12."""
    x = float(x or 0)
    if abs(x - round(x)) < 1e-9:
        return f"{int(round(x)):,}".replace(",", "\u202f")
    return f"{x:,.2f}".rstrip("0").rstrip(".").replace(",", "\u202f").replace(".", ",")


def trade_of(lot):
    t = lot["trade"] if "trade" in lot.keys() else None
    if t in TRADE:
        return t
    n = (lot["name"] or "").lower()
    for k, words in GUESS:
        if any(w in n for w in words):
            return k
    return "autre"


# --------------------------------------------------------------------------
# Calculs
# --------------------------------------------------------------------------
def scurve(start, end, at):
    """Part prévue faite à la date : courbe en S (lent au début et à la fin, rapide au milieu)."""
    if not start or not end or end <= start:
        return None
    t = (at - start).days / max(1, (end - start).days)
    t = max(0.0, min(1.0, t))
    return 100 * t * t * (3 - 2 * t)


def items_of(d, lot_id):
    return d.execute("SELECT * FROM bq_items WHERE lot_id = ? ORDER BY kind DESC, position, id", (lot_id,)).fetchall()


def att_lines(d, att_id):
    return {r["item_id"]: r["qty"] for r in d.execute("SELECT item_id, qty FROM work_attachment_lines WHERE attachment_id = ?", (att_id,))}


def last_validated(d, lot_id, at=None, before_number=None):
    q = "SELECT * FROM work_attachments WHERE lot_id = ? AND status IN ('valide', 'paye')"
    args = [lot_id]
    if at:
        q += " AND substr(validated_at, 1, 10) <= ?"
        args.append(at.isoformat())
    if before_number:
        q += " AND number < ?"
        args.append(before_number)
    return d.execute(q + " ORDER BY number DESC LIMIT 1", args).fetchone()


def amount_of(items, qty):
    works = sum((qty.get(i["id"], 0) or 0) * i["price"] for i in items if i["kind"] == "travaux")
    prov = sum((qty.get(i["id"], 0) or 0) * i["price"] for i in items if i["kind"] == "provision")
    return round(works), round(prov)


def lot_figures(d, p, lot, at=None):
    """Tout ce qu'on sait d'un corps d'état à une date : marché, provisions, fait validé, prévu, estimation, payé."""
    at = at or today()
    items = items_of(d, lot["id"])
    works = [i for i in items if i["kind"] == "travaux"]
    market = round(sum(i["qty"] * i["price"] for i in works)) or (lot["amount"] or 0)
    provision = round(sum(i["qty"] * i["price"] for i in items if i["kind"] == "provision"))
    has_bq = bool(works)
    att = last_validated(d, lot["id"], at) if has_bq else None
    done_w, done_p = amount_of(items, att_lines(d, att["id"])) if att else (0, 0)
    sts = [] if has_bq else lot_steps(d, lot["id"])
    step_est = None
    if has_bq:
        real = min(100.0, 100 * done_w / market) if market else 0.0
    elif sts:
        tot = sum(x["amount"] for x in sts) or 1
        real = 100 * sum(x["amount"] for x in sts if x["status"] in VALIDATED) / tot
        step_est = sum(x["amount"] * step_pct(x) for x in sts) / tot
        done_w = round(market * real / 100)
    else:
        real = float(lot["progress"] or 0)
        done_w = round(market * real / 100)
    pend = d.execute("SELECT * FROM work_attachments WHERE lot_id = ? AND status IN ('soumis', 'certifie') ORDER BY number DESC LIMIT 1",
                     (lot["id"],)).fetchone()
    pend_pct = None
    if pend and market:
        pw, _pp = amount_of(items, att_lines(d, pend["id"]))
        pend_pct = min(100.0, 100 * pw / market)
    planned = scurve(d_(lot["start_date"]), d_(lot["end_date"]), at)
    est = d.execute("SELECT * FROM progress_estimates WHERE lot_id = ? AND day <= ? ORDER BY day DESC, source = 'ia' DESC LIMIT 1",
                    (lot["id"], at.isoformat())).fetchone()
    paid = d.execute("SELECT COALESCE(SUM(net), 0) FROM work_attachments WHERE lot_id = ? AND status = 'paye'", (lot["id"],)).fetchone()[0]
    if not paid and not items:
        paid = d.execute("SELECT COALESCE(SUM(amount), 0) FROM steps WHERE lot_id = ? AND status = 'paye'", (lot["id"],)).fetchone()[0]
    to_pay = d.execute("SELECT COALESCE(SUM(net), 0) FROM work_attachments WHERE lot_id = ? AND status = 'valide'", (lot["id"],)).fetchone()[0]
    t = trade_of(lot)
    gap = None if planned is None else real - planned
    tone = "none" if planned is None else ("late" if gap < -8 else "watch" if gap < -3 else "ok")
    return {"lot": lot, "trade": t, "trade_name": TRADE[t][0], "short": TRADE[t][1], "color": TRADE[t][2],
            "market": market, "provision": provision, "has_bq": has_bq, "n_items": len(items),
            "done": done_w, "prov_used": done_p, "real": real, "planned": planned, "gap": gap, "tone": tone,
            "pending": pend, "pending_pct": pend_pct, "estimate": est, "paid": (paid or 0) + (0 if has_bq else 0),
            "to_pay": to_pay or 0, "last_att": att, "steps": sts, "step_est": step_est, "family": FAMILY_OF.get(t, "so"),
            "payee": lot["company"] or (M.user_name(d, p["chef_id"]) if p["chef_id"] else "")}


def lots_of(d, pid):
    order = {k: i for i, (k, *_r) in enumerate(TRADES)}
    rows = d.execute("SELECT * FROM lots WHERE project_id = ? ORDER BY id", (pid,)).fetchall()
    return sorted(rows, key=lambda r: (order.get(trade_of(r), 99), r["id"]))


def weighted(figs, key):
    w = [(f["market"], f[key]) for f in figs if f[key] is not None and f["market"]]
    tot = sum(m for m, _v in w)
    return (sum(m * v for m, v in w) / tot) if tot else None


def estimate_pct(f):
    e = f["estimate"]
    if e:
        return float(e["pct"])
    return f.get("step_est")


def overview(d, p, at=None):
    at = at or today()
    figs = [lot_figures(d, p, lot, at) for lot in lots_of(d, p["id"])]
    for f in figs:
        f["est"] = estimate_pct(f)
    real = weighted(figs, "real")
    planned = weighted(figs, "planned")
    est_rows = [dict(f, est_or_real=f["est"] if f["est"] is not None else f["real"]) for f in figs]
    est = weighted(est_rows, "est_or_real") if any(f["est"] is not None for f in figs) else None
    last_est = d.execute("SELECT MAX(day) FROM progress_estimates WHERE project_id = ?", (p["id"],)).fetchone()[0]
    fams = []
    for fk, fname, fdesc in FAMILIES:
        ff = [f for f in figs if f["family"] == fk]
        if ff:
            fams.append({"key": fk, "name": fname, "desc": fdesc, "figs": ff, "real": weighted(ff, "real"), "planned": weighted(ff, "planned")})
    return {"figs": figs, "families": fams, "real": real, "planned": planned, "est": est, "est_day": d_(last_est),
            "gap": None if real is None or planned is None else real - planned, "budget": budget(d, p, figs)}


def initial_market(d, p, figs=None):
    figs = figs if figs is not None else [lot_figures(d, p, lot) for lot in lots_of(d, p["id"])]
    m = sum(f["market"] for f in figs)
    if m:
        return m
    return d.execute("SELECT COALESCE(SUM(amount), 0) FROM steps WHERE project_id = ? AND id NOT IN "
                     "(SELECT step_id FROM change_orders WHERE step_id IS NOT NULL AND project_id = ?)", (p["id"], p["id"])).fetchone()[0]


def cap_pct(p):
    v = p["co_cap_pct"] if "co_cap_pct" in p.keys() and p["co_cap_pct"] is not None else CAP_DEFAULT
    return max(0, min(CAP_MAX, v))


def change_cap(d, p, figs=None):
    base = initial_market(d, p, figs)
    acc = d.execute("SELECT COALESCE(SUM(amount), 0) FROM change_orders WHERE project_id = ? AND status = 'acceptee'", (p["id"],)).fetchone()[0]
    prop = d.execute("SELECT COALESCE(SUM(amount), 0) FROM change_orders WHERE project_id = ? AND status = 'proposee'", (p["id"],)).fetchone()[0]
    cap = round(base * cap_pct(p) / 100)
    return {"base": base, "accepted": acc, "proposed": prop, "pct": cap_pct(p), "cap": cap, "left": max(0, cap - acc - prop),
            "used_pct": (100 * acc / base) if base else 0}


def budget(d, p, figs):
    cc = change_cap(d, p, figs)
    market = sum(f["market"] for f in figs)
    prov = sum(f["provision"] for f in figs)
    done = sum(f["done"] for f in figs)
    prov_used = sum(f["prov_used"] for f in figs)
    paid = sum(f["paid"] for f in figs)
    to_pay = sum(f["to_pay"] for f in figs)
    current = market + prov + cc["accepted"]
    executed = done + prov_used
    return {"market": market, "provision": prov, "prov_used": prov_used, "prov_left": max(0, prov - prov_used),
            "changes": cc, "current": current, "executed": executed, "exec_pct": (100 * executed / current) if current else 0,
            "paid": paid, "to_pay": to_pay, "left": max(0, current - paid)}


def timeline(d, p, figs):
    """Courbes au jour près : prévu, réel validé, estimation (photo IA ou chef)."""
    starts = [d_(f["lot"]["start_date"]) for f in figs if d_(f["lot"]["start_date"])]
    ends = [d_(f["lot"]["end_date"]) for f in figs if d_(f["lot"]["end_date"])]
    t0 = min(starts) if starts else today() - timedelta(days=60)
    t1 = max(ends + [today() + timedelta(days=14)]) if ends else today() + timedelta(days=60)
    market = {f["lot"]["id"]: f["market"] for f in figs}
    tot = sum(market.values()) or 1
    # étapes d'attachements validés par lot
    steps = {}
    for f in figs:
        if not f["has_bq"]:
            continue
        items = items_of(d, f["lot"]["id"])
        pts = []
        for a in d.execute("SELECT * FROM work_attachments WHERE lot_id = ? AND status IN ('valide', 'paye') ORDER BY number", (f["lot"]["id"],)):
            w, _pv = amount_of(items, att_lines(d, a["id"]))
            pts.append((d_(a["validated_at"]), min(100.0, 100 * w / f["market"]) if f["market"] else 0))
        steps[f["lot"]["id"]] = pts
    ests = {}
    for e in d.execute("SELECT lot_id, day, pct, source FROM progress_estimates WHERE project_id = ? ORDER BY day, source = 'ia'", (p["id"],)):
        ests.setdefault(e["lot_id"], []).append((d_(e["day"]), e["pct"]))

    def at_(pts, day, default):
        v = default
        for dd, val in pts:
            if dd and dd <= day:
                v = val
            else:
                break
        return v
    days, planned, real, est = [], [], [], []
    n = (t1 - t0).days
    step = max(1, n // 160)
    for k in range(0, n + 1, step):
        day = t0 + timedelta(days=k)
        days.append(day)
        pl = [(market[f["lot"]["id"]], scurve(d_(f["lot"]["start_date"]), d_(f["lot"]["end_date"]), day)) for f in figs]
        pl = [(m, v) for m, v in pl if v is not None]
        planned.append(sum(m * v for m, v in pl) / (sum(m for m, _v in pl) or 1) if pl else None)
        if day <= today():
            r = sum(market[f["lot"]["id"]] * (at_(steps.get(f["lot"]["id"], []), day, 0) if f["has_bq"] else f["real"]) for f in figs) / tot
            real.append(r)
            if ests:
                e = sum(market[f["lot"]["id"]] * at_(ests.get(f["lot"]["id"], []), day,
                                                      at_(steps.get(f["lot"]["id"], []), day, 0) if f["has_bq"] else f["real"]) for f in figs) / tot
                est.append(e if any(dd <= day for pts in ests.values() for dd, _v in pts[:1]) else None)
            else:
                est.append(None)
        else:
            real.append(None)
            est.append(None)
    return {"days": days, "planned": planned, "real": real, "est": est, "t0": t0, "t1": t1}


def chart_svg(tl, w=760, h=250):
    """Courbe en S dessinée côté serveur : rien à charger, lisible hors ligne et à l'impression."""
    L_, R_, T_, B_ = 36, 12, 14, 28
    t0, t1 = tl["t0"], tl["t1"]
    span = max(1, (t1 - t0).days)

    def x(day):
        return L_ + (w - L_ - R_) * (day - t0).days / span

    def y(v):
        return T_ + (h - T_ - B_) * (1 - v / 100)

    def path(vals):
        out, pen = [], False
        for day, v in zip(tl["days"], vals):
            if v is None:
                pen = False
                continue
            out.append(f"{'L' if pen else 'M'}{x(day):.1f},{y(v):.1f}")
            pen = True
        return " ".join(out)
    grid = "".join(f'<line x1="{L_}" x2="{w - R_}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="pg-grid"/>'
                   f'<text x="{L_ - 6}" y="{y(v) + 4:.1f}" class="pg-ax" text-anchor="end">{v}</text>' for v in (0, 25, 50, 75, 100))
    months, cur = [], date(t0.year, t0.month, 1)
    while cur <= t1:
        if cur >= t0:
            months.append(f'<text x="{x(cur):.1f}" y="{h - 8}" class="pg-ax" text-anchor="middle">{MONTHS[cur.month - 1]}</text>'
                          f'<line x1="{x(cur):.1f}" x2="{x(cur):.1f}" y1="{T_}" y2="{h - B_}" class="pg-vgrid"/>')
        cur = date(cur.year + (cur.month == 12), cur.month % 12 + 1, 1)
    tx = x(today())
    area = path(tl["real"])
    last_real = next((v for v in reversed(tl["real"]) if v is not None), None)
    today_lbl = _("aujourd'hui")
    fill = (f'<path d="{area} L{tx:.1f},{y(0):.1f} L{x(tl["days"][0]):.1f},{y(0):.1f} Z" class="pg-area"/>' if area else "")
    return (f'<svg viewBox="0 0 {w} {h}" class="pg-chart" role="img" aria-label="{_("Avancement prévu et réel")}">'
            f'{grid}{"".join(months)}{fill}'
            f'<path d="{path(tl["planned"])}" class="pg-planned"/>'
            f'<path d="{path(tl["est"])}" class="pg-est"/>'
            f'<path d="{area}" class="pg-real"/>'
            f'<line x1="{tx:.1f}" x2="{tx:.1f}" y1="{T_ - 4}" y2="{h - B_}" class="pg-today"/>'
            f'<text x="{tx:.1f}" y="{T_ - 4}" class="pg-ax pg-today-t" text-anchor="middle">{today_lbl}</text>'
            + (f'<circle cx="{tx:.1f}" cy="{y(last_real):.1f}" r="4.5" class="pg-dot"/>' if last_real is not None else "")
            + '</svg>')


def periods(tl, kind):
    """Tableau par période : prévu dans la période, réalisé (validé), estimé, écart cumulé."""
    days = tl["days"]
    if not days:
        return []
    def val(series, day):
        best = None
        for i, dd in enumerate(days):
            if dd <= day:
                best = series[i]
            else:
                break
        return best
    t = today()
    if kind == "jour":
        bounds = [(t - timedelta(days=k + 1), t - timedelta(days=k)) for k in range(0, 14)]
    elif kind == "mois":
        bounds, cur = [], date(t.year, t.month, 1)
        for _k in range(8):
            prev = date(cur.year - (cur.month == 1), (cur.month - 2) % 12 + 1, 1)
            bounds.append((prev - timedelta(days=1), min(t, date(cur.year + (cur.month == 12), cur.month % 12 + 1, 1) - timedelta(days=1))))
            cur = prev
        bounds = [(a + timedelta(days=0), b) for a, b in bounds]
    else:
        monday = t - timedelta(days=t.weekday())
        bounds = [(monday - timedelta(days=7 * (k + 1)) + timedelta(days=6), min(t, monday - timedelta(days=7 * k) + timedelta(days=6)))
                  for k in range(0, 10)]
    out = []
    for a, b in bounds:
        if b < days[0]:
            continue
        pa, pb = val(tl["planned"], a) or 0, val(tl["planned"], b) or 0
        ra, rb = val(tl["real"], a) or 0, val(tl["real"], b) or 0
        ea, eb = val(tl["est"], a), val(tl["est"], b)
        out.append({"start": a + timedelta(days=1), "end": b, "planned": pb - pa, "real": rb - ra,
                    "est": (eb - ea) if ea is not None and eb is not None else None,
                    "cum_planned": pb, "cum_real": rb, "gap": rb - pb})
    return out


# --------------------------------------------------------------------------
# Étapes : planning prévu, % d'avancement, rattachement aux corps d'état
# --------------------------------------------------------------------------
VALIDATED = ("versement", "paye", "valide")


def step_pct(st):
    """% d'avancement d'une étape : 100 si validée ; sinon le dernier % donné (chef, photo IA) ; déclarée terminée = 100 déclaré."""
    keys = st.keys() if hasattr(st, "keys") else st
    if st["status"] in VALIDATED:
        return 100.0
    v = float(st["progress"] or 0) if "progress" in keys else 0.0
    if st["status"] == "declare":
        return 100.0
    if st["status"] == "attente":
        return v
    return min(v, 99.0)


def schedule(p, steps):
    """Dates prévues de chaque étape, à la suite, depuis le début du chantier (durées prévues ; 20 jours par défaut)."""
    cur = d_(p["start_date"]) or d_(p["created_at"]) or today()
    out = {}
    for st in steps:
        days = st["planned_days"] if "planned_days" in st.keys() and st["planned_days"] else 20
        out[st["id"]] = (cur, cur + timedelta(days=days))
        cur = cur + timedelta(days=days)
    return out


def steps_view(d, p):
    """Toutes les étapes avec leur % réel, leur % prévu à ce jour, leur écart et leurs dates prévues.
    Gardé le temps d'une page : la frise, la liste et la carte du chef le demandent plusieurs fois."""
    try:
        from flask import g, has_request_context
        if has_request_context() and request_method() == "GET":
            cache = g.setdefault("_steps_view", {})
            if p["id"] not in cache:
                cache[p["id"]] = _steps_view(d, p)
            return cache[p["id"]]
    except RuntimeError:
        pass
    return _steps_view(d, p)


def request_method():
    from flask import request
    return request.method


def _steps_view(d, p):
    steps = d.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (p["id"],)).fetchall()
    sch = schedule(p, steps)
    t = today()
    rows = []
    for st in steps:
        a, b = sch[st["id"]]
        planned = 100 * max(0.0, min(1.0, (t - a).days / max(1, (b - a).days)))
        real = step_pct(st)
        gap = real - planned
        tone = "done" if st["status"] in VALIDATED else ("late" if gap < -15 and planned > 0 else ("watch" if gap < -5 and planned > 0 else "ok"))
        rows.append({"st": st, "real": real, "planned": planned, "gap": gap, "start": a, "end": b, "tone": tone,
                     "trade": st["trade"] if "trade" in st.keys() and st["trade"] else trade_of({"name": st["name"], "trade": None}),
                     "src": st["progress_src"] if "progress_src" in st.keys() else None,
                     "at": st["progress_at"] if "progress_at" in st.keys() else None})
    return rows


def steps_families(p):
    """Étapes rangées en Gros œuvre, Second œuvre, Finitions et extérieurs, Réception : % réel et prévu de chaque famille."""
    rows = steps_view(db(), p)
    out = {}
    for i, r in enumerate(rows, 1):
        fam = FAMILY_OF.get(r["trade"], "fin" if r["trade"] == "autre" else "go")
        out.setdefault(fam, []).append((i, r))
    fams = []
    for key, name, desc in FAMILIES:
        if key not in out:
            continue
        items = out[key]
        w = [max(1, r["st"]["amount"] or 0) for _i, r in items]
        tw = sum(w)
        real = sum(x * r["real"] for x, (_i, r) in zip(w, items)) / tw
        planned = sum(x * r["planned"] for x, (_i, r) in zip(w, items)) / tw
        done = all(r["tone"] == "done" for _i, r in items)
        gap = real - planned
        tone = "done" if done else ("late" if gap < -15 and planned > 0 else ("watch" if gap < -5 and planned > 0 else "ok"))
        validated = sum(x for x, (_i, r) in zip(w, items) if r["st"]["status"] in VALIDATED) / tw * 100
        fams.append({"key": key, "name": name, "desc": desc, "real": real, "planned": planned, "tone": tone, "validated": validated,
                     "items": items, "amount": sum(r["st"]["amount"] or 0 for _i, r in items)})
    return fams


def set_step_progress(d, st, pct, src, user_id=None):
    pct = round(max(0.0, min(100.0, float(pct))), 1)
    d.execute("UPDATE steps SET progress = ?, progress_src = ?, progress_at = ?, progress_by = ? WHERE id = ?",
              (pct, src, M.now_iso(), user_id, st["id"]))
    if st["status"] == "attente" and pct > 0:
        d.execute("UPDATE steps SET status = 'en_cours', started_at = COALESCE(started_at, ?) WHERE id = ? AND status = 'attente' "
                  "AND NOT EXISTS (SELECT 1 FROM steps s2 WHERE s2.project_id = ? AND s2.position < ? AND s2.status = 'attente')",
                  (M.now_iso(), st["id"], st["project_id"], st["position"]))


def _trade_key(name):
    return trade_of({"name": name, "trade": None})


def group_steps(d, p, uid):
    """Chantier déjà découpé en étapes : un corps d'état par famille de travaux trouvée, montants et dates repris des étapes."""
    steps = d.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (p["id"],)).fetchall()
    if not steps or d.execute("SELECT 1 FROM lots WHERE project_id = ?", (p["id"],)).fetchone():
        return 0
    sch = schedule(p, steps)
    by = {}
    for st in steps:
        k = (st["trade"] if "trade" in st.keys() and st["trade"] in TRADE else None) or _trade_key(st["name"])
        by.setdefault(k, []).append(st)
    for k, sts in by.items():
        lid = d.execute("INSERT INTO lots (project_id, name, trade, amount, status, start_date, end_date, created_by, created_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        (p["id"], str(TRADE[k][1]), k, sum(x["amount"] for x in sts), "prevu",
                         min(sch[x["id"]][0] for x in sts).isoformat(), max(sch[x["id"]][1] for x in sts).isoformat(), uid, M.now_iso())).lastrowid
        for x in sts:
            d.execute("UPDATE steps SET trade = ?, lot_id = ? WHERE id = ?", (k, lid, x["id"]))
    return len(by)


def create_standard(d, p, uid):
    have = {trade_of(lot) for lot in lots_of(d, p["id"])}
    n = 0
    for k in STANDARD:
        if k in have:
            continue
        d.execute("INSERT INTO lots (project_id, name, trade, amount, status, created_by, created_at) VALUES (?,?,?,?,?,?,?)",
                  (p["id"], str(TRADE[k][1]), k, 0, "prevu", uid, M.now_iso()))
        n += 1
    return n


def lot_steps(d, lot_id):
    return d.execute("SELECT * FROM steps WHERE lot_id = ? ORDER BY position", (lot_id,)).fetchall()


# --------------------------------------------------------------------------
# Accès
# --------------------------------------------------------------------------
def access(p):
    """owner / controle / execution / lecture, ou None."""
    me = M.current_user()
    role = M.project_role(p, me)
    if role in ("owner",):
        return "owner"
    if role in ("inspecteur",):
        return "controle"
    if role == "chef":
        return "execution"
    if role == "intervenant":
        mr = g.get("member_role")
        if mr in ("conducteur", "entrepreneur"):
            return "execution"
        return "lecture"
    if role == "admin":
        return "lecture"
    return None


def can_submit(p, lot, acc):
    me = M.current_user()
    if acc == "owner":
        return True
    if acc != "execution":
        return False
    return me["id"] == p["chef_id"] or lot["user_id"] == me["id"] or g.get("member_role") == "conducteur"


def controllers(d, p):
    return M.controllers_of(d, p)


def load(project_id):
    p = db().execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not p:
        abort(404)
    acc = access(p)
    if not acc:
        abort(403)
    g.project = p
    g.project_role = M.project_role(p)
    return p, acc


def get_lot(p, lot_id):
    lot = db().execute("SELECT * FROM lots WHERE id = ? AND project_id = ?", (lot_id, p["id"])).fetchone()
    if not lot:
        abort(404)
    return lot


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------
def pilot_page(project_id):
    p, acc = load(project_id)
    d = db()
    if request.method == "POST":
        return pilot_post(p, acc)
    # les corps d'état se rangent tout seuls à partir des étapes : pas de bouton à trouver
    if not d.execute("SELECT 1 FROM lots WHERE project_id = ? LIMIT 1", (p["id"],)).fetchone():
        if group_steps(d, p, M.current_user()["id"]):
            d.commit()
    ov = overview(d, p)
    tl = timeline(d, p, ov["figs"])
    kind = request.args.get("periode", "semaine")
    if kind not in ("jour", "semaine", "mois"):
        kind = "semaine"
    atts = d.execute("SELECT a.*, l.name AS lot_name FROM work_attachments a JOIN lots l ON l.id = a.lot_id WHERE a.project_id = ? "
                     "AND a.status IN ('soumis', 'certifie', 'valide') ORDER BY a.id", (p["id"],)).fetchall()
    nxt, last = meeting_dates(d, p)
    return render_template("chantier_pilotage.html", p=p, acc=acc, ov=ov, steps=steps_view(d, p), chart=chart_svg(tl), per=periods(tl, kind), periode=kind,
                           atts=atts, ATT_STATUS=ATT_STATUS, ATT_TONE=ATT_TONE, TRADES=TRADES, next_meeting=nxt, last_meeting=last,
                           ai=ai_on(), has_ctrl=bool(controllers(d, p)), today=today(), cap_max=CAP_MAX)


def pilot_post(p, acc):
    d = db()
    f = request.form
    action = f.get("action")
    back = redirect(url_for("site_pilot", project_id=p["id"]))
    me = M.current_user()
    if action == "init_trades":
        if acc != "owner":
            abort(403)
        n = group_steps(d, p, me["id"]) or create_standard(d, p, me["id"])
        M.log(p["id"], L("%(n)s corps d'état ajoutés", n=n), d, me["id"])
        d.commit()
        flash(_("Corps d'état créés à partir de vos étapes : ajoutez l'entreprise de chacun si vous le souhaitez.")
              if d.execute("SELECT 1 FROM steps WHERE project_id = ? AND lot_id IS NOT NULL", (p["id"],)).fetchone()
              else _("Corps d'état créés : ajoutez à chacun son marché (postes et prix) et ses dates."), "ok")
        return back
    if action == "settings":
        if acc != "owner":
            abort(403)
        cap = M.to_int(f.get("co_cap_pct"), -1)
        days = M.to_int(f.get("meeting_days"), -1)
        if not 0 <= cap <= CAP_MAX or not 0 <= days <= 60:
            flash(_("Plafond des avenants entre 0 et %(m)s %% ; réunion tous les 0 à 60 jours.", m=CAP_MAX), "error")
            return back
        d.execute("UPDATE projects SET co_cap_pct = ?, meeting_days = ? WHERE id = ?", (cap, days, p["id"]))
        M.log(p["id"], L("Pilotage réglé : avenants plafonnés à %(c)s %% du marché, réunion tous les %(d)s jours", c=cap, d=days), d, me["id"])
        d.commit()
        flash(_("Réglages enregistrés."), "ok")
        return redirect(url_for("site_pilot", project_id=p["id"]) + "#reglages")
    if action == "estimate_chef":
        lot = get_lot(p, M.to_int(f.get("lot_id")))
        if not can_submit(p, lot, acc):
            abort(403)
        pct = M.to_float(f.get("pct"))
        if pct is None or not 0 <= pct <= 100:
            flash(_("Indiquez un pourcentage entre 0 et 100."), "error")
            return back
        save_estimate(d, p, lot["id"], today(), pct, "chef", (f.get("note") or "").strip()[:300] or None, [], me["id"])
        d.commit()
        flash(_("Estimation du jour enregistrée pour %(l)s.", l=lot["name"]), "ok")
        return redirect(url_for("pilot_lot", project_id=p["id"], lot_id=lot["id"]) + "#estimation")
    if action == "estimate_ia":
        if acc not in ("owner", "execution", "controle"):
            abort(403)
        n, msg = run_ai(d, p)
        flash(msg, "ok" if n else "error")
        return redirect(url_for("site_pilot", project_id=p["id"]) + "#corps")
    abort(400)


def save_estimate(d, p, lot_id, day, pct, source, note, proof_ids, user_id):
    d.execute("INSERT INTO progress_estimates (project_id, lot_id, day, pct, source, note, proof_ids, user_id, created_at) VALUES (?,?,?,?,?,?,?,?,?) "
              "ON CONFLICT(lot_id, day, source) DO UPDATE SET pct = excluded.pct, note = excluded.note, proof_ids = excluded.proof_ids, "
              "user_id = excluded.user_id, created_at = excluded.created_at",
              (p["id"], lot_id, day.isoformat(), round(max(0, min(100, pct)), 1), source, note, json.dumps(proof_ids), user_id, M.now_iso()))


def lot_page(project_id, lot_id):
    p, acc = load(project_id)
    lot = get_lot(p, lot_id)
    d = db()
    me = M.current_user()
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        back = redirect(url_for("pilot_lot", project_id=project_id, lot_id=lot_id))
        locked = d.execute("SELECT 1 FROM work_attachments WHERE lot_id = ? AND status != 'brouillon'", (lot_id,)).fetchone()
        if action in ("item_add", "item_del", "lot_info"):
            if acc != "owner" and not (acc == "execution" and not locked and can_submit(p, lot, acc)):
                abort(403)
        if action == "lot_info":
            t = f.get("trade")
            d.execute("UPDATE lots SET trade = ?, company = ?, start_date = ?, end_date = ?, updated_at = ? WHERE id = ?",
                      (t if t in TRADE else trade_of(lot), (f.get("company") or "").strip()[:120] or None,
                       (f.get("start_date") or "")[:10] or None, (f.get("end_date") or "")[:10] or None, M.now_iso(), lot_id))
            d.commit()
            flash(_("Corps d'état mis à jour."), "ok")
            return back
        if action == "item_add":
            if locked and acc == "owner" and f.get("kind") != "provision":
                flash(_("Le marché est figé depuis le premier attachement : passez par un avenant pour ajouter des travaux."), "error")
                return back
            label = (f.get("label") or "").strip()[:160]
            qty = M.to_float(f.get("qty"))
            price = M.to_int(re.sub(r"\D", "", f.get("price") or ""), 0)
            unit = f.get("unit") if f.get("unit") in UNITS else None
            if not label or not qty or qty <= 0 or price <= 0 or not unit:
                flash(_("Désignation, unité, quantité et prix unitaire sont nécessaires."), "error")
                return back
            pos = d.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM bq_items WHERE lot_id = ?", (lot_id,)).fetchone()[0]
            d.execute("INSERT INTO bq_items (project_id, lot_id, code, label, unit, qty, price, kind, position, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (project_id, lot_id, (f.get("code") or "").strip()[:12] or None, label, unit, qty, price,
                       "provision" if f.get("kind") == "provision" else "travaux", pos, M.now_iso()))
            sync_lot_amount(d, lot_id)
            d.commit()
            return redirect(url_for("pilot_lot", project_id=project_id, lot_id=lot_id) + "#bordereau")
        if action == "item_del":
            it = d.execute("SELECT * FROM bq_items WHERE id = ? AND lot_id = ?", (M.to_int(f.get("item_id")), lot_id)).fetchone()
            if not it:
                abort(404)
            if d.execute("SELECT 1 FROM work_attachment_lines l JOIN work_attachments a ON a.id = l.attachment_id WHERE l.item_id = ? "
                         "AND a.status != 'brouillon' AND l.qty > 0", (it["id"],)).fetchone():
                flash(_("Ce poste figure dans un attachement : il ne peut plus être retiré."), "error")
                return back
            d.execute("DELETE FROM bq_items WHERE id = ?", (it["id"],))
            sync_lot_amount(d, lot_id)
            d.commit()
            return redirect(url_for("pilot_lot", project_id=project_id, lot_id=lot_id) + "#bordereau")
        if action == "att_new":
            if not can_submit(p, lot, acc):
                abort(403)
            if d.execute("SELECT 1 FROM work_attachments WHERE lot_id = ? AND status IN ('brouillon', 'soumis', 'certifie')", (lot_id,)).fetchone():
                flash(_("Un attachement est déjà en cours sur ce corps d'état : terminez-le d'abord."), "error")
                return back
            if not items_of(d, lot_id):
                flash(_("Ajoutez d'abord les postes du marché (bordereau)."), "error")
                return back
            num = d.execute("SELECT COALESCE(MAX(number), 0) + 1 FROM work_attachments WHERE lot_id = ?", (lot_id,)).fetchone()[0]
            aid = d.execute("INSERT INTO work_attachments (project_id, lot_id, number, period_end, created_by, created_at) VALUES (?,?,?,?,?,?)",
                            (project_id, lot_id, num, today().isoformat(), me["id"], M.now_iso())).lastrowid
            prev = last_validated(d, lot_id)
            q = att_lines(d, prev["id"]) if prev else {}
            for it in items_of(d, lot_id):
                d.execute("INSERT INTO work_attachment_lines (attachment_id, item_id, qty) VALUES (?,?,?)", (aid, it["id"], q.get(it["id"], 0)))
            d.commit()
            return redirect(url_for("attachment_page", project_id=project_id, att_id=aid))
        abort(400)
    fig = lot_figures(d, p, lot)
    items = items_of(d, lot_id)
    prev = last_validated(d, lot_id)
    done_q = att_lines(d, prev["id"]) if prev else {}
    atts = d.execute("SELECT * FROM work_attachments WHERE lot_id = ? ORDER BY number DESC", (lot_id,)).fetchall()
    ests = d.execute("SELECT e.*, u.name AS author FROM progress_estimates e LEFT JOIN users u ON u.id = e.user_id WHERE e.lot_id = ? "
                     "ORDER BY e.day DESC, e.source LIMIT 7", (lot_id,)).fetchall()
    locked = d.execute("SELECT 1 FROM work_attachments WHERE lot_id = ? AND status != 'brouillon'", (lot_id,)).fetchone()
    return render_template("pilot_lot.html", p=p, acc=acc, lot=lot, f=fig, items=items, done_q=done_q, atts=atts, ests=ests,
                           ATT_STATUS=ATT_STATUS, ATT_TONE=ATT_TONE, TRADES=TRADES, UNITS=UNITS, locked=bool(locked),
                           can_submit=can_submit(p, lot, acc), today=today())


def sync_lot_amount(d, lot_id):
    tot = d.execute("SELECT COALESCE(SUM(qty * price), 0) FROM bq_items WHERE lot_id = ? AND kind = 'travaux'", (lot_id,)).fetchone()[0]
    if tot:
        d.execute("UPDATE lots SET amount = ?, updated_at = ? WHERE id = ?", (round(tot), M.now_iso(), lot_id))


def compute_att(d, p, att):
    """Décompte : cumul des quantités × prix, moins ce que couvrait l'attachement validé précédent, moins la retenue."""
    items = items_of(d, att["lot_id"])
    cur = att_lines(d, att["id"])
    prev_att = last_validated(d, att["lot_id"], before_number=att["number"])
    prev = att_lines(d, prev_att["id"]) if prev_att else {}
    rows = []
    for it in items:
        q, pq = cur.get(it["id"], 0) or 0, prev.get(it["id"], 0) or 0
        rows.append({"it": it, "qty": q, "prev": pq, "period": q - pq, "amount": round(q * it["price"]),
                     "period_amount": round((q - pq) * it["price"]), "pct": (100 * q / it["qty"]) if it["qty"] else 0,
                     "over": q > it["qty"] + 1e-9})
    gross = sum(r["amount"] for r in rows)
    previous = sum(round(r["prev"] * r["it"]["price"]) for r in rows)
    period = gross - previous
    rpct = p["retention_pct"] if "retention_pct" in p.keys() and p["retention_pct"] else 0
    retention = round(max(0, period) * rpct / 100)
    return {"rows": rows, "gross": gross, "previous": previous, "period": period, "retention": retention,
            "retention_pct": rpct, "net": period - retention, "prev_att": prev_att}


def attachment_page(project_id, att_id):
    p, acc = load(project_id)
    d = db()
    att = d.execute("SELECT * FROM work_attachments WHERE id = ? AND project_id = ?", (att_id, project_id)).fetchone()
    if not att:
        abort(404)
    lot = get_lot(p, att["lot_id"])
    me = M.current_user()
    ctrl = controllers(d, p)
    back = redirect(url_for("attachment_page", project_id=project_id, att_id=att_id))
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        st = att["status"]
        if action in ("save", "submit"):
            if st != "brouillon" or not can_submit(p, lot, acc):
                abort(403)
            for it in items_of(d, lot["id"]):
                raw = f.get(f"q{it['id']}")
                if raw is None:
                    continue
                q = M.to_float(raw.replace("\u202f", "").replace("\xa0", "")) if raw.strip() else 0
                if q is None or q < 0:
                    flash(_("Quantité illisible pour « %(l)s ».", l=it["label"]), "error")
                    return back
                d.execute("UPDATE work_attachment_lines SET qty = ? WHERE attachment_id = ? AND item_id = ?", (q, att_id, it["id"]))
            pe = (f.get("period_end") or "")[:10]
            d.execute("UPDATE work_attachments SET note = ?, period_end = ? WHERE id = ?",
                      ((f.get("note") or "").strip()[:1500] or None, pe if d_(pe) else att["period_end"], att_id))
            c = compute_att(d, p, d.execute("SELECT * FROM work_attachments WHERE id = ?", (att_id,)).fetchone())
            if action == "submit":
                if c["period"] <= 0:
                    flash(_("Rien de plus que l'attachement précédent : augmentez les quantités faites."), "error")
                    d.commit()
                    return back
                d.execute("UPDATE work_attachments SET status = 'soumis', submitted_at = ?, gross = ?, previous = ?, period = ?, retention = ?, net = ? "
                          "WHERE id = ?", (M.now_iso(), c["gross"], c["previous"], c["period"], c["retention"], c["net"], att_id))
                who = ctrl or M.owners_of(p, d)
                M.notify(p["id"], who, L("Attachement à certifier") if ctrl else L("Attachement à valider"),
                         L("%(l)s, attachement n° %(n)s : %(m)s FCFA de travaux sur la période.", l=lot["name"], n=att["number"], m=money(c["period"])),
                         url_for("attachment_page", project_id=p["id"], att_id=att_id), important=True, db=d)
                M.log(p["id"], L("Attachement n° %(n)s soumis : %(l)s", n=att["number"], l=lot["name"]), d, me["id"])
                flash(_("Attachement soumis au bureau de contrôle.") if ctrl else _("Attachement soumis au propriétaire."), "ok")
            d.commit()
            return back
        if action == "certify":
            if st != "soumis" or acc != "controle":
                abort(403)
            d.execute("UPDATE work_attachments SET status = 'certifie', certified_by = ?, certified_at = ?, review_note = ? WHERE id = ?",
                      (me["id"], M.now_iso(), (f.get("review_note") or "").strip()[:800] or None, att_id))
            M.notify(p["id"], M.owners_of(p, d), L("Attachement certifié, à valider"),
                     L("%(l)s, n° %(n)s : %(m)s FCFA nets à payer après votre validation.", l=lot["name"], n=att["number"], m=money(att["net"])),
                     url_for("attachment_page", project_id=p["id"], att_id=att_id), important=True, db=d)
            M.log(p["id"], L("Attachement n° %(n)s certifié par le bureau de contrôle : %(l)s", n=att["number"], l=lot["name"]), d, me["id"])
            d.commit()
            flash(_("Attachement certifié : le propriétaire peut le valider."), "ok")
            return back
        if action == "return":
            if not ((st == "soumis" and acc in ("controle", "owner")) or (st == "certifie" and acc == "owner")):
                abort(403)
            why = (f.get("review_note") or "").strip()[:800]
            if not why:
                flash(_("Dites ce qu'il faut corriger."), "error")
                return back
            d.execute("UPDATE work_attachments SET status = 'brouillon', review_note = ?, certified_by = NULL, certified_at = NULL WHERE id = ?",
                      (why, att_id))
            M.notify(p["id"], [x for x in {att["created_by"], lot["user_id"], p["chef_id"]} if x], L("Attachement à reprendre"),
                     L("%(l)s, n° %(n)s : %(w)s", l=lot["name"], n=att["number"], w=why),
                     url_for("attachment_page", project_id=p["id"], att_id=att_id), db=d)
            M.log(p["id"], L("Attachement n° %(n)s renvoyé pour correction : %(l)s", n=att["number"], l=lot["name"]), d, me["id"])
            d.commit()
            flash(_("Renvoyé pour correction."), "ok")
            return back
        if action == "validate":
            if acc != "owner" or not (st == "certifie" or (st == "soumis" and not ctrl)):
                abort(403)
            c = compute_att(d, p, att)
            d.execute("UPDATE work_attachments SET status = 'valide', validated_by = ?, validated_at = ?, gross = ?, previous = ?, period = ?, "
                      "retention = ?, net = ? WHERE id = ?",
                      (me["id"], M.now_iso(), c["gross"], c["previous"], c["period"], c["retention"], c["net"], att_id))
            fig = lot_figures(d, p, lot)
            d.execute("UPDATE lots SET progress = ?, status = ?, updated_at = ? WHERE id = ?",
                      (round(fig["real"]), "termine" if fig["real"] >= 99.5 else "en_cours", M.now_iso(), lot["id"]))
            payee = lot["user_id"] or p["chef_id"]
            M.notify(p["id"], [x for x in {payee, att["created_by"]} if x], L("Attachement validé"),
                     L("%(l)s, n° %(n)s : %(m)s FCFA nets à recevoir.", l=lot["name"], n=att["number"], m=money(c["net"])),
                     url_for("pay_order", kind="decompte", ref_id=att_id), important=True, db=d)
            M.log(p["id"], L("Attachement n° %(n)s validé (définitif) : %(l)s, %(m)s FCFA nets", n=att["number"], l=lot["name"], m=money(c["net"])), d, me["id"])
            M.emit_event(d, p["id"], "attachement.valide", {"attachement_id": att_id, "lot_id": lot["id"], "net": c["net"]})
            d.commit()
            flash(_("Validé. Il est définitif ; le bon à payer est prêt."), "ok")
            return redirect(url_for("pay_order", kind="decompte", ref_id=att_id))
        if action == "reopen":
            if acc != "owner" or st != "valide" or d.execute("SELECT 1 FROM payment_records WHERE kind = 'decompte' AND ref_id = ? "
                                                              "AND status IN ('declare', 'confirme')", (att_id,)).fetchone():
                abort(403)
            if d.execute("SELECT 1 FROM work_attachments WHERE lot_id = ? AND number > ?", (lot["id"], att["number"])).fetchone():
                flash(_("Un attachement plus récent existe : on ne peut plus rouvrir celui-ci."), "error")
                return back
            d.execute("UPDATE work_attachments SET status = 'certifie' WHERE id = ?" if att["certified_at"] else
                      "UPDATE work_attachments SET status = 'soumis' WHERE id = ?", (att_id,))
            M.log(p["id"], L("Attachement n° %(n)s rouvert par le propriétaire : %(l)s", n=att["number"], l=lot["name"]), d, me["id"])
            d.commit()
            flash(_("Rouvert : vous pouvez le renvoyer ou le valider à nouveau."), "ok")
            return back
        if action == "delete":
            if st != "brouillon" or not can_submit(p, lot, acc):
                abort(403)
            d.execute("DELETE FROM work_attachments WHERE id = ?", (att_id,))
            d.commit()
            return redirect(url_for("pilot_lot", project_id=project_id, lot_id=lot["id"]))
        abort(400)
    c = compute_att(d, p, att)
    names = {k: M.user_name(d, att[k]) for k in ("created_by", "certified_by", "validated_by") if att[k]}
    paid_open = d.execute("SELECT 1 FROM payment_records WHERE kind = 'decompte' AND ref_id = ? AND status IN ('declare', 'confirme')", (att_id,)).fetchone()
    return render_template("pilot_attachment.html", p=p, acc=acc, lot=lot, att=att, c=c, names=names, has_ctrl=bool(ctrl),
                           ATT_STATUS=ATT_STATUS, ATT_TONE=ATT_TONE, can_submit=can_submit(p, lot, acc), paid_open=bool(paid_open),
                           trade=TRADE[trade_of(lot)])


# --------------------------------------------------------------------------
# Estimation par photo (IA)
# --------------------------------------------------------------------------
def ai_on():
    return bool(M.env("ANTHROPIC_API_KEY"))


def run_ai(d, p):
    """L'IA regarde les photos vérifiées des derniers jours et estime le % fait par corps d'état."""
    if not ai_on():
        return 0, _("L'estimation par photo n'est pas disponible pour le moment : le chef peut donner la sienne sur chaque corps d'état.")
    lots = lots_of(d, p["id"])
    if not lots:
        return 0, _("Créez d'abord les corps d'état.")
    since = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat(timespec="seconds")
    proofs = d.execute("SELECT * FROM proofs WHERE project_id = ? AND ok = 1 AND created_at >= ? ORDER BY id DESC LIMIT 12",
                       (p["id"], since)).fetchall()
    proofs = [pr for pr in proofs if pr["filename"].lower().rsplit(".", 1)[-1] in ("jpg", "jpeg", "png", "webp")][:6]
    if not proofs:
        return 0, _("Aucune photo vérifiée ces 3 derniers jours : demandez au chef de photographier chaque corps d'état.")
    from PIL import Image
    from services import vision as V
    content = []
    for pr in proofs:
        path = os.path.join(M.UPLOAD_DIR, pr["filename"])
        try:
            content += [{"type": "text", "text": f"Photo du {pr['created_at'][:10]}{' : ' + pr['note'] if pr['note'] else ''}"},
                        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": V._jpeg_b64(Image.open(path))}}]
        except OSError:
            continue
    if not content:
        return 0, _("Photos illisibles.")
    desc = []
    for lot in lots:
        f = lot_figures(d, p, lot)
        posts = ", ".join(f"{i['label']} ({M.fmt_qty(i['qty'])} {i['unit']})" for i in items_of(d, lot["id"]) if i["kind"] == "travaux")[:500]
        desc.append(f'- id {lot["id"]} · {TRADE[f["trade"]][0]} · {lot["name"]} · validé {round(f["real"])} %' + (f" · postes : {posts}" if posts else ""))
    open_steps = d.execute("SELECT * FROM steps WHERE project_id = ? AND status = 'en_cours' ORDER BY position", (p["id"],)).fetchall()
    sdesc = "\n".join(f'- étape id {st["id"]} · {st["name"]} · {round(step_pct(st))} % aujourd\'hui' for st in open_steps)
    content.append({"type": "text", "text": (
        "Tu es économiste de la construction et tu suis un chantier à distance pour le maître d'ouvrage.\n"
        f"Chantier : {p['name']}. Corps d'état (avec l'avancement déjà validé par attachement) :\n" + "\n".join(desc) + "\n"
        + (f"Étapes en cours :\n{sdesc}\nPour chacune, estime aussi le % fait de l'étape (\"etapes\": [{{\"id\": entier, \"pct\": nombre}}]).\n" if open_steps else "")
        + "Pour chaque corps d'état, estime le pourcentage du marché réellement réalisé d'après ce que montrent les photos. "
        "Ne descends pas sous l'avancement déjà validé sauf défaut visible. Si les photos ne montrent rien d'un corps d'état, "
        "renvoie null pour lui.\nRéponds uniquement en JSON : "
        '{"lots": [{"id": entier, "pct": nombre ou null, "commentaire": "une phrase simple"}], "resume": "deux phrases simples"}')})
    try:
        r = V._call(content)
    except Exception:  # noqa: BLE001 - l'IA peut être indisponible : on le dit simplement
        return 0, _("L'estimation par photo n'a pas répondu. Réessayez plus tard.")
    ids = {lot["id"] for lot in lots}
    n = 0
    for row in r.get("lots") or []:
        try:
            lid, pct = int(row.get("id")), row.get("pct")
        except (TypeError, ValueError):
            continue
        if lid in ids and pct is not None:
            save_estimate(d, p, lid, today(), float(pct), "ia", str(row.get("commentaire") or "")[:300], [pr["id"] for pr in proofs], None)
            n += 1
    by = {st["id"]: st for st in open_steps}
    for row in r.get("etapes") or []:
        try:
            sid, pct = int(row.get("id")), float(row.get("pct"))
        except (TypeError, ValueError):
            continue
        if sid in by and 0 <= pct <= 100 and pct > step_pct(by[sid]):    # l'IA ne fait jamais reculer une étape
            set_step_progress(d, by[sid], pct, "ia")
    d.commit()
    return n, (_("Estimation du jour faite sur %(n)s photo(s) pour %(k)s corps d'état.", n=len(proofs), k=n) if n
               else _("Les photos ne permettent pas d'estimer l'avancement aujourd'hui."))


# --------------------------------------------------------------------------
# Réunions de chantier
# --------------------------------------------------------------------------
def meeting_dates(d, p):
    last = d.execute("SELECT * FROM site_meetings WHERE project_id = ? AND status = 'tenue' ORDER BY held_on DESC LIMIT 1", (p["id"],)).fetchone()
    planned = d.execute("SELECT * FROM site_meetings WHERE project_id = ? AND status = 'prevue' ORDER BY held_on LIMIT 1", (p["id"],)).fetchone()
    every = p["meeting_days"] if "meeting_days" in p.keys() and p["meeting_days"] is not None else MEETING_DAYS
    if planned:
        nxt = d_(planned["held_on"])
    elif every and last:
        nxt = d_(last["held_on"]) + timedelta(days=every)
    else:
        nxt = None
    return nxt, last


def meetings_page(project_id):
    p, acc = load(project_id)
    d = db()
    me = M.current_user()
    if request.method == "POST":
        if acc not in ("owner", "execution", "controle"):
            abort(403)
        day = d_(request.form.get("held_on")) or today()
        num = d.execute("SELECT COALESCE(MAX(number), 0) + 1 FROM site_meetings WHERE project_id = ?", (project_id,)).fetchone()[0]
        mid = d.execute("INSERT INTO site_meetings (project_id, number, held_on, place, created_by, created_at) VALUES (?,?,?,?,?,?)",
                        (project_id, num, day.isoformat(), (request.form.get("place") or "").strip()[:120] or _("Sur le chantier"),
                         me["id"], M.now_iso())).lastrowid
        M.notify(p["id"], [u for u in team_ids(d, p) if u != me["id"]], L("Réunion de chantier"),
                 L("Réunion n° %(n)s le %(d)s : %(w)s.", n=num, d=day.strftime("%d/%m/%Y"), w=request.form.get("place") or _("sur le chantier")),
                 url_for("meeting_page", project_id=p["id"], mid=mid), db=d)
        d.commit()
        return redirect(url_for("meeting_page", project_id=project_id, mid=mid))
    rows = d.execute("SELECT m.*, (SELECT COUNT(*) FROM meeting_actions a WHERE a.meeting_id = m.id) AS n_act, "
                     "(SELECT COUNT(*) FROM meeting_actions a WHERE a.meeting_id = m.id AND a.done_at IS NULL) AS n_open "
                     "FROM site_meetings m WHERE m.project_id = ? ORDER BY m.held_on DESC, m.id DESC", (project_id,)).fetchall()
    nxt, last = meeting_dates(d, p)
    open_actions = d.execute("SELECT a.*, m.number FROM meeting_actions a JOIN site_meetings m ON m.id = a.meeting_id WHERE a.project_id = ? "
                             "AND a.done_at IS NULL ORDER BY COALESCE(a.due, '9999'), a.id", (project_id,)).fetchall()
    return render_template("pilot_meetings.html", p=p, acc=acc, rows=rows, next_meeting=nxt, last=last, open_actions=open_actions,
                           today=today(), every=p["meeting_days"])


def team_ids(d, p):
    ids = set(M.owners_of(p, d))
    if p["chef_id"]:
        ids.add(p["chef_id"])
    ids |= {r[0] for r in d.execute("SELECT user_id FROM project_members WHERE project_id = ?", (p["id"],))}
    ids |= {r[0] for r in d.execute("SELECT user_id FROM lots WHERE project_id = ? AND user_id IS NOT NULL", (p["id"],))}
    return sorted(ids)


def agenda(d, p):
    """Ordre du jour préparé : chiffres du jour, retards, argent en attente, actions ouvertes."""
    ov = overview(d, p)
    late = [f for f in ov["figs"] if f["tone"] == "late"]
    atts = d.execute("SELECT a.*, l.name AS lot_name FROM work_attachments a JOIN lots l ON l.id = a.lot_id WHERE a.project_id = ? "
                     "AND a.status IN ('soumis', 'certifie', 'valide')", (p["id"],)).fetchall()
    cos = d.execute("SELECT * FROM change_orders WHERE project_id = ? AND status = 'proposee'", (p["id"],)).fetchall()
    acts = d.execute("SELECT a.*, m.number FROM meeting_actions a JOIN site_meetings m ON m.id = a.meeting_id WHERE a.project_id = ? "
                     "AND a.done_at IS NULL ORDER BY a.id", (p["id"],)).fetchall()
    return {"ov": ov, "late": late, "atts": atts, "cos": cos, "acts": acts}


def meeting_page(project_id, mid):
    p, acc = load(project_id)
    d = db()
    m = d.execute("SELECT * FROM site_meetings WHERE id = ? AND project_id = ?", (mid, project_id)).fetchone()
    if not m:
        abort(404)
    me = M.current_user()
    back = redirect(url_for("meeting_page", project_id=project_id, mid=mid))
    can_edit = acc in ("owner", "execution", "controle")
    if request.method == "POST":
        if not can_edit:
            abort(403)
        f = request.form
        action = f.get("action")
        if action == "save" and m["status"] == "prevue":
            people = [x for x in f.getlist("present") if x][:40]
            extra = [x.strip() for x in (f.get("others") or "").split(",") if x.strip()][:20]
            d.execute("UPDATE site_meetings SET attendees = ?, notes = ?, place = ?, held_on = ? WHERE id = ?",
                      (json.dumps(people + extra, ensure_ascii=False), (f.get("notes") or "").strip()[:6000] or None,
                       (f.get("place") or m["place"] or "").strip()[:120], (d_(f.get("held_on")) or d_(m["held_on"])).isoformat(), mid))
            d.commit()
            flash(_("Enregistré."), "ok")
            return back
        if action == "act_add":
            label = (f.get("label") or "").strip()[:200]
            if not label:
                return back
            d.execute("INSERT INTO meeting_actions (project_id, meeting_id, lot_id, label, who, due, created_at) VALUES (?,?,?,?,?,?,?)",
                      (project_id, mid, M.to_int(f.get("lot_id"), None), label, (f.get("who") or "").strip()[:80] or None,
                       (d_(f.get("due")) or None) and d_(f.get("due")).isoformat(), M.now_iso()))
            d.commit()
            return redirect(url_for("meeting_page", project_id=project_id, mid=mid) + "#actions")
        if action == "act_toggle":
            a = d.execute("SELECT * FROM meeting_actions WHERE id = ? AND project_id = ?", (M.to_int(f.get("act_id")), project_id)).fetchone()
            if not a:
                abort(404)
            d.execute("UPDATE meeting_actions SET done_at = ? WHERE id = ?", (None if a["done_at"] else M.now_iso(), a["id"]))
            d.commit()
            return redirect(request.referrer or url_for("meeting_page", project_id=project_id, mid=mid))
        if action == "close" and m["status"] == "prevue":
            ag = agenda(d, p)
            snap = {"real": ag["ov"]["real"], "planned": ag["ov"]["planned"],
                    "lots": [{"name": f["lot"]["name"], "short": str(f["short"]), "real": f["real"], "planned": f["planned"]} for f in ag["ov"]["figs"]]}
            d.execute("UPDATE site_meetings SET status = 'tenue', snapshot = ?, closed_at = ? WHERE id = ?",
                      (json.dumps(snap), M.now_iso(), mid))
            M.notify(p["id"], [u for u in team_ids(d, p) if u != me["id"]], L("Compte rendu de réunion"),
                     L("Réunion n° %(n)s : compte rendu, décisions et actions à faire.", n=m["number"]),
                     url_for("meeting_page", project_id=p["id"], mid=mid), db=d)
            M.log(p["id"], L("Réunion de chantier n° %(n)s tenue, compte rendu diffusé", n=m["number"]), d, me["id"])
            d.commit()
            flash(_("Compte rendu diffusé à tous les intervenants."), "ok")
            return back
        abort(400)
    ag = agenda(d, p) if m["status"] == "prevue" else None
    snap = json.loads(m["snapshot"]) if m["snapshot"] else None
    acts = d.execute("SELECT * FROM meeting_actions WHERE meeting_id = ? ORDER BY id", (mid,)).fetchall()
    people = []
    for uid in team_ids(d, p):
        u = d.execute("SELECT id, name FROM users WHERE id = ?", (uid,)).fetchone()
        if u:
            people.append(u["name"])
    present = json.loads(m["attendees"]) if m["attendees"] else []
    return render_template("pilot_meeting.html", p=p, acc=acc, m=m, ag=ag, snap=snap, acts=acts, people=people, present=present,
                           can_edit=can_edit, lots=lots_of(d, p["id"]), today=today())


# --------------------------------------------------------------------------
# Étapes : validées = définitives, sauf pour le propriétaire
# --------------------------------------------------------------------------
def step_reopen(project_id, step_id):
    p = M.load_project(project_id, roles=("owner",))
    d = db()
    st = d.execute("SELECT * FROM steps WHERE id = ? AND project_id = ?", (step_id, project_id)).fetchone()
    if not st:
        abort(404)
    if st["status"] != "versement" or p["pay_mode"] == "sequestre" or d.execute(
            "SELECT 1 FROM payment_records WHERE kind = 'etape' AND ref_id = ? AND status IN ('declare', 'confirme')", (step_id,)).fetchone():
        flash(_("Cette étape ne peut plus être rouverte : un paiement est déjà en route ou fait."), "error")
        return redirect(url_for("step_page", project_id=project_id, step_id=step_id))
    d.execute("UPDATE steps SET status = 'declare' WHERE id = ?", (step_id,))
    M.log(project_id, L("Étape « %(s)s » rouverte par le propriétaire", s=st["name"]), d, M.current_user()["id"])
    M.notify(project_id, M.chef_ids(p), L("Étape rouverte"), L("« %(s)s » est de nouveau à valider.", s=st["name"]),
             url_for("step_page", project_id=project_id, step_id=step_id), db=d)
    d.commit()
    flash(_("Étape rouverte : elle attend de nouveau votre validation."), "ok")
    return redirect(url_for("step_page", project_id=project_id, step_id=step_id))


def step_reopenable(st):
    if st["status"] != "versement":
        return False
    p = g.get("project")
    if p is not None and p["pay_mode"] == "sequestre":
        return False
    return not db().execute("SELECT 1 FROM payment_records WHERE kind = 'etape' AND ref_id = ? AND status IN ('declare', 'confirme')",
                            (st["id"],)).fetchone()


# --------------------------------------------------------------------------
# Branchements
# --------------------------------------------------------------------------
def extra_payment_due(d, kind, ref_id):
    if kind != "decompte":
        return None
    a = d.execute("SELECT * FROM work_attachments WHERE id = ?", (ref_id,)).fetchone()
    if not a or a["status"] not in ("valide", "paye"):
        return None
    p = d.execute("SELECT * FROM projects WHERE id = ?", (a["project_id"],)).fetchone()
    lot = d.execute("SELECT * FROM lots WHERE id = ?", (a["lot_id"],)).fetchone()
    return dict(item=a, amount=a["net"], payee_id=lot["user_id"] or p["chef_id"],
                label=L("Décompte n° %(n)s · %(l)s", n=a["number"], l=lot["name"]),
                open=a["status"] == "valide", done=a["status"] == "paye",
                back=url_for("attachment_page", project_id=p["id"], att_id=a["id"]), project=p)


def extra_finalize(d, due):
    if due["kind"] != "decompte":
        return
    a = d.execute("SELECT * FROM work_attachments WHERE id = ?", (due["ref_id"],)).fetchone()
    d.execute("UPDATE work_attachments SET status = 'paye', paid_at = ? WHERE id = ?", (M.now_iso(), due["ref_id"]))
    if a:
        d.execute("UPDATE lots SET paid = (SELECT COALESCE(SUM(net), 0) FROM work_attachments WHERE lot_id = ? AND status = 'paye'), "
                  "updated_at = ? WHERE id = ?", (a["lot_id"], M.now_iso(), a["lot_id"]))


def todo(d, p, user):
    if not user:
        return []
    role = M.project_role(p, user)
    out = []
    ctrl = controllers(d, p)
    for a in d.execute("SELECT a.*, l.name AS lot_name FROM work_attachments a JOIN lots l ON l.id = a.lot_id WHERE a.project_id = ? "
                       "AND a.status IN ('soumis', 'certifie') ORDER BY a.id", (p["id"],)).fetchall():
        url = url_for("attachment_page", project_id=p["id"], att_id=a["id"])
        if a["status"] == "soumis" and user["id"] in ctrl:
            out.append({"kind": "attachement", "title": _("Attachement à certifier : %(l)s", l=a["lot_name"]),
                        "sub": _("N° %(n)s · %(m)s FCFA de travaux sur la période", n=a["number"], m=M.compact(a["period"])),
                        "url": url, "cta": _("Contrôler"), "urgent": False})
        elif role == "owner" and (a["status"] == "certifie" or not ctrl):
            out.append({"kind": "attachement", "title": _("Décompte à valider : %(l)s", l=a["lot_name"]),
                        "sub": _("N° %(n)s · %(m)s FCFA nets", n=a["number"], m=M.compact(a["net"])) +
                        (" · " + _("certifié par le bureau de contrôle") if a["status"] == "certifie" else ""),
                        "url": url, "cta": _("Décider"), "urgent": False})
    nxt, _last = meeting_dates(d, p)
    if nxt and nxt <= today() and (role in ("owner", "chef") or user["id"] in ctrl) and lots_of(d, p["id"]):
        planned = d.execute("SELECT id FROM site_meetings WHERE project_id = ? AND status = 'prevue' ORDER BY held_on LIMIT 1", (p["id"],)).fetchone()
        out.append({"kind": "reunion", "title": _("Réunion de chantier à tenir"),
                    "sub": _("Prévue le %(d)s : ordre du jour prêt", d=nxt.strftime("%d/%m")),
                    "url": url_for("meeting_page", project_id=p["id"], mid=planned["id"]) if planned else url_for("meetings_page", project_id=p["id"]),
                    "cta": _("Ouvrir"), "urgent": False})
    return out


def alerts(d, p, s):
    out = []
    lots = lots_of(d, p["id"])
    if not lots:
        return out
    for f in [lot_figures(d, p, lot) for lot in lots]:
        if f["tone"] == "late":
            out.append((_("%(t)s en retard de %(g)s points sur le prévu", t=f["short"], g=round(-f["gap"])),
                        url_for("pilot_lot", project_id=p["id"], lot_id=f["lot"]["id"]),
                        _("Fait %(r)s %% contre %(p)s %% prévus à ce jour.", r=round(f["real"]), p=round(f["planned"]))))
    return out


def accounting_rows(d, project_id):
    rows = []
    for a in d.execute("SELECT a.*, l.name AS lot_name FROM work_attachments a JOIN lots l ON l.id = a.lot_id WHERE a.project_id = ? "
                       "AND a.status = 'paye' ORDER BY a.paid_at", (project_id,)):
        rows.append(((a["paid_at"] or "")[:10], "decompte", _("Décompte n° %(n)s · %(l)s", n=a["number"], l=a["lot_name"]), a["lot_name"],
                     a["net"], f"DEC-{a['lot_id']}-{a['number']}", "paye"))
    return rows


def project_card(p):
    """Petit résumé pour l'accueil du chantier : réel, prévu, écart (rien s'il n'y a pas de corps d'état)."""
    d = db()
    if not d.execute("SELECT 1 FROM lots WHERE project_id = ?", (p["id"],)).fetchone():
        return None
    ov = overview(d, p)
    return ov


def init(module):
    global M
    M = module
    app = M.app
    M.SCHEMA += SCHEMA
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    lr = M.login_required
    app.add_url_rule("/chantiers/<int:project_id>/pilotage", "site_pilot", lr(pilot_page), methods=["GET", "POST"])
    app.add_url_rule("/chantiers/<int:project_id>/pilotage/lots/<int:lot_id>", "pilot_lot", lr(lot_page), methods=["GET", "POST"])
    app.add_url_rule("/chantiers/<int:project_id>/attachements/<int:att_id>", "attachment_page", lr(attachment_page), methods=["GET", "POST"])
    app.add_url_rule("/chantiers/<int:project_id>/reunions", "meetings_page", lr(meetings_page), methods=["GET", "POST"])
    app.add_url_rule("/chantiers/<int:project_id>/reunions/<int:mid>", "meeting_page", lr(meeting_page), methods=["GET", "POST"])
    app.add_url_rule("/chantiers/<int:project_id>/etapes/<int:step_id>/rouvrir", "step_reopen", lr(step_reopen), methods=["POST"])
    app.jinja_env.globals.update(steps_families=steps_families, steps_pct=lambda p: {r["st"]["id"]: r for r in steps_view(db(), p)}, FAMILY=FAMILY,
                                 pilot_card=project_card, step_reopenable=step_reopenable, change_cap=lambda p: change_cap(db(), p),
                                 money=money, TRADE=TRADE, fmt_qty=qf, qin=lambda x: f"{float(x or 0):g}".replace('.', ','))

    base_due, base_fin = M.extra_payment_due, M.extra_finalize
    M.extra_payment_due = lambda d, kind, ref_id: extra_payment_due(d, kind, ref_id) or base_due(d, kind, ref_id)

    def fin(d, due):
        base_fin(d, due)
        extra_finalize(d, due)
    M.extra_finalize = fin
    base_todo = M.quality_todo
    M.quality_todo = lambda d, p, user: base_todo(d, p, user) + todo(d, p, user)
    base_alerts = M.extra_alerts
    M.extra_alerts = lambda d, p, s: base_alerts(d, p, s) + alerts(d, p, s)
    base_acc = M.extra_accounting_rows
    M.extra_accounting_rows = lambda d, pid: base_acc(d, pid) + accounting_rows(d, pid)

    base_fn = M.project_functions

    def project_functions(p, role=None, advanced=None, features=None):
        G = base_fn(p, role, advanced, features)
        role = role or g.get("project_role") or M.project_role(p)
        if role in ("owner", "chef", "inspecteur", "intervenant", "admin"):
            items = [{"label": _("Avancement"), "desc": _("Réel et prévu par famille, corps d'état et étape ; d'où vient chaque %"),
                      "url": url_for("site_pilot", project_id=p["id"]), "ic": "chart"},
                     {"label": _("Réunions de chantier"), "desc": _("Ordre du jour prêt, présents, décisions, actions"),
                      "url": url_for("meetings_page", project_id=p["id"]), "ic": "people"}]
            G.insert(0, {"key": "pilotage", "title": _("Pilotage du chantier"), "items": items})
        return G
    M.project_functions = project_functions

    # Avenants : le total ne dépasse pas le plafond fixé par le propriétaire
    view = app.view_functions["change_orders_page"]

    def guarded(project_id):
        if request.method == "POST" and request.form.get("action") in ("create", "accept"):
            d = db()
            p = d.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            if p is not None and M.current_user() and M.project_role(p) in ("owner", "chef"):
                cc = change_cap(d, p)
                if request.form.get("action") == "create":
                    amount = M.to_int(re.sub(r"\D", "", request.form.get("amount") or ""), 0)
                    over = cc["accepted"] + cc["proposed"] + amount > cc["cap"]
                else:
                    c = d.execute("SELECT * FROM change_orders WHERE id = ? AND project_id = ?",
                                  (M.to_int(request.form.get("co_id") or request.form.get("id")), project_id)).fetchone()
                    over = bool(c) and cc["accepted"] + c["amount"] > cc["cap"]
                if over and cc["base"]:
                    flash(_("Plafond des avenants atteint : %(c)s %% du marché initial, soit %(m)s FCFA au total. "
                            "Reste %(r)s FCFA. Le propriétaire peut relever le plafond (100 %% au plus) dans le pilotage.",
                            c=M.fmt_qty(cc["pct"]), m=money(cc["cap"]), r=money(cc["left"])), "error")
                    return redirect(url_for("change_orders_page", project_id=project_id))
        return view(project_id)
    app.view_functions["change_orders_page"] = guarded


# --------------------------------------------------------------------------
# Démonstration
# --------------------------------------------------------------------------
BQ = {
    "vrd": [("V1", "Terrassement en déblai", "m³", 640, 4_500), ("V2", "Réseau d'assainissement PVC Ø160", "ml", 220, 18_000),
            ("V3", "Voirie en pavés autobloquants", "m²", 900, 14_000), ("V4", "Regards de visite", "u", 14, 120_000),
            ("P1", "Somme à valoir : raccordement CIE / SODECI", "forfait", 1, 6_000_000)],
    "gros_oeuvre": [("G1", "Béton armé des fondations", "m³", 160, 185_000), ("G2", "Élévation en agglos de 15", "m²", 2_400, 14_500),
                    ("G3", "Dalles en hourdis", "m²", 1_350, 38_000), ("G4", "Poteaux et poutres en béton armé", "m³", 120, 210_000),
                    ("P2", "Somme à valoir : renforcement de sol", "forfait", 1, 8_000_000)],
    "electricite": [("E1", "Tableau électrique par logement", "u", 12, 450_000), ("E2", "Points lumineux et prises", "u", 540, 28_000),
                    ("E3", "Câblage colonne montante", "ml", 180, 22_000)],
    "plomberie": [("B1", "Alimentation PPR par logement", "ens", 12, 650_000), ("B2", "Évacuations PVC", "ml", 420, 9_500),
                  ("B3", "Appareils sanitaires posés", "u", 72, 145_000)],
    "revetements": [("R1", "Carrelage sol 60×60", "m²", 980, 16_000), ("R2", "Faïence murale", "m²", 420, 14_000),
                    ("R3", "Peinture intérieure deux couches", "m²", 3_800, 2_800)],
    "menuiserie": [("M1", "Portes isoplanes posées", "u", 84, 145_000), ("M2", "Fenêtres aluminium", "u", 96, 185_000),
                   ("M3", "Portes d'entrée blindées", "u", 12, 420_000)],
}


def demo(d, ago, user_by_email):
    """Résidence Les Palmiers : six corps d'état avec leur bordereau, des attachements (payé, validé, certifié, soumis),
    l'estimation par photo des 30 derniers jours, deux réunions tenues et la suivante prévue, un avenant dans le plafond."""
    p = d.execute("SELECT * FROM projects WHERE name LIKE 'Résidence Les Palmiers%'").fetchone()
    if not p:
        return
    pid = p["id"]
    t = today()
    awa = user_by_email("awa@demo.fondarox.ci")
    sub = user_by_email("soustraitant@demo.fondarox.ci")
    chef = p["chef_id"]
    owner = p["owner_id"]
    if awa and not d.execute("SELECT 1 FROM project_members WHERE project_id = ? AND user_id = ?", (pid, awa)).fetchone():
        d.execute("INSERT INTO project_members (project_id, user_id, role, created_at) VALUES (?,?,?,?)", (pid, awa, "controleur", ago(120)))
    d.execute("UPDATE projects SET co_cap_pct = 15, retention_pct = COALESCE(NULLIF(retention_pct, 0), 5) WHERE id = ?", (pid,))
    # corps d'état : ceux du promoteur, plus VRD et revêtements ; dates prévues
    plan = {"vrd": (-150, -35), "gros_oeuvre": (-140, 110), "electricite": (-60, 120), "plomberie": (-55, 115),
            "revetements": (-10, 150), "menuiserie": (10, 160)}
    real = {"vrd": 0.97, "gros_oeuvre": 0.66, "electricite": 0.24, "plomberie": 0.36, "revetements": 0.04, "menuiserie": 0.0}
    have = {trade_of(lot): lot for lot in lots_of(d, pid)}
    for k in ("vrd", "gros_oeuvre", "electricite", "plomberie", "revetements", "menuiserie"):
        short = TRADE[k][1]
        if k not in have:
            lid = d.execute("INSERT INTO lots (project_id, name, company, trade, amount, status, created_by, created_at) VALUES (?,?,?,?,?,?,?,?)",
                            (pid, str({"vrd": "VRD", "revetements": "Revêtements"}.get(k, short)),
                             {"vrd": "Routes & Réseaux CI", "revetements": "Déco Sol Abidjan"}.get(k), k, 0, "prevu", owner, ago(150))).lastrowid
            have[k] = d.execute("SELECT * FROM lots WHERE id = ?", (lid,)).fetchone()
    for k, lot in have.items():
        a, b = plan.get(k, (-60, 60))
        d.execute("UPDATE lots SET trade = ?, start_date = ?, end_date = ? WHERE id = ?",
                  (k, (t + timedelta(days=a)).isoformat(), (t + timedelta(days=b)).isoformat(), lot["id"]))
        rows = BQ.get(k, [])
        works = sum(q * pr for c, _l, _u, q, pr in rows if not c.startswith("P"))
        scale = (lot["amount"] / works) if lot["amount"] and works else 1   # garde le montant du lot déjà signé
        for pos, (code, label, unit, qty, price) in enumerate(rows):
            price = price if code.startswith("P") else int(round(price * scale / 50) * 50)
            d.execute("INSERT INTO bq_items (project_id, lot_id, code, label, unit, qty, price, kind, position, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (pid, lot["id"], code, label, unit, qty, price, "provision" if code.startswith("P") else "travaux", pos, ago(150)))
        sync_lot_amount(d, lot["id"])
    d.commit()
    # attachements : un par mois écoulé depuis le début du lot ; le dernier dans des états différents selon le lot
    last_state = {"vrd": "paye", "gros_oeuvre": "certifie", "electricite": "soumis", "plomberie": "valide", "revetements": "brouillon"}
    for k, lot in have.items():
        if k not in last_state:
            continue
        items = items_of(d, lot["id"])
        start = plan[k][0]
        months = max(1, min(5, (-start) // 30))
        for n in range(1, months + 1):
            frac = real[k] * n / months
            day_back = -start - (n * (-start) // months) + 2
            status = "paye" if n < months else last_state[k]
            aid = d.execute("INSERT INTO work_attachments (project_id, lot_id, number, period_end, status, created_by, created_at) VALUES (?,?,?,?,?,?,?)",
                            (pid, lot["id"], n, (t - timedelta(days=day_back)).isoformat(), "brouillon",
                             sub if k == "plomberie" and sub else chef, ago(day_back))).lastrowid
            for it in items:
                q = it["qty"] * (min(1.0, frac * (1.25 if it["kind"] == "travaux" and it["position"] == 0 else 0.9))
                                 if it["kind"] == "travaux" else (0.5 if frac > 0.5 else 0))
                d.execute("INSERT INTO work_attachment_lines (attachment_id, item_id, qty) VALUES (?,?,?)", (aid, it["id"], round(q, 1)))
            att = d.execute("SELECT * FROM work_attachments WHERE id = ?", (aid,)).fetchone()
            c = compute_att(d, p, att)
            sets = {"gross": c["gross"], "previous": c["previous"], "period": c["period"], "retention": c["retention"], "net": c["net"]}
            if status != "brouillon":
                sets.update(status="soumis", submitted_at=ago(day_back))
            if status in ("certifie", "valide", "paye") and awa:
                sets.update(status="certifie", certified_by=awa, certified_at=ago(max(0, day_back - 1)),
                            review_note="Quantités contrôlées sur place, conformes aux photos." if n == months else None)
            if status in ("valide", "paye"):
                sets.update(status="valide", validated_by=owner, validated_at=ago(max(0, day_back - 2)))
            if status == "paye":
                sets.update(status="paye", paid_at=ago(max(0, day_back - 4)))
            d.execute(f"UPDATE work_attachments SET {', '.join(k2 + ' = ?' for k2 in sets)} WHERE id = ?", (*sets.values(), aid))
            if status == "paye":
                d.execute("INSERT INTO payment_records (project_id, kind, ref_id, payer_id, payee_id, amount, method, reference, paid_on, status, "
                          "created_at, answered_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                          (pid, "decompte", aid, owner, lot["user_id"] or chef, c["net"], "virement", f"VIR-{lot['id']}{n:02d}-{4410 + n}",
                           (t - timedelta(days=max(0, day_back - 4))).isoformat(), "confirme", ago(max(0, day_back - 4)), ago(max(0, day_back - 4))))
            d.commit()
        fig = lot_figures(d, p, lot)
        d.execute("UPDATE lots SET progress = ?, status = ?, paid = (SELECT COALESCE(SUM(net), 0) FROM work_attachments WHERE lot_id = ? AND status = 'paye') "
                  "WHERE id = ?", (round(fig["real"]), "en_cours" if fig["real"] < 99.5 else "termine", lot["id"], lot["id"]))
    # estimation quotidienne par photo : 30 jours, légèrement au-dessus du validé (le travail avance avant d'être attaché)
    for k, lot in have.items():
        if k == "menuiserie":
            continue
        a, b = plan[k]
        for back in range(30, -1, -1):
            day = t - timedelta(days=back)
            if day < t + timedelta(days=a):
                continue
            pct = min(100, real[k] * 100 * (1 + 0.006 * (30 - back)) + (2 if k != "vrd" else 0))
            d.execute("INSERT OR IGNORE INTO progress_estimates (project_id, lot_id, day, pct, source, note, created_at) VALUES (?,?,?,?,?,?,?)",
                      (pid, lot["id"], day.isoformat(), round(pct, 1), "ia",
                       {"gros_oeuvre": "Élévation du 2e étage du bâtiment B en cours, coffrage des poteaux visible.",
                        "electricite": "Gaines encastrées posées au rez-de-chaussée des deux bâtiments.",
                        "plomberie": "Colonnes d'évacuation montées jusqu'au 1er étage.",
                        "revetements": "Premiers carreaux posés dans l'appartement témoin A01.",
                        "vrd": "Pavés posés sur l'allée principale ; reste le parking."}.get(k) if back == 0 else None,
                       ago(back)))
    # avenant accepté (dans le plafond) et un proposé
    d.execute("INSERT INTO change_orders (project_id, user_id, title, reason, amount, extra_days, status, decided_by, decided_at, created_at) "
              "VALUES (?,?,?,?,?,?,?,?,?,?)", (pid, chef, "Mur de clôture côté rue rehaussé à 2,40 m", "Demande de la mairie au permis modificatif",
                                               9_800_000, 10, "acceptee", owner, ago(40), ago(44)))
    d.execute("INSERT INTO change_orders (project_id, user_id, title, reason, amount, extra_days, created_at) VALUES (?,?,?,?,?,?,?)",
              (pid, chef, "Groupe électrogène de secours 60 kVA", "Coupures fréquentes dans le quartier", 14_500_000, 7, ago(3)))
    # réunions : deux tenues, une prévue demain
    team = [x for x in (owner, chef, awa, sub) if x]
    names = [M.user_name(d, x) for x in team]
    for n, back, notes, acts in (
            (1, 15, "Point sur le gros œuvre du bâtiment B : retard de 6 jours dû aux pluies. Le VRD est presque fini.",
             [("Livrer les agglos du 2e étage du bâtiment B", "Chef de chantier", -8, True),
              ("Envoyer le plan d'exécution électrique révisé", "Elec Plus SARL", -5, True)]),
            (2, 8, "Le gros œuvre reprend le rythme. Plomberie en avance au bâtiment A. Choix du carrelage validé par le promoteur.",
             [("Renforcer l'équipe de maçons (2 de plus) jusqu'à fin du mois", "BTP Akwaba", 6, False),
              ("Photographier chaque gaine avant fermeture des murs", "Elec Plus SARL", 2, False),
              ("Transmettre le devis du groupe électrogène", "Chef de chantier", -1, True)])):
        mid = d.execute("INSERT INTO site_meetings (project_id, number, held_on, place, status, attendees, notes, snapshot, created_by, created_at, closed_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (pid, n, (t - timedelta(days=back)).isoformat(), "Bungalow de chantier", "tenue", json.dumps(names, ensure_ascii=False), notes,
                         json.dumps({"real": 30 + 4 * n, "planned": 36 + 5 * n, "lots": []}), chef, ago(back), ago(back))).lastrowid
        for label, who, due, done in acts:
            d.execute("INSERT INTO meeting_actions (project_id, meeting_id, label, who, due, done_at, created_at) VALUES (?,?,?,?,?,?,?)",
                      (pid, mid, label, who, (t + timedelta(days=due)).isoformat(), ago(max(0, back - 3)) if done else None, ago(back)))
    d.execute("INSERT INTO site_meetings (project_id, number, held_on, place, status, created_by, created_at) VALUES (?,?,?,?,?,?,?)",
              (pid, 3, (t + timedelta(days=1)).isoformat(), "Bungalow de chantier", "prevue", chef, ago(1)))
    d.commit()
