"""Avance de démarrage par étape : le chef reçoit une part de l'étape avant les travaux, et doit la justifier.

Un module à part, branché sur l'application par init(module) à la fin de app.py (comme qualite.py).

Sur le terrain, le chef a besoin d'argent avant de commencer (ciment, fer, ouvriers payés à la semaine). C'est aussi là
que se perd l'argent de la diaspora. Les règles :
- le propriétaire fixe un pourcentage par chantier (30 % par défaut, de 0 à 50 ; 0 = pas d'avance) ;
- le chef demande l'avance quand l'étape est en cours, au plus ce pourcentage du montant de l'étape ;
- pas de nouvelle avance tant que la précédente n'est pas justifiée, ni si l'étape d'avant n'est pas validée ;
- le propriétaire verse (hors de ChantierVrai, référence notée) ou refuse avec un motif ;
- le chef justifie : factures, photos de livraison, ouvriers payés (montant par ligne, pièce jointe) ;
- l'avance est déduite du paiement de l'étape à la validation (bon à payer, séquestre, paiement simple) ;
- alerte au propriétaire si l'avance est versée et qu'aucune photo vérifiée n'arrive pendant 7 jours.
"""
import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone

from flask import abort, flash, g, has_request_context, redirect, request, url_for

from services.i18n import L, _

M = None

DEFAULT_PCT = 30     # % du montant de l'étape, réglable par chantier
MAX_PCT = 50         # au-delà, plus une avance : un paiement d'avance du chantier entier
STALL_DAYS = 7       # avance versée sans photo vérifiée depuis : alerte
STATUS = {"demandee": L("Demandée"), "refusee": L("Refusée"), "versee": L("Versée, à justifier"), "justifiee": L("Justifiée")}
KINDS = {"materiaux": L("Matériaux"), "ouvriers": L("Ouvriers payés"), "transport": L("Transport, location"), "autre": L("Autre")}

SCHEMA = """
CREATE TABLE IF NOT EXISTS step_advances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    step_id INTEGER NOT NULL REFERENCES steps(id) ON DELETE CASCADE,
    amount INTEGER NOT NULL,
    pct REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'demandee',
    note TEXT,
    decision_note TEXT,
    pay_ref TEXT,
    requested_by INTEGER NOT NULL REFERENCES users(id),
    requested_at TEXT NOT NULL,
    decided_by INTEGER REFERENCES users(id),
    decided_at TEXT,
    paid_at TEXT,
    justified_at TEXT,
    justified_by_owner INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS advance_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    advance_id INTEGER NOT NULL REFERENCES step_advances(id) ON DELETE CASCADE,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    amount INTEGER NOT NULL,
    doc_id INTEGER,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_advances_step ON step_advances(step_id);
"""
MIGRATIONS = {
    "projects": [("advance_pct", f"REAL NOT NULL DEFAULT {DEFAULT_PCT}")],
    "steps": [("advance", "INTEGER NOT NULL DEFAULT 0")],
}


def _now():
    return M.now_iso()


def pct_of(p):
    v = p["advance_pct"] if "advance_pct" in p.keys() and p["advance_pct"] is not None else DEFAULT_PCT
    return max(0, min(MAX_PCT, v))


def justified(db, adv_id):
    return db.execute("SELECT COALESCE(SUM(amount), 0) FROM advance_lines WHERE advance_id = ?", (adv_id,)).fetchone()[0] or 0


def current(db, step_id):
    """L'avance de l'étape (la dernière qui n'a pas été refusée), ou la dernière refusée s'il n'y en a pas d'autre."""
    return (db.execute("SELECT * FROM step_advances WHERE step_id = ? AND status != 'refusee' ORDER BY id DESC LIMIT 1", (step_id,)).fetchone()
            or db.execute("SELECT * FROM step_advances WHERE step_id = ? ORDER BY id DESC LIMIT 1", (step_id,)).fetchone())


