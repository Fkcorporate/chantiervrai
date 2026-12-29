"""Qualite du chantier : ce qu'un ingenieur exige avant de payer, et a la fin des travaux.

Un module a part, branche sur l'application par init(module) a la fin de app.py (comme vues.py).

1. Point d'arret avant coulage. Pour une etape en beton arme (fondations, poteaux, dalle…), le chef demande la
   validation du ferraillage et du coffrage avec des photos verifiees du jour. Le controleur du chantier valide
   (a defaut, le proprietaire, a distance sur photos, et c'est marque). Couler sans cette validation reste
   possible, mais c'est signale au proprietaire et visible pour toujours.
2. Essais du beton. Au coulage : essai d'affaissement (cone d'Abrams) et eprouvettes prelevees pour le
   laboratoire. Ensuite : resultats a 7 et 28 jours, avec le proces-verbal du laboratoire. Un resultat a 28 jours
   sous la resistance de la classe commandee bloque tout nouveau paiement jusqu'a une decision d'expertise.
   Sans coulage declare avec essai et eprouvettes, une etape en beton ne peut pas etre payee.
3. Reception avec reserves. Le proprietaire (ou le controleur) prononce la reception et liste les defauts a
   reprendre ; le chef les leve avec une photo ; le proprietaire confirme chaque levee.
4. Retenue de garantie et penalites de retard. Une part de chaque paiement d'etape est retenue (5 % conseilles)
   et rendue a la levee des reserves, ou un an apres la reception. Apres la date de fin du contrat (prolongee
   des delais acceptes dans les avenants), une penalite par jour est deduite des paiements suivants, plafonnee.
"""
import json
import os
from datetime import date, datetime, timedelta, timezone

from flask import abort, flash, g, redirect, render_template, request, url_for

from services.i18n import L, _

M = None      # le module app, fourni par init()

CONCRETE_WORDS = ("fondation", "semelle", "radier", "soubassement", "longrine", "poteau", "poutre", "chainage",
                  "elevation", "dalle", "plancher", "voile", "beton")
CLASSES = {"C20/25": 20, "C25/30": 25, "C30/37": 30}      # resistance caracteristique a 28 jours (MPa)
DEFAULT_CLASS = "C25/30"
MIN_SAMPLES = 3            # une serie d'eprouvettes
SLUMP_LOW, SLUMP_HIGH = 50, 180   # mm : en dessous, mal mis en place ; au-dessus, eau ajoutee sur le chantier
R7_RATIO = 0.6             # a 7 jours, un beton normal atteint 60 a 70 % de sa resistance a 28 jours
RESULT_LATE_DAYS = 35      # resultat a 28 jours attendu au plus tard 5 semaines apres le coulage
HOLD_PROOF_HOURS = 72      # photos du ferraillage prises dans les 3 derniers jours
RETENTION_DEFAULT = 5
WARRANTY_DAYS = 365        # retenue rendue au plus tard un an apres la reception

# Ce que le proprietaire regarde sur les photos quand il valide le ferraillage a distance (cadre Standard et Expert)
REBAR_CHECKS = [
    ("cales", L("Des cales sous les barres"), L("Les barres ne touchent ni le sol ni le coffrage : le béton doit passer dessous.")),
    ("espacement", L("Des barres bien espacées"), L("Écarts réguliers, sans trou plus large qu'une main (environ 20 cm).")),
    ("ligatures", L("Des barres propres et attachées"), L("Pas de rouille qui s'écaille ; du fil de fer aux croisements.")),
    ("coffrage", L("Un coffrage fermé et bien étayé"), L("Pas de jour entre les planches ; étais droits et serrés.")),
]
FRAMES = ("standard", "expert")

POUR_STATUS = {"arret": L("Point d'arrêt demandé"), "pret": L("Prêt à couler"), "refuse": L("Ferraillage à reprendre"),
               "coule": L("Coulé, résultats attendus"), "ok": L("Résistance conforme"), "ko": L("Résistance insuffisante"),
               "ko_traite": L("Expertise faite")}
RESERVE_STATUS = {"ouverte": L("À reprendre"), "a_verifier": L("Levée à vérifier"), "levee": L("Levée")}
SEVERITY = {"mineure": L("Mineure"), "majeure": L("Majeure")}

SCHEMA = """
CREATE TABLE IF NOT EXISTS pours (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    step_id INTEGER NOT NULL REFERENCES steps(id) ON DELETE CASCADE,
    element TEXT NOT NULL,
    concrete_class TEXT NOT NULL DEFAULT 'C25/30',
    status TEXT NOT NULL DEFAULT 'arret',
    hold_proofs TEXT,
    hold_by INTEGER REFERENCES users(id),
    hold_at TEXT,
    hold_remote INTEGER NOT NULL DEFAULT 0,
    hold_note TEXT,
    poured_at TEXT,
    without_hold INTEGER NOT NULL DEFAULT 0,
    slump_mm INTEGER,
    samples INTEGER,
    lab TEXT,
    pour_by INTEGER REFERENCES users(id),
    r7 REAL,
    r28 REAL,
    result_doc INTEGER,
    result_by INTEGER REFERENCES users(id),
    result_at TEXT,
    result_from_chef INTEGER NOT NULL DEFAULT 0,
    treat_note TEXT,
    treat_doc INTEGER,
    treat_by INTEGER REFERENCES users(id),
    treat_at TEXT,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reserves (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    place TEXT,
    description TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'mineure',
    due_date TEXT,
    status TEXT NOT NULL DEFAULT 'ouverte',
    lift_doc INTEGER,
    lift_note TEXT,
    lifted_by INTEGER REFERENCES users(id),
    lifted_at TEXT,
    confirmed_by INTEGER REFERENCES users(id),
    confirmed_at TEXT,
    refuse_note TEXT,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);
"""
MIGRATIONS = {
    "users": [("frame", "TEXT")],
    "steps": [("retention", "INTEGER NOT NULL DEFAULT 0"), ("penalty", "INTEGER NOT NULL DEFAULT 0")],
    "pours": [("review_id", "INTEGER")],
    "projects": [("concrete_tests", "INTEGER NOT NULL DEFAULT 0"), ("retention_pct", "REAL NOT NULL DEFAULT 0"), ("penalty_permille", "REAL NOT NULL DEFAULT 0"),
                 ("penalty_cap_pct", "REAL NOT NULL DEFAULT 10"), ("contract_end", "TEXT"), ("reception_at", "TEXT"),
                 ("reception_by", "INTEGER"), ("reserves_lifted_at", "TEXT"), ("retention_released_at", "TEXT"),
                 ("retention_amount", "INTEGER"), ("retention_paid_at", "TEXT")],
}


# --------------------------------------------------------------------------
# Outils
# --------------------------------------------------------------------------
def is_concrete(name):
    n = M.MAT.plain(name or "")
    return any(w in n for w in CONCRETE_WORDS)


def fck(cls):
    return CLASSES.get(cls, CLASSES[DEFAULT_CLASS])


