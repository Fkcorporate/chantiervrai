"""Vues précises : carte et 3D calculées (drone), scan 3D au sol, satellite 30 cm partagé par quartier.
Un faux moteur NodeODM tourne en HTTP sur la machine (même API que NodeODM / WebODM) et renvoie une orthophoto
GeoTIFF en UTM et un modèle GLB, comme ODM.
Lancement : CV_SYNC=1 python3 test_vues_precises.py
"""
import io, json, os, re, struct, sys, tempfile, threading, uuid as UUID
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
inst = os.environ.get("CV_TEST_DIR") or tempfile.mkdtemp(prefix="cv_test_")
os.environ["CV_INSTANCE"] = inst
os.environ.pop("PHOTOGRAMMETRY_URL", None)

import numpy as np
import tifffile
from PIL import Image, ImageDraw

import app as A
from services import photogrammetry as P

A.app.config["TESTING"] = True
ok = 0
SITE = (5.3521, -3.8892)


def check(cond, msg):
    global ok
    assert cond, msg
    ok += 1
    print("  ✓", msg)


def tok(c, url="/"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


def post(c, url, data, page="/", files=False):
    data = dict(data); data["csrf"] = tok(c, page)
    return c.post(url, data=data, follow_redirects=True, content_type="multipart/form-data" if files else None)


def dms(x):
    x = abs(x); d = int(x); m = int((x - d) * 60); s = round(((x - d) * 60 - m) * 60, 4)
    return (float(d), float(m), s)


def drone_jpg(lat, lng, seed):
    rng = np.random.default_rng(seed)
    im = Image.fromarray(rng.integers(60, 200, (300, 400, 3), dtype=np.uint8))
    ex = Image.Exif()
    ex[0x8825] = {1: "N", 2: dms(lat), 3: "W", 4: dms(lng)}
    ex.get_ifd(0x8769)[0x9003] = datetime.now().strftime("%Y:%m:%d %H:%M:%S")
    b = io.BytesIO(); im.save(b, "JPEG", exif=ex.tobytes()); return b.getvalue()


def utm_geotiff(path, center, half_m, px=200, rgb=None):
    """Orthophoto GeoTIFF en UTM (EPSG 326zz), centrée sur center, de 2*half_m de côté, comme ODM l'écrit."""
    e, n, zone, north = P.latlng_to_utm(*center)
    scale = 2 * half_m / px
    arr = rgb if rgb is not None else np.zeros((px, px, 3), np.uint8)
    keys = (1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, 32600 + zone)
    tifffile.imwrite(path, arr, photometric="rgb", extratags=[
        (33550, "d", 3, (scale, scale, 0.0), False),
        (33922, "d", 6, (0.0, 0.0, 0.0, e - half_m, n + half_m, 0.0), False),
        (34735, "H", len(keys), keys, False)])
    return e, n, zone


def glb_bytes():
    js = json.dumps({"asset": {"version": "2.0"}}).encode()
    js += b" " * (-len(js) % 4)
    return b"glTF" + struct.pack("<II", 2, 12 + 8 + len(js)) + struct.pack("<I", len(js)) + b"JSON" + js


# ---------------------------------------------------------------- faux moteur NodeODM
class Engine:
    tasks, calls, fail_next = {}, [], False
    options = [{"name": "orthophoto-png"}, {"name": "gltf"}, {"name": "skip-orthophoto"}, {"name": "dsm"}]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n)

    def do_GET(self):
        path, _q, query = self.path.partition("?")
        Engine.calls.append(("GET", path, query))
        if path == "/options":
            return self._json(Engine.options)
        m = re.match(r"/task/([^/]+)/(info|download/all.zip)", path)
        if not m or m.group(1) not in Engine.tasks:
            return self._json({"error": "task not found"}, 404)
        t = Engine.tasks[m.group(1)]
        if m.group(2) == "info":
            t["polls"] += 1
            code = 20 if t["polls"] < 2 else 40
            return self._json({"uuid": m.group(1), "status": {"code": code}, "progress": 50 if code == 20 else 100})
        b = t["zip"]
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_POST(self):
        path, _q, query = self.path.partition("?")
        body = self._body()
        Engine.calls.append(("POST", path, query))
        if path == "/task/new/init":
            if Engine.fail_next:
                Engine.fail_next = False
                return self._json({"error": "Node is full"}, 500)
            u = str(UUID.uuid4())
            fields = dict(re.findall(rb'name="([^"]+)"\r\n\r\n([^\r]*)', body))
            Engine.tasks[u] = {"images": 0, "polls": 0, "options": json.loads(fields.get(b"options", b"[]")),
                               "outputs": json.loads(fields.get(b"outputs", b"[]")), "zip": b""}
            return self._json({"uuid": u})
        m = re.match(r"/task/new/(upload|commit)/(.+)", path)
        if m and m.group(2) in Engine.tasks:
            t = Engine.tasks[m.group(2)]
            if m.group(1) == "upload":
                t["images"] += body.count(b'name="images"')
                return self._json({"success": True})
            t["zip"] = Engine.result_zip(t)
            return self._json({"uuid": m.group(2)})
        return self._json({"error": "bad request"}, 400)

    @staticmethod
    def _noop():
        pass


