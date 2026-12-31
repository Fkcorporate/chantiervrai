"""Maison 3D et menu allégé : les étapes construisent les bonnes parties de la maison, une partie n'est construite qu'une fois
validée sur photos, la maquette apparaît sur le chantier et sur l'accueil, l'esquisse 3D est dans la création,
et le menu du propriétaire tient en Accueil · Mon chantier · ＋ · Paiements · Plus.
Lancement : python3 test_maison3d.py
"""
import os, re, sys, tempfile, json, html as H
from PIL import Image

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_m3d_")
import app as A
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
    r = c.post("/connexion", data=dict(email=email, password="Demo-Chantier-2026", csrf=t))
    assert r.status_code == 302, email
    return c


# 1. Des noms d'étapes aux parties de la maison
seen = [0]
names = {"Fondations : semelles et longrines": ["fond"], "Soubassement": ["soub"], "Dalle basse": ["dalle0"],
         "Élévation des murs et poteaux (rez-de-chaussée)": ["murs0"], "Dalle haute": ["dalle1"],
         "Élévation des murs et poteaux (1er étage)": ["murs1"], "Charpente, couverture en tôles et zinguerie": ["toit"],
         "Menuiseries extérieures : portes et fenêtres": ["menext"], "Piscine": ["piscine"], "Clôture et portail": ["cloture"],
         "Carrelage, faïence et sols": ["int"], "Peinture intérieure et extérieure": ["peinture"]}
check(all(M3.parts_of(n, 2, "tole", seen) == k for n, k in names.items()), "chaque étape du plan construit la bonne partie de la maison")
check(M3.parts_of("Élévation des murs", 3, "tole", [0]) == ["murs0", "dalle1", "murs1", "dalle2", "murs2"], "des murs sans niveau précisé montent niveau par niveau, chacun sur sa dalle")
sq = [0]; seq3 = [M3.parts_of(n, 3, "dalle", sq) for n, _a, _d in A.DEFAULT_STEPS]
check(seq3[3] == ["murs0", "dalle1", "murs1", "dalle2", "murs2"] and seq3[4] == ["toit"] and seq3[5] == ["menext", "enduit", "peinture"],
      "étapes par défaut, R+2 à toit-terrasse : étages dans l'ordre, dalle haute = toit, puis fenêtres, enduits, peinture")
sq = [0]; seq2 = [M3.parts_of(n, 2, "tole", sq) for n, _a, _d in A.DEFAULT_STEPS]
check(seq2[5] == ["toit", "menext", "enduit", "peinture"], "« Toiture et finitions » finit la maison : toit, fenêtres, enduits, peinture")
check(M3.parts_of("Dalle haute", 1, "dalle", [0]) == ["toit"], "plain-pied à toit-terrasse : la dalle haute est le toit")

# 2. Une partie n'est construite qu'une fois TOUTES ses étapes validées
p = {"building_type": "maison", "levels": 0, "roof": None, "surface_floor": 120, "id": 0}
st = [{"id": 1, "name": "Élévation des murs", "status": "paye", "paid_at": "2026-05-01", "declared_at": None},
      {"id": 2, "name": "Chaînages et poteaux", "status": "declare", "paid_at": None, "declared_at": "2026-05-09"}]
m = M3.model(p, st)
check([x["s"] for x in m["steps"]] == ["done", "cur"] and m["steps"][0]["at"] == "2026-05-01" and m["steps"][1]["at"] is None,
      "seule une étape payée ou versée compte comme validée ; une étape déclarée reste « en cours »")
check(M3.model(dict(p, building_type="route_neuve"), st) is None and M3.model(dict(p, building_type="infrastructure"), st) is None,
      "pas de maquette pour une route ou une infrastructure")
check(m["floors"] == 1 and m["w"] * m["d"] >= 100, "gabarit tiré de la surface habitable et des niveaux")