def is_controller(db, p, role=None):
    role = role or g.get("project_role") or M.project_role(p)
    return role in ("inspecteur", "admin") or M.current_user()["id"] in M.controllers_of(db, p)


def pours_of(db, project_id, step_id=None):
    q = ("SELECT po.*, st.name AS step_name, u.name AS hold_name FROM pours po JOIN steps st ON st.id = po.step_id "
         "LEFT JOIN users u ON u.id = po.hold_by WHERE po.project_id = ?")
    args = [project_id]
    if step_id:
        q += " AND po.step_id = ?"
        args.append(step_id)
    return [dict(r) for r in db.execute(q + " ORDER BY po.id DESC", args).fetchall()]


def pour_flags(po):
    """Ce qui cloche sur un coulage : (gravite, texte)."""
    out = []
    if po["without_hold"]:
        out.append(("bad", L("Coulé sans validation du ferraillage")))
    if po["slump_mm"] is not None and po["slump_mm"] > SLUMP_HIGH:
        out.append(("warn", L("Béton trop liquide (%(v)s mm) : eau ajoutée sur le chantier ? La résistance baisse.",
                              v=po["slump_mm"])))
    elif po["slump_mm"] is not None and po["slump_mm"] < SLUMP_LOW:
        out.append(("warn", L("Béton trop sec (%(v)s mm) : risque de vides (nids de cailloux).", v=po["slump_mm"])))
    if po["samples"] is not None and po["samples"] < MIN_SAMPLES:
        out.append(("warn", L("Moins de %(n)s éprouvettes : résultat peu fiable.", n=MIN_SAMPLES)))
    if po["r7"] is not None and po["r28"] is None and po["r7"] < R7_RATIO * fck(po["concrete_class"]):
        out.append(("warn", L("À 7 jours, %(v)s MPa : faible pour un %(c)s. Surveillez le résultat à 28 jours.",
                              v=M.fmt_qty(po["r7"]), c=po["concrete_class"])))
    if po["poured_at"] and po["r28"] is None and po["status"] == "coule":
        days = (datetime.now(timezone.utc) - datetime.fromisoformat(po["poured_at"])).days
        if days > RESULT_LATE_DAYS:
            out.append(("warn", L("Résultat à 28 jours en retard (coulé il y a %(n)s jours).", n=days)))
    if po["result_from_chef"] and po["r28"] is not None:
        out.append(("warn", L("Résultat saisi par l'entreprise : vérifiez le procès-verbal du laboratoire.")))
    return out


def poured_ok(po):
    return po["poured_at"] and po["slump_mm"] is not None and (po["samples"] or 0) >= MIN_SAMPLES


def frame_of(user):
    """Cadre d'affichage : Standard (mots simples, l'essentiel) ou Expert (chiffres, classes, tout le détail).
    Par défaut : Standard pour les propriétaires et les chefs, Expert pour les professionnels et l'équipe."""
    if not user:
        return "standard"
    if user["frame"] in FRAMES:
        return user["frame"]
    return "standard" if user["role"] in ("proprio", "chef") and not user["is_admin"] else "expert"


def reception_ready(db, p):
    """La réception se prononce à la dernière étape (en cours, déclarée ou payée)."""
    last = db.execute("SELECT status FROM steps WHERE project_id = ? ORDER BY position DESC LIMIT 1", (p["id"],)).fetchone()
    return bool(last) and last["status"] in ("en_cours", "declare", "versement", "paye")


def quality_todo(db, p, user):
    """Ce qui attend cette personne sur ce chantier, côté béton et réception."""
    if not user or not p:
        return []
    role = M.project_role(p, user)
    if role not in ("owner", "chef", "inspecteur", "admin", "intervenant"):
        return []
    controllers = M.controllers_of(db, p)
    ctrl = role in ("inspecteur", "admin") or user["id"] in controllers
    deciders = role == "owner" or ctrl
    hub = lambda a: url_for("quality_hub", project_id=p["id"], _anchor=a)
    out = []
    for po in db.execute("SELECT po.*, st.name AS step_name FROM pours po JOIN steps st ON st.id = po.step_id WHERE "
                         "po.project_id = ? AND po.status IN ('arret', 'refuse', 'pret', 'ko', 'coule') ORDER BY po.id",
                         (p["id"],)).fetchall():
        a = f"coulage-{po['id']}"
        if po["status"] == "arret" and (ctrl or (role == "owner" and not controllers)):
            out.append({"kind": "beton", "title": _("Ferraillage à vérifier : %(e)s", e=po["element"]),
                        "sub": _("Le chef attend votre feu vert pour couler"), "url": hub(a), "cta": _("Vérifier"), "urgent": True})
        elif po["status"] == "ko" and deciders:
            out.append({"kind": "beton", "title": _("Béton trop faible : %(e)s", e=po["element"]),
                        "sub": _("Paiements suspendus jusqu'à l'expertise"), "url": hub(a), "cta": _("Décider"), "urgent": True})
        elif po["result_from_chef"] and po["r28"] is not None and deciders:
            out.append({"kind": "beton", "title": _("Résultat du laboratoire à confirmer : %(e)s", e=po["element"]),
                        "sub": _("Saisi par l'entreprise"), "url": hub(a), "cta": _("Vérifier"), "urgent": False})
        elif role == "chef" and po["status"] == "refuse":
            out.append({"kind": "beton", "title": _("Ferraillage à reprendre : %(e)s", e=po["element"]),
                        "sub": po["hold_note"] or "", "url": hub(a), "cta": _("Voir"), "urgent": True})
        elif role == "chef" and po["status"] == "pret" and not po["poured_at"]:
            out.append({"kind": "beton", "title": _("Vous pouvez couler : %(e)s", e=po["element"]),
                        "sub": _("Déclarez le coulage avec la mesure au cône"), "url": hub(a), "cta": _("Déclarer"), "urgent": False})
    names = None
    for r in db.execute("SELECT r.id, r.ouvrage, r.label, r.status, st.status AS step_status FROM quality_reviews r "
                        "LEFT JOIN steps st ON st.id = r.step_id WHERE r.project_id = ? AND r.status IN ('photos', 'pret') "
                        "AND NOT EXISTS (SELECT 1 FROM quality_reviews n WHERE n.previous_id = r.id) ORDER BY r.id",
                        (p["id"],)).fetchall():
        names = names or {o["slug"]: o["name"] for o in M.QUAL.catalog(g.get("lang", "fr"))}
        name = names.get(r["ouvrage"], r["ouvrage"]) + (f" · {r['label']}" if r["label"] else "")
        url = url_for("quality_page", rid=r["id"])
        if r["status"] == "photos" and role == "chef":
            out.append({"kind": "qualite", "title": _("Photos de contrôle à prendre : %(o)s", o=name),
                        "sub": _("Photos guidées pour le contrôle qualité"), "url": url, "cta": _("Prendre"), "urgent": False})
        elif r["status"] == "pret" and deciders and r["step_status"] in ("en_cours", "declare"):
            n = len([x for x in M.q_open_issues(db, project_id=p["id"]) if x["rid"] == r["id"]])
            if n:
                out.append({"kind": "qualite", "title": _("Problème probable : %(o)s", o=name),
                            "sub": _("%(n)s point(s) à regarder avant de payer", n=n), "url": url, "cta": _("Voir"),
                            "urgent": True})
    for r in db.execute("SELECT * FROM reserves WHERE project_id = ? AND status IN ('ouverte', 'a_verifier') ORDER BY id",
                        (p["id"],)).fetchall():
        if r["status"] == "a_verifier" and deciders:
            out.append({"kind": "reserve", "title": _("Réparation à vérifier : %(d)s", d=r["description"][:60]),
                        "sub": _("Photo envoyée par le chef"), "url": hub("reserve-%s" % r["id"]), "cta": _("Vérifier"), "urgent": False})
        elif r["status"] == "ouverte" and role == "chef":
            out.append({"kind": "reserve", "title": _("Défaut à reprendre : %(d)s", d=r["description"][:60]),
                        "sub": r["refuse_note"] or r["place"] or "", "url": hub("reserve-%s" % r["id"]), "cta": _("Lever"),
                        "urgent": False})
    return out


