"""Entretien routier : profil « Gestionnaire de réseau » (fonds routier, agence, collectivité), PME d'entretien, mission de contrôle.

Pensé comme un fonds d'entretien routier le pratique :
- Réseau : routes et tronçons (code, région, revêtu ou en terre, PK, extrémités sur la carte), note d'état 1 à 5 et son historique.
- Programme annuel (budget) → marchés confiés à des PME (entretien courant, périodique, urgences ; montant, ordre de service, délai,
  retenue de garantie, avance, pénalités), avec leur bordereau de prix unitaires et leurs tronçons.
- Exécution : la PME déclare chaque intervention sur un tronçon (prix du bordereau, quantité, PK, photos avant et après) ;
  les photos sont contrôlées à 100 m au plus du tronçon. La mission de contrôle certifie ou rejette sur place.
- Décomptes mensuels : cumul certifié, précédent, montant de la période, retenue de garantie, remboursement de l'avance,
  pénalités de retard (plafonnées à 10 %), net à payer. Circuit : préparé → certifié (contrôle) → validé (gestionnaire) → payé.
- Urgences : signalement géolocalisé (coupure, ravinement, ouvrage emporté…), gravité, prise en charge, résolution.
- Tableau de bord du financeur : budget, engagé, payé, exécution physique et financière par programme, région, marché, PME ;
  alertes (décomptes en attente, attachements à contrôler, dépassements du bordereau, tronçons sans preuve depuis 30 jours,
  délais dépassés, urgences ouvertes) ; carte du réseau ; note des PME ; export CSV.
"""
import csv
import io
import json
import math
import os
from datetime import date, datetime, timedelta, timezone

from flask import Response, abort, flash, g, redirect, render_template, request, send_from_directory, url_for

from services.i18n import L, _

M = R = None


def PGQ(x):
    return M.PILOTAGE.qf(x)

KINDS = {"courant": L("Entretien courant"), "periodique": L("Entretien périodique"), "urgence": L("Travaux d'urgence")}
SURFACES = {"revetue": L("Revêtue"), "terre": L("En terre")}
STATES = {5: L("Très bon"), 4: L("Bon"), 3: L("Moyen"), 2: L("Mauvais"), 1: L("Très mauvais")}
WORK_STATUS = {"declare": L("À contrôler"), "controle": L("Certifié"), "rejete": L("Rejeté")}
DEC_STATUS = {"prepare": L("Préparé"), "certifie": L("Certifié par le contrôle"), "valide": L("Validé, à payer"), "paye": L("Payé")}
INC_KINDS = {"coupure": L("Route coupée"), "ravinement": L("Ravinement, érosion"), "ouvrage": L("Ouvrage endommagé ou emporté"),
             "nids": L("Nids-de-poule dangereux"), "eboulement": L("Éboulement, arbre tombé"), "autre": L("Autre")}
INC_STATUS = {"signale": L("Signalée"), "pris_en_charge": L("Prise en charge"), "resolu": L("Résolue")}
SEVERITY = {3: L("Grave : circulation coupée ou dangereuse"), 2: L("Moyenne : circulation gênée"), 1: L("Faible")}
ROLES = {"gestionnaire": L("Gestionnaire du programme"), "moad": L("Maître d'ouvrage délégué"), "controle": L("Mission de contrôle"),
         "pme": L("PME d'entretien"), "lecture": L("Lecture seule (bailleur, tutelle)")}
CORRIDOR = 100           # m autour du tronçon pour les photos
STALE_DAYS = 30
OVER_QTY = 1.10          # dépassement du bordereau signalé au-delà de 110 % des quantités prévues
PENALTY_CAP = 0.10

