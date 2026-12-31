"""Espace pro : le site parle aux particuliers (la diaspora d'abord), les professionnels ont leur partie à eux.

- /pro : la page des professionnels (chefs de chantier et entreprises, artisans, architectes et bureaux d'études,
  fournisseurs, maîtres d'ouvrage publics).
- /pro/inscription : « Faites-vous connaître » : compte, métier, zone, entreprise, RCCM, années d'expérience,
  pièces justificatives et photos de réalisations. Le profil est publié après vérification par l'équipe.
- /admin/pros : l'équipe vérifie les pièces, publie ou refuse avec un motif.
- /pro/annuaire : le propriétaire choisit ses artisans : métier, zone, avis des propriétaires, réalisations prouvées
  (chantiers suivis sur Fondarox, photos vérifiées sur place). Il propose une mission sur son chantier ; l'artisan
  accepte et rejoint le chantier comme intervenant.
"""
import json
import os

from flask import abort, flash, g, redirect, render_template, request, send_from_directory, url_for
from werkzeug.security import generate_password_hash

M = None
_ = None

KINDS = {"chef": "Chef de chantier ou entreprise", "artisan": "Artisan", "architecte": "Architecte ou bureau d'études",
         "fournisseur": "Fournisseur de matériaux"}
TRADES = {"macon": "Maçon", "ferrailleur": "Ferrailleur", "coffreur": "Coffreur", "electricien": "Électricien", "plombier": "Plombier",
          "menuisier": "Menuisier", "carreleur": "Carreleur", "peintre": "Peintre", "soudeur": "Soudeur, métallier",
          "etancheur": "Étancheur", "couvreur": "Charpentier, couvreur", "terrassier": "Terrassier", "frigoriste": "Climatisation, froid",
          "plaquiste": "Plaquiste, faux plafond"}
DOC_KINDS = {"rccm": "RCCM ou registre", "identite": "Pièce d'identité", "attestation": "Attestation, diplôme ou carte pro",
             "assurance": "Assurance", "autre": "Autre"}
MAX_DOCS, MAX_WORKS = 6, 8

SCHEMA = """
CREATE TABLE IF NOT EXISTS pro_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    trades TEXT,
    zones TEXT,
    company TEXT,
    rccm TEXT,
    years INTEGER,
    about TEXT,
    docs TEXT,
    works TEXT,
    status TEXT NOT NULL DEFAULT 'en_attente',
    refuse_reason TEXT,
    reviewed_by INTEGER,
    reviewed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS pro_invites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    pro_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    trade TEXT,
    message TEXT,
    status TEXT NOT NULL DEFAULT 'envoyee',
    created_at TEXT NOT NULL,
    answered_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_pro_invites_pro ON pro_invites(pro_id, status);
CREATE TABLE IF NOT EXISTS pro_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    author_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    pro_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    rating INTEGER NOT NULL,
    comment TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (project_id, author_id, pro_id)
);
"""
# Les avis : ceux du chef de chantier (contractor_reviews, un par chantier) et ceux des artisans (pro_reviews, un par artisan)
REVIEWS_SQL = ("SELECT project_id, author_id, contractor_id AS pro_id, rating, comment, created_at FROM contractor_reviews "
               "UNION ALL SELECT project_id, author_id, pro_id, rating, comment, created_at FROM pro_reviews")


def _dir(uid):
    return os.path.join(M.UPLOAD_DIR, "pros", str(int(uid)))


def _j(v, default):
    try:
        return json.loads(v) if v else default
    except ValueError:
        return default


