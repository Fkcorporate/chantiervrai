"""Vues precises du chantier : carte et 3D calculees, scan 3D au sol, satellite 30 cm partage par quartier.

Un module a part, branche sur l'application par init(module) a la fin de app.py (comme entreprise.py).

1. Carte et 3D calculees (drone). Les photos d'un passage de drone partent vers un moteur de photogrammetrie
   (services/photogrammetry.py, API NodeODM) ; il renvoie une orthophoto a quelques centimetres par pixel,
   posee a sa place sur la carte, et un modele 3D (GLB). Lance tout seul a la fin d'une mission de drone,
   ou a la main depuis les vues du chantier. Suivi en arriere-plan, repris par la tache « relancer ».
2. Scan 3D au sol. Photos ou video prises en faisant le tour du chantier -> modele 3D ou l'on se deplace.
   La position du telephone doit etre sur le terrain, comme pour une preuve.
3. Satellite 30 cm partage. Une image Pleiades Neo ou SkySat couvre plusieurs km² : l'equipe regroupe les
   demandes d'un meme quartier, commande une image, la depose une fois ; chaque chantier couvert recoit son
   morceau, et le cout est reparti entre les chantiers qui l'ont demande.
"""
import json
import math
import os
import secrets
import shutil
from datetime import datetime, timedelta, timezone

from flask import abort, flash, g, redirect, render_template, request, url_for
from PIL import Image

from services import photogrammetry as PHOTO
from services import run_async
from services.i18n import L, _

M = None      # le module app, fourni par init()

JOB_STATUS = {"en_attente": L("En attente d'envoi"), "en_file": L("En file d'attente"), "calcul": L("Calcul en cours"),
              "termine": L("Terminé"), "simulation": L("Aperçu assemblé"), "echec": L("Échec"), "annule": L("Annulé")}
JOB_KINDS = {"aerien": L("Carte et 3D (drone)"), "sol": L("Scan 3D au sol")}
ACTIVE = ("en_attente", "en_file", "calcul")
POLL_SECONDS = 20            # suivi d'un calcul en cours, dans le fil qui l'a lance
POLL_MAX_HOURS = 6           # au-dela, la tache « relancer » prend le relais
VIDEO_MAX_S = 180
VHR_ZONE_KM2 = 5             # surface minimale d'une commande Pleiades Neo
VHR_ZONE_RADIUS_M = 1100     # chantiers a moins de 1,1 km l'un de l'autre : meme image de 5 km²
VHR_PRICE_KM2_FCFA = 18_500  # ~32,50 $ le km² (nouvelle prise de vue Pleiades Neo, catalogue SkyWatch juin 2026)
VHR_CROP_M = 160             # demi-cote du morceau d'image remis a chaque chantier

