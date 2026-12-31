"""« Décider » : tout ce qui attend le propriétaire, sur tous ses chantiers, dans une seule pile de cartes.

- Étapes terminées à payer : la carte montre la preuve et l'avis avant paiement ; le geste ouvre la page de décision
  (on ne paie jamais d'un simple glissement).
- Photos et objectifs du jour des dernières 48 h : un glissement à droite les approuve (avec 5 s pour annuler),
  à gauche ouvre la contestation avec un motif.
- Achats, travaux en plus et contrôles qualité : une carte qui mène à la bonne page.

Le même module fournit la barre du bas du propriétaire, identique sur toutes les pages
(Accueil · Chantier · Décider · Preuves · Messages), et la phrase d'état de l'accueil (« Est-ce que ça va ? »).
"""
from datetime import datetime, timedelta, timezone

from flask import abort, g, jsonify, render_template, request, url_for

M = None
_ = None
MIGRATIONS = {"proofs": [("owner_ok_at", "TEXT")], "daily_goals": [("owner_ok_at", "TEXT")]}
QUIET_DAYS = 5          # au-delà, l'accueil signale qu'aucune photo n'est arrivée


def _cutoff(hours):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")


def _days(iso):
    try:
        t = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - t).total_seconds() / 86400


def _owned(me):
    return M.get_db().execute("SELECT * FROM projects WHERE owner_id = ? ORDER BY id", (me["id"],)).fetchall()


