"""Infrastructure routière : plans de chaussée, tracé au PK, schéma itinéraire, couloir des photos, création.
Lancement : python3 test_routes.py
"""
import html as H
import os, re, sys, tempfile, json
from datetime import timedelta
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_route_")
import app as A
import etapes as ET
import routes as R
import pilotage as PG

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


def web(email):
    c = A.app.test_client()
    pg = c.get("/connexion").get_data(as_text=True)
    c.post("/connexion", data={"email": email, "password": PW, "csrf": re.search(r'name="csrf" value="([^"]+)"', pg).group(1)})
    return c


def page(c, url):
    r = c.get(url)
    return r.status_code, H.unescape(r.get_data(as_text=True)).replace(" ", " ").replace(" ", " ")


def post(c, url, data, from_url=None):
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get(from_url or url).get_data(as_text=True)).group(1)
    return c.post(url, data=dict(data, csrf=tok))


one = lambda q, *a: s.execute(q, a).fetchone()
ami, kof, awa = web("aminata@demo.fondarox.ci"), web("koffi@demo.fondarox.ci"), web("awa@demo.fondarox.ci")

print("Géométrie et PK")
axis = [(5.0, -4.0), (5.0, -3.99), (5.009, -3.99)]
Lm = R.axis_length(axis)
check(abs(Lm - 2110) < 30, f"longueur de l'axe calculée ({round(Lm)} m)")
sx, off = R.chainage(axis, 5.0003, -3.995)
check(abs(sx - 553) < 15 and abs(off - 33) < 5, f"une photo reçoit son PK et son écart à l'axe ({round(sx)} m, {round(off)} m)")
with A.app.app_context():
    check(R.pk(3250) == "3+250" and R.parse_pk("3+250") == 3250 and R.parse_pk("3,25") == 3250 and R.parse_pk("3") == 3000 and R.parse_pk("3250") == 3250,
          "PK lus et écrits : 3+250, 3,25 km, 3250 m")

print("Plans de route")
for kind, n_min in (("construction", 12), ("rehabilitation", 11), ("reprofilage", 7)):
    pl = R.plan(kind, 10)
    check(len(pl) >= n_min and abs(sum(w for _n, w, _d, _t in pl) - 1) < 0.01, f"{kind} : {len(pl)} étapes, parts = 100 %")
names = [n for n, *_r in R.plan("construction", 10, "enrobe")]
check(any("Couche de forme" in n for n in names) and any("Couche de base" in n for n in names) and any("enrobé" in n for n in names)
      and any("dalots" in n for n in names) and any("marquage" in n for n in names), "couches de chaussée, enrobé, ouvrages, signalisation")
check(all(PG.trade_of({"name": n, "trade": None}) == t for n, _w, _d, t in R.plan("construction", 10) + R.plan("rehabilitation", 10) + R.plan("reprofilage", 10)),
      "chaque étape de route retrouve son corps d'état par son nom")
with A.app.app_context():
    chk = [c[0] for c in A.checks_for_step("Couche de fondation (graveleux latéritique)")]
check(any("compactage" in c for c in chk) and not any("ferraillage" in c.lower() for c in chk), "couche de fondation : essai de compactage, pas de ferraillage")
with A.app.app_context():
    chk = [c[0] for c in A.checks_for_step("Fondations : semelles et longrines")]
check(any("ferraillage" in c.lower() for c in chk), "les fondations d'un bâtiment gardent leurs contrôles")

