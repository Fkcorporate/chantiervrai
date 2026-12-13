"""Promoteurs et entreprises générales : les situations de travaux des sous-traitants, à contrôler avant de payer.

Un module à part, branché sur l'application par init(module) à la fin de app.py (comme qualite.py).

Chaque mois, le sous-traitant d'un lot dépose sa situation : l'avancement cumulé qu'il revendique, le montant qu'il
facture et sa facture. ChantierVrai ne reprend pas son montant : il le recalcule (avancement × montant du lot, moins
ce qui a déjà été validé, moins la retenue de garantie) et signale ce qui cloche : montant facturé au-dessus du calcul,
bond d'avancement trop fort, aucune photo vérifiée du chantier depuis la situation précédente, dépassement du marché.
Le conducteur ou la direction valide (en baissant l'avancement si besoin), refuse avec un motif, puis marque payé :
le lot est mis à jour (avancement, réglé) et la ligne part dans l'export comptable.
Les situations à contrôler arrivent dans « À valider », sur l'accueil et sur la page de l'entreprise, tous chantiers
confondus.
"""
import os
from datetime import datetime, timezone

from flask import abort, flash, g, redirect, request, url_for

from services.i18n import L, _

M = None

STATUS = {"soumise": L("À contrôler"), "validee": L("Validée, à payer"), "refusee": L("Refusée"), "payee": L("Payée")}
JUMP = 35            # points d'avancement en une situation au-delà desquels on alerte
TOLERANCE = 0.01     # 1 % d'écart toléré entre le montant facturé et le calcul

SCHEMA = """
CREATE TABLE IF NOT EXISTS lot_situations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    lot_id INTEGER NOT NULL REFERENCES lots(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    period TEXT,
    progress_claimed INTEGER NOT NULL,
    amount_invoiced INTEGER,
    progress_validated INTEGER,
    amount_computed INTEGER NOT NULL DEFAULT 0,
    retention INTEGER NOT NULL DEFAULT 0,
    amount_due INTEGER NOT NULL DEFAULT 0,
    flags TEXT,
    status TEXT NOT NULL DEFAULT 'soumise',
    doc_id INTEGER,
    note TEXT,
    decision_note TEXT,
    pay_ref TEXT,
    submitted_by INTEGER NOT NULL REFERENCES users(id),
    submitted_at TEXT NOT NULL,
    decided_by INTEGER REFERENCES users(id),
    decided_at TEXT,
    paid_at TEXT
);
"""


def compute(p, lot, progress, previous_validated):
    """Montant d'une situation : (avancement cumulé × montant du lot) − déjà validé, puis retenue de garantie."""
    progress = max(0, min(100, int(progress)))
    gross = max(0, round(lot["amount"] * progress / 100) - previous_validated)
    pct = p["retention_pct"] if "retention_pct" in p.keys() and p["retention_pct"] else 0
    retention = round(gross * pct / 100)
    return gross, retention, gross - retention


def validated_before(db, lot_id, exclude=None):
    """Montant brut déjà validé sur le lot (situations validées ou payées)."""
    q = "SELECT COALESCE(SUM(amount_computed), 0) FROM lot_situations WHERE lot_id = ? AND status IN ('validee', 'payee')"
    args = [lot_id]
    if exclude:
        q += " AND id != ?"
        args.append(exclude)
    return db.execute(q, args).fetchone()[0] or 0


def last_validated(db, lot_id):
    r = db.execute("SELECT progress_validated, decided_at, submitted_at FROM lot_situations WHERE lot_id = ? AND "
                   "status IN ('validee', 'payee') ORDER BY number DESC LIMIT 1", (lot_id,)).fetchone()
    return r