def blockers(db, p, st):
    """Pourquoi le chef ne peut pas demander d'avance sur cette étape (liste vide : il peut)."""
    out = []
    if pct_of(p) <= 0:
        out.append(_("Le propriétaire n'accorde pas d'avance sur ce chantier."))
    if st["status"] != "en_cours":
        out.append(_("L'avance se demande quand l'étape est en cours."))
    cur = db.execute("SELECT 1 FROM step_advances WHERE step_id = ? AND status != 'refusee'", (st["id"],)).fetchone()
    if cur:
        out.append(_("Une avance a déjà été demandée pour cette étape."))
    open_ = db.execute("SELECT a.amount, s.name FROM step_advances a JOIN steps s ON s.id = a.step_id WHERE a.project_id = ? "
                       "AND a.status = 'versee' AND a.step_id != ?", (p["id"], st["id"])).fetchone()
    if open_:
        out.append(_("L'avance de « %(s)s » n'est pas encore justifiée : justifiez-la d'abord.", s=open_["name"]))
    prev = db.execute("SELECT name, status FROM steps WHERE project_id = ? AND position < ? ORDER BY position DESC LIMIT 1",
                      (p["id"], st["position"])).fetchone()
    if prev and prev["status"] not in ("versement", "paye", "valide"):
        out.append(_("L'étape précédente « %(s)s » n'est pas encore validée.", s=prev["name"]))
    return out


def advance_ctx(p, st):
    """Ce que montre le bloc « Avance de démarrage » de la page d'une étape."""
    db = M.get_db()
    me = M.current_user()
    role = g.get("project_role")
    a = current(db, st["id"])
    lines = []
    if a:
        lines = [dict(r) for r in db.execute("SELECT * FROM advance_lines WHERE advance_id = ? ORDER BY id", (a["id"],))]
    pct = pct_of(p)
    is_chef = role == "chef" and me and me["id"] == p["chef_id"]
    is_owner = role == "owner" and g.get("member_role") not in ("lecteur",)
    blk = blockers(db, p, st) if is_chef else []
    done = justified(db, a["id"]) if a else 0
    return {
        "pct": pct, "max": int(st["amount"] * pct / 100) // 1000 * 1000, "a": dict(a) if a else None, "lines": lines,
        "justified": done, "left": max(0, (a["amount"] if a else 0) - done),
        "jpct": min(100, round(100 * done / a["amount"])) if a and a["amount"] else 0,
        "can_request": is_chef and not blk, "blockers": blk, "is_chef": is_chef,
        "can_decide": is_owner and a is not None and a["status"] == "demandee",
        "can_justify": is_chef and a is not None and a["status"] == "versee",
        "can_accept_proofs": is_owner and a is not None and a["status"] == "versee",
        "show": pct > 0 or a is not None, "STATUS": M.tr(STATUS), "KINDS": M.tr(KINDS),
    }


def step_url(p, st):
    return url_for("step_page", project_id=p["id"], step_id=st["id"]) + "#avance"


def save_doc(db, p, me, file, title):
    if not file or not file.filename:
        return None
    if M.ext_of(file.filename) not in M.DOC_EXT:
        return False
    raw = file.read()
    name = f"{secrets.token_hex(12)}.{M.ext_of(file.filename)}"
    with open(os.path.join(M.DOC_DIR, name), "wb") as fh:
        fh.write(raw)
    return db.execute("INSERT INTO documents (project_id, user_id, category, title, filename, original_name, sha256, size, is_public, "
                      "created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (p["id"], me["id"], "Avance", title[:150], name, file.filename[:150], hashlib.sha256(raw).hexdigest(), len(raw), 0,
                       _now())).lastrowid


def maybe_justified(db, p, a, me):
    if a["status"] == "versee" and justified(db, a["id"]) >= a["amount"]:
        db.execute("UPDATE step_advances SET status = 'justifiee', justified_at = ? WHERE id = ?", (_now(), a["id"]))
        st = M.get_step(p["id"], a["step_id"])
        M.log(p["id"], L("Avance de « %(s)s » entièrement justifiée", s=st["name"]), db, me["id"])
        M.notify(p["id"], M.owners_of(p, db), L("Avance justifiée"),
                 L("« %(s)s » : le chef a justifié les %(a)s FCFA d'avance.", s=st["name"], a=M.fcfa_txt(a["amount"])), step_url(p, st), db=db)
        return True
    return False