SCHEMA = """
CREATE TABLE IF NOT EXISTS photogrammetry_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    mission_id INTEGER,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    engine_uuid TEXT,
    progress INTEGER NOT NULL DEFAULT 0,
    n_images INTEGER NOT NULL DEFAULT 0,
    folder TEXT,
    error TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT,
    finished_at TEXT,
    ortho_id INTEGER,
    model_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_photogrammetry_jobs_project ON photogrammetry_jobs(project_id, id);
CREATE TABLE IF NOT EXISTS vhr_images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,
    acquired_on TEXT NOT NULL,
    south REAL NOT NULL,
    west REAL NOT NULL,
    north REAL NOT NULL,
    east REAL NOT NULL,
    cost INTEGER,
    n_projects INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL
);
"""
MIGRATIONS = {
    "media3d": [("south", "REAL"), ("west", "REAL"), ("north", "REAL"), ("east", "REAL"), ("job_id", "INTEGER")],
    "imagery_orders": [("vhr_id", "INTEGER"), ("cost_share", "INTEGER")],
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def jobs_dir():
    d = os.path.join(M.M3D_DIR, "jobs")
    os.makedirs(d, exist_ok=True)
    return d


def original_path(media_row):
    """Photo de drone telle qu'envoyee (avec son EXIF : GPS, camera), gardee pour le calcul. Sinon la copie reduite."""
    orig = os.path.join(M.M3D_DIR, "orig", media_row["filename"])
    return orig if os.path.exists(orig) else os.path.join(M.M3D_DIR, media_row["filename"])


# --------------------------------------------------------------------------
# 1. Calculs : lancement, suivi, resultats
# --------------------------------------------------------------------------
def start_job(db, p, user, kind, sources, mission_id=None):
    """Prepare un calcul. sources = [(chemin, lat, lng)]. Retourne l'id du calcul (lance en arriere-plan)."""
    cur = db.execute("INSERT INTO photogrammetry_jobs (project_id, mission_id, kind, status, n_images, created_by, created_at, "
                     "updated_at) VALUES (?,?,?,?,?,?,?,?)",
                     (p["id"], mission_id, kind, "en_attente", len(sources), user["id"] if user else None, now(), now()))
    job_id = cur.lastrowid
    folder = os.path.join(jobs_dir(), str(job_id))
    os.makedirs(os.path.join(folder, "images"), exist_ok=True)
    manifest = []
    for i, (path, lat, lng) in enumerate(sources):
        ext = os.path.splitext(path)[1].lower() or ".jpg"
        name = f"img_{i:04d}{ext}"
        shutil.copyfile(path, os.path.join(folder, "images", name))
        manifest.append({"file": name, "lat": lat, "lng": lng})
    with open(os.path.join(folder, "manifest.json"), "w") as fh:
        json.dump(manifest, fh)
    db.execute("UPDATE photogrammetry_jobs SET folder = ? WHERE id = ?", (folder, job_id))
    M.log(p["id"], L("%(what)s lancé avec %(n)s photo(s)", what=JOB_KINDS[kind], n=len(sources)), db)
    db.commit()
    run_async(run_job, job_id)
    return job_id


def _set(db, job_id, **cols):
    cols["updated_at"] = now()
    db.execute("UPDATE photogrammetry_jobs SET " + ", ".join(f"{k} = ?" for k in cols) + " WHERE id = ?",
               (*cols.values(), job_id))
    db.commit()


def run_job(job_id):
    """Envoie le calcul et le suit jusqu'au bout (ou jusqu'a POLL_MAX_HOURS ; la tache « relancer » continue ensuite).
    Tourne hors de toute requete (fil en arriere-plan, tache planifiee) : contexte propre pour les textes traduits."""
    with M.app.test_request_context():
        _run_job(job_id)


def _run_job(job_id):
    import time
    db = M.connect()
    try:
        job = db.execute("SELECT * FROM photogrammetry_jobs WHERE id = ?", (job_id,)).fetchone()
        if not job or job["status"] != "en_attente":
            return
        if not PHOTO.configured():
            simulate(db, job)
            return
        paths = sorted(os.path.join(job["folder"], "images", f) for f in os.listdir(os.path.join(job["folder"], "images")))
        try:
            uuid = PHOTO.submit(paths, job["kind"], f"Fondarox chantier {job['project_id']} calcul {job_id}")
        except PHOTO.EngineError as e:
            _set(db, job_id, status="en_attente", error=str(e)[:300])         # nouvel essai par la tache « relancer »
            return
        _set(db, job_id, status="en_file", engine_uuid=uuid, error=None)
        deadline = time.time() + POLL_MAX_HOURS * 3600
        while time.time() < deadline:
            if poll_one(db, job_id):
                return
            time.sleep(float(os.environ.get("PHOTOGRAMMETRY_POLL", POLL_SECONDS)))
    except Exception as e:                       # ne jamais faire tomber le serveur pour un calcul
        M.app.logger.warning("Calcul de photogrammétrie %s : %s", job_id, e)
        _set(db, job_id, status="echec", error=str(e)[:300])
    finally:
        db.close()


def poll_one(db, job_id):
    """Consulte le moteur une fois. Retourne True quand le calcul est fini (termine ou echec)."""
    job = db.execute("SELECT * FROM photogrammetry_jobs WHERE id = ?", (job_id,)).fetchone()
    if not job or job["status"] not in ("en_file", "calcul"):
        return True
    try:
        st = PHOTO.info(job["engine_uuid"])
    except PHOTO.EngineError as e:
        _set(db, job_id, error=str(e)[:300])
        return False
    if st["status"] in ("en_file", "calcul"):
        _set(db, job_id, status=st["status"], progress=st["progress"])
        return False
    if st["status"] == "termine":
        finish(db, job)
        return True
    _set(db, job_id, status="echec" if st["status"] == "echec" else "annule", error=st["error"][:300] or None)
    p = db.execute("SELECT * FROM projects WHERE id = ?", (job["project_id"],)).fetchone()
    with M.app.test_request_context():
        M.notify(p["id"], M.admins(db, "verify"), L("Calcul de photogrammétrie en échec"),
                 L("%(p)s : %(e)s", p=p["name"], e=st["error"][:200] or "?"), "/admin", db=db)
    db.commit()
    return True


def finish(db, job):
    """Recupere les resultats : orthophoto posee sur la carte, modele 3D, alertes."""
    zip_path = os.path.join(job["folder"], "resultats.zip")
    PHOTO.download(job["engine_uuid"], zip_path)
    out = PHOTO.extract(zip_path, job["folder"])
    p = db.execute("SELECT * FROM projects WHERE id = ?", (job["project_id"],)).fetchone()
    ortho_id = model_id = None
    if out["ortho"]:
        ortho_id = save_ortho(db, p, job, out["ortho"], out["bounds"],
                              L("Calculée automatiquement à partir de %(n)s photos", n=job["n_images"]))
    if out["glb"] and PHOTO.is_glb(out["glb"]):
        name = f"{secrets.token_hex(12)}.glb"
        shutil.copyfile(out["glb"], os.path.join(M.M3D_DIR, name))
        model_id = db.execute(
            "INSERT INTO media3d (project_id, user_id, kind, filename, original_name, note, created_at, mission_id, job_id) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (p["id"], job["created_by"], "modele3d", name, "modele.glb",
             M.I18N.render(L("Modèle 3D calculé (%(what)s, %(n)s photos)", what=JOB_KINDS[job["kind"]], n=job["n_images"])),
             now(), job["mission_id"], job["id"])).lastrowid
    _set(db, job["id"], status="termine", progress=100, finished_at=now(), ortho_id=ortho_id, model_id=model_id, error=None)
    what = []
    if ortho_id:
        what.append(M.I18N.render(L("la vue du dessus, posée sur la carte")))
    if model_id:
        what.append(M.I18N.render(L("le modèle 3D")))
    with M.app.test_request_context():
        M.notify(p["id"], M.owners_of(p, db), L("Carte et 3D du chantier prêtes"),
                 L("%(what)s : à voir dans les vues du chantier.", what=" et ".join(what) or "?"),
                 f"/chantiers/{p['id']}?onglet=vues#precises", important=True, db=db)
    M.log(p["id"], L("%(what)s terminé", what=JOB_KINDS[job["kind"]]), db)
    db.commit()