def profile_of(uid):
    r = M.get_db().execute("SELECT * FROM pro_profiles WHERE user_id = ?", (uid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["trades_l"] = _j(r["trades"], [])
    d["docs_l"] = _j(r["docs"], [])
    d["works_l"] = _j(r["works"], [])
    return d


def stats_of(uid):
    """Avis des propriétaires et réalisations prouvées sur Fondarox (chantiers où le pro a travaillé, photos vérifiées)."""
    db = M.get_db()
    rv = db.execute(f"SELECT COUNT(*) AS n, AVG(rating) AS avg FROM ({REVIEWS_SQL}) WHERE pro_id = ?", (uid,)).fetchone()
    pids = {r[0] for r in db.execute("SELECT id FROM projects WHERE chef_id = ?", (uid,))} | \
        {r[0] for r in db.execute("SELECT project_id FROM project_members WHERE user_id = ?", (uid,))}
    photos = 0
    if pids:
        marks = ",".join("?" * len(pids))
        photos = db.execute(f"SELECT COUNT(*) FROM proofs WHERE ok = 1 AND project_id IN ({marks})", list(pids)).fetchone()[0]
    return {"reviews": rv["n"] or 0, "avg": round(rv["avg"], 1) if rv["avg"] else None, "projects": len(pids), "photos": photos}


def _save_files(files, folder, images_only):
    out = []
    for fl in files:
        name, _img = M.save_upload(fl, folder, images_only=images_only)
        if name:
            out.append(name)
    return out


# ------------------------------------------------------------------ pages publiques
def pro_page():
    return render_template("pro.html", contact=M.env("CONTACT_EMAIL"), KINDS=M.tr(KINDS), TRADES=M.tr(TRADES))


def signup():
    me = M.current_user()
    if me and request.method == "GET":
        return redirect(url_for("pro_profile_edit"))
    if request.method == "POST":
        f = request.form
        kind = f.get("kind")
        name, email = (f.get("name") or "").strip()[:120], (f.get("email") or "").strip().lower()[:160]
        password = f.get("password") or ""
        trades = [t for t in f.getlist("trades") if t in TRADES]
        err = None
        if kind not in KINDS:
            err = _("Dites ce que vous faites : chef de chantier, artisan, architecte ou fournisseur.")
        elif kind == "artisan" and not trades:
            err = _("Choisissez au moins un métier.")
        elif not name or "@" not in email or not (f.get("phone") or "").strip():
            err = _("Renseignez votre nom, votre e-mail et votre téléphone.")
        elif not (f.get("zones") or "").strip():
            err = _("Dites dans quelles villes ou communes vous travaillez.")
        elif not f.get("terms"):
            err = _("Acceptez les conditions d'utilisation et la politique de confidentialité.")
        else:
            err = M.SEC.password_problem(password, email)
        if not err and not any(fl and fl.filename for fl in request.files.getlist("docs")):
            err = _("Ajoutez au moins une pièce justificative (RCCM, pièce d'identité, attestation) : sans preuve, pas de profil publié.")
        if err:
            flash(err, "error")
            return render_template("pro_signup.html", f=f, KINDS=M.tr(KINDS), TRADES=M.tr(TRADES), DOC_KINDS=M.tr(DOC_KINDS))
        db = M.get_db()
        role = {"chef": "chef", "fournisseur": "fournisseur"}.get(kind, "pro")
        try:
            cur = db.execute("INSERT INTO users (name, email, phone, password_hash, role, created_at, zone, bio, terms_at, lang, verify_requested) "
                             "VALUES (?,?,?,?,?,?,?,?,?,?,1)",
                             (name, email, f.get("phone", "").strip()[:40], generate_password_hash(password), role, M.now_iso(),
                              (f.get("zones") or "").strip()[:80], (f.get("about") or "").strip()[:600] or None, M.now_iso(), g.lang))
        except M.DB.integrity_errors():
            flash(_("Un compte existe déjà avec cet e-mail : connectez-vous, puis complétez votre profil pro."), "error")
            return redirect(url_for("login"))
        uid = cur.lastrowid
        if role == "pro":
            db.execute("UPDATE users SET profession = ? WHERE id = ?", ("architecte" if kind == "architecte" else "artisan", uid))
        if role == "fournisseur":
            db.execute("UPDATE users SET supplier_terms_at = ? WHERE id = ?", (M.now_iso(), uid))
        docs = [{"f": n, "k": f.get("doc_kind") if f.get("doc_kind") in DOC_KINDS else "autre"}
                for n in _save_files(request.files.getlist("docs")[:MAX_DOCS], _dir(uid), False)]
        works = _save_files(request.files.getlist("works")[:MAX_WORKS], _dir(uid), True)
        db.execute("INSERT INTO pro_profiles (user_id, kind, trades, zones, company, rccm, years, about, docs, works, created_at) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (uid, kind, json.dumps(trades), (f.get("zones") or "").strip()[:200], (f.get("company") or "").strip()[:120] or None,
                    (f.get("rccm") or "").strip()[:60] or None, M.to_int(f.get("years"), None), (f.get("about") or "").strip()[:800] or None,
                    json.dumps(docs), json.dumps(works), M.now_iso()))
        _alert_team(db, name)
        db.commit()
        M.start_session(db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())
        flash(_("Profil envoyé. L'équipe vérifie vos pièces sous 48 h ; ensuite les propriétaires vous trouvent dans l'annuaire."), "ok")
        return redirect(url_for("pro_profile_edit"))
    return render_template("pro_signup.html", f={}, KINDS=M.tr(KINDS), TRADES=M.tr(TRADES), DOC_KINDS=M.tr(DOC_KINDS))


def _alert_team(db, name):
    admins = [r[0] for r in db.execute("SELECT id FROM users WHERE is_admin = 1").fetchall()]
    M.notify(None, admins, M.L("Profil pro à vérifier"), M.L("%(n)s demande la publication de son profil.", n=name), "/admin/pros", db=db)


def profile_edit():
    me = M.current_user()
    db = M.get_db()
    pr = profile_of(me["id"])
    if request.method == "POST":
        f = request.form
        kind = f.get("kind") if f.get("kind") in KINDS else (pr["kind"] if pr else "artisan")
        trades = [t for t in f.getlist("trades") if t in TRADES]
        docs = (pr["docs_l"] if pr else []) + [{"f": n, "k": f.get("doc_kind") if f.get("doc_kind") in DOC_KINDS else "autre"}
                                               for n in _save_files(request.files.getlist("docs")[:MAX_DOCS], _dir(me["id"]), False)]
        works = (pr["works_l"] if pr else []) + _save_files(request.files.getlist("works")[:MAX_WORKS], _dir(me["id"]), True)
        vals = (kind, json.dumps(trades), (f.get("zones") or "").strip()[:200], (f.get("company") or "").strip()[:120] or None,
                (f.get("rccm") or "").strip()[:60] or None, M.to_int(f.get("years"), None), (f.get("about") or "").strip()[:800] or None,
                json.dumps(docs[:MAX_DOCS * 2]), json.dumps(works[-MAX_WORKS * 2:]), M.now_iso())
        if pr:
            db.execute("UPDATE pro_profiles SET kind = ?, trades = ?, zones = ?, company = ?, rccm = ?, years = ?, about = ?, docs = ?, works = ?, "
                       "updated_at = ?, status = CASE WHEN status = 'refuse' THEN 'en_attente' ELSE status END WHERE user_id = ?", vals + (me["id"],))
        else:
            db.execute("INSERT INTO pro_profiles (kind, trades, zones, company, rccm, years, about, docs, works, updated_at, user_id, created_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", vals + (me["id"], M.now_iso()))
            _alert_team(db, me["name"])
        db.execute("UPDATE users SET verify_requested = 1 WHERE id = ?", (me["id"],))
        db.commit()
        flash(_("Profil enregistré."), "ok")
        return redirect(url_for("pro_profile_edit"))
    invites = db.execute("SELECT i.*, p.name AS project_name, p.address, u.name AS owner_name FROM pro_invites i JOIN projects p ON p.id = i.project_id "
                         "JOIN users u ON u.id = i.owner_id WHERE i.pro_id = ? ORDER BY i.id DESC LIMIT 20", (me["id"],)).fetchall()
    return render_template("pro_profile_edit.html", pr=pr, st=stats_of(me["id"]), invites=invites, KINDS=M.tr(KINDS), TRADES=M.tr(TRADES),
                           DOC_KINDS=M.tr(DOC_KINDS))


def pro_file(uid, name):
    """Les photos de réalisations : visibles de tout compte connecté. Les pièces : seulement le pro lui-même et l'équipe."""
    me = M.current_user()
    pr = profile_of(uid)
    if not pr:
        abort(404)
    if name in pr["works_l"]:
        return send_from_directory(_dir(uid), name, max_age=86400)
    if name in [d["f"] for d in pr["docs_l"]] and (me["id"] == uid or M.can("users", me) or me["is_admin"]):
        return send_from_directory(_dir(uid), name, max_age=0)
    abort(404)


# ------------------------------------------------------------------ vérification par l'équipe
def admin_pros():
    db = M.get_db()
    if request.method == "POST":
        uid = M.to_int(request.form.get("uid"))
        act = request.form.get("action")
        pr = profile_of(uid)
        if not pr or act not in ("verifier", "refuser"):
            abort(400)
        if act == "verifier":
            db.execute("UPDATE pro_profiles SET status = 'verifie', refuse_reason = NULL, reviewed_by = ?, reviewed_at = ? WHERE user_id = ?",
                       (M.current_user()["id"], M.now_iso(), uid))
            db.execute("UPDATE users SET verified = 1, verify_requested = 1 WHERE id = ?", (uid,))
            msg = M.L("Votre profil pro est vérifié : les propriétaires vous trouvent dans l'annuaire Fondarox.")
        else:
            why = (request.form.get("reason") or "").strip()[:300] or _("Pièces insuffisantes")
            db.execute("UPDATE pro_profiles SET status = 'refuse', refuse_reason = ?, reviewed_by = ?, reviewed_at = ? WHERE user_id = ?",
                       (why, M.current_user()["id"], M.now_iso(), uid))
            msg = M.L("Votre profil pro n'est pas encore publié : %(r)s. Complétez-le puis renvoyez-le.", r=why)
        M.notify(None, [uid], M.L("Votre profil pro"), msg, "/pro/profil", important=True, db=db)
        db.commit()
        flash(_("Profil mis à jour."), "ok")
        return redirect(url_for("admin_pros"))
    rows = db.execute("SELECT p.*, u.name, u.email, u.phone FROM pro_profiles p JOIN users u ON u.id = p.user_id "
                      "ORDER BY (p.status = 'en_attente') DESC, p.created_at DESC LIMIT 200").fetchall()
    items = [dict(r, trades_l=_j(r["trades"], []), docs_l=_j(r["docs"], []), works_l=_j(r["works"], [])) for r in rows]
    return render_template("admin_pros.html", items=items, KINDS=M.tr(KINDS), TRADES=M.tr(TRADES), DOC_KINDS=M.tr(DOC_KINDS))


# ------------------------------------------------------------------ annuaire et choix des artisans
def directory():
    db = M.get_db()
    metier = request.args.get("metier", "")
    zone = (request.args.get("zone") or "").strip()[:60]
    rows = db.execute("SELECT p.*, u.name, u.zone AS uzone, u.id AS uid FROM pro_profiles p JOIN users u ON u.id = p.user_id "
                      "WHERE p.status = 'verifie' AND u.blocked = 0 AND u.deleted = 0").fetchall()
    items = []
    for r in rows:
        trades = _j(r["trades"], [])
        if metier and metier not in trades and metier != r["kind"]:
            continue
        if zone and zone.lower() not in (r["zones"] or "").lower():
            continue
        items.append(dict(r, trades_l=trades, works_l=_j(r["works"], []), st=stats_of(r["user_id"])))
    # Les chefs et entrepreneurs déjà vérifiés par l'ancien circuit apparaissent aussi
    known = {i["user_id"] for i in items}
    if not metier or metier == "chef":
        for u in db.execute("SELECT * FROM users WHERE verified = 1 AND verify_requested = 1 AND blocked = 0 AND deleted = 0 AND "
                            "(role = 'chef' OR (role = 'pro' AND profession = 'entrepreneur'))").fetchall():
            if u["id"] in known or (zone and zone.lower() not in (u["zone"] or "").lower()):
                continue
            items.append({"user_id": u["id"], "uid": u["id"], "name": u["name"], "kind": "chef", "trades_l": [], "zones": u["zone"] or "",
                          "company": None, "years": None, "works_l": [], "st": stats_of(u["id"])})
    items.sort(key=lambda i: (-(i["st"]["avg"] or 0), -i["st"]["photos"], i["name"]))
    return render_template("pro_directory.html", items=items, metier=metier, zone=zone, KINDS=M.tr(KINDS), TRADES=M.tr(TRADES))


def public_profile(uid):
    db = M.get_db()
    me = M.current_user()
    u = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    pr = profile_of(uid)
    if not u or u["deleted"]:
        abort(404)
    if not ((pr and pr["status"] == "verifie") or u["verified"] or me["id"] == uid or me["is_admin"]):
        abort(404)
    mine = [p for p in M.user_projects(me) if M.project_role(p, me) == "owner"] if me["role"] in ("proprio", "pro") else []
    if request.method == "POST":
        act = request.form.get("action")
        if act == "invite":
            p = next((x for x in mine if x["id"] == M.to_int(request.form.get("project_id"))), None)
            if not p:
                abort(403)
            if db.execute("SELECT 1 FROM pro_invites WHERE project_id = ? AND pro_id = ? AND status = 'envoyee'", (p["id"], uid)).fetchone():
                flash(_("Une proposition est déjà en attente pour ce chantier."), "error")
                return redirect(url_for("pro_public", uid=uid))
            trade = request.form.get("trade") if request.form.get("trade") in TRADES else None
            msg = (request.form.get("message") or "").strip()[:500] or None
            db.execute("INSERT INTO pro_invites (project_id, pro_id, owner_id, trade, message, created_at) VALUES (?,?,?,?,?,?)",
                       (p["id"], uid, me["id"], trade, msg, M.now_iso()))
            M.notify(p["id"], [uid], M.L("Proposition de mission"), M.L("%(n)s vous propose une mission sur « %(p)s » (%(a)s).", n=me["name"],
                                                                          p=p["name"], a=p["address"] or ""), "/pro/profil", important=True, db=db)
            db.commit()
            flash(_("Proposition envoyée. Vous êtes prévenu dès que %(n)s répond.", n=u["name"]), "ok")
            return redirect(url_for("pro_public", uid=uid))
        if act == "review":
            p = next((x for x in mine if x["id"] == M.to_int(request.form.get("project_id"))), None)
            worked = p and (p["chef_id"] == uid or db.execute("SELECT 1 FROM project_members WHERE project_id = ? AND user_id = ?",
                                                              (p["id"], uid)).fetchone())
            rating = M.to_int(request.form.get("rating"), 0)
            if not worked or not 1 <= rating <= 5:
                flash(_("Vous pouvez noter un professionnel qui a travaillé sur un de vos chantiers."), "error")
                return redirect(url_for("pro_public", uid=uid))
            com = (request.form.get("comment") or "").strip()[:600] or None
            cr = db.execute("SELECT contractor_id FROM contractor_reviews WHERE project_id = ? AND author_id = ?", (p["id"], me["id"])).fetchone()
            if cr and cr[0] == uid:
                db.execute("UPDATE contractor_reviews SET rating = ?, comment = ?, created_at = ? WHERE project_id = ? AND author_id = ?",
                           (rating, com, M.now_iso(), p["id"], me["id"]))
            elif db.execute("SELECT 1 FROM pro_reviews WHERE project_id = ? AND author_id = ? AND pro_id = ?", (p["id"], me["id"], uid)).fetchone():
                db.execute("UPDATE pro_reviews SET rating = ?, comment = ?, created_at = ? WHERE project_id = ? AND author_id = ? AND pro_id = ?",
                           (rating, com, M.now_iso(), p["id"], me["id"], uid))
            else:
                db.execute("INSERT INTO pro_reviews (project_id, author_id, pro_id, rating, comment, created_at) VALUES (?,?,?,?,?,?)",
                           (p["id"], me["id"], uid, rating, com, M.now_iso()))
            db.commit()
            flash(_("Merci pour votre avis."), "ok")
            return redirect(url_for("pro_public", uid=uid))
        abort(400)
    reviews = []
    mine_ids = {x["id"] for x in mine}
    for r in db.execute(f"SELECT r.*, a.name AS author, p.commune FROM ({REVIEWS_SQL}) r JOIN users a ON a.id = r.author_id "
                        "JOIN projects p ON p.id = r.project_id WHERE r.pro_id = ? ORDER BY r.created_at DESC LIMIT 30", (uid,)).fetchall():
        r = dict(r)
        if r["project_id"] not in mine_ids and not me["is_admin"]:
            parts = (r["author"] or "").split()
            r["author"] = (parts[0] + (" " + parts[-1][:1] + "." if len(parts) > 1 else "")) if parts else _("Un propriétaire")
        reviews.append(r)
    worked_on = [p for p in mine if p["chef_id"] == uid or db.execute(
        "SELECT 1 FROM project_members WHERE project_id = ? AND user_id = ?", (p["id"], uid)).fetchone()]
    return render_template("pro_public.html", u=u, pr=pr, st=stats_of(uid), reviews=reviews, mine=mine, worked_on=worked_on,
                           KINDS=M.tr(KINDS), TRADES=M.tr(TRADES))


def answer_invite(inv_id):
    db = M.get_db()
    me = M.current_user()
    inv = db.execute("SELECT * FROM pro_invites WHERE id = ? AND pro_id = ?", (inv_id, me["id"])).fetchone()
    if not inv or inv["status"] != "envoyee":
        abort(404)
    ok = request.form.get("action") == "accepter"
    p = db.execute("SELECT * FROM projects WHERE id = ?", (inv["project_id"],)).fetchone()
    db.execute("UPDATE pro_invites SET status = ?, answered_at = ? WHERE id = ?", ("acceptee" if ok else "refusee", M.now_iso(), inv_id))
    if ok:
        if me["role"] == "chef" and not p["chef_id"]:
            db.execute("UPDATE projects SET chef_id = ? WHERE id = ?", (me["id"], p["id"]))
        elif not db.execute("SELECT 1 FROM project_members WHERE project_id = ? AND user_id = ?", (p["id"], me["id"])).fetchone():
            role = "architecte" if me["profession"] == "architecte" else "entrepreneur" if me["role"] == "chef" else "artisan"
            db.execute("INSERT INTO project_members (project_id, user_id, role, created_at) VALUES (?,?,?,?)", (p["id"], me["id"], role, M.now_iso()))
        M.log(p["id"], M.L("%(n)s rejoint le chantier (%(t)s)", n=me["name"], t=TRADES.get(inv["trade"] or "", "") or KINDS.get(
            (profile_of(me["id"]) or {}).get("kind", ""), "")), db)
    M.notify(p["id"], [inv["owner_id"]], M.L("Mission acceptée") if ok else M.L("Mission déclinée"),
             M.L("%(n)s a accepté de travailler sur « %(p)s ».", n=me["name"], p=p["name"]) if ok else
             M.L("%(n)s n'est pas disponible pour « %(p)s ».", n=me["name"], p=p["name"]), url_for("pro_public", uid=me["id"]), db=db)
    db.commit()
    flash(_("Vous avez rejoint le chantier.") if ok else _("Proposition déclinée."), "ok")
    return redirect(url_for("project", project_id=p["id"]) if ok else url_for("pro_profile_edit"))


def demo(db, ago):
    """Trois artisans vérifiés dans l'annuaire, un en attente de vérification."""
    pw = generate_password_hash("Demo-Chantier-2026")
    def add(name, email, kind, trades, zones, company, years, about, status, profession="artisan"):
        if db.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
            return None
        uid = db.execute("INSERT INTO users (name, email, phone, password_hash, role, created_at, zone, bio, terms_at, lang, verify_requested, verified, "
                         "profession) VALUES (?,?,?,?,?,?,?,?,?,?,1,?,?)",
                         (name, email, "07 00 00 01 %02d" % (len(name) % 90), pw, "pro", ago(90), zones, about, ago(90), "fr",
                          1 if status == "verifie" else 0, profession)).lastrowid
        db.execute("INSERT INTO pro_profiles (user_id, kind, trades, zones, company, years, about, docs, works, status, created_at, reviewed_at) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (uid, kind, json.dumps(trades), zones, company, years, about,
                                                        json.dumps([{"f": "rccm-demo.pdf", "k": "rccm"}]), "[]", status, ago(80),
                                                        ago(78) if status == "verifie" else None))
        return uid
    el = add("Yao Électricité (démo)", "electricien@demo.fondarox.ci", "artisan", ["electricien"], "Bingerville, Cocody, Abidjan", "Yao Électricité",
             12, "Installation électrique complète de maisons et immeubles, mise en conformité.", "verifie")
    add("Plomberie Kouassi (démo)", "plombier@demo.fondarox.ci", "artisan", ["plombier", "etancheur"], "Bingerville, Abidjan", None, 8,
        "Plomberie, sanitaires, étanchéité des toitures-terrasses.", "verifie")
    add("Atelier Fofana (démo)", "carreleur@demo.fondarox.ci", "artisan", ["carreleur", "peintre"], "Abidjan, Grand-Bassam", None, 6,
        "Carrelage, faïence et peinture de finition.", "verifie")
    add("Archi Bâtir (démo)", "archi.batir@demo.fondarox.ci", "architecte", [], "Abidjan", "Archi Bâtir SARL", 15,
        "Plans, permis de construire, suivi de chantier.", "en_attente", profession="architecte")
    villa = db.execute("SELECT id, owner_id FROM projects WHERE name = 'Villa R+1 à Bingerville'").fetchone()
    if el and villa:
        db.execute("INSERT INTO project_members (project_id, user_id, role, created_at) VALUES (?,?,?,?)", (villa["id"], el, "artisan", ago(20)))
        db.execute("INSERT INTO pro_reviews (project_id, author_id, pro_id, rating, comment, created_at) VALUES (?,?,?,?,?,?)",
                   (villa["id"], villa["owner_id"], el, 5,
                    "Gaines posées avant le coulage comme prévu, travail propre.", ago(10)))