def checks(db, p, lot, claimed, invoiced, computed_net):
    """Ce qui cloche dans une situation : liste de textes stockés (I18N)."""
    out = []
    prev = last_validated(db, lot["id"])
    prev_pct = prev["progress_validated"] if prev else 0
    if claimed < prev_pct:
        out.append(L("Avancement revendiqué (%(c)s %%) inférieur à celui déjà validé (%(v)s %%).", c=claimed, v=prev_pct))
    elif claimed - prev_pct > JUMP:
        out.append(L("Bond de %(n)s points d'avancement depuis la situation précédente : vérifiez sur place.", n=claimed - prev_pct))
    if invoiced is not None and computed_net and invoiced > computed_net * (1 + TOLERANCE):
        out.append(L("Montant facturé (%(i)s FCFA) supérieur au calcul (%(c)s FCFA) : écart de %(d)s FCFA.",
                     i=M.fcfa_txt(invoiced), c=M.fcfa_txt(computed_net), d=M.fcfa_txt(invoiced - computed_net)))
    since = prev["decided_at"] if prev else None
    q = "SELECT COUNT(*) FROM proofs WHERE project_id = ? AND ok = 1"
    args = [p["id"]]
    if since:
        q += " AND created_at >= ?"
        args.append(since)
    if not db.execute(q, args).fetchone()[0]:
        out.append(L("Aucune photo vérifiée du chantier depuis la situation précédente."))
    if claimed >= 100 and lot["status"] != "termine":
        out.append(L("Lot déclaré fini à 100 % : prévoyez la réception du lot et ses réserves."))
    return [M.I18N.store(x) for x in out]


def can_decide(p, role, user, lot):
    return role in ("owner", "admin", "chef") and user["id"] != lot["user_id"] and g.get("member_role") != "lecteur"


