"""Maison 3D et menu allégé : les étapes construisent les bonnes parties de la maison, une partie n'est construite qu'une fois
validée sur photos, la maquette apparaît sur le chantier et sur l'accueil, l'esquisse 3D est dans la création,
et le menu du propriétaire tient en Accueil · Mon chantier · ＋ · Paiements · Plus.
Lancement : python3 test_maison3d.py
"""
import os, re, sys, tempfile, json, html as H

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
check(M3.parts_of("Élévation des murs", 3, "tole", [0]) == ["murs0", "murs1", "murs2"], "des murs sans niveau précisé couvrent tous les niveaux")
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
check(mm is not None and 'class="m3d-range"' in h and "Plan RDC" in h, "page du chantier : maquette 3D avec curseur dans le temps et plan des pièces")
data = json.loads(H.unescape(mm.group(1)))
real = {r["id"]: r["status"] for r in s.execute("SELECT id, status FROM steps WHERE project_id = ?", (pid,)).fetchall()}
check(all((x["s"] == "done") == (real[x["id"]] in ("versement", "paye")) for x in data["steps"]),
      "la maquette suit exactement les validations du chantier")
check("maison3d.js" in h, "le moteur 3D est chargé")

# 4. Menu du propriétaire
hh = own.get("/").get_data(as_text=True)
bb = re.search(r'<nav class="bottombar".*?</nav>', hh, re.S).group(0)
check(["Accueil", "Mon chantier", "Paiements"] == re.findall(r'</span><span>([^<]+)</span></a>', bb) and "bb-plus" in bb,
      "menu du bas : Accueil · Mon chantier · ＋ · Paiements · Plus")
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

print(f"\n{ok} contrôles réussis.")
