"""Villa moderne dans la maquette, image du projet, Aujourd'hui / Demain, avancement lu sur photo.
Lancement : python3 test_image_projet.py
"""
import io, json, os, re, subprocess, sys, tempfile, html as H

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_imgp_")
from PIL import Image
import app as A
import image_projet as IP
import maison3d as M3

A.app.config["TESTING"] = True
A.app.config["STAFF_2FA"] = False
assert "Propriétaire" in A.app.test_cli_runner().invoke(args=["demo"]).output
s = A.connect()
ok = 0


def check(cond, label):
    global ok
    assert cond, label
    ok += 1
    print("  ok ", label)


def login(email):
    c = A.app.test_client()
    t = re.search(r'name="csrf" value="([^"]+)"', c.get("/connexion").get_data(as_text=True)).group(1)
    assert c.post("/connexion", data=dict(email=email, password="Demo-Chantier-2026", csrf=t)).status_code == 302, email
    return c


def tok(c, url):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


def proj(pid):
    return s.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()


def jpeg(color=(200, 210, 220)):
    b = io.BytesIO()
    Image.new("RGB", (640, 420), color).save(b, "JPEG")
    b.seek(0)
    return b


owner = login("aminata@demo.fondarox.ci")
chef = login("koffi@demo.fondarox.ci")
other = login("maitre.ouvrage@demo.fondarox.ci")
pid = 1

# 1. Démonstration : villa moderne, image du projet, lecture de la dernière photo
p = proj(pid)
check(p["m3d_style"] == "moderne" and p["goal_image"], "démo : villa moderne avec une image du projet")
with A.app.test_request_context():
    A.g.lang = "fr"
    hm = A.house_model(p)
check(hm["style"] == "moderne" and hm["roof"] == "dalle", "maquette : style moderne, toit-terrasse")
check(hm.get("goal") and hm.get("photo") and "dalle0" in hm["photo"]["cur"], "maquette : objectif et « vu sur la photo »")
h = H.unescape(owner.get(f"/chantiers/{pid}").get_data(as_text=True))
check("adn-card" in h and "Ce que l'IA voit le" in h and "m3d-goal" in h, "accueil : carte Aujourd'hui / Demain et bascule de la maquette")
r = owner.get(f"/chantiers/{pid}/image-projet/fichier")
check(r.status_code == 200 and r.mimetype == "image/jpeg", "image du projet servie au propriétaire")
check(other.get(f"/chantiers/{pid}/image-projet/fichier").status_code in (403, 404), "image du projet refusée hors du chantier")
h = H.unescape(owner.get(f"/chantiers/{pid}/aujourdhui-demain").get_data(as_text=True))
check("adn-ba" in h and "Avancement lu sur la photo" in h and "Cohérent avec l'étape en cours" in h, "page Aujourd'hui / Demain")

# 2. Remplacer l'image : l'IA lit la façade, on reprend dans la maquette
A.VISION.ai_enabled = lambda: True
A.VISION.read_facade = lambda raw: {"shape": "L", "length": None, "width": None, "levels": 3, "floor_height": None, "roof": "dalle",
                                    "floors": [], "wall_color": "#FFFFFF", "roof_color": None, "style": "moderne",
                                    "accent_color": "#333844", "note": ""}
old = p["goal_image"]
dims = (p["dim_w"], p["dim_d"])
t = tok(owner, f"/chantiers/{pid}/aujourdhui-demain")
r = owner.post(f"/chantiers/{pid}/image-projet", data={"csrf": t, "image": (jpeg(), "rendu.jpg")}, content_type="multipart/form-data")
p = proj(pid)
check(r.status_code == 302 and p["goal_image"] != old and json.loads(p["goal_read"])["levels"] == 3, "image remplacée et lue par l'IA")
check(not os.path.exists(os.path.join(IP.GOAL_DIR, old)), "l'ancienne image est effacée")
t = tok(owner, f"/chantiers/{pid}/aujourdhui-demain")
r = owner.post(f"/chantiers/{pid}/image-projet", data={"csrf": t, "image": (io.BytesIO(b"pas une image"), "x.jpg")}, content_type="multipart/form-data")
check(proj(pid)["goal_image"] == p["goal_image"], "un fichier qui n'est pas une image est refusé")
h = H.unescape(owner.get(f"/chantiers/{pid}/aujourdhui-demain").get_data(as_text=True))
check("Reprendre dans la maquette 3D" in h and "R+2" in h, "ce que l'IA a lu est proposé")
owner.post(f"/chantiers/{pid}/image-projet/appliquer", data={"csrf": tok(owner, f"/chantiers/{pid}/aujourdhui-demain")})
p = proj(pid)
check(p["levels"] == 2 and p["shape"] == "L" and p["accent_color"] == "#333844" and p["shape_source"] == "photo_ia", "maquette reprise de l'image du projet")
check((p["dim_w"], p["dim_d"]) == dims, "les cotes déjà saisies sont gardées")

# 3. Avancement lu sur une photo : estimation enregistrée, sans toucher aux étapes
seen = {}