def save_ortho(db, p, job, png_path, bounds, note, max_side=4096):
    im = Image.open(png_path)
    im.thumbnail((max_side, max_side))
    name = f"{secrets.token_hex(12)}.png"
    im.save(os.path.join(M.M3D_DIR, name), "PNG", optimize=True)
    s = w = n = e = clat = clng = None
    if bounds:
        s, w, n, e = bounds
        clat, clng = (s + n) / 2, (w + e) / 2
    return db.execute(
        "INSERT INTO media3d (project_id, user_id, kind, filename, original_name, lat, lng, note, created_at, mission_id, "
        "job_id, south, west, north, east) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (p["id"], job["created_by"], "orthophoto", name, "orthophoto.png", clat, clng, M.I18N.render(note), now(),
         job["mission_id"], job["id"], s, w, n, e)).lastrowid


def simulate(db, job):
    """Sans moteur : apercu assemble pour un vol de drone (photos posees a leur position), rien pour un scan au sol."""
    with open(os.path.join(job["folder"], "manifest.json")) as fh:
        manifest = json.load(fh)
    pts = [(os.path.join(job["folder"], "images", x["file"]), x["lat"], x["lng"]) for x in manifest if x["lat"] is not None]
    p = db.execute("SELECT * FROM projects WHERE id = ?", (job["project_id"],)).fetchone()
    if job["kind"] == "aerien" and len(pts) >= 2:
        out = os.path.join(job["folder"], "apercu.png")
        bounds = PHOTO.simulate_mosaic(pts, out)
        ortho_id = save_ortho(db, p, job, out, bounds, L("Aperçu assemblé à partir des photos de drone"))
        _set(db, job["id"], status="simulation", progress=100, finished_at=now(), ortho_id=ortho_id,
             error=M.I18N.render(L("Moteur de photogrammétrie non configuré : aperçu simulé, sans modèle 3D.")))
    else:
        _set(db, job["id"], status="simulation", progress=0, finished_at=now(),
             error=M.I18N.render(L("Moteur de photogrammétrie non configuré : le modèle 3D sera calculé dès qu'il le sera.")))