def situation_action(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "intervenant", "inspecteur", "admin"))
    db = M.get_db()
    me = M.current_user()
    role = g.project_role
    f = request.form
    lot = db.execute("SELECT * FROM lots WHERE id = ? AND project_id = ?", (M.to_int(f.get("lot_id")), project_id)).fetchone()
    if not lot:
        abort(404)
    back = redirect(url_for("lots_page", project_id=project_id, situation=lot["id"]) + f"#lot-{lot['id']}")   # situations ouvertes
    action = f.get("action")
    if action == "soumettre":
        if not (me["id"] == lot["user_id"] or role in ("owner", "admin", "chef")):
            abort(403)
        if db.execute("SELECT 1 FROM lot_situations WHERE lot_id = ? AND status = 'soumise'", (lot["id"],)).fetchone():
            flash(_("Une situation de ce lot attend déjà d'être contrôlée."), "error")
            return back
        claimed = M.to_int(f.get("progress"))
        if claimed is None or not 0 < claimed <= 100:
            flash(_("Indiquez l'avancement cumulé du lot, entre 1 et 100 %."), "error")
            return back
        invoiced = M.to_int(str(f.get("amount") or "").replace(" ", "")) if f.get("amount") else None
        prev_total = validated_before(db, lot["id"])
        gross, ret, net = compute(p, lot, claimed, prev_total)
        if gross <= 0:
            flash(_("Rien de nouveau à payer : cet avancement est déjà couvert par les situations validées."), "error")
            return back
        doc = None
        file = request.files.get("file")
        if file and file.filename:
            if M.ext_of(file.filename) not in M.DOC_EXT:
                flash(_("Choisissez un fichier (PDF, Word, Excel, image, DWG, ZIP)."), "error")
                return back
            import hashlib
            import secrets
            raw = file.read()
            name = f"{secrets.token_hex(12)}.{M.ext_of(file.filename)}"
            with open(os.path.join(M.DOC_DIR, name), "wb") as fh:
                fh.write(raw)
            doc = db.execute("INSERT INTO documents (project_id, user_id, category, title, filename, original_name, sha256, size, "
                             "is_public, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                             (project_id, me["id"], "Situation", f"{lot['name']} – {_('situation de travaux')}"[:150], name,
                              file.filename[:150], hashlib.sha256(raw).hexdigest(), len(raw), 0, M.now_iso())).lastrowid
        number = (db.execute("SELECT COALESCE(MAX(number), 0) FROM lot_situations WHERE lot_id = ?", (lot["id"],)).fetchone()[0] or 0) + 1
        flags = checks(db, p, lot, claimed, invoiced, net)
        db.execute("INSERT INTO lot_situations (project_id, lot_id, number, period, progress_claimed, amount_invoiced, amount_computed, "
                   "retention, amount_due, flags, status, doc_id, note, submitted_by, submitted_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (project_id, lot["id"], number, f.get("period", "").strip()[:20] or datetime.now(timezone.utc).strftime("%Y-%m"),
                    claimed, invoiced, gross, ret, net, "\n".join(flags) or None, "soumise", doc, f.get("note", "").strip()[:500] or None,
                    me["id"], M.now_iso()))
        M.log(project_id, L("Situation n° %(n)s du lot « %(l)s » déposée : %(p)s %%, %(a)s FCFA calculés", n=number, l=lot["name"],
                            p=claimed, a=M.fcfa_txt(net)), db, me["id"])
        deciders = [u for u in set(M.owners_of(p, db) + ([p["chef_id"]] if p["chef_id"] else [])) if u != me["id"]]
        M.notify(project_id, deciders, L("Situation de travaux à contrôler"),
                 L("« %(l)s » : situation n° %(n)s, %(p)s %% revendiqués, %(a)s FCFA calculés.", l=lot["name"], n=number, p=claimed,
                   a=M.fcfa_txt(net)), url_for("lots_page", project_id=project_id) + f"#lot-{lot['id']}", important=bool(flags), db=db)
        db.commit()
        flash(_("Situation déposée. Montant calculé : %(a)s FCFA.", a=M.fcfa_txt(net)), "ok")
        return back
    sit = db.execute("SELECT * FROM lot_situations WHERE id = ? AND lot_id = ?", (M.to_int(f.get("situation_id")), lot["id"])).fetchone()
    if not sit:
        abort(404)
    if not can_decide(p, role, me, lot):
        abort(403)
    if action == "valider" and sit["status"] == "soumise":
        pct = M.to_int(f.get("progress_validated"), sit["progress_claimed"])
        prev = last_validated(db, lot["id"])
        pct = max(prev["progress_validated"] if prev else 0, min(pct, sit["progress_claimed"]))
        gross, ret, net = compute(p, lot, pct, validated_before(db, lot["id"], exclude=sit["id"]))
        note = f.get("note", "").strip()[:500] or None
        if pct < sit["progress_claimed"] and not note:
            flash(_("Expliquez pourquoi vous retenez moins que l'avancement revendiqué."), "error")
            return back
        db.execute("UPDATE lot_situations SET status = 'validee', progress_validated = ?, amount_computed = ?, retention = ?, "
                   "amount_due = ?, decision_note = ?, decided_by = ?, decided_at = ? WHERE id = ?",
                   (pct, gross, ret, net, note, me["id"], M.now_iso(), sit["id"]))
        db.execute("UPDATE lots SET progress = ?, status = CASE WHEN ? >= 100 THEN 'termine' WHEN status = 'prevu' THEN 'en_cours' "
                   "ELSE status END, updated_at = ? WHERE id = ?", (pct, pct, M.now_iso(), lot["id"]))
        M.log(project_id, L("Situation n° %(n)s du lot « %(l)s » validée : %(p)s %%, %(a)s FCFA à payer", n=sit["number"],
                            l=lot["name"], p=pct, a=M.fcfa_txt(net)), db, me["id"])
        if lot["user_id"]:
            M.notify(project_id, [lot["user_id"]], L("Situation validée"),
                     L("« %(l)s », situation n° %(n)s : %(p)s %% retenus, %(a)s FCFA à payer.", l=lot["name"], n=sit["number"], p=pct,
                       a=M.fcfa_txt(net)) + (f" {note}" if note else ""),
                     url_for("lots_page", project_id=project_id) + f"#lot-{lot['id']}", db=db)
        db.commit()
        flash(_("Situation validée : %(a)s FCFA à payer.", a=M.fcfa_txt(net)), "ok")
        return back
    if action == "refuser" and sit["status"] == "soumise":
        note = f.get("note", "").strip()[:500]
        if not note:
            flash(_("Dites au sous-traitant pourquoi la situation est refusée."), "error")
            return back
        db.execute("UPDATE lot_situations SET status = 'refusee', decision_note = ?, decided_by = ?, decided_at = ? WHERE id = ?",
                   (note, me["id"], M.now_iso(), sit["id"]))
        M.log(project_id, L("Situation n° %(n)s du lot « %(l)s » refusée : %(m)s", n=sit["number"], l=lot["name"], m=note), db, me["id"])
        if lot["user_id"]:
            M.notify(project_id, [lot["user_id"]], L("Situation refusée"), L("« %(l)s » : %(m)s", l=lot["name"], m=note),
                     url_for("lots_page", project_id=project_id) + f"#lot-{lot['id']}", important=True, db=db)
        db.commit()
        flash(_("Situation refusée. Le sous-traitant est prévenu."), "ok")
        return back
    if action == "payer" and sit["status"] == "validee":
        db.execute("UPDATE lot_situations SET status = 'payee', pay_ref = ?, paid_at = ? WHERE id = ?",
                   (f.get("pay_ref", "").strip()[:80] or None, M.now_iso(), sit["id"]))
        db.execute("UPDATE lots SET paid = paid + ?, updated_at = ? WHERE id = ?", (sit["amount_due"], M.now_iso(), lot["id"]))
        M.log(project_id, L("Situation n° %(n)s du lot « %(l)s » payée : %(a)s FCFA", n=sit["number"], l=lot["name"],
                            a=M.fcfa_txt(sit["amount_due"])), db, me["id"])
        db.commit()
        flash(_("Paiement enregistré."), "ok")
        return back
    abort(400)