def fake(img, goal, steps, parts):
    seen["parts"] = [k for k, _ in parts]
    seen["goal"] = goal is not None
    return {"step": steps[3], "done": ["site", "fond", "soub", "dalle0", "murs0"], "cur": ["dalle1"], "confidence": 0.7,
            "description": "Les murs du rez-de-chaussée sont montés."}


A.VISION.read_progress = fake
pr = s.execute("SELECT id FROM proofs WHERE project_id = ? AND ok = 1 AND (kind IS NULL OR kind != 'video') ORDER BY id LIMIT 1", (pid,)).fetchone()[0]
before = [tuple(r) for r in s.execute("SELECT id, status FROM steps WHERE project_id = ? ORDER BY position", (pid,))]
check(chef.post(f"/chantiers/{pid}/photos/{pr}/lire-avancement", data={"csrf": "x"}).status_code in (400, 403), "lecture refusée sans jeton")
r = owner.post(f"/chantiers/{pid}/photos/{pr}/lire-avancement", data={"csrf": tok(owner, f"/chantiers/{pid}/aujourdhui-demain?photo={pr}")})
rd = s.execute("SELECT * FROM photo_reads WHERE project_id = ? AND proof_id = ? ORDER BY id DESC", (pid, pr)).fetchone()
check(r.status_code == 302 and rd and json.loads(rd["cur"]) == ["dalle1"] and seen["goal"], "photo lue, l'image du projet sert de repère")
check("murs1" in seen["parts"] and "piscine" not in seen["parts"], "parties proposées d'après la maquette")
check([tuple(r) for r in s.execute("SELECT id, status FROM steps WHERE project_id = ? ORDER BY position", (pid,))] == before,
      "la lecture ne change ni les étapes ni les paiements")
h = H.unescape(owner.get(f"/chantiers/{pid}/aujourdhui-demain?photo={pr}").get_data(as_text=True))
check("Murs du rez-de-chaussée" in h and "plus avancée que l'étape en cours" in h, "estimation et écart avec l'étape en cours")
check(other.post(f"/chantiers/{pid}/photos/{pr}/lire-avancement", data={"csrf": tok(other, "/compte")}).status_code in (403, 404),
      "lecture refusée hors du chantier")

# 4. Forme : choisir le style ; création avec le style moderne
t = tok(owner, f"/chantiers/2/forme")
owner.post("/chantiers/2/forme", data={"csrf": t, "shape": "rect", "dim_w": "24", "dim_d": "12", "floor_h": "3", "levels": "1", "roof": "tole",
                                       "m3d_style": "moderne", "source": "saisie"})
p2 = proj(2)
with A.app.test_request_context():
    A.g.lang = "fr"
    hm2 = M3.model(p2, [])
check(p2["m3d_style"] == "moderne" and hm2["roof"] == "dalle", "page Forme : villa moderne enregistrée, toit-terrasse")
h = owner.get("/chantiers/2/forme").get_data(as_text=True)
check('data-style="moderne" aria-checked="true"' in h, "page Forme : le style choisi est coché")
h = owner.get("/chantiers/nouveau").get_data(as_text=True) if owner.get("/chantiers/nouveau").status_code == 200 else ""
check(not h or ('id="npx-style"' in h and 'name="m3d_style"' in h), "création : choix du style dans l'esquisse")

# 5. Retirer l'image
owner.post(f"/chantiers/{pid}/image-projet/supprimer", data={"csrf": tok(owner, f"/chantiers/{pid}/aujourdhui-demain")})
check(proj(pid)["goal_image"] is None, "image du projet retirée")
h = H.unescape(owner.get(f"/chantiers/{pid}").get_data(as_text=True))
check("adn-invite" in h, "invitation à ajouter l'image du projet")

# 6. Le moteur 3D dessine la villa moderne (auvent, verre, cadres) sans erreur
js = r"""
global.window = { matchMedia: () => ({ matches: false }) }; global.document = { readyState: 'complete', querySelector: () => null, querySelectorAll: () => [] };
require(process.argv[1]);
const M = window.Maison3D, m = M.esquisse({ type: 'maison', levels: 1, surface: 260, style: 'moderne' }), c = M.esquisse({ type: 'maison', levels: 1, surface: 260 });
const st = {}; ['site','fond','soub','dalle0','murs0','dalle1','murs1','toit','menext','enduit','peinture'].forEach(k => st[k] = 'done');
const P = M.Scene(m, st, {}), Q = M.Scene(c, st, {});
console.log(JSON.stringify({ n: P.length, clear: P.filter(p => p.clear).length, wood: P.filter(p => p.c && p.c[0] === 178 && p.c[1] === 128).length,
  roof: m.roof, classic: Q.filter(p => p.clear).length }));
"""
out = subprocess.run(["node", "-e", js, os.path.join(BASE, "static", "maison3d.js")], capture_output=True, text=True, timeout=60)
res = json.loads(out.stdout.strip().splitlines()[-1])
check(res["clear"] >= 3 and res["wood"] >= 5 and res["roof"] == "dalle", "villa moderne : garde-corps vitré, bardage bois, toit-terrasse")
check(res["classic"] == 0, "maison classique inchangée")

print(f"\n{ok} vérifications : image du projet, Aujourd'hui / Demain, avancement lu sur photo, villa moderne")