print("Démo : réhabilitation de 12,4 km")
rp = s.execute("SELECT * FROM projects WHERE road_kind IS NOT NULL").fetchone()
owner = s.execute("SELECT email FROM users WHERE id = ?", (rp["owner_id"],)).fetchone()["email"]
own = web(owner)
RU = f"/chantiers/{rp['id']}/route"
code, h = page(own, RU)
check(code == 200 and "Schéma itinéraire" in h and "PK 0+000 → PK 12+400" in h, "page Route : 12,4 km du PK 0+000 au PK 12+400")
check(h.count('class="rd-c"') >= 12 * 13, "schéma itinéraire : chaque étape × 13 tronçons")
check("Chaussée" in h and "Assainissement et ouvrages" in h and "Signalisation et sécurité" in h, "familles de la route")
code, h2 = page(own, f"/chantiers/{rp['id']}?onglet=etapes")
check("Travaux préparatoires" in h2 and "Chaussée" in h2 and "Gros œuvre" not in h2, "onglet Étapes rangé en familles de route")
code, hp = page(own, f"/chantiers/{rp['id']}?onglet=plus")
check("Route : tracé et avancement au PK" in hp, "accès depuis « Plus »")

print("Déclarer une couche au PK")
st = s.execute("SELECT * FROM steps WHERE project_id = ? AND name LIKE 'Imprégnation%'", (rp["id"],)).fetchone()
post(kof, RU, {"action": "declare", "step_id": st["id"], "pk_from": "0+000", "pk_to": "3+100", "pct": "100"}, RU)
v = one("SELECT progress, progress_src, status FROM steps WHERE id = ?", st["id"])
check(abs(v[0] - round(310000 / 12400, 1)) < 0.2 and v[1] == "troncons" and v[2] == "en_cours",
      f"imprégnation faite sur 3,1 km : {v[0]} % de la route, l'étape démarre")
check(one("SELECT pct FROM road_progress WHERE step_id = ? AND sec = 3", st["id"])[0] == 10, "tronçon PK 3 à 4 couvert sur 100 m : 10 %")
post(kof, RU, {"action": "declare", "step_id": st["id"], "pk_from": "20+000", "pk_to": "22+000", "pct": "100"}, RU)
check(one("SELECT progress FROM steps WHERE id = ?", st["id"])[0] == v[0], "PK hors de la route refusés")
post(kof, f"/chantiers/{rp['id']}/etapes/{st['id']}/avancement", {"pct": "90"}, RU)
check(one("SELECT progress FROM steps WHERE id = ?", st["id"])[0] == v[0], "pas de % global à la main sur une étape suivie au PK")
paid = s.execute("SELECT * FROM steps WHERE project_id = ? AND status = 'paye' LIMIT 1", (rp["id"],)).fetchone()
post(kof, RU, {"action": "declare", "step_id": paid["id"], "pk_from": "0", "pk_to": "2", "pct": "10"}, RU)
check(not one("SELECT 1 FROM road_progress WHERE step_id = ?", paid["id"]), "une étape payée ne bouge plus")
check(post(awa, RU, {"action": "settings", "corridor": "10"}, RU).status_code in (403, 404), "seul le propriétaire règle la route")
check(post(own, RU, {"action": "declare", "step_id": st["id"], "pk_from": "5", "pk_to": "6", "pct": "100"}).status_code == 403, "le propriétaire ne déclare pas l'avancement : il valide")

print("Photos dans le couloir de la route")
p2 = s.execute("SELECT * FROM projects WHERE id = ?", (rp["id"],)).fetchone()
ax = R.axis_of(p2)
mid = R.point_at(ax, 6000)
d1, lim, by = A.site_distance(p2, mid[0] + 0.0002, mid[1])
check(d1 < lim and by, f"photo au PK 6+000, à {d1} m de l'axe : acceptée (couloir {lim} m)")
d2, lim, by = A.site_distance(p2, mid[0] + 0.01, mid[1])
check(d2 > lim, f"photo à {d2} m de l'axe : refusée")
far = A.haversine(mid[0], mid[1], p2["lat"], p2["lng"])
check(far > p2["radius"], f"le PK 6+000 est à {round(far)} m du point du chantier : sans tracé, la photo aurait été refusée")

