"""Maquette 3D des routes : chaque étape du plan devient une couche, l'avancement par tronçon suit le schéma itinéraire,
la maquette apparaît sur la page Route et sur la page du chantier, sans vues par étage.
Lancement : python3 test_route3d.py
"""
import json, os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_r3d_")
import app as A
import maison3d as M3
import routes as R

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
    r = c.post("/connexion", data=dict(email=email, password="Demo-Chantier-2026", csrf=t))
    assert r.status_code == 302, email
    return c


# 1. Les étapes des trois plans de route deviennent des couches
for kind in ("construction", "rehabilitation", "reprofilage"):
    keys = [M3.road_layer(n) for n, *_ in R.plan(kind, 8)]
    check(all(keys), f"plan {kind} : chaque étape a sa couche")
check(M3.road_layer("Couche de base (graveleux concassé ou grave-ciment)") == "base", "couche de base")
check(M3.road_layer("Rechargement et renforcement de la couche de base") == "renf", "le renforcement n'est pas confondu avec la base")
check(M3.road_layer("Curage des fossés et des exutoires") == "fosse" and M3.road_layer("Pose de buses et petits ouvrages") == "ouv", "fossés et ouvrages")
check(M3.road_layer("Repli et réception des travaux") == "recep", "la réception est reconnue")
check(M3.road_layer("Coulage de la dalle haute") is None, "une étape de bâtiment n'est pas une couche de route")

# 2. Le modèle de la route de démonstration (réhabilitation de 12,4 km)
row = s.execute("SELECT * FROM projects WHERE road_kind IS NOT NULL").fetchone()
with A.app.test_request_context():
    m = M3.house_model(row)
check(m and m["type"] == "route" and m["kind"] == "rehabilitation", "maquette de type route")
check(len(m["secs"]) == 13 and 12000 < m["L"] < 13000, "13 tronçons d'un kilomètre")
check(m["axis"] and len(m["axis"]) >= 2, "l'axe dessiné est transmis")
lay = m["layers"]
check(lay["purge"]["v"][0] == 100 and lay["purge"]["v"][-1] == 0, "purges faites au début, pas à la fin")
check(lay["base"]["v"][:8] == [100.0] * 8 and lay["base"]["v"][8] == 40, "scarification : 8 km faits, le 9e à 40 %")
check(lay["base"]["s"] == "cur", "l'étape en cours est marquée en cours")
check(lay["fosse"]["v"][:4] == [100.0] * 4 and lay["fosse"]["v"][4] == 0, "fossés curés sur 4 km")
check(lay["prep"]["s"] == "done" and set(lay["prep"]["v"]) == {100.0}, "travaux préparatoires validés sur toute la route")
check(lay["rev"]["s"] == "todo" and not any(lay["rev"]["v"]), "revêtement pas commencé")
check("recep" not in lay, "la réception n'est pas dessinée")
check(json.loads(json.dumps(m))["L"] == m["L"], "modèle sérialisable")

# 3. Les pages
owner = s.execute("SELECT email FROM users WHERE id = ?", (row["owner_id"],)).fetchone()["email"]
c = login(owner)
for url in (f"/chantiers/{row['id']}/route", f"/chantiers/{row['id']}"):
    h = c.get(url).get_data(as_text=True)
    check("La route en 3D" in h and 'data-m3d=' in h, f"maquette 3D sur {url}")
    part = h.split("La route en 3D", 1)[1][:4000]
    check("m3d-view" not in part and "tronçon par tronçon" in part, f"pas de vues par étage, note de la route sur {url}")
h = c.get(f"/chantiers/{row['id']}").get_data(as_text=True)
check(f'href="/chantiers/{row["id"]}/route">Tracé' in h, "bouton Tracé vers la page Route")
print(f"{ok} contrôles réussis")