# 3. Sur le chantier et sur l'accueil
own = login("aminata@demo.fondarox.ci")
pid = s.execute("SELECT p.id FROM projects p JOIN users u ON u.id = p.owner_id WHERE u.email = 'aminata@demo.fondarox.ci' ORDER BY p.id").fetchone()[0]
h = own.get(f"/chantiers/{pid}").get_data(as_text=True)
mm = re.search(r"class=\"m3d m3d-card[^\"]*\" data-m3d='([^']+)'", h)
check(mm is not None and 'class="m3d-range"' in h and 'data-floor="0"' in h and 'data-floor="-1"' in h and "Fondations" in h, "page du chantier : maquette 3D avec curseur dans le temps et plan des pièces")
data = json.loads(H.unescape(mm.group(1)))
real = {r["id"]: r["status"] for r in s.execute("SELECT id, status FROM steps WHERE project_id = ?", (pid,)).fetchall()}
check(all((x["s"] == "done") == (real[x["id"]] in ("versement", "paye")) for x in data["steps"]),
      "la maquette suit exactement les validations du chantier")
check("maison3d.js" in h, "le moteur 3D est chargé")

# 4. Menu du propriétaire
hh = own.get("/").get_data(as_text=True)
bb = re.search(r'<nav class="tabs tabs-5 obar".*?</nav>', hh, re.S).group(0)
check(re.findall(r'data-ob="(\w+)"', bb) == ["home", "site", "decide", "proofs", "chat"] and 'class="bottombar"' not in hh,
      "menu du bas : Accueil · Chantier · Décider · Preuves · Messages, le reste dans le menu du haut")
sheet = hh.split('id="nav-sheet"')[1].split("</dialog>")[0]
check("Carte" in sheet and "Assistant" in sheet and "Aide" in sheet, "Carte, Assistant et Aide restent dans « Plus »")
r = own.get("/mon-chantier")
check(r.status_code == 302 and ("/chantiers/" in r.headers["Location"] or r.headers["Location"].endswith("#chantiers")), "« Mon chantier » mène au chantier")
r = own.get("/mes-paiements")
check(r.status_code in (200, 302), "« Paiements » s'ouvre")

# 5. Esquisse 3D à la création
h = own.get("/chantiers/nouveau").get_data(as_text=True)
check('id="npx-3d"' in h and "Maison3D.esquisse" in h and "pas un plan de construction" in h,
      "création : esquisse 3D mise à jour selon les réponses, présentée comme indicative")

# 6. Forme saisie : rectangle, L ou U, cotes, hauteur, orientation, pièces
import io
from services import ifc as IFC, vision as VIS
csrf = lambda h: re.search(r'name="csrf" value="([^"]+)"', h).group(1)
pid2 = s.execute("SELECT p.id FROM projects p JOIN users u ON u.id = p.owner_id WHERE u.email = 'aminata@demo.fondarox.ci' AND p.id NOT IN "
                 "(SELECT project_id FROM bim_models) ORDER BY p.id").fetchone()
h = H.unescape(own.get(f"/chantiers/{pid}/forme").get_data(as_text=True))
check("Lire le plan de l'architecte" in h and "Placer et orienter sur la carte" in h and "Forme et cotes" in h and 'id="fm-3d"' in h,
      "page Forme : plan lu par l'IA, carte satellite, cotes, maquette IFC, aperçu 3D")
target = pid2[0] if pid2 else pid
h = own.get(f"/chantiers/{target}/forme").get_data(as_text=True)
r = own.post(f"/chantiers/{target}/forme", data=dict(csrf=csrf(h), shape="U", dim_w="10", dim_d="16", floor_h="3.2", levels="0", roof="tuile",
                                                    orient="20", source="carte", fp_lat="5.351", fp_lng="-3.889"))
row = s.execute("SELECT shape, dim_w, dim_d, floor_h, orient, roof, levels, shape_source FROM projects WHERE id = ?", (target,)).fetchone()
check(r.status_code == 302 and tuple(row) == ("U", 16.0, 10.0, 3.2, 110.0, "tuile", 0, "carte"),
      "forme enregistrée ; longueur toujours la plus grande cote (orientation corrigée d'un quart de tour)")
pr = s.execute("SELECT * FROM projects WHERE id = ?", (target,)).fetchone()
with A.app.test_request_context():
    hm = A.house_model(pr)
check(hm["shape"] == "U" and hm["w"] == 16.0 and hm["d"] == 10.0 and hm["fh"] == 3.2 and hm["roof"] == "tuile" and hm["floors"] == 1 and hm["source"] == "carte",
      "la maquette prend la forme, les cotes, la hauteur et la toiture saisies")