def quality_suggestions(p, st):
    """Page d'une étape : contrôles qualité conseillés pour cette étape, avec leur état."""
    db = M.get_db()
    names = {o["slug"]: o["name"] for o in M.QUAL.catalog(g.get("lang", "fr"))}
    out = []
    for slug in M.QUAL.suggest(M.I18N.render(st["name"], "fr")):
        r = db.execute("SELECT id, status, score, mode FROM quality_reviews WHERE step_id = ? AND ouvrage = ? ORDER BY id DESC LIMIT 1",
                       (st["id"], slug)).fetchone()
        issues = len([x for x in M.q_open_issues(db, step_id=st["id"]) if r and x["rid"] == r["id"]])
        out.append({"slug": slug, "name": names.get(slug, slug), "review": dict(r) if r else None, "issues": issues})
    return out


def quality_inbox(cards):
    """Accueil (un ou plusieurs chantiers) : ce qui attend l'utilisateur, chantier par chantier."""
    db, me = M.get_db(), M.current_user()
    out = []
    for c in cards or []:
        p = c[0] if isinstance(c, (tuple, list)) else c
        for q in M.quality_todo(db, p, me):     # béton, réception, qualité, et ce qu'ajoutent les autres modules
            out.append(dict(q, project=p["name"], pid=p["id"]))
    return out


def frame_action():
    me = M.current_user()
    frame = request.form.get("frame")
    if frame in FRAMES:
        db = M.get_db()
        db.execute("UPDATE users SET frame = ? WHERE id = ?", (frame, me["id"]))
        db.commit()
    return redirect(M.local_url(request.form.get("next") or request.referrer))


# --------------------------------------------------------------------------
# Barriere avant paiement
# --------------------------------------------------------------------------
def quality_gate(db, p, st, can_override=False):
    out = []
    for po in pours_of(db, p["id"]):
        if po["status"] == "ko":
            out.append(L("La résistance du béton de « %(e)s » est insuffisante (%(r)s MPa pour %(t)s exigés). Faites "
                         "une expertise (carottage) et enregistrez la décision avant tout nouveau paiement.",
                         e=po["element"], r=M.fmt_qty(po["r28"]), t=fck(po["concrete_class"])))
    if p["concrete_tests"] and is_concrete(st["name"]) and not any(poured_ok(po) for po in pours_of(db, p["id"], st["id"])):
        msg = L("Aucun coulage déclaré avec l'essai d'affaissement et %(n)s éprouvettes pour cette étape en béton.",
                n=MIN_SAMPLES)
        if can_override and not out:
            M.log(p["id"], L("Étape « %(name)s » validée sans essai du béton, sur décision du propriétaire", name=st["name"]),
                  db)
        else:
            out.append(msg)
    return out


# --------------------------------------------------------------------------
# Retenue de garantie et penalites
# --------------------------------------------------------------------------
def contract_total(db, p):
    total = p["montant_marche"] or db.execute("SELECT COALESCE(SUM(amount), 0) FROM steps WHERE project_id = ?",
                                              (p["id"],)).fetchone()[0]
    extra = db.execute("SELECT COALESCE(SUM(amount), 0) FROM change_orders WHERE project_id = ? AND status = 'acceptee'",
                       (p["id"],)).fetchone()[0]
    return (total or 0) + (extra or 0)


def contract_end(db, p):
    """Date de fin du contrat, prolongee des delais acceptes dans les avenants. None si inconnue."""
    end = None
    if p["contract_end"]:
        try:
            end = date.fromisoformat(p["contract_end"][:10])
        except ValueError:
            end = None
    if end is None:
        pred = M.project_prediction(p, M.project_stats(p["id"], db), db)
        end = pred["planned_end"] if pred else None
    if end is None:
        return None
    extra = db.execute("SELECT COALESCE(SUM(extra_days), 0) FROM change_orders WHERE project_id = ? AND status = 'acceptee'",
                       (p["id"],)).fetchone()[0]
    return end + timedelta(days=extra or 0)


def penalty_state(db, p, today=None):
    """Retard et penalites dues a ce jour."""
    today = today or datetime.now(timezone.utc).date()
    end = contract_end(db, p)
    total = contract_total(db, p)
    out = {"end": end, "days": 0, "due": 0, "cap": round(total * (p["penalty_cap_pct"] or 0) / 100), "total": total,
           "on": bool(p["penalty_permille"])}
    if not out["on"] or end is None:
        return out
    steps = db.execute("SELECT status, paid_at FROM steps WHERE project_id = ?", (p["id"],)).fetchall()
    if steps and all(s["status"] in ("paye", "versement") for s in steps):
        last = max((s["paid_at"] or "") for s in steps)
        if last:
            today = min(today, date.fromisoformat(last[:10]))
    out["days"] = max(0, (today - end).days)
    out["due"] = min(round(out["days"] * total * p["penalty_permille"] / 1000), out["cap"])
    return out


def apply_deductions(db, p, st):
    gross = st["amount"]
    retention = round(gross * (p["retention_pct"] or 0) / 100)
    already = db.execute("SELECT COALESCE(SUM(penalty), 0) FROM steps WHERE project_id = ? AND id != ? AND status IN "
                         "('versement', 'paye')", (p["id"], st["id"])).fetchone()[0]
    penalty = max(0, min(penalty_state(db, p)["due"] - (already or 0), gross - retention))
    db.execute("UPDATE steps SET retention = ?, penalty = ? WHERE id = ?", (retention, penalty, st["id"]))
    if retention or penalty:
        M.log(p["id"], L("« %(name)s » : retenue de garantie %(r)s FCFA, pénalités de retard %(pe)s FCFA", name=st["name"],
                         r=M.fcfa_txt(retention), pe=M.fcfa_txt(penalty)), db)
    return db.execute("SELECT * FROM steps WHERE id = ?", (st["id"],)).fetchone()


