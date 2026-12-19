"""Commercialisation : plan de vente, options, grille des prix, ajustements, historique, export.\nLancement : python3 test_commercialisation.py\n"""
import html as H, os, re, sys, tempfile
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_comm_")
import app as A
import promotion as PR
import commercialisation as CM

A.app.config["TESTING"] = True
A.app.test_cli_runner().invoke(args=["demo"])
PW = "Demo-Chantier-2026"
s = A.connect()
ok = 0


def check(cond, msg):
    global ok
    assert cond, msg
    ok += 1
    print("  ✓", msg)


def web(email=None):
    c = A.app.test_client()
    if email:
        page = c.get("/connexion").get_data(as_text=True)
        c.post("/connexion", data={"email": email, "password": PW, "csrf": re.search(r'name="csrf" value="([^"]+)"', page).group(1)})
    return c


def page(c, url):
    return H.unescape(c.get(url).get_data(as_text=True)).replace(" ", " ")


def post(c, url, data, from_url=None):
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get(from_url or url).get_data(as_text=True)).group(1)
    return c.post(url, data=dict(data, csrf=tok))


one = lambda q, *a: s.execute(q, a).fetchone()
res = one("SELECT id FROM projects WHERE name LIKE 'Résidence Les Palmiers%'")[0]
imm = one("SELECT id FROM projects WHERE name LIKE 'Immeuble R+4%'")[0]
vid = one("SELECT id FROM projects WHERE name LIKE 'Villa%'")[0]
prom, own, buyer = web("promoteur@demo.fondarox.ci"), web("aminata@demo.fondarox.ci"), web("acquereur@demo.fondarox.ci")


C = f"/chantiers/{res}/commercialisation"
print("Accès")
check(own.get(f"/chantiers/{vid}/commercialisation").status_code in (403, 404), "un particulier n'a pas la commercialisation")
check(buyer.get(C).status_code in (403, 404), "un acquéreur non plus")
h = page(prom, f"/chantiers/{res}?onglet=plus")
check("Commercialisation" in h, "le promoteur l'a dans « Promotion immobilière »")

print("Plan de vente")
h = page(prom, C)
units = s.execute("SELECT * FROM units WHERE project_id = ? ORDER BY building, code", (res,)).fetchall()
check(all(f'data-code="{u["code"]}"' in h for u in units), "chaque logement est sur le plan")
check("R+2" in h and "RDC" in h and h.index("R+2") < h.index("RDC"), "étages du plus haut au plus bas")
check('class="cm-u cm-option' in h and "Sous option" in h, "les logements sous option ont leur couleur")
check("Commercialisé" in h and "Reste à vendre" in h and "Rythme de vente" in h and "Prix moyen au m²" in h, "chiffres de commercialisation")
fg = CM.figures([dict(u) for u in units])
taken = sum(1 for u in units if u["status"] != "disponible")
check(fg["total"] == 12 and fg["taken"] == taken == 9 and fg["pct_n"] == 75, "75 % commercialisé (9 logements sur 12)")
check(fg["v_taken"] + fg["v_free"] == sum(u["price"] for u in units), "vendu + reste à vendre = valeur du programme")
check(fg["options"] == 2, "deux options en cours (démo)")

print("Options")
free = [u for u in units if u["status"] == "disponible" and not u["option_until"]]
u0 = free[0]
r = post(prom, C, {"action": "option", "unit_id": u0["id"], "name": "Konan Yao", "phone": "+225 07 00 00 00", "days": "7"})
row = one("SELECT * FROM units WHERE id = ?", u0["id"])
check(row["option_name"] == "Konan Yao" and row["option_until"] > A.now_iso() and row["status"] == "disponible", "option posée pour 7 jours, le logement reste à vendre")
post(prom, C, {"action": "option", "unit_id": u0["id"], "name": "Autre", "days": "7"})
check(one("SELECT option_name FROM units WHERE id = ?", u0["id"])[0] == "Konan Yao", "pas de deuxième option sur le même logement")
sold = next(u for u in units if u["status"] == "vendu")
post(prom, C, {"action": "option", "unit_id": sold["id"], "name": "X", "days": "7"})
check(one("SELECT option_name FROM units WHERE id = ?", sold["id"])[0] is None, "pas d'option sur un logement vendu")
post(prom, C, {"action": "option", "unit_id": free[1]["id"] if len(free) > 1 else u0["id"], "name": "Long", "days": "90"})
if len(free) > 1:
    until = one("SELECT option_until FROM units WHERE id = ?", free[1]["id"])[0]
    from datetime import datetime, timedelta, timezone
    check(datetime.fromisoformat(until) <= datetime.now(timezone.utc) + timedelta(days=CM.OPTION_MAX, minutes=1), "option limitée à 30 jours")