def advance_action(project_id, step_id):
    p = M.load_project(project_id, roles=("owner", "chef"))
    db = M.get_db()
    me = M.current_user()
    role = g.project_role
    st = M.get_step(project_id, step_id)
    if not st:
        abort(404)
    f = request.form
    action = f.get("action")
    back = redirect(step_url(p, st))
    a = current(db, step_id)
    if action == "demander":
        if role != "chef" or me["id"] != p["chef_id"]:
            abort(403)
        blk = blockers(db, p, st)
        if blk:
            flash(blk[0], "error")
            return back
        pct = pct_of(p)
        top = int(st["amount"] * pct / 100)
        amount = M.to_int(f.get("amount"), top)
        if not 0 < amount <= top:
            flash(_("L'avance va de 1 à %(m)s FCFA (%(p)s %% de l'étape).", m=M.fcfa_txt(top), p=M.fmt_qty(pct)), "error")
            return back
        note = f.get("note", "").strip()[:500]
        if not note:
            flash(_("Dites à quoi servira l'avance (ex. 40 sacs de ciment, fer de 10, ouvriers de la semaine)."), "error")
            return back
        db.execute("INSERT INTO step_advances (project_id, step_id, amount, pct, status, note, requested_by, requested_at) "
                   "VALUES (?,?,?,?,?,?,?,?)", (project_id, step_id, amount, round(100 * amount / st["amount"], 1), "demandee", note,
                                                me["id"], _now()))
        M.log(project_id, L("Avance de démarrage demandée pour « %(s)s » : %(a)s FCFA", s=st["name"], a=M.fcfa_txt(amount)), db, me["id"])
        M.notify(project_id, M.owners_of(p, db), L("Avance de démarrage demandée"),
                 L("« %(s)s » : %(a)s FCFA avant les travaux. %(n)s", s=st["name"], a=M.fcfa_txt(amount), n=note), step_url(p, st),
                 important=True, db=db)
        db.commit()
        flash(_("Avance demandée. Le propriétaire est prévenu."), "ok")
        return back
    if not a:
        abort(404)
    owner_ok = role == "owner" and g.get("member_role") not in ("lecteur",)
    if action == "verser" and a["status"] == "demandee":
        if not owner_ok:
            abort(403)
        ref = f.get("pay_ref", "").strip()[:80] or None
        db.execute("UPDATE step_advances SET status = 'versee', pay_ref = ?, decided_by = ?, decided_at = ?, paid_at = ?, decision_note = ? "
                   "WHERE id = ?", (ref, me["id"], _now(), _now(), f.get("note", "").strip()[:500] or None, a["id"]))
        db.execute("UPDATE steps SET advance = ? WHERE id = ?", (a["amount"], step_id))
        M.log(project_id, L("Avance de « %(s)s » versée : %(a)s FCFA", s=st["name"], a=M.fcfa_txt(a["amount"]))
              + (L(" (réf. %(r)s)", r=ref) if ref else ""), db, me["id"])
        M.notify(project_id, [p["chef_id"]], L("Avance versée"),
                 L("« %(s)s » : %(a)s FCFA. Justifiez-la au fur et à mesure (factures, livraisons, ouvriers payés) : elle sera "
                   "déduite du paiement de l'étape.", s=st["name"], a=M.fcfa_txt(a["amount"])), step_url(p, st), important=True, db=db)
        M.emit_event(db, project_id, "avance.versee", {"etape_id": step_id, "etape": st["name"], "montant": a["amount"], "reference": ref})
        db.commit()
        flash(_("Avance enregistrée comme versée. Elle sera déduite du paiement de l'étape."), "ok")
        return back
    if action == "refuser" and a["status"] == "demandee":
        if not owner_ok:
            abort(403)
        note = f.get("note", "").strip()[:500]
        if not note:
            flash(_("Dites au chef pourquoi vous refusez l'avance."), "error")
            return back
        db.execute("UPDATE step_advances SET status = 'refusee', decision_note = ?, decided_by = ?, decided_at = ? WHERE id = ?",
                   (note, me["id"], _now(), a["id"]))
        M.log(project_id, L("Avance de « %(s)s » refusée : %(m)s", s=st["name"], m=note), db, me["id"])
        M.notify(project_id, [p["chef_id"]], L("Avance refusée"), L("« %(s)s » : %(m)s", s=st["name"], m=note), step_url(p, st),
                 important=True, db=db)
        db.commit()
        flash(_("Avance refusée. Le chef est prévenu."), "ok")
        return back
    if action == "justifier" and a["status"] == "versee":
        if role != "chef" or me["id"] != p["chef_id"]:
            abort(403)
        kind = f.get("kind") if f.get("kind") in KINDS else "autre"
        label = f.get("label", "").strip()[:200]
        amount = M.to_int(f.get("amount"))
        if not label or amount <= 0:
            flash(_("Indiquez ce qui a été payé et son montant."), "error")
            return back
        doc = save_doc(db, p, me, request.files.get("file"), f"{st['name']} – {_('avance')} – {label}")
        if doc is False:
            flash(_("Choisissez une photo ou un fichier (PDF, image)."), "error")
            return back
        if doc is None and kind != "ouvriers":
            flash(_("Ajoutez la photo de la facture ou de la livraison."), "error")
            return back
        db.execute("INSERT INTO advance_lines (advance_id, project_id, kind, label, amount, doc_id, user_id, created_at) VALUES (?,?,?,?,?,?,?,?)",
                   (a["id"], project_id, kind, label, amount, doc, me["id"], _now()))
        db.commit()
        if maybe_justified(db, p, a, me):
            flash(_("Avance entièrement justifiée. Merci."), "ok")
        else:
            left = a["amount"] - justified(db, a["id"])
            flash(_("Justificatif ajouté. Reste à justifier : %(a)s FCFA.", a=M.fcfa_txt(max(0, left))), "ok")
        db.commit()
        return back
    if action == "accepter" and a["status"] == "versee":
        if not owner_ok:
            abort(403)
        db.execute("UPDATE step_advances SET status = 'justifiee', justified_at = ?, justified_by_owner = 1 WHERE id = ?", (_now(), a["id"]))
        M.log(project_id, L("Avance de « %(s)s » acceptée comme justifiée par le propriétaire (%(j)s FCFA de pièces sur %(a)s)",
                            s=st["name"], j=M.fcfa_txt(justified(db, a["id"])), a=M.fcfa_txt(a["amount"])), db, me["id"])
        db.commit()
        flash(_("Avance considérée comme justifiée. Le chef peut demander la suivante."), "ok")
        return back
    abort(400)