def guarantee_state(db, p):
    rows = db.execute("SELECT COALESCE(SUM(retention), 0), COALESCE(SUM(penalty), 0) FROM steps WHERE project_id = ? "
                      "AND status IN ('versement', 'paye')", (p["id"],)).fetchone()
    retained, deducted = rows[0] or 0, rows[1] or 0
    pen = penalty_state(db, p)
    left = max(0, pen["due"] - deducted)
    open_res = db.execute("SELECT COUNT(*) FROM reserves WHERE project_id = ? AND status != 'levee'", (p["id"],)).fetchone()[0]
    reasons = []
    if not p["reception_at"]:
        reasons.append(L("la réception n'est pas prononcée"))
    elif open_res and (datetime.now(timezone.utc) - datetime.fromisoformat(p["reception_at"])).days < WARRANTY_DAYS:
        reasons.append(L("%(n)s réserve(s) à lever", n=open_res))
    return {"retained": retained, "penalties_deducted": deducted, "penalties_left": left, "pen": pen,
            "releasable": max(0, retained - left), "open_reserves": open_res, "blocked": reasons,
            "released": bool(p["retention_released_at"]), "paid": bool(p["retention_paid_at"])}


def extra_payment_due(db, kind, ref_id):
    if kind != "garantie":
        return None
    p = db.execute("SELECT * FROM projects WHERE id = ?", (ref_id,)).fetchone()
    if not p or not p["retention_released_at"]:
        return None
    return dict(item=p, amount=p["retention_amount"] or 0, payee_id=p["chef_id"], label=L("Retenue de garantie rendue"),
                open=not p["retention_paid_at"] and p["pay_mode"] in ("suivi", "manuel"), done=bool(p["retention_paid_at"]),
                back=url_for("quality_hub", project_id=p["id"], _anchor="garanties"), project=p)


def extra_finalize(db, due):
    if due["kind"] == "garantie":
        db.execute("UPDATE projects SET retention_paid_at = ? WHERE id = ?", (M.now_iso(), due["ref_id"]))


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------
def save_doc(db, p, file, category, title):
    if not file or not file.filename:
        return None
    if M.ext_of(file.filename) not in M.DOC_EXT:
        return False
    import hashlib
    import secrets
    raw = file.read()
    name = f"{secrets.token_hex(12)}.{M.ext_of(file.filename)}"
    with open(os.path.join(M.DOC_DIR, name), "wb") as fh:
        fh.write(raw)
    return db.execute("INSERT INTO documents (project_id, user_id, category, title, filename, original_name, sha256, size, "
                      "is_public, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (p["id"], M.current_user()["id"], category, title[:150], name, file.filename[:150],
                       hashlib.sha256(raw).hexdigest(), len(raw), 0, M.now_iso())).lastrowid


def num(v, lo=None, hi=None):
    try:
        x = float(str(v).replace(",", ".").replace(" ", ""))
    except (TypeError, ValueError):
        return None
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        return None
    return x


def mark_checks(db, st, me_id, note):
    """Le controleur a valide le point d'arret : les controles ferraillage, coffrage et « avant betonnage » de
    l'etape passent conformes."""
    M.seed_checks(db, st["project_id"])
    for c in M.step_checks(db, st["id"]):
        n = M.MAT.plain(c["name"])
        if c["status"] != "conforme" and any(w in n for w in ("ferraill", "coffrage", "avant betonnage")):
            db.execute("UPDATE step_checks SET status = 'conforme', note = ?, checked_by = ?, checked_at = ? WHERE id = ?",
                       (note, me_id, M.now_iso(), c["id"]))


def set_essai(db, po, me_id):
    """Resultat a 28 jours confirme par le proprietaire ou le controleur : controle « essai beton » de l'etape."""
    for c in M.step_checks(db, po["step_id"]):
        if c["kind"] == "essai":
            db.execute("UPDATE step_checks SET status = ?, value = ?, note = ?, doc_id = COALESCE(?, doc_id), checked_by = ?, "
                       "checked_at = ? WHERE id = ?", ("conforme" if po["r28"] >= fck(po["concrete_class"]) else "non_conforme",
                                                       po["r28"], f"{po['element']} · {po['lab'] or ''}".strip(" ·"),
                                                       po["result_doc"], me_id, M.now_iso(), c["id"]))


REBAR_SHOTS = ("ensemble", "cales", "cadres", "recouvrement")


def rebar_review(db, p, st, proof_ids, user_id):
    """Le point d'arrêt et le contrôle qualité « ferraillage » ne font qu'un : les photos envoyées pour le feu vert
    sont analysées avec la grille du ferraillage (cales, espacements, recouvrements, propreté, coffrage)."""
    owner = db.execute("SELECT lang FROM users WHERE id = ?", (p["owner_id"],)).fetchone()
    rid = db.execute("INSERT INTO quality_reviews (project_id, step_id, ouvrage, label, lang, status, created_by, created_at) "
                     "VALUES (?,?,?,?,?,?,?,?)", (p["id"], st["id"], "ferraillage", None,
                                                  (owner["lang"] if owner and owner["lang"] else "fr"), "analyse", user_id,
                                                  M.now_iso())).lastrowid
    for shot, pid in zip(REBAR_SHOTS, proof_ids):
        db.execute("INSERT INTO quality_photos (review_id, proof_id, shot, created_at) VALUES (?,?,?,?)",
                   (rid, pid, shot, M.now_iso()))
    return rid


def review_info(db, rid):
    if not rid:
        return None
    r = db.execute("SELECT id, status, score, mode FROM quality_reviews WHERE id = ?", (rid,)).fetchone()
    if not r:
        return None
    issues = [x for x in M.q_open_issues(db, project_id=db.execute("SELECT project_id FROM quality_reviews WHERE id = ?",
                                                                     (rid,)).fetchone()[0]) if x["rid"] == rid]
    return {"id": r["id"], "status": r["status"], "score": r["score"], "issues": len(issues), "ai": r["mode"] == "ia",
            "labels": [M.q_label("ferraillage", x["point"], x["label"]) for x in issues][:3]}


def notify_ko(db, p, po):
    M.notify(p["id"], M.owners_of(p, db) + M.controllers_of(db, p) + ([p["chef_id"]] if p["chef_id"] else []),
             L("Béton non conforme"),
             L("« %(e)s » : %(r)s MPa à 28 jours pour %(t)s exigés (%(c)s). Les paiements sont suspendus jusqu'à "
               "l'expertise.", e=po["element"], r=M.fmt_qty(po["r28"]), t=fck(po["concrete_class"]), c=po["concrete_class"]),
             url_for("quality_hub", project_id=p["id"], _anchor="beton"), important=True, db=db)
    M.emit_event(db, p["id"], "anomalie", {"type": "beton_non_conforme", "element": po["element"], "r28": po["r28"]})


