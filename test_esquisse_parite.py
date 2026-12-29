"""L'esquisse 3D vue à la création et la maquette du chantier créé sont la même maison : niveaux, cotes, toiture, forme,
pièces, couleurs. Et la lecture d'un plan ou d'une photo à la création remplit la maquette (IA simulée).
Lancement : python3 test_esquisse_parite.py
"""
import json, os, re, subprocess, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_esq_")
import app as A
import maison3d as M3
from services import vision as VIS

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


c = A.app.test_client()
tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/connexion").get_data(as_text=True)).group(1)
assert c.post("/connexion", data=dict(email="aminata@demo.fondarox.ci", password="Demo-Chantier-2026", csrf=tok)).status_code == 302
h = c.get("/chantiers/nouveau").get_data(as_text=True)
tok = re.search(r'name="csrf" value="([^"]+)"', h).group(1)
check("Vous avez un plan ou une photo ?" in h and 'data-kind="photo"' in h and 'id="npx-3d-src"' in h,
      "création : lecture d'un plan ou d'une photo, et origine des mesures sous l'esquisse")

CASES = [
    ("Villa simple", {"levels": "1", "surface_floor": "220"}),
    ("Villa en L", {"levels": "1", "surface_floor": "260", "shape": "L", "x_roof": "tuile", "x_rooms": "6", "x_baths": "3"}),
    ("Plain-pied cotes", {"levels": "0", "surface_floor": "140", "dim_w": "9", "dim_d": "15", "floor_h": "3,2"}),
    ("R+2 en U", {"levels": "2", "surface_floor": "600", "shape": "U"}),
    ("Sans surface", {"levels": "1"}),
    ("D'après une photo", {"levels": "1", "surface_floor": "200", "x_roof": "tuile", "wall_color": "#E8D9B5", "roof_color": "#8A3B22",
                           "shape_source": "photo_ia"}),
    ("D'après un plan", {"levels": "1", "surface_floor": "180", "dim_w": "12", "dim_d": "10", "shape_source": "plan_ia",
                         "plan_rooms": json.dumps([[{"name": "Séjour", "area": 30}, {"name": "Cuisine", "area": 12}], [{"name": "Chambre", "area": 14}]])}),
]