def situations_of(p, lot):
    db = M.get_db()
    rows = [dict(r) for r in db.execute("SELECT s.*, u.name AS by_name FROM lot_situations s LEFT JOIN users u ON u.id = s.submitted_by "
                                        "WHERE s.lot_id = ? ORDER BY s.number DESC", (lot["id"],)).fetchall()]
    for r in rows:
        r["flags"] = [M.I18N.render(x) for x in (r["flags"] or "").split("\n") if x]
    me = M.current_user()
    role = g.get("project_role")
    prev = last_validated(db, lot["id"])
    return {"rows": rows, "can_submit": bool(me) and (me["id"] == lot["user_id"] or role in ("owner", "admin", "chef")),
            "can_decide": bool(me) and can_decide(p, role, me, lot), "open": any(r["status"] == "soumise" for r in rows),
            "prev_pct": prev["progress_validated"] if prev else 0, "STATUS": M.tr(STATUS)}


def todo(db, p, user):
    """Situations à contrôler (pour qui décide) ou refusées (pour le sous-traitant)."""
    if not user:
        return []
    role = M.project_role(p, user)
    out = []
    for s in db.execute("SELECT s.*, l.name AS lot_name, l.user_id AS lot_user FROM lot_situations s JOIN lots l ON l.id = s.lot_id "
                        "WHERE s.project_id = ? AND s.status IN ('soumise', 'refusee', 'validee') ORDER BY s.id", (p["id"],)).fetchall():
        url = url_for("lots_page", project_id=p["id"], situation=s["lot_id"]) + f"#lot-{s['lot_id']}"   # arrive situations ouvertes
        decider = role in ("owner", "admin", "chef") and user["id"] != s["lot_user"]
        if s["status"] == "soumise" and decider:
            out.append({"kind": "situation", "title": _("Situation à contrôler : %(l)s", l=s["lot_name"]),
                        "sub": _("n° %(n)s · %(p)s %% · %(a)s FCFA calculés", n=s["number"], p=s["progress_claimed"], a=M.compact(s["amount_due"]))
                        + (" · " + _("%(n)s point(s) à vérifier", n=len((s["flags"] or "").split("\n"))) if s["flags"] else ""),
                        "url": url, "cta": _("Contrôler"), "urgent": bool(s["flags"])})
        elif s["status"] == "validee" and role == "owner":
            out.append({"kind": "situation", "title": _("Situation à payer : %(l)s", l=s["lot_name"]),
                        "sub": _("%(a)s FCFA", a=M.fcfa_txt(s["amount_due"])), "url": url, "cta": _("Payer"), "urgent": False})
        elif s["status"] == "refusee" and user["id"] == s["lot_user"] and not db.execute(
                "SELECT 1 FROM lot_situations WHERE lot_id = ? AND number > ?", (s["lot_id"], s["number"])).fetchone():
            out.append({"kind": "situation", "title": _("Situation refusée : %(l)s", l=s["lot_name"]), "sub": s["decision_note"] or "",
                        "url": url, "cta": _("Voir"), "urgent": True})
    return out


