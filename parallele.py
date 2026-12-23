"""Travaux en parallèle et photos du chef.

- Plusieurs étapes peuvent être en cours en même temps (la plomberie encastrée pendant le gros œuvre,
  l'électricité pendant la plomberie…). Le propriétaire ou le chef en démarre une de plus ; la réception
  attend que tout le reste soit terminé.
- Le chef choisit ce que montre sa photo : une étape en cours, une de ses sous-étapes, ou « photo du jour ».
- Les photos du jour (livraison, problème, vue d'ensemble, sécurité) ne sont rattachées à aucune étape :
  elles passent les mêmes contrôles de lieu, de date et de doublon, vont au journal de chantier et ne comptent
  ni pour déclarer une étape terminée ni pour un paiement.
"""
from datetime import datetime, timezone

M = PG = SUB = None
_ = L = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS journal_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id),
    day TEXT NOT NULL,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    thumb TEXT,
    kind TEXT NOT NULL DEFAULT 'photo',
    tag TEXT,
    note TEXT,
    photo_lat REAL, photo_lng REAL, device_lat REAL, device_lng REAL,
    distance INTEGER,
    ok INTEGER NOT NULL,
    reasons TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS journal_photos_p ON journal_photos(project_id, day);
"""

OPEN = ("en_cours", "declare")
TAGS = ("livraison", "probleme", "ensemble", "securite", "arret")


def tag_label(t):
    return {"livraison": _("Livraison"), "probleme": _("Problème"), "ensemble": _("Vue d'ensemble"),
            "securite": _("Sécurité"), "arret": _("Chantier arrêté")}.get(t, _("Photo du jour"))


def fam_of(st):
    trade = st["trade"] if "trade" in st.keys() and st["trade"] else PG.trade_of({"name": st["name"], "trade": None})
    return PG.FAMILY_OF.get(trade, "fin" if trade == "autre" else "go")


def steps_of(d, pid):
    return d.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (pid,)).fetchall()


def blocked_reason(steps, st):
    """Pourquoi une étape à venir ne peut pas démarrer maintenant (None si elle le peut)."""
    if st["status"] != "attente":
        return _("Cette étape n'est pas à venir.")
    if fam_of(st) == "go":
        # le gros œuvre se fait dans l'ordre : on ne coule pas la dalle haute avant d'avoir monté les murs
        before = [s for s in steps if fam_of(s) == "go" and s["position"] < st["position"]
                  and s["status"] not in M.VALIDATED + ("declare",)]
        if before:
            return _("Gros œuvre : « %(s)s » doit d'abord être déclarée terminée.", s=before[-1]["name"])
    if fam_of(st) == "rec":
        rest = [s for s in steps if fam_of(s) != "rec" and s["status"] not in M.VALIDATED + ("declare",)]
        if rest:
            return _("La réception démarre quand tous les travaux sont déclarés terminés (reste : %(s)s).",
                     s=", ".join(s["name"] for s in rest[:3]) + ("…" if len(rest) > 3 else ""))
    return None


def ctx(p):
    """Pour le chef et le propriétaire : étapes ouvertes, étapes qu'on peut démarrer, cibles de photo."""
    d = M.get_db()
    steps = steps_of(d, p["id"])
    role = M.project_role(p)
    open_ = [s for s in steps if s["status"] in OPEN]
    startable = [s for s in steps if s["status"] == "attente" and not blocked_reason(steps, s)]
    targets = []
    for s in open_:
        if s["status"] != "en_cours":
            continue
        targets.append((str(s["id"]), s["name"], 0))
        for sub in SUB.ensure(d, s):
            if not sub["done"]:
                targets.append(("%s:%s" % (s["id"], sub["id"]), sub["name"], 1))
    d.commit()
    ok = {r[0]: r[1] for r in d.execute("SELECT step_id, COUNT(*) FROM proofs WHERE project_id = ? AND ok = 1 "
                                         "GROUP BY step_id", (p["id"],))}
    return {"open": open_, "startable": startable, "targets": targets, "ok": ok,
            "can_start": role in ("owner", "chef") and bool(startable), "role": role,
            "first": next((s for s in open_ if s["status"] == "en_cours"), None)}