def make_zip(t):
    files = {}
    names = {o["name"] for o in t["options"]}
    if "skip-orthophoto" not in names:
        tif = os.path.join(inst, f"ortho_{len(Engine.calls)}.tif")
        rgb = np.zeros((200, 200, 3), np.uint8); rgb[..., 1] = 160
        utm_geotiff(tif, SITE, 60, rgb=rgb)
        files["odm_orthophoto/odm_orthophoto.tif"] = open(tif, "rb").read()
        b = io.BytesIO(); Image.fromarray(rgb).save(b, "PNG")
        files["odm_orthophoto/odm_orthophoto.png"] = b.getvalue()
    if "gltf" in names:
        files["odm_texturing/odm_textured_model_geo.glb"] = glb_bytes()
    return P.zip_bytes(files)


Engine.result_zip = staticmethod(make_zip)
srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
ENGINE_URL = f"http://127.0.0.1:{srv.server_address[1]}"

# ---------------------------------------------------------------- comptes et chantier
own, chef, pilot = A.app.test_client(), A.app.test_client(), A.app.test_client()
for c, role, email in [(own, "proprio", "vp@x.ci"), (chef, "chef", "vc@x.ci")]:
    post(c, "/inscription", dict(terms="1", role=role, name=email[:2].upper(), email=email, password="Bingerville-2026",
                                 phone="0700000000"), "/inscription")
data = dict(name="Villa vues", address="Bingerville", lat=str(SITE[0]), lng=str(SITE[1]), radius="100",
            start_date=datetime.now().date().isoformat(), pay_mode="suivi", kind="prive", csrf=tok(own, "/chantiers/nouveau"))
for i, (n, a, dd) in enumerate(A.DEFAULT_STEPS):
    data[f"step_name_{i}"], data[f"step_amount_{i}"], data[f"step_days_{i}"] = n, str(a), str(dd)
pid = int(own.post("/chantiers/nouveau", data=data).headers["Location"].rstrip("/").split("/")[-1])
code = A.connect().execute("SELECT invite_code FROM projects WHERE id = ?", (pid,)).fetchone()[0]
post(chef, "/rejoindre", dict(code=code))

print("Conversion UTM et lecture des GeoTIFF")
for lat, lng in [(5.3521, -3.8892), (-4.32, 15.31), (48.85, 2.35)]:
    e, n, z, north = P.latlng_to_utm(lat, lng)
    la, lo = P.utm_to_latlng(e, n, z, north)
    assert abs(la - lat) < 1e-7 and abs(lo - lng) < 1e-7
e, n, z, _ = P.latlng_to_utm(0, -3)
check(abs(e - 500000) < 1e-6 and abs(n) < 1e-6 and z == 30, "méridien central de la zone 30 : 500 000 m E, 0 m N")
tif = os.path.join(inst, "t.tif")
utm_geotiff(tif, SITE, 60)
s, w, nn, ee = P.geotiff_bounds(tif)
check(abs((s + nn) / 2 - SITE[0]) * 111320 < 0.5 and abs((w + ee) / 2 - SITE[1]) * 111320 < 0.5
      and abs((nn - s) * 110574 - 120) < 0.5, "orthophoto UTM 30N : centre et taille retrouvés à 50 cm près")