def org_to_check(org_id):
    """Page de l'entreprise : ce qui attend, chantier par chantier (situations, béton, qualité, décisions)."""
    db, me = M.get_db(), M.current_user()
    out = []
    for p in db.execute("SELECT * FROM projects WHERE org_id = ? ORDER BY id", (org_id,)).fetchall():
        for t in M.quality_todo(db, p, me):
            out.append(dict(t, project=p["name"]))
        n = db.execute("SELECT COUNT(*) FROM steps WHERE project_id = ? AND status = 'declare'", (p["id"],)).fetchone()[0]
        if n and M.project_role(p, me) == "owner":
            out.append({"kind": "etape", "title": _("%(n)s étape(s) à valider", n=n), "sub": "", "project": p["name"],
                        "url": url_for("project", project_id=p["id"], onglet="valider"), "cta": _("Voir"), "urgent": False})
    return out


def accounting_rows(db, project_id):
    rows = []
    for s in db.execute("SELECT s.*, l.name AS lot_name, l.company FROM lot_situations s JOIN lots l ON l.id = s.lot_id "
                        "WHERE s.project_id = ? AND s.status IN ('validee', 'payee') ORDER BY s.id", (project_id,)):
        rows.append(((s["paid_at"] or s["decided_at"] or "")[:10], "sous-traitance",
                     _("Situation n° %(n)s · %(l)s · %(c)s", n=s["number"], l=s["lot_name"], c=s["company"] or "?"), s["lot_name"],
                     -s["amount_due"], s["pay_ref"] or f"SIT-{s['lot_id']}-{s['number']}", "paye" if s["status"] == "payee" else "a_payer"))
    return rows


def init(module):
    global M
    M = module
    app = M.app
    M.SCHEMA += SCHEMA
    base_todo = M.quality_todo

    def quality_todo(db, p, user):
        return base_todo(db, p, user) + todo(db, p, user)
    M.quality_todo = quality_todo
    base_extra = M.extra_accounting_rows if hasattr(M, "extra_accounting_rows") else (lambda db, pid: [])
    M.extra_accounting_rows = lambda db, pid: base_extra(db, pid) + accounting_rows(db, pid)
    app.add_url_rule("/chantiers/<int:project_id>/lots/situations", "lot_situation", M.login_required(situation_action),
                     methods=["POST"])
    app.jinja_env.globals.update(lot_situations=situations_of, org_to_check=org_to_check)