# Bordereaux types (code, désignation, unité, prix FCFA indicatif modifiable)
BPU = {
    "courant": [("1.1", "Débroussaillage des accotements et emprises", "km", 180_000),
                ("1.2", "Curage des fossés", "ml", 900),
                ("1.3", "Curage des ouvrages (buses, dalots)", "u", 45_000),
                ("1.4", "Point-à-temps (emplois partiels)", "m²", 9_500),
                ("1.5", "Bouchage de nids-de-poule", "m²", 12_000),
                ("1.6", "Reprofilage léger de la plateforme", "km", 650_000),
                ("1.7", "Cantonnage (entretien manuel)", "km", 95_000)],
    "periodique": [("2.1", "Reprofilage lourd avec compactage", "km", 2_400_000),
                   ("2.2", "Rechargement en graveleux latéritique", "m³", 11_500),
                   ("2.3", "Fourniture et pose de buses Ø 800", "ml", 185_000),
                   ("2.4", "Construction de dalot 1 × 1", "u", 6_500_000),
                   ("2.5", "Enduit superficiel bicouche", "m²", 5_800),
                   ("2.6", "Reprise des fossés en terre", "ml", 2_300)],
    "urgence": [("3.1", "Rétablissement de la circulation (remblai provisoire)", "m³", 14_000),
                ("3.2", "Dégagement de chaussée (arbres, éboulis)", "u", 120_000),
                ("3.3", "Reconstruction d'ouvrage emporté", "u", 9_000_000),
                ("3.4", "Signalisation provisoire", "u", 35_000)],
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS road_programs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER NOT NULL REFERENCES users(id), name TEXT NOT NULL, year INTEGER,
    budget INTEGER NOT NULL DEFAULT 0, funder TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS road_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT, program_id INTEGER NOT NULL REFERENCES road_programs(id) ON DELETE CASCADE,
    contract_id INTEGER, email TEXT NOT NULL, user_id INTEGER, role TEXT NOT NULL, org TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS road_contracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, program_id INTEGER NOT NULL REFERENCES road_programs(id) ON DELETE CASCADE,
    ref TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'courant', region TEXT, pme TEXT, control TEXT,
    amount INTEGER NOT NULL DEFAULT 0, os_date TEXT, duration_days INTEGER, retention_pct REAL NOT NULL DEFAULT 5,
    advance_pct REAL NOT NULL DEFAULT 0, penalty_permil REAL NOT NULL DEFAULT 1, closed INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS road_segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT, program_id INTEGER NOT NULL REFERENCES road_programs(id) ON DELETE CASCADE,
    contract_id INTEGER REFERENCES road_contracts(id) ON DELETE SET NULL, road_code TEXT, name TEXT NOT NULL, region TEXT,
    surface TEXT NOT NULL DEFAULT 'terre', pk_from REAL NOT NULL DEFAULT 0, pk_to REAL NOT NULL DEFAULT 0,
    lat_a REAL, lng_a REAL, lat_b REAL, lng_b REAL, state INTEGER, state_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS road_segment_states (
    id INTEGER PRIMARY KEY AUTOINCREMENT, segment_id INTEGER NOT NULL REFERENCES road_segments(id) ON DELETE CASCADE,
    state INTEGER NOT NULL, note TEXT, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS maint_bq (
    id INTEGER PRIMARY KEY AUTOINCREMENT, contract_id INTEGER NOT NULL REFERENCES road_contracts(id) ON DELETE CASCADE,
    code TEXT, label TEXT NOT NULL, unit TEXT NOT NULL, price INTEGER NOT NULL, qty REAL NOT NULL DEFAULT 0, position INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS maint_works (
    id INTEGER PRIMARY KEY AUTOINCREMENT, contract_id INTEGER NOT NULL REFERENCES road_contracts(id) ON DELETE CASCADE,
    segment_id INTEGER NOT NULL REFERENCES road_segments(id) ON DELETE CASCADE, bq_id INTEGER NOT NULL REFERENCES maint_bq(id),
    qty REAL NOT NULL, pk_from REAL, pk_to REAL, note TEXT, status TEXT NOT NULL DEFAULT 'declare', flags TEXT,
    created_by INTEGER, created_at TEXT NOT NULL, controlled_by INTEGER, controlled_at TEXT, control_note TEXT, decompte_id INTEGER);
CREATE TABLE IF NOT EXISTS maint_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, segment_id INTEGER NOT NULL REFERENCES road_segments(id) ON DELETE CASCADE,
    work_id INTEGER, incident_id INTEGER, kind TEXT NOT NULL, filename TEXT NOT NULL, lat REAL, lng REAL, offset_m REAL,
    pk REAL, ok INTEGER NOT NULL DEFAULT 0, taken_at TEXT, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS maint_decomptes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, contract_id INTEGER NOT NULL REFERENCES road_contracts(id) ON DELETE CASCADE,
    num INTEGER NOT NULL, period_end TEXT NOT NULL, cumul INTEGER NOT NULL, previous INTEGER NOT NULL, gross INTEGER NOT NULL,
    retention INTEGER NOT NULL, advance INTEGER NOT NULL, penalties INTEGER NOT NULL, net INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'prepare', created_by INTEGER, created_at TEXT NOT NULL,
    certified_by INTEGER, certified_at TEXT, validated_by INTEGER, validated_at TEXT, paid_at TEXT, paid_ref TEXT);
CREATE TABLE IF NOT EXISTS maint_incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT, program_id INTEGER NOT NULL REFERENCES road_programs(id) ON DELETE CASCADE,
    segment_id INTEGER REFERENCES road_segments(id) ON DELETE SET NULL, kind TEXT NOT NULL, severity INTEGER NOT NULL DEFAULT 2,
    description TEXT, lat REAL, lng REAL, status TEXT NOT NULL DEFAULT 'signale', created_by INTEGER, created_at TEXT NOT NULL,
    taken_by INTEGER, taken_at TEXT, resolved_by INTEGER, resolved_at TEXT, contract_id INTEGER);
CREATE INDEX IF NOT EXISTS idx_rseg_prog ON road_segments(program_id);
CREATE INDEX IF NOT EXISTS idx_mworks_contract ON maint_works(contract_id);
CREATE INDEX IF NOT EXISTS idx_mphotos_seg ON maint_photos(segment_id);
CREATE INDEX IF NOT EXISTS idx_rmembers_email ON road_members(email);
"""


def db():
    return M.get_db()


def now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def days_since(iso):
    if not iso:
        return None
    try:
        t = datetime.fromisoformat(iso)
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return (now() - t).days
    except ValueError:
        return None


def is_network(user):
    return bool(user and "account_kind" in user.keys() and user["account_kind"] == "reseau")


# --------------------------------------------------------------------------
# Droits : qui voit quoi
# --------------------------------------------------------------------------
def memberships(d, user):
    """{program_id: (role, {contract_ids} ou None pour tout)}"""
    out = {}
    if not user:
        return out
    for p in d.execute("SELECT id FROM road_programs WHERE owner_id = ?", (user["id"],)):
        out[p["id"]] = ("gestionnaire", None)
    for m in d.execute("SELECT * FROM road_members WHERE user_id = ? OR lower(email) = ?", (user["id"], user["email"].lower())):
        if m["user_id"] is None:
            d.execute("UPDATE road_members SET user_id = ? WHERE id = ?", (user["id"], m["id"]))
        role, cs = out.get(m["program_id"], (None, set()))
        if role in ("gestionnaire", "moad"):
            continue
        if m["role"] in ("gestionnaire", "moad", "lecture"):
            out[m["program_id"]] = (m["role"], None)
        else:
            cs = set(cs or ())
            if m["contract_id"]:
                cs.add(m["contract_id"])
            out[m["program_id"]] = (m["role"], cs)
    return out


def access(program_id, contract_id=None):
    user = M.current_user()
    d = db()
    ms = memberships(d, user)
    if program_id not in ms:
        abort(404)
    role, cs = ms[program_id]
    if contract_id is not None and cs is not None and contract_id not in cs:
        abort(404)
    g.road_role = role
    return role, cs


def is_manager(role):
    return role in ("gestionnaire", "moad")


def visible_contracts(d, program_id, cs):
    rows = d.execute("SELECT * FROM road_contracts WHERE program_id = ? ORDER BY ref", (program_id,)).fetchall()
    return [c for c in rows if cs is None or c["id"] in cs]


# --------------------------------------------------------------------------
# Géométrie d'un tronçon (segment A–B)
# --------------------------------------------------------------------------
def seg_axis(s):
    if None in (s["lat_a"], s["lng_a"], s["lat_b"], s["lng_b"]):
        return []
    return [(s["lat_a"], s["lng_a"]), (s["lat_b"], s["lng_b"])]


def place(s, lat, lng):
    """(PK en m, écart à l'axe en m, dans le couloir ?)"""
    ax = seg_axis(s)
    if not ax or lat is None or lng is None:
        return None, None, False
    along, off = R.chainage(ax, lat, lng)
    L_ = R.axis_length(ax) or 1
    pk = s["pk_from"] + along / L_ * (s["pk_to"] - s["pk_from"])
    return round(pk), round(off), off <= CORRIDOR


def seg_len_km(s):
    return max(0.0, (s["pk_to"] - s["pk_from"]) / 1000)


def pkf(m):
    return R.pk(m)


# --------------------------------------------------------------------------
# Chiffres
# --------------------------------------------------------------------------
def contract_figures(d, c):
    bq = d.execute("SELECT * FROM maint_bq WHERE contract_id = ? ORDER BY position, id", (c["id"],)).fetchall()
    works = d.execute("SELECT w.*, b.price, b.unit, b.label FROM maint_works w JOIN maint_bq b ON b.id = w.bq_id WHERE w.contract_id = ?",
                      (c["id"],)).fetchall()
    certified = sum(w["qty"] * w["price"] for w in works if w["status"] == "controle")
    declared = sum(w["qty"] * w["price"] for w in works if w["status"] == "declare")
    planned = sum(b["qty"] * b["price"] for b in bq) or c["amount"] or 1
    decs = d.execute("SELECT * FROM maint_decomptes WHERE contract_id = ? ORDER BY num", (c["id"],)).fetchall()
    paid = sum(x["net"] for x in decs if x["status"] == "paye")
    to_pay = sum(x["net"] for x in decs if x["status"] in ("certifie", "valide"))
    done_by_bq = {}
    for w in works:
        if w["status"] != "rejete":
            done_by_bq[w["bq_id"]] = done_by_bq.get(w["bq_id"], 0) + w["qty"]
    over = [b for b in bq if b["qty"] and done_by_bq.get(b["id"], 0) > b["qty"] * OVER_QTY]
    end = None
    late_days = 0
    if c["os_date"] and c["duration_days"]:
        end = date.fromisoformat(c["os_date"]) + timedelta(days=c["duration_days"])
        if date.today() > end and certified < planned * 0.98 and not c["closed"]:
            late_days = (date.today() - end).days
    elapsed = None
    if c["os_date"] and c["duration_days"]:
        elapsed = max(0.0, min(1.0, (date.today() - date.fromisoformat(c["os_date"])).days / c["duration_days"]))
    return {"bq": bq, "works": works, "certified": certified, "declared": declared, "planned": planned,
            "phys": min(100.0, 100 * certified / planned), "fin": min(100.0, 100 * paid / (c["amount"] or planned)),
            "paid": paid, "to_pay": to_pay, "decs": decs, "done_by_bq": done_by_bq, "over": over, "end": end, "late_days": late_days,
            "elapsed": None if elapsed is None else round(elapsed * 100), "to_control": sum(1 for w in works if w["status"] == "declare")}


def next_decompte(d, c, fg=None):
    fg = fg or contract_figures(d, c)
    decs = fg["decs"]
    cumul = int(round(fg["certified"]))
    previous = sum(x["gross"] for x in decs)
    gross = max(0, cumul - previous)
    retention = int(round(gross * (c["retention_pct"] or 0) / 100))
    adv_total = int(round((c["amount"] or 0) * (c["advance_pct"] or 0) / 100))
    adv_done = sum(x["advance"] for x in decs)
    advance = min(max(0, adv_total - adv_done), int(round(gross * (c["advance_pct"] or 0) / 100 * 2)))
    pen_done = sum(x["penalties"] for x in decs)
    cap = int((c["amount"] or 0) * PENALTY_CAP)
    pen = int(round((c["amount"] or 0) * (c["penalty_permil"] or 0) / 1000 * fg["late_days"]))
    penalties = max(0, min(cap - pen_done, pen - pen_done))
    return {"cumul": cumul, "previous": previous, "gross": gross, "retention": retention, "advance": advance,
            "penalties": penalties, "net": max(0, gross - retention - advance - penalties)}


def pme_scores(d, contracts):
    """Note des PME : certifié du premier coup, preuves conformes, respect du délai."""
    out = {}
    for c in contracts:
        k = c["pme"] or "—"
        rows = d.execute("SELECT status, id FROM maint_works WHERE contract_id = ?", (c["id"],)).fetchall()
        ph = d.execute("SELECT ok FROM maint_photos p JOIN maint_works w ON w.id = p.work_id WHERE w.contract_id = ?", (c["id"],)).fetchall()
        fg = contract_figures(d, c)
        s = out.setdefault(k, {"pme": k, "works": 0, "ok": 0, "rej": 0, "photos": 0, "ph_ok": 0, "late": 0, "contracts": 0, "amount": 0})
        s["works"] += len(rows); s["ok"] += sum(1 for r in rows if r["status"] == "controle"); s["rej"] += sum(1 for r in rows if r["status"] == "rejete")
        s["photos"] += len(ph); s["ph_ok"] += sum(1 for r in ph if r["ok"]); s["late"] = max(s["late"], fg["late_days"])
        s["contracts"] += 1; s["amount"] += c["amount"] or 0
    for s in out.values():
        q = (s["ok"] / max(1, s["ok"] + s["rej"])) * 50
        p = (s["ph_ok"] / max(1, s["photos"])) * 30
        t = 20 - min(20, s["late"] / 3)
        s["score"] = round(q + p + t)
    return sorted(out.values(), key=lambda x: -x["score"])


def dashboard_data(d, user, program_filter=None):
    ms = memberships(d, user)
    d.commit()
    progs = [p for p in d.execute("SELECT * FROM road_programs ORDER BY year DESC, id DESC") if p["id"] in ms]
    if program_filter:
        progs = [p for p in progs if p["id"] == program_filter]
    contracts, segs, todo, alerts = [], [], [], []
    for p in progs:
        role, cs = ms[p["id"]]
        for c in visible_contracts(d, p["id"], cs):
            fg = contract_figures(d, c)
            contracts.append({"c": c, "fg": fg, "p": p, "role": role})
        q = "SELECT s.*, (SELECT MAX(created_at) FROM maint_photos WHERE segment_id = s.id) AS last_photo FROM road_segments s WHERE s.program_id = ?"
        for s in d.execute(q, (p["id"],)):
            if cs is None or s["contract_id"] in (cs or ()):
                segs.append(s)
    budget = sum(p["budget"] for p in progs)
    engaged = sum(x["c"]["amount"] for x in contracts)
    paid = sum(x["fg"]["paid"] for x in contracts)
    certified = sum(x["fg"]["certified"] for x in contracts)
    planned = sum(x["fg"]["planned"] for x in contracts) or 1
    # à traiter
    for x in contracts:
        c, fg, role = x["c"], x["fg"], x["role"]
        for dc in fg["decs"]:
            if dc["status"] == "prepare" and role == "controle":
                todo.append({"t": _("Décompte n° %(n)s du marché %(r)s à certifier", n=dc["num"], r=c["ref"]), "url": url_for("road_contract", contract_id=c["id"]) + "#decomptes", "k": "dec"})
            if dc["status"] == "certifie" and is_manager(role):
                todo.append({"t": _("Décompte n° %(n)s du marché %(r)s à valider : %(v)s FCFA", n=dc["num"], r=c["ref"], v=M.fcfa_txt(dc["net"])),
                             "url": url_for("road_contract", contract_id=c["id"]) + "#decomptes", "k": "dec"})
            if dc["status"] == "valide" and is_manager(role):
                late = days_since(dc["validated_at"]) or 0
                todo.append({"t": _("Décompte n° %(n)s du marché %(r)s validé il y a %(d)s j : à payer", n=dc["num"], r=c["ref"], d=late),
                             "url": url_for("road_contract", contract_id=c["id"]) + "#decomptes", "k": "pay", "urgent": late > 30})
        if fg["to_control"] and role in ("controle", "gestionnaire", "moad"):
            todo.append({"t": _("%(n)s intervention(s) du marché %(r)s à contrôler sur place", n=fg["to_control"], r=c["ref"]),
                         "url": url_for("road_contract", contract_id=c["id"]) + "#interventions", "k": "ctrl"})
        for b in fg["over"]:
            alerts.append({"t": _("%(r)s : « %(l)s » dépasse le bordereau (%(d)s sur %(q)s %(u)s prévus)", r=c["ref"], l=b["label"],
                                  d=PGQ(fg["done_by_bq"].get(b["id"], 0)), q=PGQ(b["qty"]), u=b["unit"]),
                           "url": url_for("road_contract", contract_id=c["id"]) + "#bordereau", "k": "over"})
        if fg["late_days"]:
            alerts.append({"t": _("%(r)s : délai dépassé de %(d)s jours (pénalités en cours)", r=c["ref"], d=fg["late_days"]),
                           "url": url_for("road_contract", contract_id=c["id"]), "k": "late"})
    stale = [s for s in segs if s["contract_id"] and (days_since(s["last_photo"]) is None or days_since(s["last_photo"]) > STALE_DAYS)]
    if stale:
        alerts.append({"t": _("%(n)s tronçon(s) sous marché sans aucune preuve depuis %(d)s jours", n=len(stale), d=STALE_DAYS),
                       "url": url_for("road_home") + "#reseau-carte", "k": "stale"})
    ids = [p["id"] for p in progs] or [0]
    incidents = d.execute(f"SELECT i.*, s.name AS seg_name, s.road_code FROM maint_incidents i LEFT JOIN road_segments s ON s.id = i.segment_id "
                          f"WHERE i.program_id IN ({','.join('?' * len(ids))}) AND i.status != 'resolu' ORDER BY i.severity DESC, i.id DESC", ids).fetchall()
    for i in incidents:
        if i["severity"] >= 3:
            alerts.insert(0, {"t": _("Urgence : %(k)s sur %(s)s (signalée il y a %(d)s j)", k=M.tr(INC_KINDS).get(i["kind"]), s=i["seg_name"] or "—",
                                     d=days_since(i["created_at"]) or 0), "url": url_for("road_incidents") + f"#inc-{i['id']}", "k": "urg"})
    # par région
    regions = {}
    for x in contracts:
        r = x["c"]["region"] or "—"
        a = regions.setdefault(r, {"region": r, "engaged": 0, "certified": 0, "planned": 0, "paid": 0, "km": 0, "contracts": 0})
        a["engaged"] += x["c"]["amount"]; a["certified"] += x["fg"]["certified"]; a["planned"] += x["fg"]["planned"]; a["paid"] += x["fg"]["paid"]
        a["contracts"] += 1
    for s in segs:
        r = s["region"] or "—"
        if r in regions:
            regions[r]["km"] += seg_len_km(s)
    states = {k: sum(seg_len_km(s) for s in segs if s["state"] == k) for k in STATES}
    rated = sum(states.values())
    return {"progs": progs, "contracts": contracts, "segs": segs, "budget": budget, "engaged": engaged, "paid": paid,
            "phys": 100 * certified / planned if contracts else 0, "fin": 100 * paid / engaged if engaged else 0,
            "todo": todo, "alerts": alerts, "incidents": incidents, "regions": sorted(regions.values(), key=lambda a: a["region"]),
            "km": sum(seg_len_km(s) for s in segs), "states": states, "good_pct": round(100 * (states[4] + states[5]) / rated) if rated else None,
            "pmes": pme_scores(d, [x["c"] for x in contracts]), "ms": ms, "stale": {s["id"] for s in stale}}


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------
def home():
    user = M.current_user()
    d = db()
    pf = M.to_int(request.args.get("programme"), None)
    data = dashboard_data(d, user, pf)
    if not data["ms"] and not is_network(user):
        abort(404)
    if request.args.get("format") == "csv":
        return export(data)
    return render_template("reseau_home.html", D=data, pf=pf, KINDS=M.tr(KINDS), STATES=M.tr(STATES), INC_KINDS=M.tr(INC_KINDS),
                           SURFACES=M.tr(SURFACES), seg_len_km=seg_len_km, days_since=days_since, is_manager=is_manager,
                           can_create=is_network(user), pkf=pkf, STALE_DAYS=STALE_DAYS, this_year=date.today().year)


def new_program():
    user = M.current_user()
    if not is_network(user):
        abort(403)
    f = request.form
    name = (f.get("name") or "").strip()[:120]
    if not name:
        flash(_("Donnez un nom au programme."), "error")
        return redirect(url_for("road_home"))
    d = db()
    cur = d.execute("INSERT INTO road_programs (owner_id, name, year, budget, funder, created_at) VALUES (?,?,?,?,?,?)",
                    (user["id"], name, M.to_int(f.get("year"), date.today().year), M.to_int(f.get("budget"), 0),
                     (f.get("funder") or "").strip()[:120] or None, M.now_iso()))
    d.commit()
    flash(_("Programme créé : ajoutez ses tronçons et ses marchés."), "ok")
    return redirect(url_for("road_program", program_id=cur.lastrowid))


def program(program_id):
    role, cs = access(program_id)
    d = db()
    p = d.execute("SELECT * FROM road_programs WHERE id = ?", (program_id,)).fetchone()
    if request.method == "POST":
        if not is_manager(role):
            abort(403)
        return program_post(d, p)
    contracts = [{"c": c, "fg": contract_figures(d, c)} for c in visible_contracts(d, program_id, cs)]
    segs = d.execute("SELECT s.*, c.ref AS cref, (SELECT MAX(created_at) FROM maint_photos WHERE segment_id = s.id) AS last_photo "
                     "FROM road_segments s LEFT JOIN road_contracts c ON c.id = s.contract_id WHERE s.program_id = ? ORDER BY s.road_code, s.pk_from",
                     (program_id,)).fetchall()
    segs = [s for s in segs if cs is None or s["contract_id"] in cs]
    members = d.execute("SELECT m.*, c.ref FROM road_members m LEFT JOIN road_contracts c ON c.id = m.contract_id WHERE m.program_id = ? ORDER BY m.role",
                        (program_id,)).fetchall() if is_manager(role) else []
    return render_template("reseau_program.html", prog=p, role=role, contracts=contracts, segs=segs, members=members,
                           KINDS=M.tr(KINDS), SURFACES=M.tr(SURFACES), STATES=M.tr(STATES), ER_ROLES=M.tr(ROLES), seg_len_km=seg_len_km, n_works=d.execute("SELECT COUNT(*) FROM maint_works w JOIN road_contracts c ON c.id = w.contract_id WHERE c.program_id = ?", (program_id,)).fetchone()[0],
                           days_since=days_since, pkf=pkf, is_manager=is_manager, STALE_DAYS=STALE_DAYS)


def program_post(d, p):
    f = request.form
    a = f.get("action")
    back = redirect(url_for("road_program", program_id=p["id"]) + (f.get("anchor") or ""))
    if a == "contract":
        ref, name = (f.get("ref") or "").strip()[:40], (f.get("name") or "").strip()[:160]
        kind = f.get("kind") if f.get("kind") in KINDS else "courant"
        if not ref or not name:
            flash(_("Indiquez la référence et l'objet du marché."), "error")
            return back
        cur = d.execute("INSERT INTO road_contracts (program_id, ref, name, kind, region, pme, control, amount, os_date, duration_days, "
                        "retention_pct, advance_pct, penalty_permil, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (p["id"], ref, name, kind, (f.get("region") or "").strip()[:60] or None, (f.get("pme") or "").strip()[:120] or None,
                         (f.get("control") or "").strip()[:120] or None, M.to_int(f.get("amount"), 0), f.get("os_date") or None,
                         M.to_int(f.get("duration"), None), M.to_float(f.get("retention")) if f.get("retention") else 5,
                         M.to_float(f.get("advance")) or 0, M.to_float(f.get("penalty")) if f.get("penalty") else 1, M.now_iso()))
        cid = cur.lastrowid
        if f.get("bpu_type"):
            for i, (code, label, unit, price) in enumerate(BPU.get(kind, [])):
                d.execute("INSERT INTO maint_bq (contract_id, code, label, unit, price, qty, position) VALUES (?,?,?,?,?,?,?)",
                          (cid, code, label, unit, price, 0, i))
        for k, role in (("pme_email", "pme"), ("control_email", "controle")):
            e = (f.get(k) or "").strip().lower()
            if "@" in e:
                add_member(d, p["id"], e, role, cid, f.get("pme") if role == "pme" else f.get("control"))
        d.commit()
        flash(_("Marché %(r)s créé. Complétez son bordereau et affectez-lui des tronçons.", r=ref), "ok")
        return redirect(url_for("road_contract", contract_id=cid))
    if a == "segment":
        s = seg_from_form(f)
        if not s:
            flash(_("Indiquez au moins le nom du tronçon et ses PK de début et de fin."), "error")
            return back
        d.execute("INSERT INTO road_segments (program_id, contract_id, road_code, name, region, surface, pk_from, pk_to, lat_a, lng_a, lat_b, lng_b, "
                  "state, state_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (p["id"], M.to_int(f.get("contract_id"), None) or None, *s, M.now_iso()))
        d.commit()
        flash(_("Tronçon ajouté."), "ok")
        return back
    if a == "import":
        fl = request.files.get("csv")
        if not fl:
            abort(400)
        n = import_segments(d, p, fl.read().decode("utf-8-sig", "replace"))
        d.commit()
        flash(_("%(n)s tronçon(s) importé(s).", n=n), "ok" if n else "error")
        return back
    if a == "member":
        e = (f.get("email") or "").strip().lower()
        role = f.get("role") if f.get("role") in ROLES else "lecture"
        if "@" not in e:
            flash(_("Adresse e-mail invalide."), "error")
            return back
        add_member(d, p["id"], e, role, M.to_int(f.get("contract_id"), None) or None, (f.get("org") or "").strip()[:120] or None)
        d.commit()
        flash(_("%(e)s a accès au programme (%(r)s). S'il n'a pas encore de compte, il lui suffit d'en créer un avec cette adresse.",
                e=e, r=M.tr(ROLES)[role]), "ok")
        return back
    if a == "unmember":
        d.execute("DELETE FROM road_members WHERE id = ? AND program_id = ?", (M.to_int(f.get("member_id")), p["id"]))
        d.commit()
        return back
    if a == "budget":
        d.execute("UPDATE road_programs SET budget = ?, funder = ? WHERE id = ?",
                  (M.to_int(f.get("budget"), p["budget"]), (f.get("funder") or "").strip()[:120] or None, p["id"]))
        d.commit()
        return back
    abort(400)


def add_member(d, program_id, email, role, contract_id=None, org=None):
    if d.execute("SELECT 1 FROM road_members WHERE program_id = ? AND lower(email) = ? AND role = ? AND COALESCE(contract_id, 0) = ?",
                 (program_id, email, role, contract_id or 0)).fetchone():
        return
    u = d.execute("SELECT id FROM users WHERE lower(email) = ? AND deleted = 0", (email,)).fetchone()
    d.execute("INSERT INTO road_members (program_id, contract_id, email, user_id, role, org, created_at) VALUES (?,?,?,?,?,?,?)",
              (program_id, contract_id, email, u["id"] if u else None, role, org, M.now_iso()))


def seg_from_form(f):
    name = (f.get("name") or "").strip()[:120]
    a, b = R.parse_pk(f.get("pk_from")), R.parse_pk(f.get("pk_to"))
    if not name or a is None or b is None or b <= a:
        return None
    co = [M.to_float(f.get(k)) for k in ("lat_a", "lng_a", "lat_b", "lng_b")]
    st = M.to_int(f.get("state"), None)
    return ((f.get("road_code") or "").strip()[:20] or None, name, (f.get("region") or "").strip()[:60] or None,
            f.get("surface") if f.get("surface") in SURFACES else "terre", a, b, *co,
            st if st in STATES else None, M.now_iso() if st in STATES else None)


def import_segments(d, p, text):
    """CSV : code;nom;région;revêtement (revetue/terre);pk_debut;pk_fin;lat_debut;lng_debut;lat_fin;lng_fin;marché (référence)"""
    refs = {c["ref"]: c["id"] for c in d.execute("SELECT id, ref FROM road_contracts WHERE program_id = ?", (p["id"],))}
    sample = text[:2000]
    delim = ";" if sample.count(";") >= sample.count(",") else ","
    n = 0
    for row in csv.reader(io.StringIO(text), delimiter=delim):
        if len(row) < 6 or not row[1].strip() or row[0].strip().lower() in ("code", "route"):
            continue
        row += [""] * (11 - len(row))
        f = {"road_code": row[0], "name": row[1], "region": row[2], "surface": row[3].strip().lower(), "pk_from": row[4], "pk_to": row[5],
             "lat_a": row[6], "lng_a": row[7], "lat_b": row[8], "lng_b": row[9]}
        s = seg_from_form(f)
        if not s:
            continue
        d.execute("INSERT INTO road_segments (program_id, contract_id, road_code, name, region, surface, pk_from, pk_to, lat_a, lng_a, lat_b, lng_b, "
                  "state, state_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (p["id"], refs.get(row[10].strip()), *s, M.now_iso()))
        n += 1
        if n >= 2000:
            break
    return n


def contract(contract_id):
    d = db()
    c = d.execute("SELECT * FROM road_contracts WHERE id = ?", (contract_id,)).fetchone()
    if not c:
        abort(404)
    role, cs = access(c["program_id"], contract_id)
    p = d.execute("SELECT * FROM road_programs WHERE id = ?", (c["program_id"],)).fetchone()
    if request.method == "POST":
        return contract_post(d, p, c, role)
    fg = contract_figures(d, c)
    segs = d.execute("SELECT s.*, (SELECT MAX(created_at) FROM maint_photos WHERE segment_id = s.id) AS last_photo FROM road_segments s "
                     "WHERE s.contract_id = ? ORDER BY s.road_code, s.pk_from", (contract_id,)).fetchall()
    works = d.execute("SELECT w.*, b.label, b.unit, b.price, b.code, s.name AS seg_name, s.road_code, u.name AS who, "
                      "(SELECT COUNT(*) FROM maint_photos WHERE work_id = w.id) AS n_ph, "
                      "(SELECT COUNT(*) FROM maint_photos WHERE work_id = w.id AND ok = 1) AS n_ok "
                      "FROM maint_works w JOIN maint_bq b ON b.id = w.bq_id JOIN road_segments s ON s.id = w.segment_id "
                      "LEFT JOIN users u ON u.id = w.created_by WHERE w.contract_id = ? ORDER BY w.id DESC LIMIT 200", (contract_id,)).fetchall()
    photos = {}
    for ph in d.execute("SELECT * FROM maint_photos WHERE work_id IN (SELECT id FROM maint_works WHERE contract_id = ?) ORDER BY kind DESC, id",
                        (contract_id,)):
        photos.setdefault(ph["work_id"], []).append(ph)
    nxt = next_decompte(d, c, fg)
    unpaid_unpicked = [x for x in fg["decs"] if x["status"] != "paye"]
    resp = M.app.make_response(render_template("reseau_contract.html", prog=p, c=c, fg=fg, role=role, segs=segs, works=works, photos=photos, nxt=nxt,
                           KINDS=M.tr(KINDS), STATES=M.tr(STATES), WORK_STATUS=M.tr(WORK_STATUS), DEC_STATUS=M.tr(DEC_STATUS),
                           SURFACES=M.tr(SURFACES), seg_len_km=seg_len_km, pkf=pkf, is_manager=is_manager, days_since=days_since,
                           can_decompte=role in ("pme", "gestionnaire", "moad") and nxt["gross"] > 0 and not any(x["status"] == "prepare" for x in unpaid_unpicked),
                           OVER_QTY=OVER_QTY))
    if role == "pme":
        resp.headers["X-CV-Offline"] = "1"     # page gardée par l'application : la PME déclare même sans réseau
    return resp


def contract_post(d, p, c, role):
    f = request.form
    a = f.get("action")
    me = M.current_user()
    back = redirect(url_for("road_contract", contract_id=c["id"]) + (f.get("anchor") or ""))
    if a == "bq":
        if not is_manager(role):
            abort(403)
        for b in d.execute("SELECT * FROM maint_bq WHERE contract_id = ?", (c["id"],)).fetchall():
            if f.get(f"del{b['id']}") and not d.execute("SELECT 1 FROM maint_works WHERE bq_id = ?", (b["id"],)).fetchone():
                d.execute("DELETE FROM maint_bq WHERE id = ?", (b["id"],))
                continue
            q, pr = M.to_float(f.get(f"q{b['id']}")), M.to_int(f.get(f"p{b['id']}"), None)
            d.execute("UPDATE maint_bq SET qty = ?, price = ? WHERE id = ?", (q if q is not None and q >= 0 else b["qty"], pr or b["price"], b["id"]))
        if (f.get("new_label") or "").strip() and (f.get("new_unit") or "").strip() and M.to_int(f.get("new_price"), 0):
            pos = (d.execute("SELECT MAX(position) FROM maint_bq WHERE contract_id = ?", (c["id"],)).fetchone()[0] or 0) + 1
            d.execute("INSERT INTO maint_bq (contract_id, code, label, unit, price, qty, position) VALUES (?,?,?,?,?,?,?)",
                      (c["id"], (f.get("new_code") or "").strip()[:12] or None, f.get("new_label").strip()[:160], f.get("new_unit").strip()[:12],
                       M.to_int(f.get("new_price")), M.to_float(f.get("new_qty")) or 0, pos))
        d.commit()
        flash(_("Bordereau enregistré."), "ok")
        return back
    if a == "work":
        if role not in ("pme", "gestionnaire", "moad"):
            abort(403)
        s = d.execute("SELECT * FROM road_segments WHERE id = ? AND contract_id = ?", (M.to_int(f.get("segment_id")), c["id"])).fetchone()
        b = d.execute("SELECT * FROM maint_bq WHERE id = ? AND contract_id = ?", (M.to_int(f.get("bq_id")), c["id"])).fetchone()
        qty = M.to_float(f.get("qty"))
        if not s or not b or not qty or qty <= 0:
            flash(_("Choisissez le tronçon, le prix du bordereau et la quantité faite."), "error")
            return back
        if f.get("offline") == "1":
            try:
                if (datetime.now() - datetime.fromtimestamp(int(f.get("queued_at") or 0) / 1000)).days > OFFLINE_MAX_DAYS:
                    flash(_("Intervention gardée trop longtemps sur le téléphone (plus de %(d)s jours) : déclarez-la à nouveau avec des photos récentes.", d=OFFLINE_MAX_DAYS), "error")
                    return back
            except (ValueError, OSError, OverflowError):
                pass
        pa, pb = R.parse_pk(f.get("pk_from")), R.parse_pk(f.get("pk_to"))
        cur = d.execute("INSERT INTO maint_works (contract_id, segment_id, bq_id, qty, pk_from, pk_to, note, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                        (c["id"], s["id"], b["id"], qty, pa, pb, (f.get("note") or "").strip()[:500] or None, me["id"], M.now_iso()))
        wid = cur.lastrowid
        seen = offline_time(f)
        if seen:      # heure à laquelle la PME a déclaré sur place, sans réseau
            d.execute("UPDATE maint_works SET done_at = ? WHERE id = ?", (seen, wid))
        flags, got, why = [], {"avant": 0, "apres": 0}, []
        for kind in ("avant", "apres"):
            for fl in request.files.getlist(f"photo_{kind}")[:6]:
                r = save_photo(d, s, fl, kind, me["id"], work_id=wid, form_lat=f.get("lat"), form_lng=f.get("lng"))
                if r is None:
                    continue
                flags += r["flags"]
                if r["refused"]:
                    flags.append("photo_refusee")
                    why += r["refused"]
                    continue
                got[kind] += 1
                if not r["ok"]:
                    flags.append("photo_hors_troncon")
        if f.get("offline") == "1":
            flags.append("envoi_differe")
        if not got["apres"]:
            flags.append("sans_photo_apres")
        done = sum(w["qty"] for w in d.execute("SELECT qty FROM maint_works WHERE bq_id = ? AND status != 'rejete'", (b["id"],)))
        if b["qty"] and done > b["qty"] * OVER_QTY:
            flags.append("depassement_bordereau")
        d.execute("UPDATE maint_works SET flags = ?, refusals = ? WHERE id = ?",
                  (",".join(sorted(set(flags))) or None, "; ".join(sorted(set(why))) or None, wid))
        d.commit()
        msg = _("Intervention enregistrée : %(q)s %(u)s de « %(l)s » sur %(s)s. La mission de contrôle va la vérifier.", q=PGQ(qty), u=b["unit"], l=b["label"], s=s["name"])
        flash(msg + ("" if not flags else " " + _("Points à vérifier : %(f)s.", f=", ".join(FLAG_TXT().get(x, x) for x in sorted(set(flags)))))
              + ("" if not why else " " + _("Photos refusées : %(w)s.", w="; ".join(sorted(set(why))))),
              "ok" if not flags else "error")
        return back
    if a in ("certify", "reject"):
        if role not in ("controle", "gestionnaire", "moad"):
            abort(403)
        w = d.execute("SELECT * FROM maint_works WHERE id = ? AND contract_id = ?", (M.to_int(f.get("work_id")), c["id"])).fetchone()
        if not w or w["status"] != "declare":
            abort(404)
        note = (f.get("note") or "").strip()[:500] or None
        if a == "reject" and not note:
            flash(_("Dites pourquoi l'intervention est rejetée : la PME doit savoir quoi reprendre."), "error")
            return back
        qty = M.to_float(f.get("qty"))
        d.execute("UPDATE maint_works SET status = ?, controlled_by = ?, controlled_at = ?, control_note = ?, qty = ? WHERE id = ?",
                  ("controle" if a == "certify" else "rejete", me["id"], M.now_iso(), note,
                   qty if a == "certify" and qty and 0 < qty <= w["qty"] else w["qty"], w["id"]))
        d.commit()
        flash(_("Intervention certifiée.") if a == "certify" else _("Intervention rejetée."), "ok")
        return back
    if a == "decompte":
        if role not in ("pme", "gestionnaire", "moad"):
            abort(403)
        nx = next_decompte(d, c)
        if nx["gross"] <= 0:
            flash(_("Rien de nouveau certifié depuis le dernier décompte."), "error")
            return back
        if d.execute("SELECT 1 FROM maint_decomptes WHERE contract_id = ? AND status = 'prepare'", (c["id"],)).fetchone():
            flash(_("Un décompte attend déjà la certification du contrôle."), "error")
            return back
        num = (d.execute("SELECT MAX(num) FROM maint_decomptes WHERE contract_id = ?", (c["id"],)).fetchone()[0] or 0) + 1
        cur = d.execute("INSERT INTO maint_decomptes (contract_id, num, period_end, cumul, previous, gross, retention, advance, penalties, net, created_by, created_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (c["id"], num, date.today().isoformat(), nx["cumul"], nx["previous"], nx["gross"],
                                                            nx["retention"], nx["advance"], nx["penalties"], nx["net"], me["id"], M.now_iso()))
        d.execute("UPDATE maint_works SET decompte_id = ? WHERE contract_id = ? AND status = 'controle' AND decompte_id IS NULL", (cur.lastrowid, c["id"]))
        d.commit()
        flash(_("Décompte n° %(n)s préparé : %(v)s FCFA nets. Il part à la mission de contrôle.", n=num, v=PGQ(nx["net"])), "ok")
        return back
    if a in ("dec_certify", "dec_validate", "dec_pay", "dec_reject"):
        dc = d.execute("SELECT * FROM maint_decomptes WHERE id = ? AND contract_id = ?", (M.to_int(f.get("dec_id")), c["id"])).fetchone()
        if not dc:
            abort(404)
        step = {"dec_certify": ("prepare", "certifie", ("controle",)), "dec_validate": ("certifie", "valide", ("gestionnaire", "moad")),
                "dec_pay": ("valide", "paye", ("gestionnaire", "moad")), "dec_reject": (None, None, ("controle", "gestionnaire", "moad"))}[a]
        if role not in step[2]:
            abort(403)
        if a == "dec_reject":
            if dc["status"] == "paye":
                abort(400)
            d.execute("UPDATE maint_works SET decompte_id = NULL WHERE decompte_id = ?", (dc["id"],))
            d.execute("DELETE FROM maint_decomptes WHERE id = ?", (dc["id"],))
            d.commit()
            flash(_("Décompte renvoyé : la PME peut le refaire."), "ok")
            return back
        if dc["status"] != step[0]:
            abort(400)
        col = {"certifie": "certified", "valide": "validated", "paye": "paid"}[step[1]]
        if step[1] == "paye":
            d.execute("UPDATE maint_decomptes SET status = 'paye', paid_at = ?, paid_ref = ? WHERE id = ?",
                      (M.now_iso(), (f.get("ref") or "").strip()[:60] or None, dc["id"]))
        else:
            d.execute(f"UPDATE maint_decomptes SET status = ?, {col}_by = ?, {col}_at = ? WHERE id = ?", (step[1], me["id"], M.now_iso(), dc["id"]))
        d.commit()
        flash({"certifie": _("Décompte certifié : il part au gestionnaire pour validation."), "valide": _("Décompte validé : il est à payer."),
               "paye": _("Paiement enregistré.")}[step[1]], "ok")
        return back
    if a == "assign":
        if not is_manager(role):
            abort(403)
        for sid in request.form.getlist("segment_ids"):
            d.execute("UPDATE road_segments SET contract_id = ? WHERE id = ? AND program_id = ?", (c["id"], M.to_int(sid), p["id"]))
        d.commit()
        return back
    if a == "close":
        if not is_manager(role):
            abort(403)
        d.execute("UPDATE road_contracts SET closed = 1 - closed WHERE id = ?", (c["id"],))
        d.commit()
        return back
    abort(400)


def FLAG_TXT():
    return {"photo_hors_troncon": _("photo prise loin du tronçon"), "sans_photo_apres": _("pas de photo après travaux"),
            "depassement_bordereau": _("quantité au-delà du bordereau"), "sans_position": _("photo sans position GPS"),
            "photo_refusee": _("photo refusée (déjà envoyée, copiée ou trop ancienne)"),
            "photo_sans_date": _("photo sans date de prise de vue"), "photo_proche": _("photo très proche d'une autre intervention"),
            "avant_apres_identiques": _("photos avant et après presque identiques"), "envoi_differe": _("envoyée après coup, sans réseau sur place")}


MAX_AGE_DAYS = 7          # au-delà, la photo ne prouve pas des travaux récents
OFFLINE_MAX_DAYS = 7      # une intervention gardée sur le téléphone faute de réseau reste acceptée une semaine


def offline_time(f):
    """Heure de saisie sur le téléphone d'un envoi fait après coup (champ queued_at, en millisecondes), au format de la base.
    None si l'envoi n'est pas différé, si l'heure est absurde (dans le futur) ou si elle a plus de OFFLINE_MAX_DAYS jours."""
    if f.get("offline") != "1":
        return None
    try:
        t = datetime.fromtimestamp(int(f.get("queued_at") or 0) / 1000, timezone.utc).replace(tzinfo=None)
    except (ValueError, OSError, OverflowError):
        return None
    now = datetime.utcnow()
    if t > now + timedelta(minutes=5) or (now - t).days >= OFFLINE_MAX_DAYS:
        return None
    return min(t, now).replace(tzinfo=timezone.utc).isoformat(timespec="seconds")


def photo_checks(d, s, img, raw, taken, work_id, kind):
    """Contrôles anti-fraude d'une photo d'entretien : (refus, signalements, empreinte).
    Refus : fichier déjà envoyé (n'importe où dans l'application), copie quasi certaine d'une photo d'une autre
    intervention du programme, photo plus vieille que MAX_AGE_DAYS ou datée dans le futur.
    Signalements : pas de date, ressemblance forte avec une autre intervention, après identique à l'avant."""
    import hashlib, json
    refused, flags = [], []
    sha = hashlib.sha256(raw).hexdigest()
    if d.execute("SELECT 1 FROM maint_photos WHERE sha256 = ? UNION SELECT 1 FROM proofs WHERE sha256 = ? "
                 "UNION SELECT 1 FROM journal_photos WHERE sha256 = ?", (sha, sha, sha)).fetchone():
        refused.append(_("fichier déjà envoyé"))
    if taken is None:
        flags.append("photo_sans_date")
    else:
        age = (datetime.now() - taken).total_seconds() / 86400
        if age > MAX_AGE_DAYS:
            refused.append(_("photo prise il y a %(d)s jours (%(m)s au plus)", d=int(age), m=MAX_AGE_DAYS))
        elif age < -1:
            refused.append(_("date de prise de vue dans le futur"))
    feat = None
    try:
        feat = M.VISION.features(img)
    except Exception:
        pass
    if feat is not None and not refused and float(M.np.asarray(img.convert("L").resize((64, 64))).std()) >= 6:
        rows = d.execute("SELECT p.id, p.feat, p.work_id, p.kind FROM maint_photos p JOIN road_segments g ON g.id = p.segment_id "
                         "WHERE g.program_id = ? AND p.feat IS NOT NULL AND p.ok = 1 ORDER BY p.id DESC LIMIT 400",
                         (s["program_id"],)).fetchall()
        others = [r for r in rows if r["work_id"] != work_id or work_id is None]
        if others:
            dist, i = M.VISION.nearest(feat, [json.loads(r["feat"]) for r in others])
            if dist <= M.NEAR_DUP_REFUSE:
                refused.append(_("copie d'une photo déjà envoyée pour une autre intervention"))
            elif dist <= M.NEAR_DUP_FLAG:
                flags.append("photo_proche")
        if kind == "apres" and work_id:
            befores = [r for r in rows if r["work_id"] == work_id and r["kind"] == "avant"]
            if befores and M.VISION.nearest(feat, [json.loads(r["feat"]) for r in befores])[0] <= M.NEAR_DUP_REFUSE:
                flags.append("avant_apres_identiques")
    return refused, flags, sha, (json.dumps(feat) if feat is not None else None)


def save_photo(d, s, fl, kind, uid, work_id=None, incident_id=None, form_lat=None, form_lng=None):
    """Contrôle et enregistre une photo. Renvoie None (pas d'image) ou
    {"ok": True|False (sur le tronçon ou non), "refused": [motifs] (photo non gardée), "flags": [...]}."""
    if not fl or not fl.filename:
        return None
    raw = fl.read()
    try:
        img = M.Image.open(io.BytesIO(raw))
        img.load()
    except Exception:
        return None
    lat, lng, taken = M.read_exif(img)
    refused, flags, sha, feat = photo_checks(d, s, img, raw, taken, work_id, kind)
    if refused:
        return {"ok": False, "refused": refused, "flags": flags}
    if lat is None:
        lat, lng = M.to_float(form_lat), M.to_float(form_lng)
        if lat is None:
            flags.append("sans_position")
    name = M.save_image(img, M.UPLOAD_DIR, prefix="er_")
    pk, off, ok = place(s, lat, lng)
    d.execute("INSERT INTO maint_photos (segment_id, work_id, incident_id, kind, filename, lat, lng, offset_m, pk, ok, taken_at, created_by, "
              "created_at, sha256, feat, flags) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (s["id"], work_id, incident_id, kind, name, lat, lng, off, pk, 1 if ok else 0, taken.isoformat() if taken else None, uid,
               M.now_iso(), sha, feat, ",".join(flags) or None))
    return {"ok": bool(ok), "refused": [], "flags": flags}


def segment(segment_id):
    d = db()
    s = d.execute("SELECT * FROM road_segments WHERE id = ?", (segment_id,)).fetchone()
    if not s:
        abort(404)
    role, cs = access(s["program_id"])
    if cs is not None and s["contract_id"] not in cs:
        abort(404)
    if request.method == "POST":
        if request.form.get("action") == "state" and role in ("controle", "gestionnaire", "moad"):
            st = M.to_int(request.form.get("state"), None)
            if st in STATES:
                me = M.current_user()
                d.execute("INSERT INTO road_segment_states (segment_id, state, note, created_by, created_at) VALUES (?,?,?,?,?)",
                          (s["id"], st, (request.form.get("note") or "").strip()[:300] or None, me["id"], M.now_iso()))
                d.execute("UPDATE road_segments SET state = ?, state_at = ? WHERE id = ?", (st, M.now_iso(), s["id"]))
                for fl in request.files.getlist("photo")[:4]:
                    _r = save_photo(d, s, fl, "etat", me["id"], form_lat=request.form.get("lat"), form_lng=request.form.get("lng"))
                    if _r and _r["refused"]:
                        flash(_("Photo refusée : %(w)s.", w="; ".join(_r["refused"])), "error")
                d.commit()
                flash(_("État du tronçon enregistré."), "ok")
            return redirect(url_for("road_segment", segment_id=s["id"]))
        abort(403)
    c = d.execute("SELECT * FROM road_contracts WHERE id = ?", (s["contract_id"],)).fetchone() if s["contract_id"] else None
    works = d.execute("SELECT w.*, b.label, b.unit, b.price FROM maint_works w JOIN maint_bq b ON b.id = w.bq_id WHERE w.segment_id = ? ORDER BY w.id DESC",
                      (s["id"],)).fetchall()
    photos = d.execute("SELECT * FROM maint_photos WHERE segment_id = ? ORDER BY id DESC LIMIT 60", (s["id"],)).fetchall()
    states = d.execute("SELECT st.*, u.name AS who FROM road_segment_states st LEFT JOIN users u ON u.id = st.created_by WHERE segment_id = ? ORDER BY st.id DESC",
                       (s["id"],)).fetchall()
    incidents = d.execute("SELECT * FROM maint_incidents WHERE segment_id = ? ORDER BY id DESC", (s["id"],)).fetchall()
    return render_template("reseau_segment.html", s=s, c=c, role=role, works=works, photos=photos, states=states, incidents=incidents,
                           STATES=M.tr(STATES), SURFACES=M.tr(SURFACES), WORK_STATUS=M.tr(WORK_STATUS), INC_KINDS=M.tr(INC_KINDS),
                           INC_STATUS=M.tr(INC_STATUS), seg_len_km=seg_len_km, pkf=pkf, CORRIDOR=CORRIDOR)


def incidents():
    user = M.current_user()
    d = db()
    ms = memberships(d, user)
    d.commit()
    if not ms:
        abort(404)
    if request.method == "POST":
        f = request.form
        a = f.get("action")
        if a == "new":
            s = d.execute("SELECT * FROM road_segments WHERE id = ?", (M.to_int(f.get("segment_id")),)).fetchone()
            if not s or s["program_id"] not in ms:
                abort(404)
            kind = f.get("kind") if f.get("kind") in INC_KINDS else "autre"
            sev = M.to_int(f.get("severity"), 2)
            seen = offline_time(f)
            if f.get("offline") == "1" and not seen:
                flash(_("Urgence gardée trop longtemps sur le téléphone (plus de %(d)s jours) : signalez-la à nouveau si elle est toujours là.", d=OFFLINE_MAX_DAYS), "error")
                return redirect(url_for("road_incidents"))
            # signalée sans réseau : le délai d'intervention court depuis le moment où elle a été vue, pas depuis l'envoi
            cur = d.execute("INSERT INTO maint_incidents (program_id, segment_id, kind, severity, description, lat, lng, created_by, created_at, contract_id, sent_at) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (s["program_id"], s["id"], kind, sev if sev in SEVERITY else 2,
                                                             (f.get("description") or "").strip()[:800] or None, M.to_float(f.get("lat")),
                                                             M.to_float(f.get("lng")), user["id"], seen or M.now_iso(), s["contract_id"],
                                                             M.now_iso() if seen else None))
            for fl in request.files.getlist("photo")[:4]:
                _r = save_photo(d, s, fl, "urgence", user["id"], incident_id=cur.lastrowid, form_lat=f.get("lat"), form_lng=f.get("lng"))
                if _r and _r["refused"]:
                    flash(_("Photo refusée : %(w)s.", w="; ".join(_r["refused"])), "error")
            d.commit()
            flash(_("Urgence signalée. Le gestionnaire et la PME du tronçon la voient tout de suite."), "ok")
        elif a in ("take", "resolve"):
            i = d.execute("SELECT * FROM maint_incidents WHERE id = ?", (M.to_int(f.get("incident_id")),)).fetchone()
            if not i or i["program_id"] not in ms or ms[i["program_id"]][0] == "lecture":
                abort(404)
            if a == "take":
                d.execute("UPDATE maint_incidents SET status = 'pris_en_charge', taken_by = ?, taken_at = ? WHERE id = ?", (user["id"], M.now_iso(), i["id"]))
            else:
                d.execute("UPDATE maint_incidents SET status = 'resolu', resolved_by = ?, resolved_at = ? WHERE id = ?", (user["id"], M.now_iso(), i["id"]))
            d.commit()
        return redirect(url_for("road_incidents"))
    ids = list(ms) or [0]
    rows = d.execute(f"SELECT i.*, s.name AS seg_name, s.road_code, s.region, u.name AS who FROM maint_incidents i LEFT JOIN road_segments s ON s.id = i.segment_id "
                     f"LEFT JOIN users u ON u.id = i.created_by WHERE i.program_id IN ({','.join('?' * len(ids))}) ORDER BY (i.status = 'resolu'), i.severity DESC, i.id DESC",
                     ids).fetchall()
    segs = d.execute(f"SELECT id, name, road_code FROM road_segments WHERE program_id IN ({','.join('?' * len(ids))}) ORDER BY road_code, pk_from", ids).fetchall()
    photos = {}
    for ph in d.execute(f"SELECT * FROM maint_photos WHERE incident_id IN (SELECT id FROM maint_incidents WHERE program_id IN ({','.join('?' * len(ids))}))", ids):
        photos.setdefault(ph["incident_id"], []).append(ph)
    return render_template("reseau_incidents.html", rows=rows, segs=segs, photos=photos, INC_KINDS=M.tr(INC_KINDS), INC_STATUS=M.tr(INC_STATUS),
                           SEVERITY=M.tr(SEVERITY), days_since=days_since, ro=all(v[0] == "lecture" for v in ms.values()))


def photo(photo_id):
    d = db()
    ph = d.execute("SELECT p.*, s.program_id, s.contract_id FROM maint_photos p JOIN road_segments s ON s.id = p.segment_id WHERE p.id = ?",
                   (photo_id,)).fetchone()
    if not ph:
        abort(404)
    ms = memberships(d, M.current_user())
    if ph["program_id"] not in ms:
        abort(404)
    resp = send_from_directory(M.UPLOAD_DIR, ph["filename"], max_age=3600)
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


def export(data):
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow([_("Programme"), _("Marché"), _("Objet"), _("Type"), _("Région"), _("PME"), _("Montant (FCFA)"), _("Certifié (FCFA)"),
                _("Payé (FCFA)"), _("Exécution physique (%)"), _("Exécution financière (%)"), _("Retard (jours)"), _("Interventions à contrôler")])
    k = M.tr(KINDS)
    for x in data["contracts"]:
        c, fg = x["c"], x["fg"]
        w.writerow([x["p"]["name"], c["ref"], c["name"], k.get(c["kind"], c["kind"]), c["region"] or "", c["pme"] or "", c["amount"],
                    int(fg["certified"]), fg["paid"], round(fg["phys"], 1), round(fg["fin"], 1), fg["late_days"], fg["to_control"]])
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="execution-programme-entretien.csv"'})


# --------------------------------------------------------------------------
# Profil et branchements
# --------------------------------------------------------------------------
def init(module, routes):
    global M, R
    M, R = module, routes
    M.SCHEMA += SCHEMA
    M.MIGRATIONS.setdefault("users", []).append(("account_kind", "TEXT"))
    M.MIGRATIONS.setdefault("maint_photos", []).extend([("sha256", "TEXT"), ("feat", "TEXT"), ("flags", "TEXT")])
    M.MIGRATIONS.setdefault("maint_works", []).append(("refusals", "TEXT"))
    app = M.app
    lr = M.login_required
    app.add_url_rule("/reseau", "road_home", lr(home))
    app.add_url_rule("/reseau/programmes", "road_new_program", lr(new_program), methods=["POST"])
    app.add_url_rule("/reseau/programmes/<int:program_id>", "road_program", lr(program), methods=["GET", "POST"])
    app.add_url_rule("/reseau/marches/<int:contract_id>", "road_contract", lr(contract), methods=["GET", "POST"])
    app.add_url_rule("/reseau/troncons/<int:segment_id>", "road_segment", lr(segment), methods=["GET", "POST"])
    app.add_url_rule("/reseau/urgences", "road_incidents", lr(incidents), methods=["GET", "POST"])
    app.add_url_rule("/reseau/photos/<int:photo_id>", "road_photo", lr(photo))
    app.jinja_env.globals.update(er_flag_txt=lambda k: FLAG_TXT().get(k, k), ER_SOFT_FLAGS=("envoi_differe", "photo_sans_date", "photo_proche"))

    # accueil : un gestionnaire de réseau arrive sur son tableau de bord
    base_home = app.view_functions["home"]

    def home_view():
        u = M.current_user()
        if is_network(u):
            return redirect(url_for("road_home"))
        return base_home()
    app.view_functions["home"] = home_view

    # inscription : profil « Gestionnaire de réseau routier » (compte propriétaire + profil réseau)
    base_reg = app.view_functions["register"]

    def register_view():
        if request.method == "POST" and request.form.get("role") == "reseau":
            f = request.form.copy()
            f["role"] = "proprio"
            request.form = f
            email = (f.get("email") or "").strip().lower()
            d = db()
            existed = d.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone()
            r = base_reg()
            u = d.execute("SELECT * FROM users WHERE email = ? AND deleted = 0", (email,)).fetchone()
            if u and not existed and getattr(r, "status_code", 200) in (301, 302, 303):
                d.execute("UPDATE users SET account_kind = 'reseau' WHERE id = ?", (u["id"],))
                d.commit()
                return redirect(url_for("road_home"))
            return r
        return base_reg()
    app.view_functions["register"] = register_view

    def road_only(me):
        """Gestionnaire de réseau, ou PME / contrôle / sous-traitant qui n'a que des marchés d'entretien (aucun chantier)."""
        if not me:
            return False
        if is_network(me):
            return True
        if "road_only" in M.g:
            return M.g.road_only
        d = db()
        v = bool(memberships(d, me)) and not d.execute(
            "SELECT 1 FROM projects WHERE owner_id = ? OR chef_id = ? UNION SELECT 1 FROM project_members WHERE user_id = ? LIMIT 1",
            (me["id"], me["id"], me["id"])).fetchone()
        M.g.road_only = v
        return v
    M.road_only = road_only

    def my_networks():
        u = M.current_user()
        if not u:
            return []
        d = db()
        ms = memberships(d, u)
        if not ms:
            return []
        rows = d.execute(f"SELECT * FROM road_programs WHERE id IN ({','.join('?' * len(ms))})", list(ms)).fetchall()
        return [(r, M.tr(ROLES).get(ms[r["id"]][0])) for r in rows]
    app.jinja_env.globals.update(my_networks=my_networks, is_network=is_network)

    # Menu et libellé du profil : le gestionnaire n'a que son réseau ; une PME ou un contrôle membre d'un programme
    # retrouve « Entretien routier » dans son menu.
    base_nav = M.app_nav

    def app_nav(me):
        nav = base_nav(me)
        mk = lambda key, label, url, icon, eps: dict(key=key, label=label, url=url, icon=icon, eps=eps)
        road = mk("reseau", _("Réseau routier"), url_for("road_home"), "road",
                  ("road_home", "road_program", "road_contract", "road_segment"))
        urg = mk("urgences", _("Urgences"), url_for("road_incidents"), "alert", ("road_incidents",))
        if road_only(me):
            keep = {i["key"]: i for i in nav["side"]}
            side = [road, urg] + [keep[k] for k in ("assistant", "help", "alerts", "account") if k in keep] + \
                   [i for i in nav["side"] if i["key"] in ("admin", "pilotage")]
            short = dict(road, label=_("Réseau"))
            return {"primary": [short, urg] + [keep[k] for k in ("assistant", "help") if k in keep],
                    "more": [i for i in side if i["key"] not in ("reseau", "urgences", "help", "alerts", "assistant")], "side": side}
        try:
            member = bool(memberships(db(), me))
        except Exception:
            member = False
        if member:
            nav["side"].insert(1, road)
            nav["more"].insert(0, road)
        return nav
    M.app_nav = app_nav

    @app.context_processor
    def _reseau_role_label():
        me = M.current_user()
        if is_network(me):
            roles = dict(M.tr(M.ROLES))
            roles[me["role"]] = _("Gestionnaire de réseau routier")
            return {"ROLES": roles, "NAV": app_nav(me)}
        return {"NAV": app_nav(me)} if me else {}

    def seg_json(s):
        return {"id": s["id"], "code": s["road_code"], "name": s["name"], "state": s["state"], "km": round(seg_len_km(s), 1),
                "a": [s["lat_a"], s["lng_a"]] if s["lat_a"] is not None else None, "b": [s["lat_b"], s["lng_b"]] if s["lat_b"] is not None else None,
                "url": url_for("road_segment", segment_id=s["id"])}

    def inc_json(i):
        return {"lat": i["lat"], "lng": i["lng"], "t": f"{M.tr(INC_KINDS).get(i['kind'])} · {i['seg_name'] or ''}"}
    app.jinja_env.filters.update(er_seg_json=seg_json, er_inc_json=inc_json,
                                 er_work_value=lambda w: (w["qty"] or 0) * (w["price"] or 0),
                                 er_ph_json=lambda p: {"lat": p["lat"], "lng": p["lng"], "ok": bool(p["ok"])})


def road_photo(kind, seed, surface="terre"):
    """Photo de démonstration d'une route (avant : herbes, nids-de-poule ; après : propre), dessinée, pas une vraie photo."""
    import random
    from PIL import Image, ImageDraw, ImageFilter
    rnd = random.Random(seed)
    W, H = 1200, 900
    im = Image.new("RGB", (W, H))
    dr = ImageDraw.Draw(im)
    for y in range(0, 420):
        t = y / 420
        dr.line([(0, y), (W, y)], fill=(int(120 + 90 * t), int(170 + 60 * t), int(220 + 20 * t)))
    dr.rectangle([0, 380, W, H], fill=(86, 128, 62))
    for k in range(40):                                   # végétation au loin
        x = rnd.randint(-40, W); r = rnd.randint(25, 70)
        dr.ellipse([x - r, 360 - r, x + r, 400 + r // 3], fill=(48 + rnd.randint(0, 25), 92 + rnd.randint(0, 30), 44))
    hz = 400 + rnd.randint(-10, 10)
    cx = W // 2 + rnd.randint(-80, 80)
    road = (70, 72, 74) if surface == "revetue" else (176, 98, 52)
    dr.polygon([(cx - 22, hz), (cx + 22, hz), (W * 0.95, H), (W * 0.05, H)], fill=road)
    shoulder = (150, 120, 80) if surface == "revetue" else (160, 86, 44)
    dr.polygon([(cx - 22, hz), (cx - 30, hz), (W * 0.0, H), (W * 0.05, H)], fill=shoulder)
    dr.polygon([(cx + 22, hz), (cx + 30, hz), (W * 1.0, H), (W * 0.95, H)], fill=shoulder)
    if surface == "revetue" and kind != "avant":
        for k in range(12):                               # marquage axial
            t0, t1 = k / 12, (k + 0.45) / 12
            y0, y1 = hz + (H - hz) * t0 ** 1.6, hz + (H - hz) * t1 ** 1.6
            w0, w1 = 1 + 6 * t0, 1 + 6 * t1
            dr.polygon([(cx - w0, y0), (cx + w0, y0), (cx + w1, y1), (cx - w1, y1)], fill=(235, 232, 220))
    # fossés
    for side in (-1, 1):
        dr.line([(cx + side * 34, hz), (W / 2 + side * W * 0.56, H)], fill=(60, 50, 40) if kind != "avant" else (70, 110, 55), width=10)
    if kind == "avant":
        for k in range(14):                               # nids-de-poule, ornières
            t = rnd.uniform(0.2, 1)
            y = hz + (H - hz) * t ** 1.3
            half = 22 + (W * 0.45) * t
            x = cx + rnd.uniform(-0.8, 0.8) * half
            rw, rh = 10 + 60 * t, 4 + 18 * t
            dr.ellipse([x - rw, y - rh, x + rw, y + rh], fill=(52, 40, 32) if surface == "revetue" else (120, 60, 30))
        for k in range(160):                              # herbes hautes sur les accotements
            t = rnd.uniform(0.05, 1)
            y = hz + (H - hz) * t
            side = rnd.choice((-1, 1))
            x = cx + side * (24 + W * 0.46 * t) + side * rnd.uniform(-30, 10) * t
            h = 10 + 70 * t
            dr.line([(x, y), (x + rnd.uniform(-8, 8), y - h)], fill=(70 + rnd.randint(0, 40), 130 + rnd.randint(0, 40), 50), width=max(1, int(4 * t)))
    im = im.filter(ImageFilter.GaussianBlur(1.2)).resize((800, 600), Image.LANCZOS)
    return im


def demo(d, ago, users):
    """Programme 2026 d'un fonds routier fictif : 3 marchés, 2 PME, une mission de contrôle, 15 tronçons, interventions, décomptes, urgences."""
    from services import demo as DEMO
    import random
    rnd = random.Random(7)
    fund, pme_a, pme_b, ctrl = users
    cur = d.execute("INSERT INTO road_programs (owner_id, name, year, budget, funder, created_at) VALUES (?,?,?,?,?,?)",
                    (fund, "Programme d'entretien routier 2026", 2026, 3_200_000_000, "Fonds routier (démo)", ago(240)))
    pid = cur.lastrowid
    today = date.today()
    specs = [("ER-26-01", "Entretien courant des routes revêtues — Sud-Comoé", "courant", "Sud-Comoé", "Kanga Travaux (démo)", pme_a, 640_000_000, 150, 300),
             ("ER-26-02", "Reprofilage et rechargement des pistes — Gbêkê", "periodique", "Gbêkê", "Bâtir Centre (démo)", pme_b, 1_150_000_000, 170, 240),
             ("ER-26-03", "Travaux d'urgence et ouvrages — Agnéby-Tiassa", "urgence", "Agnéby-Tiassa", "Kanga Travaux (démo)", pme_a, 380_000_000, 110, 180)]
    ctr = {}
    for ref, name, kind, region, pme, pme_uid, amount, started, dur in specs:
        c = d.execute("INSERT INTO road_contracts (program_id, ref, name, kind, region, pme, control, amount, os_date, duration_days, retention_pct, "
                      "advance_pct, penalty_permil, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (pid, ref, name, kind, region, pme, "Bureau de contrôle routier (démo)", amount, (today - timedelta(days=started)).isoformat(),
                       dur if ref != "ER-26-03" else 100, 5, 10 if kind == "periodique" else 0, 1, ago(started + 10))).lastrowid
        ctr[ref] = c
        for i, (code, label, unit, price) in enumerate(BPU[kind]):
            d.execute("INSERT INTO maint_bq (contract_id, code, label, unit, price, qty, position) VALUES (?,?,?,?,?,?,?)", (c, code, label, unit, price, 0, i))
        for e, r, org in ((pme_uid, "pme", pme), (ctrl, "controle", "Bureau de contrôle routier (démo)")):
            em = d.execute("SELECT email FROM users WHERE id = ?", (e,)).fetchone()["email"]
            d.execute("INSERT INTO road_members (program_id, contract_id, email, user_id, role, org, created_at) VALUES (?,?,?,?,?,?,?)",
                      (pid, c, em, e, r, org, ago(started)))
    # tronçons (coordonnées approximatives, codes fictifs)
    S = [("ER-26-01", "R-101", "Aboisso – Ayamé", "Sud-Comoé", "revetue", 0, 18000, (5.468, -3.207), (5.606, -3.160)),
         ("ER-26-01", "R-101", "Ayamé – Bianouan", "Sud-Comoé", "revetue", 18000, 41000, (5.606, -3.160), (5.810, -3.140)),
         ("ER-26-01", "R-104", "Aboisso – Maféré", "Sud-Comoé", "revetue", 0, 23000, (5.468, -3.207), (5.410, -3.030)),
         ("ER-26-01", "R-104", "Maféré – Tiapoum", "Sud-Comoé", "revetue", 23000, 52000, (5.410, -3.030), (5.140, -3.030)),
         ("ER-26-01", "R-112", "Adiaké – Etuéboué", "Sud-Comoé", "revetue", 0, 14000, (5.288, -3.302), (5.180, -3.220)),
         ("ER-26-02", "P-220", "Béoumi – Kondrobo", "Gbêkê", "terre", 0, 16000, (7.672, -5.580), (7.760, -5.500)),
         ("ER-26-02", "P-221", "Sakassou – Toumodi-Sakassou", "Gbêkê", "terre", 0, 22000, (7.454, -5.292), (7.380, -5.150)),
         ("ER-26-02", "P-222", "Botro – Diabo", "Gbêkê", "terre", 0, 19000, (7.853, -5.311), (7.770, -5.180)),
         ("ER-26-02", "P-223", "Brobo – Djébonoua", "Gbêkê", "terre", 0, 17000, (7.640, -4.960), (7.580, -5.080)),
         ("ER-26-02", "P-224", "Bouaké – Mamini", "Gbêkê", "terre", 0, 25000, (7.690, -5.030), (7.880, -5.050)),
         ("ER-26-03", "R-310", "Agboville – Rubino", "Agnéby-Tiassa", "revetue", 0, 21000, (5.928, -4.213), (6.060, -4.310)),
         ("ER-26-03", "P-311", "Tiassalé – Morokro", "Agnéby-Tiassa", "terre", 0, 12000, (5.898, -4.823), (6.000, -4.880)),
         ("ER-26-03", "P-312", "Sikensi – Gomon", "Agnéby-Tiassa", "terre", 0, 15000, (5.676, -4.575), (5.560, -4.480)),
         (None, "P-330", "Taabo – Pacobo", "Agnéby-Tiassa", "terre", 0, 26000, (6.200, -5.110), (6.330, -5.220)),
         (None, "R-120", "Bonoua – Adiaké", "Sud-Comoé", "revetue", 0, 31000, (5.270, -3.590), (5.288, -3.302))]
    seg_ids = {}
    for k, (ref, code, name, reg, surf, a, b, A, B) in enumerate(S):
        st = [4, 3, 4, 2, 4, 2, 3, 2, 3, 2, 3, 1, 3, 2, 4][k]
        sid = d.execute("INSERT INTO road_segments (program_id, contract_id, road_code, name, region, surface, pk_from, pk_to, lat_a, lng_a, lat_b, lng_b, "
                        "state, state_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (pid, ctr.get(ref), code, name, reg, surf, a, b, A[0], A[1], B[0], B[1], st, ago(60 - k), ago(230))).lastrowid
        seg_ids[name] = sid
        d.execute("INSERT INTO road_segment_states (segment_id, state, note, created_by, created_at) VALUES (?,?,?,?,?)",
                  (sid, st, "Inventaire visuel de début de programme", ctrl, ago(200)))
    # quantités prévues au bordereau
    plan_q = {"ER-26-01": {"1.1": 104, "1.2": 52000, "1.3": 60, "1.4": 9000, "1.5": 4200, "1.6": 0, "1.7": 104},
              "ER-26-02": {"2.1": 70, "2.2": 38000, "2.3": 420, "2.4": 6, "2.5": 0, "2.6": 26000},
              "ER-26-03": {"3.1": 2600, "3.2": 30, "3.3": 4, "3.4": 40}}
    for ref, cid in ctr.items():
        for b in d.execute("SELECT * FROM maint_bq WHERE contract_id = ?", (cid,)).fetchall():
            d.execute("UPDATE maint_bq SET qty = ? WHERE id = ?", (plan_q[ref].get(b["code"], 0), b["id"]))
    # interventions avec photos avant/après
    pic = [0]

    def work(ref, seg, code, qty, ago_d, status, pk_off=0.3, far=False):
        cid = ctr[ref]
        s = d.execute("SELECT * FROM road_segments WHERE id = ?", (seg_ids[seg],)).fetchone()
        b = d.execute("SELECT * FROM maint_bq WHERE contract_id = ? AND code = ?", (cid, code)).fetchone()
        pme_uid = d.execute("SELECT user_id FROM road_members WHERE contract_id = ? AND role = 'pme'", (cid,)).fetchone()["user_id"]
        wid = d.execute("INSERT INTO maint_works (contract_id, segment_id, bq_id, qty, pk_from, pk_to, status, created_by, created_at, controlled_by, controlled_at, flags) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (cid, s["id"], b["id"], qty, s["pk_from"] + (s["pk_to"] - s["pk_from"]) * pk_off * 0.8,
                                                             s["pk_from"] + (s["pk_to"] - s["pk_from"]) * min(1, pk_off + 0.2), status, pme_uid, ago(ago_d),
                                                             ctrl if status != "declare" else None, ago(ago_d - 2) if status != "declare" else None,
                                                             "photo_hors_troncon" if far else None)).lastrowid
        ax = seg_axis(s)
        for kind in ("avant", "apres"):
            lat, lng = R.point_at(ax, R.axis_length(ax) * pk_off)
            if far and kind == "apres":
                lat += 0.004
            pic[0] += 1
            name = M.save_image(road_photo(kind, 400 + pic[0], s["surface"]), M.UPLOAD_DIR, prefix="er_")
            pk, off, ok = place(s, lat, lng)
            d.execute("INSERT INTO maint_photos (segment_id, work_id, kind, filename, lat, lng, offset_m, pk, ok, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (s["id"], wid, kind, name, lat, lng, off, pk, 1 if ok else 0, pme_uid, ago(ago_d + (1 if kind == "avant" else 0))))
        if status == "rejete":
            d.execute("UPDATE maint_works SET control_note = ? WHERE id = ?", ("Fossé curé sur 600 m seulement, pas 1 200 m : à reprendre.", wid))
        return wid
    W = [("ER-26-01", "Aboisso – Ayamé", "1.1", 18, 120, "controle"), ("ER-26-01", "Ayamé – Bianouan", "1.1", 23, 110, "controle"),
         ("ER-26-01", "Aboisso – Ayamé", "1.2", 9000, 100, "controle"), ("ER-26-01", "Aboisso – Maféré", "1.4", 2100, 80, "controle"),
         ("ER-26-01", "Maféré – Tiapoum", "1.5", 1450, 60, "controle"), ("ER-26-01", "Adiaké – Etuéboué", "1.2", 1200, 18, "rejete"),
         ("ER-26-01", "Aboisso – Maféré", "1.3", 14, 9, "declare"), ("ER-26-01", "Ayamé – Bianouan", "1.4", 1800, 5, "declare"),
         ("ER-26-02", "Béoumi – Kondrobo", "2.1", 16, 140, "controle"), ("ER-26-02", "Sakassou – Toumodi-Sakassou", "2.1", 22, 120, "controle"),
         ("ER-26-02", "Béoumi – Kondrobo", "2.2", 9600, 115, "controle"), ("ER-26-02", "Sakassou – Toumodi-Sakassou", "2.2", 14800, 95, "controle"),
         ("ER-26-02", "Botro – Diabo", "2.1", 19, 70, "controle"), ("ER-26-02", "Botro – Diabo", "2.3", 96, 40, "controle"),
         ("ER-26-02", "Botro – Diabo", "2.2", 15900, 30, "controle"), ("ER-26-02", "Brobo – Djébonoua", "2.1", 8, 6, "declare"),
         ("ER-26-03", "Tiassalé – Morokro", "3.1", 1900, 95, "controle"), ("ER-26-03", "Tiassalé – Morokro", "3.3", 2, 70, "controle"),
         ("ER-26-03", "Agboville – Rubino", "3.2", 12, 40, "controle"), ("ER-26-03", "Sikensi – Gomon", "3.1", 950, 7, "declare")]
    for k, (ref, seg, code, qty, ago_d, st) in enumerate(W):
        work(ref, seg, code, qty, ago_d, st, pk_off=0.2 + 0.6 * ((k * 37) % 10) / 10, far=(k == 15))
    # décomptes
    for ref, steps in (("ER-26-01", [("paye", 100), ("valide", 45)]), ("ER-26-02", [("paye", 110), ("paye", 60), ("certifie", 20)]),
                       ("ER-26-03", [("paye", 60)])):
        cid = ctr[ref]
        c = d.execute("SELECT * FROM road_contracts WHERE id = ?", (cid,)).fetchone()
        works = d.execute("SELECT w.id, w.created_at FROM maint_works w WHERE w.contract_id = ? AND w.status = 'controle' ORDER BY w.created_at", (cid,)).fetchall()
        chunks = len(steps)
        for n, (status, age) in enumerate(steps, 1):
            limit_iso = ago(age)
            ids = [w["id"] for w in works if w["created_at"] <= limit_iso]
            if not ids:
                continue
            marks = ",".join("?" * len(ids))
            d.execute(f"UPDATE maint_works SET status = 'controle' WHERE id IN ({marks})", ids)
            # cumul jusqu'à cette date
            tmp = {"certified": sum(r["qty"] * r["price"] for r in d.execute(
                f"SELECT w.qty, b.price FROM maint_works w JOIN maint_bq b ON b.id = w.bq_id WHERE w.id IN ({marks})", ids)), "late_days": 0}
            decs = d.execute("SELECT * FROM maint_decomptes WHERE contract_id = ?", (cid,)).fetchall()
            fg = {"certified": tmp["certified"], "decs": decs, "late_days": 0}
            nx = next_decompte(d, c, fg)
            if nx["gross"] <= 0:
                continue
            did = d.execute("INSERT INTO maint_decomptes (contract_id, num, period_end, cumul, previous, gross, retention, advance, penalties, net, status, "
                            "created_by, created_at, certified_by, certified_at, validated_by, validated_at, paid_at, paid_ref) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (cid, n, ago(age)[:10], nx["cumul"], nx["previous"], nx["gross"], nx["retention"], nx["advance"], nx["penalties"], nx["net"], status,
                             pme_a if c["pme"] and "Kanga" in c["pme"] else pme_b, ago(age), ctrl, ago(age - 3), fund if status in ("valide", "paye") else None,
                             ago(age - 8) if status in ("valide", "paye") else None, ago(age - 25) if status == "paye" else None,
                             f"VIR-{2026}-{cid}{n:02d}" if status == "paye" else None)).lastrowid
            d.execute(f"UPDATE maint_works SET decompte_id = ? WHERE id IN ({marks}) AND decompte_id IS NULL", [did] + ids)
    # urgences
    for seg, kind, sev, desc, age, status in (("Tiassalé – Morokro", "ouvrage", 3, "Buse emportée au PK 7 après l'orage : passage impossible pour les camions.", 3, "pris_en_charge"),
                                              ("Taabo – Pacobo", "coupure", 3, "Bourbier sur 300 m, véhicules bloqués depuis hier.", 1, "signale"),
                                              ("Ayamé – Bianouan", "nids", 2, "Série de nids-de-poule profonds dans la descente vers le barrage.", 6, "signale"),
                                              ("Sikensi – Gomon", "eboulement", 2, "Arbre tombé en travers, dégagé par la PME.", 15, "resolu")):
        s = d.execute("SELECT * FROM road_segments WHERE id = ?", (seg_ids[seg],)).fetchone()
        lat, lng = R.point_at(seg_axis(s), R.axis_length(seg_axis(s)) * 0.45)
        d.execute("INSERT INTO maint_incidents (program_id, segment_id, kind, severity, description, lat, lng, status, created_by, created_at, taken_by, taken_at, "
                  "resolved_by, resolved_at, contract_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (pid, s["id"], kind, sev, desc, lat, lng, status, ctrl, ago(age), pme_a if status != "signale" else None,
                   ago(age - 1) if status != "signale" else None, pme_a if status == "resolu" else None, ago(age - 2) if status == "resolu" else None,
                   s["contract_id"]))
    return pid
