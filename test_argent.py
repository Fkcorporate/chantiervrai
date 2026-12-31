"""L'argent du chantier : page unique, paiements en reçus, financement en graphique, travaux en plus avant / après, fond Mapbox.
Lancement : python3 test_argent.py
"""
import os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_argent_")
os.environ.pop("MAPBOX_TOKEN", None)
import app as A
import argent as AG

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


owner = login("aminata@demo.fondarox.ci")
chef = login("koffi@demo.fondarox.ci")
pid = s.execute("SELECT id FROM projects WHERE name = 'Villa R+1 à Bingerville'").fetchone()[0]

# 1. Montants courts
with A.app.test_request_context():
    A.g.lang = "fr"
    check(AG.money_short(2950000) == "2,95 M" and AG.money_short(15500000) == "15,5 M" and AG.money_short(10000000) == "10 M", "millions lisibles")
    check(AG.money_short(45000) == "45\u202f000" and AG.money_short(-1350000) == "−1,35 M", "milliers et montants négatifs")

# 2. La page Argent
h = owner.get(f"/chantiers/{pid}/argent").get_data(as_text=True)
check('class="ag-wal"' in h and "Reste à payer" in h and "10 M" in h, "le reste à payer en grand")
check("Vérifier et payer Koffi" in h and "Dalle basse" in h, "le prochain paiement, prouvé par photos")
check("Il vous manquera jusqu" in h and "2,95 M" in h and "reste dans le budget" in h, "le manque d'argent à venir, au plus bas")
check('class="cc-line"' in h, "la courbe du solde mois par mois")
check(h.count('class="ag-tile"') == 5, "les 5 tuiles du détail")
check(h.count('<details class="rc ') == 4, "les 4 derniers paiements en reçus")
check(chef.get(f"/chantiers/{pid}/argent").status_code == 302, "le chef est renvoyé vers ses demandes d'argent")
h = owner.get(f"/chantiers/{pid}").get_data(as_text=True)
check(f"/chantiers/{pid}/argent" in h, "l'accueil du chantier mène à la page Argent")

# 3. Les paiements en reçus
h = owner.get(f"/chantiers/{pid}/paiements").get_data(as_text=True)
check(h.count('<details class="rc ') == 4 and "WAVE-TX-51102" in h, "chaque paiement est un reçu avec sa référence")
check("Orange Money" in h and "Wave" in h, "le portefeuille mobile reconnu à la référence")
check('data-f="etape"' in h and "argent.js" in h, "filtre par type de paiement")
check('class="card pay-table"' in h and "Bon à payer" in h and "format=csv" in h, "le tableau comptable et l'export restent")
check("Photos sur place" in h, "la chaîne photos → validée → payée → reçue")
csv = owner.get(f"/chantiers/{pid}/paiements?format=csv")
check(csv.status_code == 200 and "BAP-" in csv.get_data(as_text=True), "export CSV inchangé")
h = chef.get(f"/chantiers/{pid}/paiements").get_data(as_text=True)
check(h.count('<details class="rc ') == 2, "le chef voit seulement ses paiements")

# 4. Financement : graphique et solutions
h = owner.get(f"/chantiers/{pid}/financement").get_data(as_text=True)
check('class="cc-line"' in h and 'class="fin-fix"' in h, "graphique et solutions en boutons")
check('class="card fin-detail"' in h, "le tableau des mois reste, replié")
with A.app.test_request_context():
    A.g.lang = "fr"
    p = s.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    _a, _b, _c, pl, _d = A.fin_state(A.get_db(), p)
    ch = AG.chart(pl)
check(ch and len(ch["labels"]) == 7 and ch["low"] and ch["low"]["balance"] < 0, "7 mois autour d'aujourd'hui, point le plus bas marqué")

# 5. Travaux en plus : le budget avant / après
h = owner.get(f"/chantiers/{pid}/avenants").get_data(as_text=True)
check('class="co-bars"' in h and "au-delà de la réserve" in h, "l'effet sur le budget avant de dire oui")

# 6. Fond satellite : Mapbox avec MAPBOX_TOKEN
with A.app.test_request_context():
    check("arcgisonline" in A.VUES.sat_tiles()[0], "sans jeton : Esri")
    os.environ["MAPBOX_TOKEN"] = "pk.test123"
    url, z, credit = A.VUES.sat_tiles()
    check(url.startswith("https://api.mapbox.com/v4/mapbox.satellite/{z}/{x}/{y}@2x") and "pk.test123" in url and "Mapbox" in credit, "avec jeton : Mapbox")
    os.environ["MAPBOX_TOKEN"] = "sk.secret"
    check("arcgisonline" in A.VUES.sat_tiles()[0], "un jeton secret (sk.) n'est jamais mis dans les pages")
    os.environ["MAPBOX_TOKEN"] = "pk.test123"
h = owner.get(f"/chantiers/{pid}?onglet=preuves").get_data(as_text=True)
check(re.search(r"api.mapbox.com/v4/mapbox.satellite/(19|20)/", h) and "© Mapbox" in h, "le plan du terrain sur fond Mapbox")
r = owner.get(f"/chantiers/{pid}")
check("https://api.mapbox.com" in r.headers.get("Content-Security-Policy", ""), "les tuiles Mapbox sont autorisées par la page")
os.environ.pop("MAPBOX_TOKEN", None)

print(f"\n{ok} vérifications OK")