# ------------------------------------------------------------------ la pile
def deck(me=None):
    """Cartes à décider, de la plus importante à la moins urgente. Calculé une fois par requête."""
    me = me or M.current_user()
    if not me:
        return []
    if "_deck" in g:
        return g._deck
    db = M.get_db()
    projects = _owned(me)
    out = []
    if not projects:
        g._deck = out
        return out
    ids = [p["id"] for p in projects]
    names = {p["id"]: p["name"] for p in projects}
    byid = {p["id"]: p for p in projects}
    marks = ",".join("?" * len(ids))
    # 1. étapes terminées : l'argent
    for st in db.execute(f"SELECT * FROM steps WHERE project_id IN ({marks}) AND status = 'declare' ORDER BY declared_at", ids):
        cov = db.execute("SELECT id FROM proofs WHERE step_id = ? AND ok = 1 AND (kind IS NULL OR kind != 'video' OR thumb IS NOT NULL) "
                         "ORDER BY id DESC LIMIT 1", (st["id"],)).fetchone()
        n = db.execute("SELECT COUNT(*) FROM proofs WHERE step_id = ? AND ok = 1", (st["id"],)).fetchone()[0]
        try:
            v = M.app.jinja_env.globals["pay_verdict"](byid[st["project_id"]], st)
        except Exception:
            v = None
        out.append({"kind": "step", "id": st["id"], "pid": st["project_id"], "project": names[st["project_id"]],
                    "kicker": _("Étape terminée · à payer"), "title": _("%(s)s terminée", s=st["name"]),
                    "sub": _("%(n)s photo(s) vérifiée(s) sur place", n=n), "amount": st["amount"], "img": cov["id"] if cov else None,
                    "verdict": v, "at": st["declared_at"],
                    "url": url_for("pay_screen", project_id=st["project_id"], step_id=st["id"]), "rank": 0})
    # 2. achats et travaux en plus
    for r in db.execute(f"SELECT * FROM purchase_requests WHERE project_id IN ({marks}) AND status IN ('demande', 'acceptee') ORDER BY id", ids):
        out.append({"kind": "link", "id": r["id"], "pid": r["project_id"], "project": names[r["project_id"]],
                    "kicker": _("Achat à approuver") if r["status"] == "demande" else _("Achat accepté · à payer"), "title": r["title"],
                    "sub": r["supplier"] or _("Le chef attend votre accord"), "amount": r["amount"], "img": None, "at": None,
                    "url": url_for("purchases_page", project_id=r["project_id"]), "rank": 1, "icon": "bill"})
    for r in db.execute(f"SELECT * FROM change_orders WHERE project_id IN ({marks}) AND status = 'proposee' ORDER BY id", ids):
        out.append({"kind": "link", "id": r["id"], "pid": r["project_id"], "project": names[r["project_id"]],
                    "kicker": _("Travaux en plus proposés"), "title": r["title"], "sub": r["reason"] or _("À accepter ou refuser"),
                    "amount": r["amount"], "img": None, "at": None,
                    "url": url_for("change_orders_page", project_id=r["project_id"]), "rank": 1, "icon": "steps"})
    # 3. contrôles qualité et réception
    for p in projects:
        for q in M.quality_todo(db, p, me):
            out.append({"kind": "link", "id": None, "pid": p["id"], "project": p["name"], "kicker": _("Contrôle à faire"),
                        "title": q.get("title"), "sub": q.get("sub"), "amount": None, "img": None, "at": None,
                        "url": q.get("url"), "rank": 0 if q.get("urgent") else 2, "icon": "shield", "urgent": q.get("urgent")})
    # 4. photos des dernières 48 h, encore contestables
    since = _cutoff(M.CONTEST.WINDOW_H)
    for r in db.execute(f"SELECT pr.id, pr.project_id, pr.step_id, pr.created_at, s.name AS step FROM proofs pr JOIN steps s ON s.id = pr.step_id "
                        f"WHERE pr.project_id IN ({marks}) AND pr.ok = 1 AND pr.contested_at IS NULL AND pr.owner_ok_at IS NULL "
                        "AND pr.created_at >= ? AND s.status NOT IN ('paye', 'versement') "
                        "AND (pr.kind IS NULL OR pr.kind != 'video' OR pr.thumb IS NOT NULL) ORDER BY pr.created_at DESC LIMIT 12", ids + [since]):
        out.append({"kind": "photo", "id": r["id"], "pid": r["project_id"], "project": names[r["project_id"]],
                    "kicker": _("Nouvelle photo vérifiée"), "title": r["step"], "sub": _("Prise sur place, position et heure vérifiées"),
                    "amount": None, "img": r["id"], "at": r["created_at"],
                    "ok_url": url_for("decide_photo_ok", proof_id=r["id"]), "undo_url": url_for("decide_photo_undo", proof_id=r["id"]),
                    "contest_url": url_for("contest_photo", proof_id=r["id"]), "url": url_for("contest_photo", proof_id=r["id"]), "rank": 3})
    # 5. objectifs du jour déclarés faits ou en partie
    for r in db.execute(f"SELECT dg.*, s.name AS step FROM daily_goals dg LEFT JOIN steps s ON s.id = dg.step_id WHERE dg.project_id IN ({marks}) "
                        "AND dg.closed_at >= ? AND dg.contested_at IS NULL AND dg.owner_ok_at IS NULL AND dg.result IN ('fait', 'partiel') "
                        "ORDER BY dg.closed_at DESC LIMIT 12", ids + [since]):
        done = r["result"] == "fait"
        out.append({"kind": "goal", "id": r["id"], "pid": r["project_id"], "project": names[r["project_id"]],
                    "kicker": _("Objectif du jour · fait") if done else _("Objectif du jour · fait en partie"),
                    "title": r["label"], "sub": r["step"] or "", "amount": None, "img": r["proof_id"], "at": r["closed_at"],
                    "ok_url": url_for("decide_goal_ok", project_id=r["project_id"], goal_id=r["id"]),
                    "undo_url": url_for("decide_goal_undo", project_id=r["project_id"], goal_id=r["id"]),
                    "contest_url": url_for("contest_goal", project_id=r["project_id"], goal_id=r["id"]),
                    "url": url_for("daily_goals", project_id=r["project_id"], jour=r["day"]), "rank": 4})
    out.sort(key=lambda c: (c["rank"], -(_days(c["at"]) or 0) if c["kind"] in ("photo", "goal") else 0))
    g._deck = out
    return out


def deck_count(me=None):
    return len(deck(me))