def demo(db, user, ago, chef_id):
    """Démonstration : un promoteur, deux programmes, des lots et des situations de sous-traitants à contrôler."""
    from datetime import date, timedelta
    prom = user("Marc Ouattara", "promoteur@demo.chantiervrai.ci", "pro", "07 21 43 65 87")
    sub = user("Plomberie Moderne SARL", "soustraitant@demo.chantiervrai.ci", "pro", "05 44 33 22 11")
    org = db.execute("INSERT INTO organizations (name, city, created_by, created_at) VALUES (?,?,?,?)",
                     ("Les Résidences du Golfe", "Abidjan", prom, ago(150))).lastrowid
    db.execute("INSERT INTO org_members (org_id, user_id, role, created_at) VALUES (?,?,?,?)", (org, prom, "admin", ago(150)))
    out = []
    for name, addr, lat, lng, budget, days in (("Résidence Les Palmiers · 12 logements", "Bingerville, Abidjan", 5.3550, -3.8850, 360_000_000, 140),
                                               ("Immeuble R+4 à Cocody", "Cocody Angré, Abidjan", 5.3960, -3.9870, 520_000_000, 45)):
        steps = [(n, int(budget * s) // 10000 * 10000, d) for n, s, d in M.step_plan(2)]
        pid = M.create_project(db, prom, name, addr, lat, lng, 120, steps, (date.today() - timedelta(days=days)).isoformat(), pay_mode="suivi")
        db.execute("UPDATE projects SET chef_id = ?, org_id = ?, retention_pct = 5, created_at = ? WHERE id = ?",
                   (chef_id, org, ago(days + 5), pid))
        out.append(pid)
    a, b = out
    sts = db.execute("SELECT id FROM steps WHERE project_id = ? ORDER BY position", (a,)).fetchall()
    for i, s in enumerate(sts[:3]):
        db.execute("UPDATE steps SET status = 'paye', paid_at = ?, declared_at = ? WHERE id = ?", (ago(120 - i * 30), ago(121 - i * 30), s["id"]))
    db.execute("UPDATE steps SET status = 'declare', declared_at = ? WHERE id = ?", (ago(1), sts[3]["id"]))
    # Photos vérifiées du programme (reprises des photos de démonstration), une par étape payée et pour l'étape déclarée
    src = db.execute("SELECT * FROM proofs WHERE ok = 1 AND kind = 'photo' AND source = 'chef' ORDER BY id LIMIT 4").fetchall()
    for k, (s_, pr) in enumerate(zip(sts[:4], src)):
        db.execute("INSERT INTO proofs (project_id, step_id, user_id, filename, thumb, sha256, created_at, ok, kind, source, "
                   "photo_lat, photo_lng, device_lat, device_lng, distance, feat, capture, checks) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (a, s_["id"], chef_id, pr["filename"], pr["thumb"], f"{pr['sha256']}-prom{k}", ago(122 - k * 30 if k < 3 else 2), 1, "photo",
                    "chef", 5.3550, -3.8850, 5.3550, -3.8850, 8, pr["feat"], pr["capture"], pr["checks"]))
    db.execute("INSERT INTO project_members (project_id, user_id, role, created_at) VALUES (?,?,?,?)", (a, sub, "entrepreneur", ago(100)))
    lots = {}
    for name, comp, amount, paid, prog, status, uid in (
            ("Gros œuvre", "BTP Akwaba", 190_000_000, 105_000_000, 60, "en_cours", None),
            ("Électricité", "Elec Plus SARL", 34_000_000, 6_000_000, 20, "en_cours", None),
            ("Plomberie et sanitaires", "Plomberie Moderne SARL", 28_000_000, 6_650_000, 25, "en_cours", sub),
            ("Menuiseries", "Menuiserie du Plateau", 41_000_000, 0, 0, "prevu", None)):
        lots[name] = db.execute("INSERT INTO lots (project_id, name, company, amount, paid, progress, status, user_id, created_by, created_at) "
                                "VALUES (?,?,?,?,?,?,?,?,?,?)", (a, name, comp, amount, paid, prog, status, uid, prom, ago(110))).lastrowid
    db.execute("INSERT INTO lots (project_id, name, company, amount, paid, progress, status, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
               (b, "Gros œuvre", "BTP Akwaba", 290_000_000, 40_000_000, 15, "en_cours", prom, ago(40)))
    plo = lots["Plomberie et sanitaires"]
    db.execute("INSERT INTO lot_situations (project_id, lot_id, number, period, progress_claimed, amount_invoiced, progress_validated, "
               "amount_computed, retention, amount_due, status, submitted_by, submitted_at, decided_by, decided_at, paid_at, pay_ref) "
               "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (a, plo, 1, (date.today() - timedelta(days=35)).strftime("%Y-%m"), 25, 6_650_000, 25, 7_000_000, 350_000, 6_650_000,
                "payee", sub, ago(36), prom, ago(34), ago(30), "VIR-0412"))
    lot = db.execute("SELECT * FROM lots WHERE id = ?", (plo,)).fetchone()
    p = db.execute("SELECT * FROM projects WHERE id = ?", (a,)).fetchone()
    gross, ret, net = compute(p, lot, 70, 7_000_000)
    flags = checks(db, p, lot, 70, net + 1_400_000, net)
    db.execute("INSERT INTO lot_situations (project_id, lot_id, number, period, progress_claimed, amount_invoiced, amount_computed, "
               "retention, amount_due, flags, status, note, submitted_by, submitted_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (a, plo, 2, date.today().strftime("%Y-%m"), 70, net + 1_400_000, gross, ret, net, "\n".join(flags) or None, "soumise",
                "Réseaux d'eau posés aux trois niveaux, appareils du bâtiment A posés.", sub, ago(1)))
    return org