def poll_jobs(db):
    """Tache « relancer » : suit les calculs en cours et renvoie ceux dont l'envoi a echoue."""
    if not PHOTO.configured():
        return "Photogrammétrie : moteur non configuré"
    n = 0
    old = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(timespec="seconds")
    for job in db.execute("SELECT id, status FROM photogrammetry_jobs WHERE status IN ('en_attente', 'en_file', 'calcul') "
                          "AND updated_at < ?", (old,)).fetchall():
        n += 1
        if job["status"] == "en_attente":
            run_async(run_job, job["id"])
        else:
            try:
                poll_one(db, job["id"])
            except Exception as e:
                M.app.logger.warning("Suivi du calcul %s : %s", job["id"], e)
    return f"Photogrammétrie : {n} calcul(s) suivi(s)"


def drone_sources(db, project_id, mission_id=None):
    q = "SELECT * FROM media3d WHERE project_id = ? AND kind = 'drone' AND lat IS NOT NULL"
    args = [project_id]
    if mission_id:
        q += " AND mission_id = ?"
        args.append(mission_id)
    return [(original_path(r), r["lat"], r["lng"]) for r in db.execute(q + " ORDER BY id", args).fetchall()]


def on_mission_done(db, p, mission, user):
    """Fin d'un passage de drone : le calcul part tout seul s'il y a assez de photos."""
    src = drone_sources(db, p["id"], mission["id"])
    if len(src) >= PHOTO.MIN_IMAGES["aerien"]:
        start_job(db, p, user, "aerien", src, mission["id"])


def launch_page(project_id):
    """Lancer « carte et 3D » a la main (proprietaire, chef) sur un passage de drone ou toutes les photos."""
    p = M.load_project(project_id, roles=("owner", "chef"))
    db = M.get_db()
    mission_id = M.to_int(request.form.get("mission_id"), None)
    src = drone_sources(db, project_id, mission_id)
    back = redirect(url_for("project", project_id=project_id, onglet="vues", _anchor="precises"))
    if len(src) < PHOTO.MIN_IMAGES["aerien"]:
        flash(_("Il faut au moins %(n)s photos de drone avec leur position GPS.", n=PHOTO.MIN_IMAGES["aerien"]), "error")
        return back
    if db.execute("SELECT 1 FROM photogrammetry_jobs WHERE project_id = ? AND kind = 'aerien' AND status IN "
                  "('en_attente', 'en_file', 'calcul')", (project_id,)).fetchone():
        flash(_("Un calcul est déjà en cours pour ce chantier."), "error")
        return back
    start_job(db, p, M.current_user(), "aerien", src, mission_id)
    flash(_("Calcul lancé : la carte et le modèle 3D arrivent dans les vues du chantier (de quelques minutes à quelques heures)."), "ok")
    return back