def start_step(project_id, step_id):
    p = M.load_project(project_id, roles=("owner", "chef"))
    d = M.get_db()
    steps = steps_of(d, project_id)
    st = next((s for s in steps if s["id"] == step_id), None)
    if st is None:
        M.abort(404)
    why = blocked_reason(steps, st)
    nxt = M.request.form.get("back") or ""
    back = M.redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else M.url_for("project", project_id=project_id))
    if why:
        M.flash(why, "error")
        return back
    d.execute("UPDATE steps SET status = 'en_cours', started_at = ? WHERE id = ? AND status = 'attente'", (M.now_iso(), step_id))
    me = M.current_user()
    others = [s["name"] for s in steps if s["status"] in OPEN and s["id"] != step_id]
    M.log(project_id, L("Étape « %(name)s » démarrée en parallèle", name=st["name"]) if others
          else L("Étape « %(name)s » démarrée", name=st["name"]))
    if M.project_role(p) == "chef":
        M.notify(project_id, M.owners_of(p, d), L("Étape démarrée"),
                 L("Le chef de chantier démarre « %(name)s »%(o)s.", name=st["name"],
                   o=L(" en même temps que %(s)s", s=", ".join(others)) if others else ""),
                 M.url_for("project", project_id=project_id, onglet="etapes"), db=d)
    elif p["chef_id"]:
        M.notify(project_id, [p["chef_id"]], L("Étape démarrée"),
                 L("Le propriétaire ouvre « %(name)s » : vous pouvez y envoyer des preuves.", name=st["name"]),
                 M.url_for("project", project_id=project_id), db=d)
    M.emit_event(d, project_id, "etape.demarree", {"etape_id": step_id, "etape": st["name"], "parallele": bool(others)})
    d.commit()
    M.flash(_("« %(s)s » est en cours. Les photos peuvent maintenant lui être envoyées.", s=st["name"]), "ok")
    return back


def start_step_form(project_id):
    return start_step(project_id, M.to_int(M.request.form.get("step_id"), 0) or 0)


def parse_target(v):
    v = (v or "").strip()
    if v == "journal":
        return "journal", None, None
    a, _sep, b = v.partition(":")
    return "step", M.to_int(a, None), M.to_int(b, None)


def upload(project_id):
    """Remplace l'envoi de preuve du chef : il choisit l'étape (ou la sous-étape), ou envoie une photo du jour."""
    p = M.load_project(project_id, roles=("chef",))
    d = M.get_db()
    kind, sid, subid = parse_target(M.request.form.get("target"))
    if kind == "journal":
        return journal_upload(p)
    step = d.execute("SELECT * FROM steps WHERE id = ? AND project_id = ?", (sid, project_id)).fetchone() if sid else None
    if step is None:
        step = next((s for s in steps_of(d, project_id) if s["status"] == "en_cours"), None)
    back = M.redirect(M.url_for("project", project_id=project_id))
    if step is None or step["status"] != "en_cours":
        M.flash(_("Aucune étape en cours n'accepte de preuve.") if step is None else
                _("« %(s)s » n'est plus en cours : choisissez une autre étape ou « Photo du jour ».", s=step["name"]), "error")
        return back
    ok, reasons = M.process_proof(p, step, M.current_user())
    if ok is None:
        M.flash(reasons, "error")
        return back
    sub = None
    if subid:
        sub = d.execute("SELECT * FROM substeps WHERE id = ? AND step_id = ?", (subid, step["id"])).fetchone()
        if sub and M.g.get("last_proof_id"):
            d.execute("UPDATE proofs SET substep_id = ? WHERE id = ?", (sub["id"], M.g.last_proof_id))
            d.commit()
    where = step["name"] + (" › " + sub["name"] if sub else "")
    if ok:
        M.flash(_("Preuve vérifiée et envoyée au propriétaire pour « %(s)s ».", s=where), "ok")
    else:
        M.flash(_('Preuve envoyée mais refusée : ') + "; ".join(map(M.I18N.render, reasons)), "error")
    if ok and M.g.get("last_coach_tip"):
        M.flash(_("Conseil : %(t)s", t=M.I18N.render(M.g.last_coach_tip)), "error")
    return back


def journal_upload(p):
    f = M.request.form
    file = M.request.files.get("photo") or M.request.files.get("video")
    back = M.redirect(M.url_for("project", project_id=p["id"]))
    if not file or not file.filename:
        M.flash(_("Prenez une photo ou une vidéo."), "error")
        return back
    m = M.read_media(file)
    if isinstance(m, str):
        M.flash(m, "error")
        return back
    d = M.get_db()
    me = M.current_user()
    place, distance = M.check_place(p, m, f)
    when = M.check_date(d, p, me, m, f, "chef")
    reasons = list(place) + list(when["refused"])
    reasons += M.check_originality(d, p, me, m)["refused"]    # fichier ou image quasi identique à une preuve
    if not reasons and d.execute("SELECT 1 FROM journal_photos WHERE sha256 = ?", (m["sha"],)).fetchone():
        reasons.append(L("Fichier déjà envoyé"))
    ok = 0 if reasons else 1
    tag = f.get("jtag") if f.get("jtag") in TAGS else None
    note = (f.get("note") or "").strip()[:500] or None
    day = datetime.now(timezone.utc).date().isoformat()
    cur = d.execute(
        "INSERT INTO journal_photos (project_id, user_id, day, filename, sha256, thumb, kind, tag, note, photo_lat, photo_lng, "
        "device_lat, device_lng, distance, ok, reasons, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (p["id"], me["id"], day, m["name"], m["sha"], m["thumb"], "video" if m["is_video"] else "photo", tag, note,
         m["lat"], m["lng"], M.to_float(f.get("lat")), M.to_float(f.get("lng")), distance, ok,
         M.I18N.store_list(reasons), M.now_iso()))
    M.log(p["id"], L("Photo du jour envoyée") if ok else L("Photo du jour refusée"))
    if ok and tag in ("probleme", "arret"):
        M.notify(p["id"], M.owners_of(p, d), L("Problème signalé sur le chantier") if tag == "probleme" else L("Chantier arrêté aujourd'hui"),
                 note or L("Photo envoyée par le chef de chantier"),
                 M.url_for("journal_page", project_id=p["id"], _anchor="jp-%s" % cur.lastrowid), important=True, db=d)
    d.commit()
    if ok:
        M.flash(_("Photo du jour ajoutée au journal de chantier. Elle ne compte pas pour valider une étape."), "ok")
    else:
        M.flash(_("Photo du jour refusée : ") + "; ".join(map(M.I18N.render, reasons)), "error")
    return back