def beton_action(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "inspecteur", "admin", "intervenant"))
    db = M.get_db()
    me = M.current_user()
    role = g.project_role
    ctrl = is_controller(db, p, role)
    f = request.form
    action = f.get("action")
    back = redirect(request.form.get("next") or url_for("quality_hub", project_id=project_id, _anchor="beton"))
    owners = M.owners_of(p, db)
    if action == "demander":
        if role != "chef" and not ctrl:
            abort(403)
        st = M.get_step(project_id, int(f.get("step_id") or 0))
        element = f.get("element", "").strip()[:80] or st["name"]
        cls = f.get("concrete_class") if f.get("concrete_class") in CLASSES else DEFAULT_CLASS
        since = (datetime.now(timezone.utc) - timedelta(hours=HOLD_PROOF_HOURS)).isoformat()
        shots = [r[0] for r in db.execute("SELECT id FROM proofs WHERE step_id = ? AND ok = 1 AND kind = 'photo' AND "
                                          "created_at >= ? ORDER BY id DESC LIMIT 4", (st["id"], since)).fetchall()]
        if not shots:
            flash(_("Envoyez d'abord des photos du ferraillage et du coffrage (preuves de l'étape, prises sur place)."), "error")
            return back
        db.execute("INSERT INTO pours (project_id, step_id, element, concrete_class, status, hold_proofs, created_by, "
                   "created_at) VALUES (?,?,?,?,?,?,?,?)", (project_id, st["id"], element, cls, "arret", json.dumps(shots),
                                                             me["id"], M.now_iso()))
        pour_id = db.execute("SELECT id FROM pours WHERE project_id = ? ORDER BY id DESC LIMIT 1", (project_id,)).fetchone()[0]
        rid = rebar_review(db, p, st, shots, me["id"])
        db.execute("UPDATE pours SET review_id = ? WHERE id = ?", (rid, pour_id))
        db.commit()
        M.run_async(M.run_quality_analysis, rid, M.q_ai_allowed(db, p))
        who = M.controllers_of(db, p) or owners
        M.notify(project_id, who, L("Point d'arrêt : ferraillage à valider"),
                 L("« %(e)s » : le chef demande la validation du ferraillage et du coffrage avant de couler le béton.",
                   e=element), url_for("quality_hub", project_id=project_id, _anchor="beton"), important=True, db=db)
        M.log(project_id, L("Point d'arrêt demandé avant le coulage de « %(e)s »", e=element), db, me["id"])
        db.commit()
        flash(_("Demande envoyée. Ne coulez pas avant la validation du ferraillage."), "ok")
        return back
    po = db.execute("SELECT * FROM pours WHERE id = ? AND project_id = ?", (int(f.get("pour_id") or 0), project_id)).fetchone()
    if not po:
        abort(404)
    st = M.get_step(project_id, po["step_id"])
    if action in ("valider_arret", "refuser_arret"):
        controllers = M.controllers_of(db, p)
        remote = not ctrl
        if not ctrl and not (role == "owner" and not controllers):
            flash(_("Le contrôleur du chantier valide le ferraillage."), "error")
            return back
        if po["status"] not in ("arret", "refuse"):
            return back
        note = f.get("note", "").strip()[:300]
        if action == "refuser_arret" and not note:
            flash(_("Dites ce qu'il faut reprendre sur le ferraillage."), "error")
            return back
        seen = [k for k, *_r in REBAR_CHECKS if f.get(f"vu_{k}")]
        if action == "valider_arret" and remote and len(seen) < len(REBAR_CHECKS):
            flash(_("Cochez chaque point vérifié sur les photos. S'il en manque un, choisissez « À reprendre »."), "error")
            return back
        if action == "valider_arret" and remote and not note:
            note = _("Vu sur les photos : cales, espacements, ligatures, coffrage")
        status = "pret" if action == "valider_arret" else "refuse"
        db.execute("UPDATE pours SET status = ?, hold_by = ?, hold_at = ?, hold_remote = ?, hold_note = ? WHERE id = ?",
                   (status, me["id"], M.now_iso(), 1 if remote else 0, note or None, po["id"]))
        if status == "pret" and not remote:
            mark_checks(db, st, me["id"], _("Point d'arrêt validé avant coulage") + (f" : {note}" if note else ""))
        M.notify(project_id, [p["chef_id"]] if p["chef_id"] else [],
                 L("Ferraillage validé : vous pouvez couler") if status == "pret" else L("Ferraillage à reprendre"),
                 L("« %(e)s » : %(n)s", e=po["element"], n=note or _("validé.")),
                 url_for("quality_hub", project_id=project_id, _anchor="beton"), important=True, db=db)
        M.log(project_id, (L("Ferraillage de « %(e)s » validé avant coulage", e=po["element"]) if status == "pret" else
                           L("Ferraillage de « %(e)s » à reprendre : %(n)s", e=po["element"], n=note))
              + (L(" (à distance, sur photos)") if remote and status == "pret" else ""), db, me["id"])
        db.commit()
        flash(_("Point d'arrêt validé.") if status == "pret" else _("Le chef est prévenu."), "ok")
        return back
    if action == "coulage":
        if role != "chef" and not ctrl:
            abort(403)
        if po["poured_at"]:
            return back
        slump, samples = num(f.get("slump_mm"), 0, 300), num(f.get("samples"), 0, 60)
        if slump is None or samples is None:
            flash(_("Indiquez l'affaissement mesuré au cône (en mm) et le nombre d'éprouvettes prélevées."), "error")
            return back
        without = 0 if po["status"] == "pret" else 1
        db.execute("UPDATE pours SET poured_at = ?, slump_mm = ?, samples = ?, lab = ?, pour_by = ?, status = 'coule', "
                   "without_hold = ? WHERE id = ?", (M.now_iso(), int(slump), int(samples), f.get("lab", "").strip()[:80] or None,
                                                     me["id"], without, po["id"]))
        po = dict(db.execute("SELECT * FROM pours WHERE id = ?", (po["id"],)).fetchone())
        flags = [M.I18N.render(t) for _s, t in pour_flags(po)]
        M.notify(project_id, owners + M.controllers_of(db, p),
                 L("Coulé sans validation du ferraillage") if without else L("Béton coulé"),
                 L("« %(e)s » : affaissement %(s)s mm, %(n)s éprouvette(s).", e=po["element"], s=int(slump), n=int(samples))
                 + (" " + " ".join(flags) if flags else ""), url_for("quality_hub", project_id=project_id, _anchor="beton"),
                 important=bool(without or flags), db=db)
        M.log(project_id, L("Coulage de « %(e)s » : affaissement %(s)s mm, %(n)s éprouvette(s)", e=po["element"],
                            s=int(slump), n=int(samples)) + (L(", sans validation du ferraillage") if without else ""),
              db, me["id"])
        db.commit()
        flash(_("Coulage enregistré. Envoyez les éprouvettes au laboratoire.") if not without else
              _("Coulage enregistré, mais sans validation du ferraillage : le propriétaire est prévenu."), "ok" if not without else "error")
        return back
    if action == "resultat":
        if role not in ("owner", "chef") and not ctrl:
            abort(403)
        if not po["poured_at"]:
            return back
        r7, r28 = num(f.get("r7"), 1, 120), num(f.get("r28"), 1, 120)
        if r7 is None and r28 is None:
            flash(_("Indiquez au moins une résistance (en MPa)."), "error")
            return back
        doc = save_doc(db, p, request.files.get("file"), "Essai béton", f"{po['element']} – {_('essai béton')}")
        if doc is False:
            flash(_("Choisissez un fichier (PDF, Word, Excel, image, DWG, ZIP)."), "error")
            return back
        if r28 is not None and not doc and not po["result_doc"]:
            flash(_("Joignez le procès-verbal du laboratoire pour le résultat à 28 jours."), "error")
            return back
        from_chef = 1 if role == "chef" and not ctrl else 0
        r7 = r7 if r7 is not None else po["r7"]
        r28 = r28 if r28 is not None else po["r28"]
        status = po["status"]
        if r28 is not None and not from_chef:
            status = "ok" if r28 >= fck(po["concrete_class"]) else "ko"
        db.execute("UPDATE pours SET r7 = ?, r28 = ?, result_doc = COALESCE(?, result_doc), result_by = ?, result_at = ?, "
                   "result_from_chef = ?, status = ? WHERE id = ?", (r7, r28, doc or None, me["id"], M.now_iso(), from_chef,
                                                                     status, po["id"]))
        po = dict(db.execute("SELECT * FROM pours WHERE id = ?", (po["id"],)).fetchone())
        if r28 is not None and not from_chef:
            set_essai(db, po, me["id"])
        if status == "ko":
            notify_ko(db, p, po)
        elif from_chef and r28 is not None:
            M.notify(project_id, owners + M.controllers_of(db, p), L("Résultat du laboratoire à confirmer"),
                     L("« %(e)s » : l'entreprise indique %(r)s MPa à 28 jours. Vérifiez le procès-verbal et confirmez.",
                       e=po["element"], r=M.fmt_qty(r28)), url_for("quality_hub", project_id=project_id, _anchor="beton"),
                     important=True, db=db)
        M.log(project_id, L("Essai béton de « %(e)s » : %(v)s", e=po["element"],
                            v=" · ".join(x for x in ((f"7 j {M.fmt_qty(r7)} MPa" if r7 is not None else ""),
                                                     (f"28 j {M.fmt_qty(r28)} MPa" if r28 is not None else "")) if x)),
              db, me["id"])
        db.commit()
        flash(_("Résultat enregistré.") if status != "ko" else _("Résistance insuffisante : paiements suspendus jusqu'à l'expertise."),
              "ok" if status != "ko" else "error")
        return back
    if action == "confirmer_resultat":
        if role != "owner" and not ctrl:
            abort(403)
        if po["r28"] is None or not po["result_from_chef"]:
            return back
        status = "ok" if po["r28"] >= fck(po["concrete_class"]) else "ko"
        db.execute("UPDATE pours SET result_from_chef = 0, status = ?, result_by = ? WHERE id = ?", (status, me["id"], po["id"]))
        set_essai(db, dict(po) | {"status": status}, me["id"])
        if status == "ko":
            notify_ko(db, p, po)
        db.commit()
        flash(_("Résultat confirmé."), "ok")
        return back
    if action == "traiter":
        if role != "owner" and not ctrl:
            abort(403)
        note = f.get("note", "").strip()[:500]
        if po["status"] != "ko" or not note:
            flash(_("Décrivez la décision de l'expertise (carottage, renforcement, démolition…)."), "error")
            return back
        doc = save_doc(db, p, request.files.get("file"), "Essai béton", f"{po['element']} – {_('expertise')}")
        db.execute("UPDATE pours SET status = 'ko_traite', treat_note = ?, treat_doc = ?, treat_by = ?, treat_at = ? WHERE id = ?",
                   (note, doc or None, me["id"], M.now_iso(), po["id"]))
        M.log(project_id, L("Béton de « %(e)s » : expertise enregistrée (%(n)s)", e=po["element"], n=note), db, me["id"])
        db.commit()
        flash(_("Décision enregistrée : les paiements peuvent reprendre."), "ok")
        return back
    abort(400)