print("Tracé et réglages")
post(kof, RU, {"action": "axis", "axis": json.dumps([[5.36, -3.9], [5.37, -3.91], [5.38, -3.92]])}, RU)
p3 = s.execute("SELECT * FROM projects WHERE id = ?", (rp["id"],)).fetchone()
check(len(R.axis_of(p3)) == 3 and abs(p3["road_length_m"] - R.axis_length(R.axis_of(p3))) < 2, "le chef redessine l'axe : longueur recalculée")
post(kof, RU, {"action": "axis", "axis": json.dumps([[48.85, 2.35], [48.86, 2.36]])}, RU)
check(len(R.axis_of(s.execute("SELECT * FROM projects WHERE id = ?", (rp["id"],)).fetchone())) == 3, "tracé à l'autre bout du monde refusé")
post(own, RU, {"action": "settings", "section_m": "500", "corridor": "80", "pk0": "2+000", "moad": "Agence routière (démo)", "control": "Bureau de contrôle (démo)"}, RU)
p4 = s.execute("SELECT * FROM projects WHERE id = ?", (rp["id"],)).fetchone()
check((p4["road_section_m"], p4["road_corridor"], p4["road_pk0"]) == (500, 80, 2000) and p4["road_moad"] == "Agence routière (démo)", "tronçons de 500 m, couloir 80 m, PK de départ 2+000, maître d'ouvrage délégué")
code, h = page(own, RU)
check("PK 2+000" in h and "Agence routière (démo)" in h, "PK décalés et rôles du marché affichés")

print("Création d'une route")
code, h = page(ami, "/chantiers/nouveau")
check('name="x_road_km"' in h and "Route : réhabilitation" in h and "Route en terre : reprofilage" in h, "types Route dans le formulaire")
tok = re.search(r'name="csrf" value="([^"]+)"', h).group(1)
r = ami.post("/chantiers/plan-propose", data={"csrf": tok, "budget": "900000000", "levels": "0", "building_type": "route_neuve",
                                              "x_road_km": "8", "x_road_surface": "enrobe"})
prop = r.get_json()
check(r.status_code == 200 and any("Couche de base" in x["name"] for x in prop["steps"]) and any("enrobé" in x["name"] for x in prop["steps"])
      and not any("Dalle" in x["name"] for x in prop["steps"]), "plan proposé : couches de chaussée, pas de dalle")
check(all(x["trade"].startswith("r_") or x["trade"] == "reception" for x in prop["steps"]), "chaque étape proposée a son corps d'état routier")
data = {"name": "Route test 8 km", "address": "Yamoussoukro", "lat": "6.82", "lng": "-5.27", "radius": "100", "pay_mode": "suivi",
        "start_date": A.date.today().isoformat(), "levels": "0", "building_type": "route_neuve", "x_road_km": "8", "x_road_surface": "enrobe", "x_road_width": "7,5"}
for i, x in enumerate(prop["steps"]):
    data[f"step_name_{i}"], data[f"step_amount_{i}"], data[f"step_days_{i}"], data[f"step_trade_{i}"] = x["name"], str(x["amount"]), str(x["days"]), x["trade"]
post(ami, "/chantiers/nouveau", data)
nr = one("SELECT * FROM projects WHERE name = 'Route test 8 km'")
check(nr and (nr["road_kind"], nr["road_length_m"], nr["road_surface"], nr["road_width"]) == ("construction", 8000, "enrobe", 7.5), "route créée : 8 km, enrobé, 7,5 m")
code, h = page(ami, f"/chantiers/{nr['id']}/route")
check(code == 200 and "Dessiner l'axe" in h and h.count('class="rd-c"') == len(prop["steps"]) * 8, "8 tronçons de 1 km avant même de dessiner l'axe")
code, h = page(ami, f"/chantiers/{nr['id']}/etapes/" + str(one("SELECT id FROM steps WHERE project_id = ? ORDER BY position LIMIT 1", nr["id"])[0]))
check('id="sous-etapes"' not in h, "pas de sous-étapes sur une route : elle se suit par tronçon")
code, h = page(ami, "/chantiers/" + str(one("SELECT id FROM projects WHERE name LIKE 'Villa R+1%'")[0]) + "?onglet=etapes")
check("Gros œuvre" in h and "Chaussée" not in h, "un bâtiment garde ses familles")
print(f"{ok} vérifications : routes OK")