# --------------------------------------------------------------------------
# 2. Scan 3D au sol
# --------------------------------------------------------------------------
def scan_page(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "inspecteur"))
    db = M.get_db()
    if request.method == "POST":
        back = redirect(url_for("scan_page", project_id=project_id))
        lat, lng = M.to_float(request.form.get("lat")), M.to_float(request.form.get("lng"))
        if lat is None:
            flash(_("Position du téléphone introuvable : autorisez la localisation, le scan se fait sur le terrain."), "error")
            return back
        dist, limit, _parcel = M.site_distance(p, lat, lng)
        if dist > limit:
            flash(_("Vous êtes à %(d)s m du terrain : le scan se fait sur place.", d=dist), "error")
            return back
        if request.form.get("mocked") == "1":
            flash(_("Position GPS simulée par une application (faux GPS)."), "error")
            return back
        tmp = os.path.join(jobs_dir(), f"recu_{secrets.token_hex(6)}")
        os.makedirs(tmp)
        sources = []
        try:
            for f in request.files.getlist("photos"):
                if f and f.filename and M.ext_of(f.filename) in M.IMG_EXT:
                    path = os.path.join(tmp, f"p_{len(sources):04d}.{M.ext_of(f.filename)}")
                    f.save(path)
                    try:
                        with Image.open(path) as im:
                            im.verify()
                    except Exception:
                        os.remove(path)
                        continue
                    sources.append((path, lat, lng))
            video = request.files.get("video")
            if video and video.filename:
                vpath = os.path.join(tmp, "video." + (M.ext_of(video.filename) or "mp4"))
                video.save(vpath)
                dur = M.MEDIA.probe(vpath).get("duration") or 0
                if dur > VIDEO_MAX_S:
                    flash(_("Vidéo trop longue : 3 minutes au plus en faisant le tour du chantier."), "error")
                    return back
                frames = PHOTO.video_frames(vpath, tmp)
                sources += [(fp, lat, lng) for fp in frames]
            if len(sources) < PHOTO.MIN_IMAGES["sol"]:
                flash(_("Il faut au moins %(n)s photos (ou une vidéo d'une minute) prises tout autour du chantier.",
                        n=PHOTO.MIN_IMAGES["sol"]), "error")
                return back
            start_job(db, p, M.current_user(), "sol", sources)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        flash(_("Scan envoyé : le modèle 3D arrive dans les vues du chantier."), "ok")
        return redirect(url_for("project", project_id=project_id, onglet="vues", _anchor="precises"))
    jobs = db.execute("SELECT * FROM photogrammetry_jobs WHERE project_id = ? AND kind = 'sol' ORDER BY id DESC LIMIT 10",
                      (project_id,)).fetchall()
    return render_template("scan3d.html", p=p, jobs=jobs, JOB_STATUS=JOB_STATUS, engine=PHOTO.configured(),
                           min_photos=PHOTO.MIN_IMAGES["sol"])


def precise_ctx(project_id):
    """Pour les vues du chantier : calculs recents, orthophotos posees sur la carte, nombre de photos de drone."""
    db = M.get_db()
    jobs = db.execute("SELECT * FROM photogrammetry_jobs WHERE project_id = ? ORDER BY id DESC LIMIT 6", (project_id,)).fetchall()
    orthos = db.execute("SELECT id, note, created_at, south, west, north, east FROM media3d WHERE project_id = ? AND "
                        "kind = 'orthophoto' AND north IS NOT NULL ORDER BY id DESC LIMIT 12", (project_id,)).fetchall()
    n_drone = db.execute("SELECT COUNT(*) FROM media3d WHERE project_id = ? AND kind = 'drone' AND lat IS NOT NULL",
                         (project_id,)).fetchone()[0]
    return {"jobs": jobs, "orthos": [dict(o) | {"url": url_for("media3d_file", media_id=o["id"])} for o in orthos],
            "n_drone": n_drone, "engine": PHOTO.configured(), "min_drone": PHOTO.MIN_IMAGES["aerien"],
            "running": any(j["status"] in ACTIVE for j in jobs)}


# --------------------------------------------------------------------------
# Carte du terrain : toutes les images datées au même endroit (drone, 30 cm, Google, Esri et son historique)
# --------------------------------------------------------------------------
ESRI_TILES = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
GOOGLE_TILES = "https://tile.googleapis.com/v1/2dtiles/{z}/{x}/{y}?session=%s&key=%s"
MAPBOX_TILES = "https://api.mapbox.com/v4/mapbox.satellite/{z}/{x}/{y}@2x.jpg90?access_token=%s"
_google = {"session": None, "expiry": 0, "failed_at": 0}


def mapbox_token():
    """Jeton public Mapbox (pk.…), restreint à l'adresse du site dans la console Mapbox. Vide : Google ou Esri."""
    t = (M.env("MAPBOX_TOKEN") or "").strip()
    return t if t.startswith("pk.") else ""


def sat_tiles():
    """Le fond satellite à utiliser partout : Mapbox si MAPBOX_TOKEN, sinon Google si GOOGLE_MAPS_TILES_KEY, sinon Esri.
    Retourne (adresse des tuiles {z}/{x}/{y}, niveau le plus fin, crédit)."""
    tok = mapbox_token()
    if tok:
        return MAPBOX_TILES % tok, 20, "© Mapbox © Maxar"
    sess = google_session()
    if sess:
        return GOOGLE_TILES % (sess, google_key()), 21, "Google"
    return ESRI_TILES, 19, "Esri, Maxar, Earthstar Geographics"