def _wrap_register(view):
    """Inscription particulier : on garde où vit la personne (diaspora ou sur place) pour lui parler juste (euros, décalage, preuves)."""
    def wrapped(*a, **kw):
        resp = view(*a, **kw)
        try:
            if request.method == "POST" and getattr(resp, "status_code", 200) in (302, 303):
                res = request.form.get("residence")
                email = (request.form.get("email") or "").strip().lower()
                if res in ("diaspora", "local") and email:
                    db = M.get_db()
                    db.execute("UPDATE users SET residence = ? WHERE lower(email) = ? AND residence IS NULL", (res, email))
                    db.commit()
        except Exception:
            pass
        return resp
    wrapped.__name__ = view.__name__
    return wrapped


def init(module):
    global M, _
    M = module
    _ = M._
    M.SCHEMA += SCHEMA
    M.MIGRATIONS.setdefault("users", []).append(("residence", "TEXT"))
    M.app.view_functions["register"] = _wrap_register(M.app.view_functions["register"])
    M.MEMBER_ROLES.setdefault("artisan", "artisan")
    M.MEMBER_ACCESS.setdefault("artisan", "intervenant")
    M.MEMBER_RIGHTS.setdefault("artisan", set())
    M.PROFESSIONS.setdefault("artisan", "Artisan")
    app = M.app
    app.add_url_rule("/pro", "pro_page", pro_page)
    app.add_url_rule("/pro/inscription", "pro_signup", signup, methods=["GET", "POST"])
    app.add_url_rule("/pro/profil", "pro_profile_edit", M.login_required(profile_edit), methods=["GET", "POST"])
    app.add_url_rule("/pro/fichier/<int:uid>/<name>", "pro_file", M.login_required(pro_file))
    app.add_url_rule("/pro/annuaire", "pro_directory", M.login_required(directory))
    app.add_url_rule("/pro/<int:uid>", "pro_public", M.login_required(public_profile), methods=["GET", "POST"])
    app.add_url_rule("/pro/propositions/<int:inv_id>", "pro_answer", M.login_required(answer_invite), methods=["POST"])
    app.add_url_rule("/admin/pros", "admin_pros", M.admin_required(admin_pros, perm="users"), methods=["GET", "POST"])
    app.jinja_env.globals.update(pro_profile_of=profile_of, PRO_KINDS=KINDS, PRO_TRADES=TRADES)