# ------------------------------------------------------------------ « Est-ce que ça va ? »
def pulse(cards):
    """La phrase en haut de l'accueil : un niveau (ok, hot, warn), un titre, une ligne, une action, et la photo du jour."""
    db, me = M.get_db(), M.current_user()
    d = deck(me)
    money = [c for c in d if c["kind"] == "step"]
    photo = None
    ids = [c[0]["id"] for c in cards or []]
    if ids:
        marks = ",".join("?" * len(ids))
        r = db.execute(f"SELECT pr.id, pr.project_id, pr.created_at, s.name AS step, p.name AS project FROM proofs pr "
                       f"JOIN steps s ON s.id = pr.step_id JOIN projects p ON p.id = pr.project_id WHERE pr.project_id IN ({marks}) AND pr.ok = 1 "
                       "AND (pr.kind IS NULL OR pr.kind != 'video' OR pr.thumb IS NOT NULL) ORDER BY pr.created_at DESC LIMIT 1", ids).fetchone()
        if r:
            photo = dict(r)
            photo["days"] = _days(r["created_at"])
    quiet = []
    for p, s, pred in cards or []:
        if pred and pred.get("done"):
            continue
        last = db.execute("SELECT MAX(created_at) FROM proofs WHERE project_id = ? AND ok = 1", (p["id"],)).fetchone()[0]
        started = any(x["status"] in ("en_cours", "declare") for x in s["steps"])
        dd = _days(last) if last else None
        if started and (dd is None or dd >= QUIET_DAYS):
            quiet.append((p, int(dd) if dd is not None else None))
    late = [(p, pred["delay"]) for p, s, pred in cards or [] if pred and not pred.get("done") and pred.get("delay", 0) > 7]
    chips = []
    if quiet:
        p, dd = quiet[0]
        chips.append({"level": "warn", "text": (_("%(p)s : aucune photo depuis %(n)s jours", p=p["name"], n=dd) if dd else _("%(p)s : aucune photo encore", p=p["name"])),
                      "url": url_for("chat_page", project_id=p["id"])})
    if late:
        chips.append({"level": "warn", "text": _("%(p)s : retard prévu de %(n)s jours", p=late[0][0]["name"], n=late[0][1]),
                      "url": url_for("project", project_id=late[0][0]["id"])})
    if money:
        c = money[0]
        extra = len(d) - 1
        sub = _("%(p)s · %(a)s FCFA", p=c["project"], a=M.compact(c["amount"]))
        if extra:
            sub += " · " + _("et %(n)s autre(s) chose(s) à voir", n=extra)
        return {"level": "hot", "title": _("%(s)s : à vous de décider", s=c["title"]), "sub": sub,
                "cta": _("Décider"), "url": url_for("decide_page"), "chips": chips, "photo": photo, "n": len(d)}
    if quiet:
        p, dd = quiet[0]
        return {"level": "warn", "title": _("Le chantier est silencieux"),
                "sub": _("Aucune photo depuis %(n)s jours sur %(p)s.", n=dd, p=p["name"]) if dd else _("Aucune photo encore sur %(p)s.", p=p["name"]),
                "cta": _("Demander une photo"), "url": url_for("chat_page", project_id=p["id"]), "chips": chips[1:], "photo": photo, "n": len(d)}
    if d:
        return {"level": "ok", "title": _("Tout avance"), "sub": _("%(n)s chose(s) à regarder quand vous aurez une minute.", n=len(d)),
                "cta": _("Voir"), "url": url_for("decide_page"), "chips": chips, "photo": photo, "n": len(d)}
    if not cards:
        return None
    return {"level": "ok", "title": _("Tout avance"), "sub": _("Rien à décider. Vous serez prévenu dès qu'une étape est terminée."),
            "cta": None, "url": None, "chips": chips, "photo": photo, "n": 0}


# ------------------------------------------------------------------ barre du bas du propriétaire
def focus_project(me):
    """Le chantier vers lequel pointent Chantier, Preuves et Messages hors d'un chantier."""
    if "_focus" in g:
        return g._focus
    ps = _owned(me)
    d = deck(me)
    f = None
    if ps:
        counts = {}
        for c in d:
            counts[c["pid"]] = counts.get(c["pid"], 0) + 1
        last = request.cookies.get("cv_last_project")
        f = next((p for p in ps if str(p["id"]) == last), None) or (max(ps, key=lambda p: (counts.get(p["id"], 0), p["id"])) if counts else ps[-1])
    g._focus = f
    return f


def owner_nav(p=None):
    """Les 5 onglets du propriétaire, ou None si la page n'est pas celle d'un propriétaire."""
    me = M.current_user()
    if not me:
        return None
    if p is not None and getattr(p, "keys", None) and "owner_id" in p.keys():
        if M.project_role(p, me) != "owner":
            return None
        fp = p
    else:
        if me["role"] != "proprio" or M.is_pilot(me):
            return None
        fp = focus_project(me)
    ep = request.endpoint or ""
    tab = request.args.get("onglet") or (request.view_args or {}).get("onglet") or ""
    in_project = p is not None
    on = "home" if ep == "home" else ""
    if ep in ("decide_page", "step_page", "contest_photo", "pay_screen") or tab == "valider":
        on = "decide"
    elif tab == "preuves" or ep in ("proofs_page", "proof_map"):
        on = "proofs"
    elif ep in ("chat_page",):
        on = "chat"
    elif in_project or ep in ("my_site",):
        on = "site"
    items = [{"key": "home", "label": _("Accueil"), "icon": "home", "url": url_for("home")}]
    if fp:
        items += [{"key": "site", "label": _("Chantier"), "icon": "steps", "url": url_for("project", project_id=fp["id"])},
                  {"key": "decide", "label": _("Décider"), "icon": "check", "url": url_for("decide_page"), "center": True, "badge": deck_count(me)},
                  {"key": "proofs", "label": _("Preuves"), "icon": "cam", "url": url_for("project", project_id=fp["id"], onglet="preuves")},
                  {"key": "chat", "label": _("Messages"), "icon": "chat", "url": url_for("chat_page", project_id=fp["id"]),
                   "badge": M.chat_unread(fp["id"])}]
    else:
        items += [{"key": "new", "label": _("Nouveau chantier"), "icon": "steps", "url": url_for("new_project"), "center": True}]
    for it in items:
        it["on"] = it["key"] == on
    return {"items": items, "project": fp}