def google_key():
    """Clé Google Map Tiles (API « Map Tiles » seule, restreinte au domaine du site). Vide : fond Esri."""
    return M.env("GOOGLE_MAPS_TILES_KEY")


def google_session():
    """Jeton de session des tuiles satellite Google (valable environ deux semaines), gardé en mémoire.
    Retourne None sans clé ou si Google ne répond pas (le fond Esri prend le relais, réessai après 10 min)."""
    key = google_key()
    if not key:
        return None
    t = datetime.now(timezone.utc).timestamp()
    if _google["session"] and t < _google["expiry"] - 3600:
        return _google["session"]
    if t - _google["failed_at"] < 600:
        return None
    from services import http_json
    try:
        code, body = http_json("https://tile.googleapis.com/v1/createSession?key=" + key,
                               {"mapType": "satellite", "language": "fr-FR", "region": "CI"}, timeout=6)
    except Exception:
        code, body = 0, None
    if code == 200 and isinstance(body, dict) and body.get("session"):
        _google.update(session=body["session"], expiry=float(body.get("expiry") or t + 86400), failed_at=0)
        return body["session"]
    _google["failed_at"] = t
    return None


def satview_ctx(p):
    """Tout ce que montre la carte du terrain. Les images posées à leur place, chacune avec sa date :
    vues de drone calculées, images 30 cm livrées, fond Google (si configuré) et fond Esri.
    L'historique Esri (Wayback) et la date de prise de vue d'Esri sont cherchés par le navigateur."""
    db = M.get_db()
    out = []
    for o in db.execute("SELECT id, note, created_at, south, west, north, east FROM media3d WHERE project_id = ? AND "
                        "kind = 'orthophoto' AND north IS NOT NULL ORDER BY id DESC LIMIT 12", (p["id"],)):
        out.append({"id": f"drone{o['id']}", "kind": "image", "group": "drone", "date": o["created_at"][:10],
                    "url": url_for("media3d_file", media_id=o["id"]), "bounds": [[o["south"], o["west"]], [o["north"], o["east"]]],
                    "note": o["note"] or ""})
    for o in db.execute("SELECT o.provider, o.sat_image_id, v.acquired_on, v.south, v.west, v.north, v.east FROM imagery_orders o "
                        "JOIN vhr_images v ON v.id = o.vhr_id WHERE o.project_id = ? AND o.status = 'livree' AND "
                        "o.sat_image_id IS NOT NULL ORDER BY v.acquired_on DESC", (p["id"],)):
        # Même découpe qu'à la livraison : un carré autour du chantier, limité à l'image du quartier
        half = max(VHR_CROP_M, (p["radius"] or 100) * 1.6)
        dlat = half / PHOTO.M_PER_DEG_LAT
        dlng = half / (111320 * math.cos(math.radians(p["lat"])))
        s_, w_ = max(o["south"], p["lat"] - dlat), max(o["west"], p["lng"] - dlng)
        n_, e_ = min(o["north"], p["lat"] + dlat), min(o["east"], p["lng"] + dlng)
        if n_ > s_ and e_ > w_:
            out.append({"id": f"thr{o['sat_image_id']}", "kind": "image", "group": "thr", "date": o["acquired_on"][:10],
                        "url": url_for("satellite_image", sat_id=o["sat_image_id"]), "bounds": [[s_, w_], [n_, e_]],
                        "note": M.IMAGERY_PROVIDERS.get(o["provider"], o["provider"])})
    if mapbox_token():
        out.append({"id": "mapbox", "kind": "tiles", "group": "mapbox", "date": None, "maxNative": 20, "url": MAPBOX_TILES % mapbox_token()})
    session = google_session()
    if session:
        out.append({"id": "google", "kind": "tiles", "group": "google", "date": None, "maxNative": 21,
                    "url": GOOGLE_TILES % (session, google_key()), "session": session, "key": google_key()})
    out.append({"id": "esri", "kind": "tiles", "group": "esri", "date": None, "maxNative": 19, "url": ESRI_TILES})
    parcel = (M.GEO.parse(p["parcel"]) if p["parcel"] else None) or []
    return {"sources": out, "parcel": [list(x) for x in parcel], "site": [p["lat"], p["lng"]], "radius": p["radius"] or 100,
            "google": bool(session)}


