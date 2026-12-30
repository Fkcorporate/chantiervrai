"""Fiche de prise en charge du chantier par le chef : obligatoire, même pour écrire « RAS ».

Le premier geste du chef sur un nouveau chantier : l'état du terrain le jour où il le prend en charge (accès, eau,
électricité, bornes, voisinage, observations), avec des photos si possible. Cette fiche protège le chef comme le
propriétaire en cas de litige (« le terrain était déjà comme ça »). Tant qu'elle n'est pas remplie, le chef ne peut pas
déclarer une étape terminée sur un chantier qui l'exige (tous les chantiers créés depuis l'arrivée de la fiche).
"""
import json
import os

from flask import abort, flash, g, redirect, render_template, request, url_for

M = None
_ = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS chef_intakes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id),
    terrain TEXT,
    access TEXT,
    water TEXT,
    power TEXT,
    markers TEXT,
    neighbours TEXT,
    remarks TEXT,
    ras INTEGER NOT NULL DEFAULT 0,
    photos TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chef_intakes_project ON chef_intakes(project_id);
"""
MIGRATIONS = {"projects": [("intake_required", "INTEGER NOT NULL DEFAULT 0")]}

TERRAIN = {"degage": "Dégagé, prêt à construire", "broussaille": "Broussaille à enlever", "bati": "Constructions ou ruines à démolir",
           "remblai": "Remblai ou terrain en pente", "eau": "Zone humide ou inondable"}
ACCESS = {"facile": "Facile, même pour un camion", "pluie": "Difficile en saison des pluies", "pied": "À pied seulement"}
WATER = {"oui": "Oui, sur place", "non": "Non", "prevoir": "À prévoir (forage, citerne)"}
POWER = {"oui": "Oui, compteur ou branchement", "groupe": "Groupe électrogène", "non": "Non"}
MARKERS = {"oui": "Oui, toutes visibles", "partie": "En partie", "non": "Non, à faire reposer par un géomètre"}
MAX_PHOTOS = 4


def _dir():
    return os.path.join(M.UPLOAD_DIR, "prise_en_charge")


def intake_of(p):
    """La fiche du chantier, ou None."""
    key = "_intake_%s" % p["id"]
    if key not in g:
        r = M.get_db().execute("SELECT i.*, u.name AS author FROM chef_intakes i JOIN users u ON u.id = i.user_id WHERE i.project_id = ? "
                               "ORDER BY i.id DESC LIMIT 1", (p["id"],)).fetchone()
        setattr(g, key, r)
    return g.get(key)


def intake_missing(p):
    """True si le chantier exige la fiche et qu'elle n'est pas encore remplie."""
    try:
        req = p["intake_required"]
    except (IndexError, KeyError):
        req = 0
    return bool(req) and M.app.config.get("INTAKE_ENFORCE", not M.app.config.get("TESTING")) and intake_of(p) is None


def photos_of(r):
    try:
        return json.loads(r["photos"] or "[]") if r else []
    except ValueError:
        return []


def page(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "inspecteur", "admin", "intervenant"))
    role = g.project_role
    db = M.get_db()
    cur = intake_of(p)
    if request.method == "POST":
        if role != "chef":
            abort(403)
        f = request.form
        remarks = (f.get("remarks") or "").strip()[:1500]
        ras = 1 if f.get("ras") else 0
        if not remarks and not ras:
            flash(_("Écrivez vos observations, ou cochez « RAS » s'il n'y a rien à signaler."), "error")
            return redirect(url_for("intake_page", project_id=project_id))
        names = []
        for fl in request.files.getlist("photos")[:MAX_PHOTOS]:
            name, _img = M.save_upload(fl, _dir(), images_only=True)
            if name:
                names.append(name)
        pick = lambda k, d: f.get(k) if f.get(k) in d else None  # noqa: E731
        db.execute("INSERT INTO chef_intakes (project_id, user_id, terrain, access, water, power, markers, neighbours, remarks, ras, photos, "
                   "created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (project_id, M.current_user()["id"], pick("terrain", TERRAIN), pick("access", ACCESS), pick("water", WATER),
                    pick("power", POWER), pick("markers", MARKERS), (f.get("neighbours") or "").strip()[:500] or None,
                    remarks or None, ras, json.dumps(names), M.now_iso()))
        M.log(project_id, M.L("Fiche de prise en charge remplie par %(n)s", n=M.current_user()["name"]), db)
        M.notify(project_id, M.owners_of(p, db), M.L("Fiche de prise en charge du chantier"),
                 M.L("%(n)s a pris en charge « %(p)s » et décrit l'état du terrain : %(r)s", n=M.current_user()["name"], p=p["name"],
                     r=remarks[:120] if remarks else "RAS"), url_for("intake_page", project_id=project_id), important=True, db=db)
        db.commit()
        flash(_("Fiche enregistrée. Le propriétaire est prévenu."), "ok")
        return redirect(url_for("project", project_id=project_id))
    return render_template("prise_en_charge.html", p=p, role=role, cur=cur, photos=photos_of(cur),
                           TERRAIN=M.tr(TERRAIN), ACCESS=M.tr(ACCESS), WATER=M.tr(WATER), POWER=M.tr(POWER), MARKERS=M.tr(MARKERS))


def photo(project_id, name):
    M.load_project(project_id, roles=("owner", "chef", "inspecteur", "admin", "intervenant"))
    r = intake_of({"id": project_id})
    if not r or name not in photos_of(r):
        abort(404)
    from flask import send_from_directory
    return send_from_directory(_dir(), name, max_age=86400)


def _wrap_declare(view):
    def wrapped(project_id, step_id):
        p = M.get_db().execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if p is not None and M.project_role(p) == "chef" and intake_missing(p):
            flash(_("Remplissez d'abord la fiche de prise en charge du chantier : elle est obligatoire, même pour écrire « RAS »."), "error")
            return redirect(url_for("intake_page", project_id=project_id))
        return view(project_id=project_id, step_id=step_id)
    wrapped.__name__ = view.__name__
    return wrapped


def _wrap_new_project(view):
    """Tout chantier créé à partir de maintenant exige la fiche de prise en charge."""
    def wrapped(*a, **kw):
        resp = view(*a, **kw)
        if request.method == "POST" and getattr(resp, "status_code", 200) in (302, 303):
            loc = resp.headers.get("Location", "")
            import re
            m = re.search(r"/chantiers/(\d+)", loc)
            if m:
                db = M.get_db()
                db.execute("UPDATE projects SET intake_required = 1 WHERE id = ? AND owner_id = ?", (int(m.group(1)), M.current_user()["id"]))
                db.commit()
        return resp
    wrapped.__name__ = view.__name__
    return wrapped


def demo(db):
    """La villa : fiche remplie par le chef au démarrage. Le groupe scolaire : fiche exigée, pas encore remplie."""
    villa = db.execute("SELECT id, chef_id, created_at FROM projects WHERE name = 'Villa R+1 à Bingerville'").fetchone()
    if villa and not db.execute("SELECT 1 FROM chef_intakes WHERE project_id = ?", (villa["id"],)).fetchone():
        db.execute("INSERT INTO chef_intakes (project_id, user_id, terrain, access, water, power, markers, neighbours, remarks, ras, photos, "
                   "created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (villa["id"], villa["chef_id"], "broussaille", "pluie", "prevoir", "non", "oui", "Clôture du voisin côté est à 1,20 m de la limite.",
                    "Terrain débroussaillé au premier jour. Accès boueux après la pluie : prévoir du gravier à l'entrée.", 0, "[]",
                    villa["created_at"]))
        db.execute("UPDATE projects SET intake_required = 1 WHERE id = ?", (villa["id"],))
    ecole = db.execute("SELECT id FROM projects WHERE name = 'Groupe scolaire de 6 classes'").fetchone()
    if ecole:
        db.execute("UPDATE projects SET intake_required = 1 WHERE id = ?", (ecole["id"],))


def init(module):
    global M, _
    M = module
    _ = M._
    M.SCHEMA += SCHEMA
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    app = M.app
    app.add_url_rule("/chantiers/<int:project_id>/prise-en-charge", "intake_page", M.login_required(page), methods=["GET", "POST"])
    app.add_url_rule("/chantiers/<int:project_id>/prise-en-charge/photo/<name>", "intake_photo", M.login_required(photo))
    app.view_functions["declare_step"] = _wrap_declare(app.view_functions["declare_step"])
    app.view_functions["new_project"] = _wrap_new_project(app.view_functions["new_project"])
    app.jinja_env.globals.update(intake_of=intake_of, intake_missing=intake_missing,
                                 INTAKE_LABELS={"terrain": TERRAIN, "access": ACCESS, "water": WATER, "power": POWER, "markers": MARKERS})