# ------------------------------------------------------------------ pages et gestes
def page():
    me = M.current_user()
    cards = deck(me)
    return render_template("decider.html", cards=cards, steps=[c for c in cards if c["kind"] == "step"],
                           swipe=[c for c in cards if c["kind"] in ("photo", "goal")], links=[c for c in cards if c["kind"] == "link"])


def _own_proof(proof_id):
    db = M.get_db()
    pr = db.execute("SELECT pr.*, p.owner_id FROM proofs pr JOIN projects p ON p.id = pr.project_id WHERE pr.id = ?", (proof_id,)).fetchone()
    if not pr or pr["owner_id"] != M.current_user()["id"]:
        abort(404)
    return db, pr


def _own_goal(project_id, goal_id):
    M.load_project(project_id, roles=("owner",))
    db = M.get_db()
    gl = db.execute("SELECT * FROM daily_goals WHERE id = ? AND project_id = ?", (goal_id, project_id)).fetchone()
    if not gl or not gl["closed_at"]:
        abort(404)
    return db, gl


def photo_ok(proof_id):
    db, pr = _own_proof(proof_id)
    if pr["contested_at"]:
        return jsonify(ok=False, error=_("Cette photo est déjà contestée.")), 409
    db.execute("UPDATE proofs SET owner_ok_at = ? WHERE id = ? AND owner_ok_at IS NULL", (M.now_iso(), proof_id))
    db.commit()
    return jsonify(ok=True, left=deck_count())


def photo_undo(proof_id):
    db, pr = _own_proof(proof_id)
    db.execute("UPDATE proofs SET owner_ok_at = NULL WHERE id = ?", (proof_id,))
    db.commit()
    return jsonify(ok=True)


def goal_ok(project_id, goal_id):
    db, gl = _own_goal(project_id, goal_id)
    if gl["contested_at"]:
        return jsonify(ok=False, error=_("Cet objectif est déjà contesté.")), 409
    db.execute("UPDATE daily_goals SET owner_ok_at = ? WHERE id = ? AND owner_ok_at IS NULL", (M.now_iso(), goal_id))
    db.commit()
    return jsonify(ok=True, left=deck_count())


def goal_undo(project_id, goal_id):
    db, gl = _own_goal(project_id, goal_id)
    db.execute("UPDATE daily_goals SET owner_ok_at = NULL WHERE id = ?", (goal_id,))
    db.commit()
    return jsonify(ok=True)


# ------------------------------------------------------------------ v5 : accueil plein écran et écran « Payer »
EUR_RATE = 655.957      # parité fixe du franc CFA


def eur(amount):
    return round((amount or 0) / EUR_RATE)


def week_stories(pid, days=14, limit=6):
    """Les derniers jours où le chantier a envoyé des photos vérifiées : un rond par jour, du plus récent au plus ancien."""
    db = M.get_db()
    rows = db.execute("SELECT pr.id, pr.created_at FROM proofs pr WHERE pr.project_id = ? AND pr.ok = 1 AND pr.created_at >= ? "
                      "AND (pr.kind IS NULL OR pr.kind = 'photo') ORDER BY pr.created_at DESC LIMIT 80",
                      (pid, _cutoff(days * 24))).fetchall()
    out, seen = [], {}
    today = datetime.now(timezone.utc).date()
    for r in rows:
        d = (r["created_at"] or "")[:10]
        if d not in seen:
            if len(out) >= limit:
                break
            try:
                dd = datetime.fromisoformat(d).date()
            except ValueError:
                continue
            delta = (today - dd).days
            wd = (_("Lun."), _("Mar."), _("Mer."), _("Jeu."), _("Ven."), _("Sam."), _("Dim."))[dd.weekday()]
            label = _("Aujourd'hui") if delta == 0 else _("Hier") if delta == 1 else (wd if delta < 7 else f"{dd.day:02d}/{dd.month:02d}")
            seen[d] = {"day": d, "label": label, "ids": [], "fresh": delta <= 1}
            out.append(seen[d])
        seen[d]["ids"].append(r["id"])
    return out