def photos(p, limit=60, day=None):
    d = M.get_db()
    q = ("SELECT j.*, u.name AS author FROM journal_photos j JOIN users u ON u.id = j.user_id WHERE j.project_id = ?"
         + (" AND j.day = ?" if day else "") + " ORDER BY j.id DESC LIMIT ?")
    return d.execute(q, (p["id"], day, limit) if day else (p["id"], limit)).fetchall()


def photos_by_day(p, limit=120):
    out = {}
    for r in photos(p, limit):
        out.setdefault(r["day"], []).append(r)
    return out


def _file(project_id, photo_id, thumb):
    r = M.get_db().execute("SELECT * FROM journal_photos WHERE id = ? AND project_id = ?", (photo_id, project_id)).fetchone()
    if r is None:
        M.abort(404)
    M.load_project(project_id, roles=("owner", "chef", "inspecteur", "intervenant", "admin"))
    name = r["thumb"] if thumb and r["thumb"] else r["filename"]
    return M.send_user_file(M.UPLOAD_DIR, name)


def photo(project_id, photo_id):
    return _file(project_id, photo_id, False)


def thumb(project_id, photo_id):
    return _file(project_id, photo_id, True)


def substep_name(sid):
    if not sid:
        return None
    d = M.get_db()
    r = d.execute("SELECT name FROM substeps WHERE id = ?", (sid,)).fetchone()
    return r["name"] if r else None


def init(module, pilotage, soustaches):
    global M, PG, SUB, _, L
    M, PG, SUB = module, pilotage, soustaches
    _, L = M._, M.L
    M.SCHEMA += SCHEMA
    M.MIGRATIONS.setdefault("proofs", []).append(("substep_id", "INTEGER"))
    app = M.app
    lr = M.login_required
    app.add_url_rule("/chantiers/<int:project_id>/etapes/<int:step_id>/demarrer", "start_step", lr(start_step), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/etapes/demarrer", "start_step_form", lr(start_step_form), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/journal/photos/<int:photo_id>", "journal_photo", lr(photo))
    app.add_url_rule("/chantiers/<int:project_id>/journal/photos/<int:photo_id>/vignette", "journal_thumb", lr(thumb))
    app.view_functions["upload_proof"] = lr(upload)
    app.jinja_env.globals.update(parallel_ctx=ctx, journal_photos=photos, journal_photos_by_day=photos_by_day,
                                 jtag_label=tag_label, JTAGS=TAGS, substep_name=substep_name)


def demo(d, ago):
    """Démo (Villa R+1) : une deuxième étape ouverte en parallèle et quelques photos du jour."""
    p = d.execute("SELECT * FROM projects WHERE name LIKE 'Villa R+1%'").fetchone()
    if not p or not p["chef_id"]:
        return
    chef_id = p["chef_id"]
    steps = steps_of(d, p["id"])
    cur = next((s for s in steps if s["status"] in OPEN), None)
    if cur is None:
        return
    # l'étape en tête est déclarée et attend la validation : le chef n'attend pas, il ouvre la suivante en parallèle
    par = next((s for s in steps if s["status"] == "attente" and not blocked_reason(steps, s)), None)
    if par:
        d.execute("UPDATE steps SET status = 'en_cours', started_at = ? WHERE id = ?", (ago(3), par["id"]))
    from PIL import Image, ImageDraw
    for i, (tag, note, days) in enumerate((("livraison", "Livraison de 200 sacs de ciment, bon de livraison signé", 0),
                                           ("ensemble", "Vue d'ensemble en fin de journée", 1),
                                           ("probleme", "Fuite sur la conduite d'eau du voisin, réparée à midi", 2))):
        im = Image.new("RGB", (800, 600), (150 + 20 * i, 120, 90))
        dr = ImageDraw.Draw(im)
        dr.rectangle([0, 0, 800, 260], fill=(140, 185, 225))
        dr.rectangle([120 + 60 * i, 240, 560 + 40 * i, 520], fill=(205, 200, 190))
        name = M.save_image(im, M.UPLOAD_DIR, prefix="jr_")
        when = ago(days)
        d.execute("INSERT INTO journal_photos (project_id, user_id, day, filename, sha256, kind, tag, note, photo_lat, photo_lng, "
                  "distance, ok, reasons, created_at) VALUES (?,?,?,?,?,'photo',?,?,?,?,?,1,'[]',?)",
                  (p["id"], chef_id, when[:10], name, "demo-jr-%s-%s" % (p["id"], i), tag, note, p["lat"], p["lng"], 4, when))