def settings_action(project_id):
    p = M.load_project(project_id, roles=("owner",))
    if g.get("member_role") == "lecteur":
        abort(403)
    db = M.get_db()
    raw = request.form.get("advance_pct", "")
    pct = M.to_int(raw, -1)
    if not 0 <= pct <= MAX_PCT:
        flash(_("L'avance va de 0 à %(m)s %% du montant de chaque étape.", m=MAX_PCT), "error")
    else:
        db.execute("UPDATE projects SET advance_pct = ? WHERE id = ?", (pct, project_id))
        M.log(project_id, L("Avance de démarrage réglée à %(p)s %% de chaque étape", p=pct), db, M.current_user()["id"])
        db.commit()
        flash(_("Pas d'avance sur ce chantier.") if pct == 0 else _("Avance de démarrage : %(p)s %% de chaque étape au plus.", p=pct), "ok")
    return redirect(url_for("project", project_id=project_id, onglet="etapes") + "#avance-reglage")


# --------------------------------------------------------------------------
# Branchements : déduction, argent versé, à faire, alertes, export comptable
# --------------------------------------------------------------------------
def todo(db, p, user):
    if not user:
        return []
    role = M.project_role(p, user)
    out = []
    for a in db.execute("SELECT a.*, s.name AS step_name FROM step_advances a JOIN steps s ON s.id = a.step_id WHERE a.project_id = ? "
                        "AND a.status IN ('demandee', 'versee') ORDER BY a.id", (p["id"],)).fetchall():
        url = url_for("step_page", project_id=p["id"], step_id=a["step_id"]) + "#avance"
        if a["status"] == "demandee" and role == "owner":
            out.append({"kind": "avance", "title": _("Avance demandée : %(s)s", s=a["step_name"]),
                        "sub": _("%(a)s FCFA avant les travaux (%(p)s %% de l'étape)", a=M.compact(a["amount"]), p=M.fmt_qty(a["pct"])),
                        "url": url, "cta": _("Décider"), "urgent": False})
        elif a["status"] == "versee" and role == "chef" and user["id"] == p["chef_id"]:
            left = a["amount"] - justified(db, a["id"])
            out.append({"kind": "avance", "title": _("Avance à justifier : %(s)s", s=a["step_name"]),
                        "sub": _("Reste %(a)s FCFA : factures, livraisons, ouvriers payés", a=M.compact(left)),
                        "url": url, "cta": _("Justifier"), "urgent": False})
    return out