def home_hero(cards):
    """Le chantier à mettre en grand sur l'accueil, avec sa photo, son avancement et la décision du jour."""
    if not cards:
        return None
    me = M.current_user()
    d = deck(me)
    fp = focus_project(me)
    if not fp:
        return None
    row = next((c for c in cards if c[0]["id"] == fp["id"]), cards[0])
    p, st, pred = row
    db = M.get_db()
    ph = db.execute("SELECT pr.id, pr.created_at, s.name AS step FROM proofs pr JOIN steps s ON s.id = pr.step_id WHERE pr.project_id = ? "
                    "AND pr.ok = 1 AND (pr.kind IS NULL OR pr.kind = 'photo') ORDER BY pr.created_at DESC LIMIT 1", (p["id"],)).fetchone()
    cur = st.get("current")
    if cur is not None and cur["status"] == "declare":
        sub = _("%(s)s terminée · à vous de décider", s=cur["name"])
    elif cur is not None:
        sub = _("%(s)s en cours", s=cur["name"])
    elif pred and pred.get("done"):
        sub = _("Chantier terminé")
    else:
        sub = _("En préparation")
    if pred and not pred.get("done") and pred.get("delay", 0) > 7:
        sub += " · " + _("retard prévu de %(n)s jours", n=pred["delay"])
    mine = [c for c in d if c["pid"] == p["id"]]
    return {"p": p, "s": st, "photo": dict(ph) if ph else None, "days": _days(ph["created_at"]) if ph else None, "sub": sub,
            "pct": st.get("verified_pct", 0), "decision": (mine or d or [None])[0], "more": max(0, len(d) - 1),
            "stories": week_stories(p["id"]), "many": len(cards) > 1}


def pay_page(project_id, step_id):
    p = M.load_project(project_id, roles=("owner",))
    st = M.get_step(project_id, step_id)
    if st["status"] != "declare":
        return M.redirect(url_for("step_page", project_id=project_id, step_id=step_id))
    db = M.get_db()
    steps = db.execute("SELECT id FROM steps WHERE project_id = ? ORDER BY position", (project_id,)).fetchall()
    finance = M.finance_members(db, p)
    blocking = M.blocking_checks(db, step_id)
    insp = M.inspection_missing(db, p, st)
    proofs = db.execute("SELECT id, created_at FROM proofs WHERE step_id = ? AND ok = 1 AND (kind IS NULL OR kind = 'photo') ORDER BY id DESC",
                        (step_id,)).fetchall()
    payee = db.execute("SELECT name, phone FROM users WHERE id = ?", (p["chef_id"],)).fetchone() if p["chef_id"] else None
    return render_template("payer.html", p=p, st=st, idx=next((i + 1 for i, x in enumerate(steps) if x["id"] == step_id), 1), n=len(steps),
                           verification=M.payment_verification(db, p, st), finance=finance, blocking=blocking, insp=insp,
                           proofs=proofs, payee=payee)


def _remember_project(resp):
    """Le dernier chantier ouvert devient celui des onglets Chantier, Preuves et Messages."""
    try:
        pid = (request.view_args or {}).get("project_id")
        if pid and request.method == "GET" and resp.status_code == 200 and g.get("project_role") == "owner":
            if request.cookies.get("cv_last_project") != str(pid):
                resp.set_cookie("cv_last_project", str(pid), max_age=90 * 86400, samesite="Lax", httponly=True)
    except Exception:
        pass
    return resp


def init(module):
    global M, _
    M = module
    _ = M._
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    app = M.app
    app.add_url_rule("/decider", "decide_page", M.login_required(page))
    app.add_url_rule("/decider/photo/<int:proof_id>/ok", "decide_photo_ok", M.login_required(photo_ok), methods=["POST"])
    app.add_url_rule("/decider/photo/<int:proof_id>/annuler", "decide_photo_undo", M.login_required(photo_undo), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/objectifs/<int:goal_id>/ok", "decide_goal_ok", M.login_required(goal_ok), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/objectifs/<int:goal_id>/annuler", "decide_goal_undo", M.login_required(goal_undo), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/etapes/<int:step_id>/payer", "pay_screen", M.login_required(pay_page))
    app.after_request(_remember_project)
    app.jinja_env.globals.update(owner_nav=owner_nav, home_pulse=pulse, decide_deck=deck,
                                  home_hero=home_hero, eur=eur, EUR_RATE=EUR_RATE)