# --------------------------------------------------------------------------
# 3. Satellite 30 cm partage par quartier
# --------------------------------------------------------------------------
def meters(a_lat, a_lng, b_lat, b_lng):
    return M.haversine(a_lat, a_lng, b_lat, b_lng)


def demand_clusters(db):
    """Demandes d'images en cours regroupees par quartier (une image de 5 km² les couvre toutes)."""
    rows = db.execute("SELECT o.*, p.name AS project_name, p.lat, p.lng FROM imagery_orders o JOIN projects p ON "
                      "p.id = o.project_id WHERE o.status = 'demandee' ORDER BY o.id").fetchall()
    clusters = []
    for r in rows:
        c = next((c for c in clusters if meters(c["lat"], c["lng"], r["lat"], r["lng"]) <= VHR_ZONE_RADIUS_M), None)
        if c is None:
            c = {"orders": [], "lat": r["lat"], "lng": r["lng"]}
            clusters.append(c)
        c["orders"].append(r)
        c["lat"] = sum(o["lat"] for o in c["orders"]) / len(c["orders"])
        c["lng"] = sum(o["lng"] for o in c["orders"]) / len(c["orders"])
    half = math.sqrt(VHR_ZONE_KM2) * 1000 / 2
    for c in clusters:
        dlat = half / PHOTO.M_PER_DEG_LAT
        dlng = half / (111320 * math.cos(math.radians(c["lat"])))
        c["box"] = (c["lat"] - dlat, c["lng"] - dlng, c["lat"] + dlat, c["lng"] + dlng)
        c["cost"] = VHR_ZONE_KM2 * VHR_PRICE_KM2_FCFA
        c["share"] = round(c["cost"] / len(c["orders"]))
        c["outside"] = [o for o in c["orders"] if not inside(c["box"], o["lat"], o["lng"])]
    return sorted(clusters, key=lambda c: -len(c["orders"]))


def inside(box, lat, lng):
    s, w, n, e = box
    return s <= lat <= n and w <= lng <= e


def deliver_zone(db, user, path, provider, acquired_on, cost, bounds=None):
    """Depose une image de quartier : chaque chantier couvert qui l'a demandee recoit son morceau et sa part du cout.
    Retourne (nombre de chantiers servis, id de l'image)."""
    if bounds is None:
        bounds = PHOTO.geotiff_bounds(path)
    img = PHOTO.read_raster(path)
    s, w, n, e = bounds
    vid = db.execute("INSERT INTO vhr_images (provider, acquired_on, south, west, north, east, cost, created_by, created_at) "
                     "VALUES (?,?,?,?,?,?,?,?,?)", (provider, acquired_on, s, w, n, e, cost, user["id"], now())).lastrowid
    orders = [o for o in db.execute("SELECT o.*, p.lat, p.lng FROM imagery_orders o JOIN projects p ON p.id = o.project_id "
                                    "WHERE o.status = 'demandee'").fetchall() if inside(bounds, o["lat"], o["lng"])]
    share = round(cost / len(orders)) if (cost and orders) else None
    month = acquired_on[:7]
    served = 0
    for o in orders:
        p = db.execute("SELECT * FROM projects WHERE id = ?", (o["project_id"],)).fetchone()
        half = max(VHR_CROP_M, (p["radius"] or 100) * 1.6)
        dlat = half / PHOTO.M_PER_DEG_LAT
        dlng = half / (111320 * math.cos(math.radians(p["lat"])))
        part = PHOTO.crop_latlng(img, bounds, p["lat"] - dlat, p["lng"] - dlng, p["lat"] + dlat, p["lng"] + dlng)
        if part is None:
            continue
        change = M.store_sat(db, p, month, "thr", part, provider)
        sat = db.execute("SELECT id FROM sat_images WHERE project_id = ? AND month = ? AND layer = 'thr'", (p["id"], month)).fetchone()
        db.execute("UPDATE imagery_orders SET status = 'livree', delivered_at = ?, sat_image_id = ?, vhr_id = ?, cost_share = ? "
                   "WHERE id = ?", (now(), sat["id"] if sat else None, vid, share, o["id"]))
        M.log(p["id"], L("Image très haute résolution de %(month)s ajoutée (%(v)s)", month=month,
                         v=M.IMAGERY_PROVIDERS.get(provider, provider))
              + (L(' (%(change)s %% de changement)', change=change) if change is not None else ""), db)
        with M.app.test_request_context():
            M.notify(p["id"], M.owners_of(p, db), L("Image satellite très haute résolution disponible"),
                     L("L'image de %(month)s de votre chantier est arrivée.", month=month)
                     + (" " + M.I18N.render(L("Image partagée avec %(n)s chantier(s) du quartier.", n=len(orders) - 1))
                        if len(orders) > 1 else ""),
                     f"/chantiers/{p['id']}?onglet=vues&couche=thr", important=True, db=db)
        served += 1
    db.execute("UPDATE vhr_images SET n_projects = ? WHERE id = ?", (served, vid))
    db.commit()
    return served, vid