def stalled(db, p):
    """Avances versées depuis plus de STALL_DAYS jours sans aucune photo vérifiée de l'étape depuis le versement."""
    lim = (datetime.now(timezone.utc) - timedelta(days=STALL_DAYS)).isoformat()
    out = []
    for a in db.execute("SELECT a.*, s.name AS step_name FROM step_advances a JOIN steps s ON s.id = a.step_id WHERE a.project_id = ? "
                        "AND a.status IN ('versee', 'justifiee') AND a.paid_at <= ? AND s.status = 'en_cours'", (p["id"], lim)).fetchall():
        if not db.execute("SELECT 1 FROM proofs WHERE project_id = ? AND step_id = ? AND ok = 1 AND created_at >= ?",
                          (p["id"], a["step_id"], a["paid_at"])).fetchone():
            days = (datetime.now(timezone.utc) - datetime.fromisoformat(a["paid_at"])).days
            out.append((a, days))
    return out


def alerts(db, p, s):
    return [(_("Avance versée il y a %(d)s jours, aucune photo de « %(s)s » depuis", d=days, s=a["step_name"]),
             url_for("step_page", project_id=p["id"], step_id=a["step_id"]) + "#avance",
             _("%(a)s FCFA versés avant les travaux : demandez au chef où en est l'étape.", a=M.fcfa_txt(a["amount"])))
            for a, days in stalled(db, p)]


def accounting_rows(db, project_id):
    p = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    rows = []
    for a in db.execute("SELECT a.*, s.name AS step_name, s.status AS step_status, s.paid_at AS step_paid FROM step_advances a "
                        "JOIN steps s ON s.id = a.step_id WHERE a.project_id = ? AND a.status IN ('versee', 'justifiee') ORDER BY a.id",
                        (project_id,)):
        rows.append(((a["paid_at"] or "")[:10], "avance", _("Avance de démarrage : %(s)s", s=a["step_name"]), a["step_name"],
                     -a["amount"], a["pay_ref"] or f"AV-{a['step_id']}", "paye"))
        # Paiement simple : l'étape figure pour son montant entier ; l'avance déjà comptée est reprise en face
        if p and p["pay_mode"] == "manuel" and a["step_status"] in ("paye", "versement"):
            rows.append(((a["step_paid"] or "")[:10], "avance", _("Avance déduite du paiement : %(s)s", s=a["step_name"]), a["step_name"],
                         a["amount"], f"AV-{a['step_id']}", "paye"))
    return rows


def step_advance(st):
    """Avance déjà versée sur cette étape (à déduire du paiement)."""
    keys = st.keys() if hasattr(st, "keys") else ()
    return (st["advance"] or 0) if "advance" in keys else 0