def reserves_action(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "inspecteur", "admin", "intervenant"))
    db = M.get_db()
    me = M.current_user()
    role = g.project_role
    ctrl = is_controller(db, p, role)
    f = request.form
    action = f.get("action")
    back = redirect(url_for("quality_hub", project_id=project_id, _anchor="reception"))
    owners = M.owners_of(p, db)
    chef = [p["chef_id"]] if p["chef_id"] else []
    if action == "ajouter":
        if role != "owner" and not ctrl:
            abort(403)
        desc = f.get("description", "").strip()[:400]
        if not desc:
            flash(_("Décrivez le défaut à reprendre."), "error")
            return back
        due = f.get("due_date", "").strip()[:10] or None
        db.execute("INSERT INTO reserves (project_id, place, description, severity, due_date, created_by, created_at) "
                   "VALUES (?,?,?,?,?,?,?)", (project_id, f.get("place", "").strip()[:80] or None, desc,
                                              "majeure" if f.get("severity") == "majeure" else "mineure", due, me["id"], M.now_iso()))
        M.notify(project_id, chef, L("Réserve à lever"), L("« %(d)s »", d=desc)
                 + (L(" avant le %(d)s.", d=M.format_d(due)) if due else ""),
                 url_for("quality_hub", project_id=project_id, _anchor="reception"), important=True, db=db)
        db.commit()
        flash(_("Réserve ajoutée. Le chef est prévenu."), "ok")
        return back
    if action == "reception":
        if role != "owner" and not ctrl:
            abort(403)
        if p["reception_at"]:
            return back
        if not reception_ready(db, p):
            flash(_("La réception se prononce à la dernière étape du chantier."), "error")
            return back
        db.execute("UPDATE projects SET reception_at = ?, reception_by = ? WHERE id = ?", (M.now_iso(), me["id"], project_id))
        n = db.execute("SELECT COUNT(*) FROM reserves WHERE project_id = ? AND status != 'levee'", (project_id,)).fetchone()[0]
        if not n:
            db.execute("UPDATE projects SET reserves_lifted_at = ? WHERE id = ?", (M.now_iso(), project_id))
        M.log(project_id, L("Réception des travaux prononcée") + (L(" avec %(n)s réserve(s)", n=n) if n else L(" sans réserve")),
              db, me["id"])
        M.notify(project_id, chef + owners, L("Réception prononcée"),
                 (L("%(n)s réserve(s) à lever.", n=n) if n else L("Sans réserve.")),
                 url_for("quality_hub", project_id=project_id, _anchor="reception"), important=True, db=db)
        M.emit_event(db, project_id, "reception", {"reserves": n})
        db.commit()
        flash(_("Réception prononcée."), "ok")
        return back
    r = db.execute("SELECT * FROM reserves WHERE id = ? AND project_id = ?", (int(f.get("reserve_id") or 0), project_id)).fetchone()
    if not r:
        abort(404)
    if action == "lever":
        if role != "chef" and not ctrl:
            abort(403)
        doc = save_doc(db, p, request.files.get("photo"), "Réception", f"{_('Levée de réserve')} – {r['description'][:80]}")
        if not doc:
            flash(_("Ajoutez une photo de la reprise."), "error")
            return back
        db.execute("UPDATE reserves SET status = 'a_verifier', lift_doc = ?, lift_note = ?, lifted_by = ?, lifted_at = ?, "
                   "refuse_note = NULL WHERE id = ?", (doc, f.get("note", "").strip()[:300] or None, me["id"], M.now_iso(), r["id"]))
        M.notify(project_id, owners + M.controllers_of(db, p), L("Réserve levée, à vérifier"), L("« %(d)s »", d=r["description"]),
                 url_for("quality_hub", project_id=project_id, _anchor="reception"), important=True, db=db)
        db.commit()
        flash(_("Levée envoyée. Le propriétaire va la vérifier."), "ok")
        return back
    if action in ("confirmer", "rouvrir"):
        if role != "owner" and not ctrl:
            abort(403)
        if action == "confirmer":
            db.execute("UPDATE reserves SET status = 'levee', confirmed_by = ?, confirmed_at = ? WHERE id = ?",
                       (me["id"], M.now_iso(), r["id"]))
        else:
            note = f.get("note", "").strip()[:300]
            if not note:
                flash(_("Dites ce qui ne va pas encore."), "error")
                return back
            db.execute("UPDATE reserves SET status = 'ouverte', refuse_note = ? WHERE id = ?", (note, r["id"]))
            M.notify(project_id, chef, L("Réserve non levée"), L("« %(d)s » : %(n)s", d=r["description"], n=note),
                     url_for("quality_hub", project_id=project_id, _anchor="reception"), important=True, db=db)
        left = db.execute("SELECT COUNT(*) FROM reserves WHERE project_id = ? AND status != 'levee'", (project_id,)).fetchone()[0]
        if not left and p["reception_at"] and not p["reserves_lifted_at"]:
            db.execute("UPDATE projects SET reserves_lifted_at = ? WHERE id = ?", (M.now_iso(), project_id))
            M.log(project_id, L("Toutes les réserves sont levées"), db, me["id"])
            M.notify(project_id, owners + chef, L("Réserves levées"),
                     L("Toutes les réserves sont levées : la retenue de garantie peut être rendue."),
                     url_for("quality_hub", project_id=project_id, _anchor="garanties"), important=True, db=db)
        db.commit()
        flash(_("Réserve levée.") if action == "confirmer" else _("Réserve rouverte. Le chef est prévenu."), "ok")
        return back
    abort(400)