print("Sans moteur : aperçu simulé")
db = A.connect()
uid = db.execute("SELECT id FROM users WHERE email = 'vc@x.ci'").fetchone()[0]
for i in range(6):
    lat, lng = SITE[0] + (i % 3) * 0.0002, SITE[1] + (i // 3) * 0.0002
    post(chef, f"/chantiers/{pid}/drone", {"kind": "drone", "files": (io.BytesIO(drone_jpg(lat, lng, i)), f"d{i}.jpg")},
         f"/chantiers/{pid}", files=True)
check(os.path.exists(os.path.join(A.M3D_DIR, "orig", A.connect().execute(
    "SELECT filename FROM media3d WHERE kind = 'drone' ORDER BY id LIMIT 1").fetchone()[0])),
      "photo de drone gardée telle qu'envoyée (GPS dans l'EXIF) pour le calcul")
h = post(chef, f"/chantiers/{pid}/carte-3d", {}, f"/chantiers/{pid}").get_data(as_text=True)
job = A.connect().execute("SELECT * FROM photogrammetry_jobs ORDER BY id DESC").fetchone()
check(job["status"] == "simulation" and job["n_images"] == 6 and job["ortho_id"], "calcul lancé par le chef : aperçu simulé")
ortho = A.connect().execute("SELECT * FROM media3d WHERE id = ?", (job["ortho_id"],)).fetchone()
check(ortho["north"] > ortho["south"] and ortho["south"] <= SITE[0] <= ortho["north"], "aperçu posé sur la carte à sa place")
page = own.get(f"/chantiers/{pid}?onglet=vues").get_data(as_text=True)
cfg = json.loads(page.split('id="satview-cfg">')[1].split("</script>")[0])
dr = [x for x in cfg["sources"] if x["group"] == "drone"]
check(dr and dr[0]["date"] == ortho["created_at"][:10] and dr[0]["bounds"][1][0] == ortho["north"] and "Aperçu assemblé" in dr[0]["note"],
      "le propriétaire voit l'aperçu sur la carte du terrain, daté, à sa place, marqué comme assemblé")
check(cfg["sources"][-1]["id"] == "esri" and not any(x["group"] == "google" for x in cfg["sources"]),
      "sans clé Google : fond Esri seul")
check("non configuré" not in page and "ANTHROPIC_API_KEY" not in page,
      "aucun message technique (moteur, clé) montré au client")

print("Avec moteur NodeODM : carte et 3D calculées")
os.environ["PHOTOGRAMMETRY_URL"] = ENGINE_URL
os.environ["PHOTOGRAMMETRY_TOKEN"] = "secret-noeud"
os.environ["PHOTOGRAMMETRY_POLL"] = "0.05"
h = post(own, f"/chantiers/{pid}/carte-3d", {}, f"/chantiers/{pid}").get_data(as_text=True)
job = A.connect().execute("SELECT * FROM photogrammetry_jobs ORDER BY id DESC").fetchone()
t = Engine.tasks[job["engine_uuid"]]
check(job["status"] == "termine" and job["progress"] == 100, "calcul envoyé, suivi et terminé")
check(t["images"] == 6 and {o["name"] for o in t["options"]} == {"orthophoto-png", "gltf"},
      "6 photos envoyées ; seules les options connues du moteur sont demandées")
check(all("token=secret-noeud" in q for m, pth, q in Engine.calls if pth != "/options" or True), "jeton du moteur joint à chaque appel")
ortho = A.connect().execute("SELECT * FROM media3d WHERE id = ?", (job["ortho_id"],)).fetchone()
check(abs((ortho["north"] + ortho["south"]) / 2 - SITE[0]) * 111320 < 1 and abs((ortho["north"] - ortho["south"]) * 110574 - 120) < 1,
      "orthophoto calculée posée sur la carte au mètre près")
model = A.connect().execute("SELECT * FROM media3d WHERE id = ?", (job["model_id"],)).fetchone()
check(model["kind"] == "modele3d" and open(os.path.join(A.M3D_DIR, model["filename"]), "rb").read(4) == b"glTF",
      "modèle 3D GLB enregistré")
page = own.get(f"/chantiers/{pid}?onglet=vues").get_data(as_text=True)
check("<model-viewer" in page and "Modèle 3D calculé" in page, "le modèle 3D s'affiche dans les vues")
check(A.connect().execute("SELECT 1 FROM notifications WHERE title LIKE '%Carte et 3D du chantier%'").fetchone() is not None,
      "le propriétaire est prévenu")

print("Moteur occupé : nouvel essai par la tâche « relancer »")
Engine.fail_next = True
h = post(own, f"/chantiers/{pid}/carte-3d", {}, f"/chantiers/{pid}").get_data(as_text=True)
job = A.connect().execute("SELECT * FROM photogrammetry_jobs ORDER BY id DESC").fetchone()
check(job["status"] == "en_attente" and "full" in (job["error"] or ""), "refus du moteur : le calcul attend, avec le motif")
db = A.connect(); db.execute("UPDATE photogrammetry_jobs SET updated_at = ? WHERE id = ?",
                             ((datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(), job["id"])); db.commit()
with A.app.app_context():
    out = A.TASKS["relancer"]()
job = A.connect().execute("SELECT * FROM photogrammetry_jobs WHERE id = ?", (job["id"],)).fetchone()
check(job["status"] == "termine" and any("Photogrammétrie" in x for x in out), "la tâche « relancer » renvoie et termine le calcul")

print("Fin d'un passage de drone : calcul automatique")
db = A.connect()
pilot_id = db.execute("INSERT INTO users (name, email, phone, password_hash, role, created_at, terms_at) VALUES (?,?,?,?,?,?,?)",
                      ("Pilote", "pil@x.ci", "0", "x", "pro", A.now_iso(), A.now_iso())).lastrowid
plan = db.execute("INSERT INTO aerial_plans (project_id, frequency, status, pilot_id, created_at) VALUES (?,?,?,?,?)",
                  (pid, "unique", "actif", pilot_id, A.now_iso())).lastrowid
mid = db.execute("INSERT INTO aerial_missions (plan_id, project_id, pilot_id, due_on, created_at) VALUES (?,?,?,?,?)",
                 (plan, pid, pilot_id, datetime.now().date().isoformat(), A.now_iso())).lastrowid
db.commit()
p = db.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
me = db.execute("SELECT * FROM users WHERE id = ?", (pilot_id,)).fetchone()
with A.app.test_request_context():
    from werkzeug.datastructures import FileStorage
    files = [FileStorage(stream=io.BytesIO(drone_jpg(SITE[0], SITE[1] + i * 1e-4, 50 + i)), filename=f"m{i}.jpg") for i in range(5)]
    A.save_media3d(db, p, me, files, "drone", mission_id=mid, need_gps=True)
    db.commit()
    n_before = db.execute("SELECT COUNT(*) FROM photogrammetry_jobs").fetchone()[0]
    A.on_mission_done(db, p, db.execute("SELECT * FROM aerial_missions WHERE id = ?", (mid,)).fetchone(), me)
job = A.connect().execute("SELECT * FROM photogrammetry_jobs ORDER BY id DESC").fetchone()
check(job["mission_id"] == mid and job["n_images"] == 5 and job["status"] == "termine",
      "5 photos du passage : carte et 3D calculées sans rien demander")

print("Scan 3D au sol")
import cv2
vid = os.path.join(inst, "tour.mp4")
wr = cv2.VideoWriter(vid, cv2.VideoWriter_fourcc(*"mp4v"), 10, (320, 240))
for i in range(120):
    fr = np.full((240, 320, 3), 40 + i, np.uint8); cv2.putText(fr, str(i), (100, 130), 0, 2, (255, 255, 255), 3); wr.write(fr)
wr.release()
far = (SITE[0] + 0.01, SITE[1])
h = post(chef, f"/chantiers/{pid}/scan-3d", {"lat": str(far[0]), "lng": str(far[1]), "video": (open(vid, "rb"), "tour.mp4")},
         f"/chantiers/{pid}/scan-3d", files=True).get_data(as_text=True)
check("du terrain" in h and A.connect().execute("SELECT COUNT(*) FROM photogrammetry_jobs WHERE kind = 'sol'").fetchone()[0] == 0,
      "scan envoyé à 1 km du terrain : refusé")
h = post(chef, f"/chantiers/{pid}/scan-3d", {"lat": str(SITE[0]), "lng": str(SITE[1]), "video": (open(vid, "rb"), "tour.mp4")},
         f"/chantiers/{pid}/scan-3d", files=True).get_data(as_text=True)
job = A.connect().execute("SELECT * FROM photogrammetry_jobs WHERE kind = 'sol' ORDER BY id DESC").fetchone()
t = Engine.tasks[job["engine_uuid"]]
check(job["n_images"] >= 15 and t["images"] == job["n_images"], "vidéo de 12 s découpée en images et envoyée au moteur")
check({o["name"] for o in t["options"]} == {"gltf", "skip-orthophoto"} and job["status"] == "termine" and job["model_id"]
      and not job["ortho_id"], "scan au sol : modèle 3D seul, sans orthophoto")
h = post(chef, f"/chantiers/{pid}/scan-3d", {"lat": str(SITE[0]), "lng": str(SITE[1]),
         "photos": (io.BytesIO(drone_jpg(*SITE, 99)), "un.jpg")}, f"/chantiers/{pid}/scan-3d", files=True).get_data(as_text=True)
check("au moins 15 photos" in h, "trop peu de photos : expliqué au chef")
check("Scan 3D au sol" in own.get(f"/chantiers/{pid}?onglet=vues").get_data(as_text=True), "accès au scan depuis les vues")

print("Satellite 30 cm partagé par quartier")
os.environ.pop("PHOTOGRAMMETRY_URL")
db = A.connect()
owner_id = db.execute("SELECT id FROM users WHERE email = 'vp@x.ci'").fetchone()[0]
neigh = []
for k, (dlat, dlng, want) in enumerate([(0.004, 0.003, True), (0.006, -0.004, False), (0.08, 0.0, True)]):
    q = db.execute("INSERT INTO projects (owner_id, name, address, lat, lng, radius, invite_code, created_at, pay_mode) "
                   "VALUES (?,?,?,?,?,?,?,?,?)", (owner_id, f"Voisin {k}", "Bingerville", SITE[0] + dlat, SITE[1] + dlng, 80,
                                                   f"VZN{k:03d}", A.now_iso(), "suivi")).lastrowid
    neigh.append(q)
    if want:
        db.execute("INSERT INTO imagery_orders (project_id, user_id, provider, status, created_at) VALUES (?,?,?,?,?)",
                   (q, owner_id, "pleiades", "demandee", A.now_iso()))
db.execute("INSERT INTO imagery_orders (project_id, user_id, provider, status, created_at) VALUES (?,?,?,?,?)",
           (pid, owner_id, "pleiades", "demandee", A.now_iso()))
db.commit()
import vues as V
with A.app.test_request_context():
    clusters = V.demand_clusters(A.connect())
check(len(clusters) == 2 and sorted(len(c["orders"]) for c in clusters) == [1, 2],
      "demandes regroupées : 2 chantiers voisins ensemble, le chantier à 9 km à part")
big = max(clusters, key=lambda c: len(c["orders"]))
check(big["share"] * 2 == big["cost"] and not big["outside"], "coût estimé et part de chacun ; zone de 5 km² qui couvre les deux")
zone = os.path.join(inst, "zone.tif")
rgb = np.zeros((1500, 1500, 3), np.uint16)
yy, xx = np.mgrid[0:1500, 0:1500]
rgb[..., 0] = (xx * 40).astype(np.uint16); rgb[..., 2] = (yy * 40).astype(np.uint16)
utm_geotiff(zone, SITE, 1150, px=1500, rgb=rgb)
from types import SimpleNamespace
admin_c = A.app.test_client()
with A.app.test_request_context():
    served, vid_id = V.deliver_zone(A.connect(), {"id": owner_id}, zone, "pleiades", "2026-12-01", 92500)
check(served == 2, "image de quartier livrée aux 2 chantiers couverts qui l'ont demandée")
rows = A.connect().execute("SELECT o.*, p.name FROM imagery_orders o JOIN projects p ON p.id = o.project_id ORDER BY o.id").fetchall()
done = [r for r in rows if r["status"] == "livree"]
check(all(r["cost_share"] == 46250 and r["vhr_id"] == vid_id for r in done), "coût partagé : 46 250 FCFA chacun")
check([r["status"] for r in rows if r["project_id"] == neigh[2]] == ["demandee"], "le chantier hors de l'image reste en attente")
sat = A.connect().execute("SELECT * FROM sat_images WHERE project_id = ? AND layer = 'thr'", (pid,)).fetchone()
im = Image.open(os.path.join(A.SAT_DIR, sat["filename"]))
check(sat["month"] == "2026-12" and 100 < im.width <= 1024, "chaque chantier reçoit son morceau d'image, recadré sur lui")
check(A.connect().execute("SELECT 1 FROM sat_images WHERE project_id = ? AND layer = 'thr'", (neigh[1],)).fetchone() is None,
      "un chantier couvert mais sans demande ne reçoit rien")
page = own.get(f"/chantiers/{pid}?onglet=vues").get_data(as_text=True)
check("votre part" in page and "46 250" in page, "le propriétaire voit sa part du coût")

db = A.connect()
db.execute("INSERT INTO imagery_orders (project_id, user_id, provider, status, created_at) VALUES (?,?,?,?,?)",
           (neigh[0], owner_id, "skysat", "demandee", A.now_iso())); db.commit()
with A.app.test_request_context("/admin/images-thr/quartiers"):
    A.g.user = A.connect().execute("SELECT * FROM users WHERE id = ?", (owner_id,)).fetchone()
    html = V.admin_zones()
check("Demandes à regrouper" in html and "Zone à commander" in html and "Images livrées" in html and "46 250" not in html,
      "page d'administration : demandes par quartier, zone à commander, images livrées")

print(f"\nTOUS LES TESTS DES VUES PRÉCISES PASSENT ({ok} vérifications)")
srv.shutdown()