def init(module):
    global M
    M = module
    app = M.app
    M.SCHEMA += SCHEMA
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    base_net = M.step_net
    M.step_net = lambda st: max(0, base_net(st) - step_advance(st))
    base_stats = M.project_stats

    def project_stats(project_id, *a, **kw):
        """L'argent versé compte aussi les avances des étapes pas encore payées (hors séquestre, qui suit ses propres flux)."""
        s = base_stats(project_id, *a, **kw)
        if s.get("sequestre"):
            return s
        adv = sum(step_advance(x) for x in s["steps"] if x["status"] != "paye")
        if adv:
            s = dict(s, paid=s["paid"] + adv, locked=s["locked"] - adv, advances=adv)
        return s
    M.project_stats = project_stats
    base_todo = M.quality_todo
    M.quality_todo = lambda db, p, user: base_todo(db, p, user) + todo(db, p, user)
    base_alerts = M.extra_alerts
    M.extra_alerts = lambda db, p, s: base_alerts(db, p, s) + alerts(db, p, s)
    base_acc = M.extra_accounting_rows
    M.extra_accounting_rows = lambda db, pid: base_acc(db, pid) + accounting_rows(db, pid)
    orig_create = M.create_project

    def create_project(db, *a, **kw):
        """Création depuis le formulaire : l'avance choisie (30 % si rien n'est changé)."""
        pid = orig_create(db, *a, **kw)
        if has_request_context() and request.method == "POST" and request.form.get("advance_pct", "") != "":
            pct = M.to_int(request.form.get("advance_pct"), DEFAULT_PCT)
            db.execute("UPDATE projects SET advance_pct = ? WHERE id = ?", (max(0, min(MAX_PCT, pct)), pid))
        return pid
    M.create_project = create_project
    lr = M.login_required
    app.add_url_rule("/chantiers/<int:project_id>/etapes/<int:step_id>/avance", "step_advance", lr(advance_action), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/avance/reglage", "advance_settings", lr(settings_action), methods=["POST"])
    app.jinja_env.globals.update(advance_ctx=advance_ctx, step_advance=step_advance, ADVANCE_MAX_PCT=MAX_PCT,
                                 advance_pct=pct_of)


def demo(db, chef_id, ago):
    """Démonstration : sur le groupe scolaire, l'avance des terrassements est versée et en partie justifiée ;
    rien n'a été photographié depuis : l'alerte apparaît chez le propriétaire."""
    p = db.execute("SELECT * FROM projects WHERE name LIKE 'Groupe scolaire%'").fetchone()
    if not p:
        return
    st = db.execute("SELECT * FROM steps WHERE project_id = ? AND status = 'en_cours' ORDER BY position LIMIT 1", (p["id"],)).fetchone()
    if not st:
        return
    amount = int(st["amount"] * DEFAULT_PCT / 100) // 1000 * 1000
    aid = db.execute("INSERT INTO step_advances (project_id, step_id, amount, pct, status, note, pay_ref, requested_by, requested_at, "
                     "decided_by, decided_at, paid_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (p["id"], st["id"], amount, DEFAULT_PCT, "versee", "Location de la pelleteuse, carburant, 8 manœuvres pour 2 semaines",
                      "OM-240611-7730", chef_id, ago(12), p["owner_id"], ago(11), ago(11))).lastrowid
    db.execute("UPDATE steps SET advance = ? WHERE id = ?", (amount, st["id"]))
    for kind, label, amt, back in (("transport", "Location pelleteuse, 4 jours", 2_400_000, 10),
                                   ("ouvriers", "8 manœuvres, première semaine", 960_000, 9),
                                   ("materiaux", "Gasoil, 600 litres", 495_000, 9)):
        db.execute("INSERT INTO advance_lines (advance_id, project_id, kind, label, amount, user_id, created_at) VALUES (?,?,?,?,?,?,?)",
                   (aid, p["id"], kind, label, amt, chef_id, ago(back)))