other = login("koffi@demo.fondarox.ci")
check(other.get(f"/chantiers/{target}/forme").status_code in (403, 404) or "Forme" in other.get(f"/chantiers/{target}/forme").get_data(as_text=True),
      "page Forme réservée aux personnes du chantier")

# 7. Lecture du plan par l'IA (réponse simulée) : rien n'est enregistré sans vérification
check(own.post(f"/chantiers/{target}/forme/plan", data=dict(csrf=csrf(h))).status_code == 400, "sans clé d'IA : lecture refusée proprement")
VIS.ai_enabled = lambda: True
VIS._call = lambda content, max_tokens=900: {"forme": "L", "longueur_m": 14.2, "largeur_m": 11, "niveaux": 2, "hauteur_sous_plafond_m": 2.9,
                                             "toit": "dalle", "pieces": [[{"nom": "Séjour", "surface_m2": 32}, {"nom": "Cuisine", "surface_m2": 11}],
                                                                        [{"nom": "Chambre 1", "surface_m2": 14}]], "remarque": "Cote de façade peu lisible."}
img = io.BytesIO(); Image.new("RGB", (60, 40), "white").save(img, "PNG"); img.seek(0)
r = own.post(f"/chantiers/{target}/forme/plan", data=dict(csrf=csrf(h), plan=(img, "plan.png")), content_type="multipart/form-data")
j = r.get_json()
check(r.status_code == 200 and j["plan"]["shape"] == "L" and j["plan"]["length"] == 14.2 and j["plan"]["levels"] == 2 and j["plan"]["floors"][0][0]["name"] == "Séjour",
      "plan lu par l'IA : forme, cotes, niveaux et pièces proposés")
check(s.execute("SELECT shape FROM projects WHERE id = ?", (target,)).fetchone()[0] == "U", "la lecture seule ne change rien : il faut enregistrer après vérification")

# 8. Maquette de l'architecte (IFC) : niveaux, hauteur d'étage et pièces avec leur surface
ifc_txt = """ISO-10303-21;
HEADER;FILE_SCHEMA(('IFC4'));ENDSEC;
DATA;
#1=IFCPROJECT('p',$,'Villa',$,$,$,$,$,$);
#10=IFCBUILDINGSTOREY('s0',$,'RDC',$,$,$,$,$,.ELEMENT.,0.);
#11=IFCBUILDINGSTOREY('s1',$,'Etage',$,$,$,$,$,.ELEMENT.,3.1);
#20=IFCSPACE('a',$,'1',$,$,$,$,'Salon',.ELEMENT.,.INTERNAL.,$);
#21=IFCSPACE('b',$,'2',$,$,$,$,'Cuisine',.ELEMENT.,.INTERNAL.,$);
#22=IFCSPACE('c',$,'3',$,$,$,$,'Chambre 1',.ELEMENT.,.INTERNAL.,$);
#30=IFCRELAGGREGATES('r',$,$,$,#10,(#20,#21));
#31=IFCRELAGGREGATES('r2',$,$,$,#11,(#22));
#40=IFCQUANTITYAREA('NetFloorArea',$,$,28.5,$);
#41=IFCELEMENTQUANTITY('q',$,$,$,$,(#40));
#42=IFCRELDEFINESBYPROPERTIES('d',$,$,$,(#20),#41);
ENDSEC;
END-ISO-10303-21;
"""
info = M3.ifc_info(IFC.parse(ifc_txt))
check(info["floors"] == 2 and abs(info["fh"] - 3.1) < 0.01 and info["rooms"][0][0] == {"name": "Salon", "area": 28.5} and info["rooms"][1][0]["name"] == "Chambre 1",
      "IFC : 2 niveaux, 3,10 m d'étage, pièces et surfaces par niveau")
m = M3.model(dict(pr), [], ifc=info)
check(m["source"] == "ifc" and m["floors"] == 2 and m["rooms"][0][1]["name"] == "Cuisine", "la maquette de l'architecte passe avant les cotes saisies")

print(f"\n{ok} contrôles réussis.")