def num(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return 0


esq_in, rows = [], []
for name, f in CASES:
    data = {"csrf": tok, "name": f"Parité {name}", "address": "Cocody", "lat": "5.36", "lng": "-3.96", "radius": "80", "pay_mode": "suivi",
            "start_date": A.date.today().isoformat(), "building_type": "maison",
            "step_name_0": "Fondations", "step_amount_0": "5000000", "step_days_0": "20",
            "step_name_1": "Élévation des murs", "step_amount_1": "8000000", "step_days_1": "30"}
    data.update(f)
    r = c.post("/chantiers/nouveau", data=data)
    assert r.status_code == 302, (name, r.status_code)
    p = s.execute("SELECT * FROM projects WHERE name = ?", (data["name"],)).fetchone()
    with A.app.test_request_context():
        rows.append(M3.house_model(p))
    rooms = json.loads(f["plan_rooms"]) if f.get("plan_rooms") else None
    esq_in.append({"type": "maison", "levels": f.get("levels"), "surface": num(f.get("surface_floor")), "roof": f.get("x_roof") or None,
                   "pool": False, "fence": False, "shape": f.get("shape") or "rect", "w": num(f.get("dim_w")), "d": num(f.get("dim_d")),
                   "fh": num(f.get("floor_h")), "beds": num(f.get("x_rooms")), "baths": num(f.get("x_baths")),
                   "wc": f.get("wall_color"), "rc": f.get("roof_color"), "rooms": rooms, "source": f.get("shape_source")})
out = subprocess.run(["node", os.path.join(BASE, "tools", "esquisse_node.js")], input=json.dumps(esq_in), capture_output=True, text=True, check=True)
esq = json.loads(out.stdout)
KEYS = ("floors", "w", "d", "fh", "roof", "shape", "surface", "wc", "rc", "rooms")
for (name, _f), m, e in zip(CASES, rows, esq):
    diff = {k: (m.get(k), e.get(k)) for k in KEYS if (m.get(k) or None) != (e.get(k) or None)}
    for k in ("beds", "baths"):
        if (m.get(k) or None) != (e.get(k) or None):
            diff[k] = (m.get(k), e.get(k))
    check(not diff, f"{name} : même maison à la création et sur le chantier" + (f" — écarts {diff}" if diff else ""))
check(rows[5]["source"] == "photo_ia" and rows[6]["source"] == "plan_ia", "l'origine (photo ou plan) suit le chantier")

# Lecture à la création, IA simulée
VIS.ai_enabled = lambda: True
VIS._call = lambda content, max_tokens=900: {"niveaux": 2, "toit": "tuile", "forme": "L", "largeur_facade_m": 13,
                                              "couleur_murs": "#e8d9b5", "couleur_toit": "#8a3b22", "remarque": "Arrière non visible."}
import io
from PIL import Image
buf = io.BytesIO(); Image.new("RGB", (64, 48), (200, 190, 170)).save(buf, "JPEG")
r = c.post("/chantiers/nouveau/lire-plan", data={"csrf": tok, "kind": "photo", "plan": (io.BytesIO(buf.getvalue()), "facade.jpg")},
           content_type="multipart/form-data")
j = r.get_json()
check(r.status_code == 200 and j["ok"] and j["plan"]["levels"] == 2 and j["plan"]["roof"] == "tuile" and j["plan"]["wall_color"] == "#E8D9B5",
      "photo de façade lue : niveaux, toiture, couleurs")
r = c.post("/chantiers/nouveau/lire-plan", data={"csrf": tok, "kind": "photo", "plan": (io.BytesIO(b"%PDF-1.4 x"), "plan.pdf")},
           content_type="multipart/form-data")
check(r.status_code == 400, "un PDF n'est pas une photo de façade")
VIS._call = lambda content, max_tokens=900: {"forme": "rectangle", "longueur_m": 12, "largeur_m": 10, "niveaux": 2, "toit": "dalle",
                                              "pieces": [[{"nom": "Séjour", "surface_m2": 30}], [{"nom": "Chambre", "surface_m2": 14}]], "remarque": ""}
r = c.post("/chantiers/nouveau/lire-plan", data={"csrf": tok, "kind": "plan", "plan": (io.BytesIO(buf.getvalue()), "plan.jpg")},
           content_type="multipart/form-data")
j = r.get_json()
check(r.status_code == 200 and j["plan"]["length"] == 12 and len(j["plan"]["floors"]) == 2, "plan lu à la création : cotes et pièces")
# La page « Lecture de plan » garde sa propre lecture (format métré)
VIS._call = lambda content, max_tokens=900: {"echelle": "1/100", "niveaux": 1, "pieces": [{"nom": "Séjour", "surface_m2": 30}],
                                              "surface_totale_m2": 30, "portes": 2, "fenetres": 3, "confiance": 0.8, "remarques": ""}
pl = VIS.read_plan(buf.getvalue(), "image/jpeg")
check("floor_area" in pl and pl["floor_area"] == 30, "la page Lecture de plan reçoit toujours son format (surfaces, murs)")
cf = A.app.test_client()
tk = re.search(r'name="csrf" value="([^"]+)"', cf.get("/connexion").get_data(as_text=True)).group(1)
cf.post("/connexion", data=dict(email="koffi@demo.fondarox.ci", password="Demo-Chantier-2026", csrf=tk))
tk = re.search(r'name="csrf" value="([^"]+)"', cf.get("/compte").get_data(as_text=True)).group(1)
r = cf.post("/chantiers/nouveau/lire-plan", data={"csrf": tk, "kind": "photo"})
check(r.status_code in (302, 403), "un chef de chantier ne lit pas de plan à la création")
print(f"{ok} contrôles réussis")