def guarantees_action(project_id):
    p = M.load_project(project_id, roles=("owner",))
    db = M.get_db()
    me = M.current_user()
    f = request.form
    back = redirect(url_for("quality_hub", project_id=project_id, _anchor="garanties"))
    if me["id"] != p["owner_id"]:
        flash(_("Seul le propriétaire principal règle les garanties du contrat."), "error")
        return back
    if f.get("action") == "regler":
        ret, pen, cap = num(f.get("retention_pct"), 0, 10), num(f.get("penalty_permille"), 0, 10), num(f.get("penalty_cap_pct"), 0, 20)
        end = f.get("contract_end", "").strip()[:10] or None
        if ret is None or pen is None or cap is None:
            flash(_("Retenue de 0 à 10 %, pénalité de 0 à 10 ‰ par jour, plafond de 0 à 20 %."), "error")
            return back
        if end:
            try:
                date.fromisoformat(end)
            except ValueError:
                flash(_("Date de fin du contrat invalide."), "error")
                return back
        db.execute("UPDATE projects SET retention_pct = ?, penalty_permille = ?, penalty_cap_pct = ?, contract_end = ? WHERE id = ?",
                   (ret, pen, cap, end, project_id))
        M.log(project_id, L("Garanties du contrat : retenue %(r)s %%, pénalité %(p)s ‰ par jour de retard (plafond %(c)s %%)",
                            r=M.fmt_qty(ret), p=M.fmt_qty(pen), c=M.fmt_qty(cap)), db, me["id"])
        M.notify(project_id, [p["chef_id"]] if p["chef_id"] else [], L("Garanties du contrat"),
                 L("Retenue de garantie %(r)s %% sur chaque paiement ; pénalité de retard %(p)s ‰ par jour après le %(d)s.",
                   r=M.fmt_qty(ret), p=M.fmt_qty(pen), d=M.format_d(end) if end else _("la fin prévue")),
                 url_for("quality_hub", project_id=project_id, _anchor="garanties"), db=db)
        db.commit()
        flash(_("Garanties enregistrées. Elles s'appliquent aux prochains paiements."), "ok")
        return back
    if f.get("action") == "essais":
        on = 1 if f.get("on") == "1" else 0
        db.execute("UPDATE projects SET concrete_tests = ? WHERE id = ?", (on, project_id))
        M.log(project_id, L("Essais du béton exigés avant de payer") if on else
              L("Essais du béton plus exigés avant de payer, sur décision du propriétaire"), db, me["id"])
        db.commit()
        flash(_("Réglage enregistré."), "ok")
        return redirect(url_for("quality_hub", project_id=project_id, _anchor="beton"))
    if f.get("action") == "liberer":
        gs = guarantee_state(db, p)
        if gs["released"] or gs["blocked"] or not gs["retained"]:
            flash(_("La retenue ne peut pas encore être rendue : %(v)s.", v=", ".join(M.I18N.render(x) for x in gs["blocked"])
                    or _("rien n'a été retenu")), "error")
            return back
        amount = gs["releasable"]
        chef = db.execute("SELECT * FROM users WHERE id = ?", (p["chef_id"],)).fetchone() if p["chef_id"] else None
        if p["pay_mode"] == "sequestre" and amount and (M.escrow(project_id)["balance"] < amount or not chef or not chef["phone"]):
            flash(_("Séquestre insuffisant ou numéro Mobile Money du chef manquant."), "error")
            return back
        db.execute("UPDATE projects SET retention_released_at = ?, retention_amount = ? WHERE id = ?", (M.now_iso(), amount, project_id))
        M.log(project_id, L("Retenue de garantie rendue : %(a)s FCFA", a=M.fcfa_txt(amount))
              + (L(" (après déduction de %(v)s FCFA de pénalités)", v=M.fcfa_txt(gs["penalties_left"])) if gs["penalties_left"] else ""),
              db, me["id"])
        if p["pay_mode"] == "manuel" or not amount:
            db.execute("UPDATE projects SET retention_paid_at = ? WHERE id = ?", (M.now_iso(), project_id))
        elif p["pay_mode"] == "sequestre":
            prov = M.PAY.get_provider()
            ref = M.tx_ref(project_id)
            try:
                r = prov.payout(ref, amount, chef["phone"], chef["name"], "")
            except Exception as e:
                r = {"status": "echoue", "error": str(e)[:200]}
            db.execute("INSERT INTO transactions (project_id, step_id, user_id, kind, amount, provider, ref, provider_ref, status, "
                       "error, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (project_id, None, me["id"], "versement", amount, prov.name, ref, r.get("provider_ref"), r["status"],
                        r.get("error"), M.now_iso(), M.now_iso()))
            if r["status"] == "echoue":
                db.execute("UPDATE projects SET retention_released_at = NULL, retention_amount = NULL WHERE id = ?", (project_id,))
                db.commit()
                flash(_("Le versement a échoué : ") + (r.get("error") or ""), "error")
                return back
            if r["status"] == "reussi":
                db.execute("UPDATE projects SET retention_paid_at = ? WHERE id = ?", (M.now_iso(), project_id))
        else:
            due = M.payment_due(db, "garantie", project_id)
            M.pay_open_notify(db, db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone(), due, me["id"])
        M.notify(project_id, [p["chef_id"]] if p["chef_id"] else [], L("Retenue de garantie rendue"),
                 L("%(a)s FCFA vous sont rendus.", a=M.fcfa_txt(amount)),
                 url_for("quality_hub", project_id=project_id, _anchor="garanties"), important=True, db=db)
        db.commit()
        flash(_("Retenue de garantie rendue : %(a)s FCFA.", a=M.fcfa_txt(amount)), "ok")
        if p["pay_mode"] == "suivi" and amount:
            return redirect(url_for("pay_order", kind="garantie", ref_id=project_id))
        return back
    abort(400)