post(prom, C, {"action": "lift", "unit_id": u0["id"]})
check(one("SELECT option_until FROM units WHERE id = ?", u0["id"])[0] is None, "option levée")
s.execute("UPDATE units SET option_name = 'Expiré', option_until = '2020-01-01T00:00:00+00:00' WHERE id = ?", (u0["id"],)); s.commit()
page(prom, C)
check(one("SELECT option_name FROM units WHERE id = ?", u0["id"])[0] is None, "une option échue tombe toute seule")
check(post(own, C, {"action": "option", "unit_id": u0["id"], "name": "X"}, f"/chantiers/{vid}").status_code in (403, 404), "un particulier ne pose pas d'option")

print("Grille des prix")
h = page(prom, C + "?vue=grille")
check(f'name="p{u0["id"]}"' in h and f'name="p{sold["id"]}"' not in h, "prix modifiable seulement pour les logements disponibles")
old = u0["price"]
post(prom, C, {"action": "prices", f"p{u0['id']}": str(old + 2_000_000), f"p{sold['id']}": "1", f"f{u0['id']}": "R+3"})
check(one("SELECT price, floor FROM units WHERE id = ?", u0["id"])[:] == (old + 2_000_000, "R+3"), "prix et étage enregistrés")
check(one("SELECT price FROM units WHERE id = ?", sold["id"])[0] == sold["price"], "le prix d'un logement vendu ne bouge pas")
check(one("SELECT 1 FROM unit_prices WHERE unit_id = ? AND old_price = ? AND new_price = ?", u0["id"], old, old + 2_000_000), "changement gardé dans l'historique")
before = {u["id"]: u["price"] for u in s.execute("SELECT * FROM units WHERE project_id = ?", (res,))}
kind = one("SELECT kind FROM units WHERE id = ?", u0["id"])[0]
post(prom, C, {"action": "adjust", "pct": "5", "kind": kind, "round": "100000"})
after = {u["id"]: (u["price"], u["status"], u["kind"]) for u in s.execute("SELECT * FROM units WHERE project_id = ?", (res,))}
moved = [i for i in after if after[i][0] != before[i]]
check(moved and all(after[i][1] == "disponible" and after[i][2] == kind for i in moved), "+5 % seulement sur les disponibles du type choisi")
check(all(after[i][0] % 100000 == 0 for i in moved), "prix arrondis à 100 000")
post(prom, C, {"action": "adjust", "pct": "60"})
check({u["id"]: u["price"] for u in s.execute("SELECT * FROM units WHERE project_id = ?", (res,))} == {i: after[i][0] for i in after}, "pas plus de 30 % d'un coup")
h = page(prom, C + "?vue=grille")
check("Derniers changements de prix" in h and "Ajustement de +5 %" in h, "historique affiché")
r = prom.get(C + "?format=csv")
t = r.get_data(as_text=True)
check(r.mimetype == "text/csv" and "Prix au m²" in t and all(u["code"] in t for u in units), "export CSV de la grille")

print("Plan de vente sans étages")
with A.app.test_request_context():
    lay = CM.layout([{"building": "C", "code": f"C{k:02d}", "floor": None, "status": "disponible"} for k in range(1, 7)])
check(len(lay[0]["levels"]) == 2 and lay[0]["width"] == 4, "sans étage : rangées de 4")
check(CM.floor_rank("RDC") == 0 and CM.floor_rank("R+2") == 2 and CM.floor_rank("3e étage") == 3 and CM.floor_rank("") is None, "étages lus en clair")
h = page(prom, f"/chantiers/{res}/logements")
check(h.count("data-code=") == 0, "la page Logements reste inchangée")
print(f"{ok} vérifications : commercialisation OK")