def admin_zones():
    db = M.get_db()
    if request.method == "POST":
        back = redirect(url_for("admin_zones"))
        f = request.form
        file = request.files.get("file")
        provider = f.get("provider") if f.get("provider") in M.IMAGERY_PROVIDERS else None
        acquired = (f.get("acquired_on") or "")[:10]
        if not (file and file.filename and provider and len(acquired) == 10):
            flash(_("Indiquez le satellite, la date de prise de vue et l'image reçue."), "error")
            return back
        bounds = None
        if all(f.get(k) for k in ("south", "west", "north", "east")):
            bounds = tuple(M.to_float(f.get(k)) for k in ("south", "west", "north", "east"))
            if None in bounds or not (bounds[0] < bounds[2] and bounds[1] < bounds[3]):
                flash(_("Limites de l'image incohérentes (sud < nord, ouest < est)."), "error")
                return back
        ext = M.ext_of(file.filename) or "tif"
        path = os.path.join(M.SAT_DIR, f"zone_{secrets.token_hex(8)}.{ext}")
        file.save(path)
        try:
            served, _vid = deliver_zone(db, M.current_user(), path, provider, acquired, M.to_int(f.get("cost"), None), bounds)
        except ValueError:
            flash(_("Image sans géoréférencement : déposez le GeoTIFF du fournisseur, ou indiquez ses limites."), "error")
            return back
        finally:
            if os.path.exists(path):
                os.remove(path)
        M.staff_log(db, M.current_user(), "imagery_zone", served)
        db.commit()
        flash(_("%(n)s chantier(s) servi(s) par cette image.", n=served), "ok" if served else "error")
        return back
    images = db.execute("SELECT * FROM vhr_images ORDER BY id DESC LIMIT 20").fetchall()
    return render_template("admin_zones.html", clusters=demand_clusters(db), images=images,
                           PROVIDERS=M.IMAGERY_PROVIDERS, price_km2=VHR_PRICE_KM2_FCFA, zone_km2=VHR_ZONE_KM2)


# --------------------------------------------------------------------------
def init(module):
    global M
    M = module
    app = M.app
    M.SCHEMA += SCHEMA
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    M.on_mission_done = on_mission_done
    app.jinja_env.globals.update(sat_tiles_url=lambda: sat_tiles()[0], sat_max=lambda: sat_tiles()[1], sat_credit=lambda: sat_tiles()[2])
    orig_retry = M.retry_tasks

    def retry_tasks():
        out = orig_retry()
        db = M.connect()
        try:
            with app.test_request_context():
                out.append(poll_jobs(db))
        finally:
            db.close()
        return out
    M.retry_tasks = retry_tasks
    M.TASKS["relancer"] = retry_tasks
    lr, ar = M.login_required, M.admin_required
    app.add_url_rule("/chantiers/<int:project_id>/carte-3d", "launch_photogrammetry", lr(launch_page), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/scan-3d", "scan_page", lr(scan_page), methods=["GET", "POST"])
    app.add_url_rule("/admin/images-thr/quartiers", "admin_zones", ar(admin_zones, perm="imagery"), methods=["GET", "POST"])
    app.jinja_env.globals.update(precise_ctx=precise_ctx, satview_ctx=satview_ctx, JOB_STATUS=JOB_STATUS, JOB_KINDS=JOB_KINDS)