def decorate(po):
    """Ce qu'il faut pour afficher un coulage, en Standard comme en Expert."""
    po["flags"] = pour_flags(po)
    po["shots"] = json.loads(po["hold_proofs"] or "[]")
    po["fck"] = fck(po["concrete_class"])
    po["result_due"] = ((datetime.fromisoformat(po["poured_at"]) + timedelta(days=28)).isoformat()
                        if po["poured_at"] else None)
    po["slump_state"] = (None if po["slump_mm"] is None else "haut" if po["slump_mm"] > SLUMP_HIGH else
                         "bas" if po["slump_mm"] < SLUMP_LOW else "ok")
    po["r7_ok"] = po["r7"] is not None and po["r7"] >= R7_RATIO * po["fck"]
    # jauge : 100 % = 1,4 fois la résistance exigée ; le trait marque l'exigence
    ref = po["r28"] if po["r28"] is not None else po["r7"]
    po["gauge"] = None if ref is None else min(100, round(ref * 100 / (po["fck"] * 1.4)))
    po["gauge_mark"] = round(100 / 1.4)
    return po


def hub_context(db, p, role):
    pours = pours_of(db, p["id"])
    for po in pours:
        decorate(po)
        po["review"] = review_info(db, po.get("review_id"))
    reserves = db.execute("SELECT r.*, u.name AS lifter FROM reserves r LEFT JOIN users u ON u.id = r.lifted_by "
                          "WHERE r.project_id = ? ORDER BY (r.status = 'levee'), r.id", (p["id"],)).fetchall()
    steps = db.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (p["id"],)).fetchall()
    return {"pours": pours, "reserves": reserves, "gs": guarantee_state(db, p),
            "concrete_steps": [s for s in steps if is_concrete(s["name"]) and s["status"] in ("en_cours", "attente", "declare")],
            "ctrl": is_controller(db, p, role), "controllers": M.controllers_of(db, p), "CLASSES": CLASSES,
            "MIN_SAMPLES": MIN_SAMPLES, "POUR_STATUS": M.tr(POUR_STATUS), "RESERVE_STATUS": M.tr(RESERVE_STATUS),
            "SEVERITY": M.tr(SEVERITY), "RETENTION_DEFAULT": RETENTION_DEFAULT, "SLUMP_LOW": SLUMP_LOW,
            "SLUMP_HIGH": SLUMP_HIGH, "todo": quality_todo(db, p, M.current_user()), "ready": reception_ready(db, p),
            "REBAR_CHECKS": [(k, M.I18N.render(t), M.I18N.render(h)) for k, t, h in REBAR_CHECKS], "R7_RATIO": R7_RATIO}


def quality_hub(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "inspecteur", "admin", "intervenant"))
    db = M.get_db()
    role = g.project_role
    return render_template("qualite.html", p=p, role=role, is_main_owner=M.current_user()["id"] == p["owner_id"],
                           **hub_context(db, p, role))


def step_quality(p, st):
    """Pour la page d'une etape : coulages, motifs de blocage, deductions prevues."""
    db = M.get_db()
    pours = pours_of(db, p["id"], st["id"])
    for po in pours:
        decorate(po)
    gate = quality_gate(db, p, st) if st["status"] in ("en_cours", "declare") else []
    gross = st["amount"]
    if st["status"] in ("versement", "paye"):
        ret, pen = st["retention"] or 0, st["penalty"] or 0
    else:
        ret = round(gross * (p["retention_pct"] or 0) / 100)
        already = db.execute("SELECT COALESCE(SUM(penalty), 0) FROM steps WHERE project_id = ? AND id != ? AND status IN "
                             "('versement', 'paye')", (p["id"], st["id"])).fetchone()[0]
        pen = max(0, min(penalty_state(db, p)["due"] - (already or 0), gross - ret))
    ko = any(po["status"] == "ko" for po in pours_of(db, p["id"]))
    return {"concrete": is_concrete(st["name"]), "pours": pours, "gate": [M.I18N.render(x) for x in gate],
            "overridable": bool(gate) and not ko,
            "retention": ret, "penalty": pen, "net": gross - ret - pen, "POUR_STATUS": M.tr(POUR_STATUS)}


def init(module):
    global M
    M = module
    app = M.app
    M.SCHEMA += SCHEMA
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    M.quality_gate = quality_gate
    M.quality_todo = quality_todo
    orig_create = M.create_project

    def create_project(db, *a, **kw):
        """Nouveaux chantiers : essais du beton exiges avant de payer une etape en beton (reglable)."""
        pid = orig_create(db, *a, **kw)
        db.execute("UPDATE projects SET concrete_tests = 1 WHERE id = ?", (pid,))
        return pid
    M.create_project = create_project
    M.apply_deductions = apply_deductions
    M.extra_payment_due = extra_payment_due
    M.extra_finalize = extra_finalize
    lr = M.login_required
    app.add_url_rule("/chantiers/<int:project_id>/beton-reception", "quality_hub", lr(quality_hub))
    app.add_url_rule("/chantiers/<int:project_id>/beton-reception/beton", "pour_action", lr(beton_action), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/beton-reception/reserves", "reserve_action", lr(reserves_action), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/beton-reception/garanties", "guarantee_action", lr(guarantees_action),
                     methods=["POST"])
    app.add_url_rule("/compte/cadre", "set_frame", lr(frame_action), methods=["POST"])
    app.jinja_env.globals.update(step_quality=step_quality, guarantee_ctx=lambda p: guarantee_state(M.get_db(), p),
                                 quality_inbox=quality_inbox, ui_frame=lambda: frame_of(M.current_user()),
                                 quality_suggestions=quality_suggestions, can_start_quality=lambda: M.q_starter(g.get("project_role")))
