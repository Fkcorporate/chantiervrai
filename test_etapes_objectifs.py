"""Plan d'étapes détaillé (4 familles), « Préciser mon projet », % d'avancement de chaque étape, objectifs du jour du chef.
Lancement : python3 test_etapes_objectifs.py
"""
import html as H
import os, re, sys, tempfile, json
from datetime import timedelta
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_obj_")
import app as A
import etapes as ET
import objectifs as OB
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

print("Plan d'étapes par familles de travaux")
with A.app.test_request_context():
    p1 = ET.plan(1)
    p_dalle = ET.plan(1, roof="dalle", hvac="split", foundation="pieux", crawl=True)
check(abs(sum(w for _n, w, _d, _t in p1) - 1) < 0.002 and abs(sum(w for _n, w, _d, _t in p_dalle) - 1) < 0.002, "les parts font 100 %")
fams = [PG.FAMILY_OF[t] for _n, _w, _d, t in p1]
check(fams[0] == "go" and fams[-1] == "rec" and max(i for i, f in enumerate(fams) if f == "go") < min(i for i, f in enumerate(fams) if f != "go"),
      "ordre du chantier : tout le gros œuvre (hors d'eau, hors d'air) d'abord, la réception à la fin")
names = [n for n, *_r in p1]
for w in ("terrassement", "Fondations", "Soubassement", "Dalle basse", "Élévation", "Charpente", "Menuiseries extérieures", "Électricité",
          "Plomberie", "Cloisons", "Enduits", "Menuiseries intérieures", "Carrelage", "Peinture", "Aménagements extérieurs", "remise des clés"):
    assert any(w in n for n in names), w
check(True, "terrassement, fondations, structure, toiture, menuiseries, réseaux, cloisons, finitions, extérieurs, réception")
nd = [n for n, *_r in p_dalle]
check(any("pieux" in n for n in nd) and any("vide sanitaire" in n for n in nd) and any("toit-terrasse" in n for n in nd)
      and any("splits" in n for n in nd) and not any("Charpente" in n for n in nd), "le plan suit le projet : pieux, vide sanitaire, toit-terrasse, climatisation")
check(len(ET.plan(3)) > 20, f"R+3 : {len(ET.plan(3))} étapes (40 au plus à la création)")

print("Création : « Préciser mon projet » (facultatif)")
code, h = page(ami, "/chantiers/nouveau")
check('id="np-precise"' in h and "Préciser mon projet" in h and 'name="x_foundation"' in h and 'name="x_control"' in h, "partie repliable dans le formulaire")
check("Piscine" in h and "Espaces verts" in h and "Cour pavée" in h, "piscine, cour, espaces verts parmi les options")
tok = re.search(r'name="csrf" value="([^"]+)"', h).group(1)
r = ami.post("/chantiers/plan-propose", data={"csrf": tok, "budget": "60000000", "levels": "1", "x_roof": "dalle", "x_hvac": "split",
                                              "x_foundation": "radier", "opt_piscine": "1", "standing": "haut", "x_soil": "a_faire"})
prop = r.get_json()
check(r.status_code == 200 and any("radier" in x["name"] for x in prop["steps"]) and any(x["name"] == "Piscine" for x in prop["steps"]),
      "la proposition tient compte des précisions et de la piscine")
check(all(x.get("trade") in PG.TRADE and x.get("trade_label") for x in prop["steps"]), "chaque étape proposée a son corps d'état")
check(sum(x["amount"] for x in prop["steps"]) == 60_000_000, "montants = budget")
check(next(x for x in prop["steps"] if x["name"] == "Piscine")["trade"] == "exterieurs", "la piscine va dans les extérieurs")
check(prop["steps"][0]["name"].startswith("Étude de sol") and prop["steps"][0]["family"] == "go", "étude de sol à faire : première étape du plan")
check('name="x_land"' in h and 'name="x_soil"' in h and 'name="x_architect"' in h and 'id="np-fam"' in h,
      "surfaces, étude de sol, architecte, budget par corps d'état dans le formulaire")
data = {"name": "Villa Riviera test", "address": "Riviera", "lat": "5.36", "lng": "-3.96", "radius": "80", "pay_mode": "suivi",
        "start_date": A.date.today().isoformat(), "levels": "1", "building_type": "maison", "x_foundation": "radier", "x_roof": "dalle",
        "x_hvac": "split", "x_rooms": "6", "x_baths": "3", "x_end": "2028-03-31", "x_permit": "PC 2026-0412", "x_crawl": "1",
        "x_control": "bureau.controle@exemple.ci", "x_land": "600", "surface_floor": "240", "x_title": "TF 4521", "x_soil": "a_faire",
        "x_architect": "archi@exemple.ci"}
for i, st in enumerate(prop["steps"]):
    data[f"step_name_{i}"], data[f"step_amount_{i}"], data[f"step_days_{i}"], data[f"step_trade_{i}"] = st["name"], str(st["amount"]), str(st["days"]), st["trade"]
post(ami, "/chantiers/nouveau", data)
pr = one("SELECT * FROM projects WHERE name = 'Villa Riviera test'")
check(pr is not None, "chantier créé")
check(one("SELECT COUNT(*) FROM steps WHERE project_id = ?", pr["id"])[0] == len(prop["steps"]) > 20, f"{len(prop['steps'])} étapes (plus de 20 acceptées)")
check(tuple(pr[k] for k in ("foundation", "roof", "hvac", "rooms", "bathrooms", "crawl_space")) == ("radier", "dalle", "split", 6, 3, 1),
      "précisions enregistrées")
check(pr["contract_end"] == "2028-03-31" and pr["permit_ref"] == "PC 2026-0412", "fin souhaitée et permis enregistrés")
check((pr["surface_land"], pr["surface_floor"], pr["land_title"], pr["soil_study"]) == (600, 240, "TF 4521", "a_faire"), "surfaces, titre foncier et étude de sol enregistrés")
check(one("SELECT 1 FROM invites WHERE email = 'archi@exemple.ci' AND project_id = ? AND role = 'architecte'", pr["id"]) is not None, "architecte invité par e-mail")
code, h = page(ami, f"/chantiers/{pr['id']}/fiche")
check("Caractéristiques techniques" in h and "Radier" in h and "À faire avant les fondations" in h, "fiche du projet : caractéristiques techniques")
post(ami, f"/chantiers/{pr['id']}/fiche", {"x_tech": "1", "x_soil": "faite", "x_foundation": "radier", "x_roof": "dalle", "x_hvac": "centrale", "x_rooms": "7", "x_baths": "3",
                                        "building_type": "maison", "levels": "1", "surface_land": "600", "surface_floor": "240", "permit_ref": "PC 2026-0412"})
pr = one("SELECT * FROM projects WHERE id = ?", pr["id"])
check((pr["soil_study"], pr["hvac"], pr["rooms"]) == ("faite", "centrale", 7), "caractéristiques modifiables dans la fiche")
check(one("SELECT COUNT(*) FROM steps WHERE project_id = ? AND trade IS NULL", pr["id"])[0] == 0, "chaque étape porte son corps d'état")
check(one("SELECT COUNT(*) FROM lots WHERE project_id = ?", pr["id"])[0] == 0, "aucun lot imposé à la création : la page Lots reste vide")
import html as _html
h = _html.unescape(ami.get(f"/chantiers/{pr['id']}/pilotage").get_data(as_text=True))
check("Gros œuvre" in h and "Second œuvre" in h, "le pilotage range les étapes tout seul, sans bouton")
check(one("SELECT COUNT(*) FROM steps WHERE project_id = ? AND lot_id IS NULL", pr["id"])[0] == 0, "chaque étape rattachée à son corps d'état")
lots = s.execute("SELECT * FROM lots WHERE project_id = ?", (pr["id"],)).fetchall()
check({l["trade"] for l in lots} >= {"terrassement", "fondations", "structure", "toiture", "electricite", "plomberie", "cvc", "revetements", "exterieurs", "reception"},
      f"corps d'état créés tout seuls à l'ouverture du pilotage ({len(lots)})")
check(sum(l["amount"] for l in lots) == 60_000_000 and all(l["start_date"] and l["end_date"] for l in lots), "montants et dates repris des étapes")
check(one("SELECT 1 FROM invites WHERE email = 'bureau.controle@exemple.ci' AND project_id = ?", pr["id"]) is not None, "bureau de contrôle invité par e-mail")
code, h = page(ami, f"/chantiers/{pr['id']}/pilotage")
check("Gros œuvre" in h and "Second œuvre" in h and "Finitions et extérieurs" in h and "Réception" in h, "pilotage par familles : gros œuvre, second œuvre, finitions, réception")
check("Par étape" in h, "et la liste des étapes avec leur %")
# création rapide sans rien préciser : toujours possible
d2 = {k: v for k, v in data.items() if not k.startswith("x_")}
d2["name"] = "Maison rapide"
post(ami, "/chantiers/nouveau", d2)
pr2 = one("SELECT * FROM projects WHERE name = 'Maison rapide'")
check(pr2 and pr2["foundation"] is None and pr2["roof"] is None, "création rapide sans les précisions")

print("Avancement de chaque étape")
villa = one("SELECT * FROM projects WHERE name LIKE 'Villa R+1%'")
cur = one("SELECT * FROM steps WHERE project_id = ? AND status = 'en_cours' ORDER BY position", villa["id"]) or \
    one("SELECT * FROM steps WHERE project_id = ? AND status = 'attente' ORDER BY position", villa["id"])
SU = f"/chantiers/{villa['id']}/etapes/{cur['id']}"
code, h = page(kof, SU)
check("Avancement de l'étape" in h and "Prévu à ce jour" in h and "Prévue du" in h, "page de l'étape : % réel, % prévu, dates prévues")
print("Sous-étapes")
import soustaches as SUB
subs = {r["name"]: r for r in s.execute("SELECT * FROM substeps WHERE step_id = ?", (cur["id"],))}
check({"Ferraillage des poteaux", "Coulage des poteaux", "Murs en agglos", "Chaînages et linteaux"} <= set(subs), "élévation : 4 sous-étapes standard")
check('id="sous-etapes"' in h and "Murs en agglos" in h and f'name="q{subs["Murs en agglos"]["id"]}"' in h and 'name="pct"' not in h,
      "page de l'étape : sous-étapes à cocher, quantités, plus de % à la main")
pr0 = one("SELECT progress, progress_src FROM steps WHERE id = ?", cur["id"])
check(abs(pr0[0] - 37.5) < 0.01 and pr0[1] == "sous_etapes", f"% calculé à partir des sous-étapes et de leur poids ({pr0[0]} %)")
mu, co, ch = subs["Murs en agglos"], subs["Coulage des poteaux"], subs["Chaînages et linteaux"]
s.execute("INSERT INTO step_checks (project_id, step_id, name, required, status, created_at) VALUES (?,?,?,1,'a_faire',?)",
          (villa["id"], cur["id"], "Contrôle du ferraillage des poteaux", A.now_iso())); s.commit()
SS = f"{SU}/sous-etapes"
post(kof, SS, {"action": "update", f"q{mu['id']}": "90", f"q0{mu['id']}": "30", f"q{co['id']}": "16", f"q0{co['id']}": "12", f"d0{ch['id']}": "0"}, SU)
check(one("SELECT qty_done FROM substeps WHERE id = ?", mu["id"])[0] == 90, "le chef met 90 m² d'agglos montés")
check(one("SELECT qty_done FROM substeps WHERE id = ?", co["id"])[0] == 12, "coulage refusé tant que le ferraillage n'est pas contrôlé conforme")
check(abs(one("SELECT progress FROM steps WHERE id = ?", cur["id"])[0] - 52.5) < 0.01, "% de l'étape recalculé : 52,5 %")
s.execute("UPDATE step_checks SET status = 'conforme' WHERE step_id = ?", (cur["id"],)); s.commit()
post(kof, SS, {"action": "update", f"q{co['id']}": "16", f"q0{co['id']}": "12"}, SU)
check(one("SELECT done FROM substeps WHERE id = ?", co["id"])[0] == 1, "ferraillage conforme : le coulage passe, la sous-étape est finie (16/16)")
post(kof, SS, {"action": "add", "name": "Appuis de fenêtres", "weight": "5", "unit": "u", "qty": "12"}, SU)
check(one("SELECT 1 FROM substeps WHERE step_id = ? AND name = 'Appuis de fenêtres' AND qty_planned = 12", cur["id"]), "le chef ajoute une sous-étape")
post(kof, f"{SU}/avancement", {"pct": "95"}, SU)
check(one("SELECT progress_src FROM steps WHERE id = ?", cur["id"])[0] == "sous_etapes", "plus de % saisi à la main sur une étape suivie par sous-étapes")
check(post(ami, SS, {"action": "update"}, SU).status_code == 403 and post(awa, SS, {"action": "update"}, SU).status_code == 403,
      "seuls le chef et le conducteur cochent les sous-étapes")
code, h = page(ami, SU)
check('id="sous-etapes"' in h and f'name="q{mu["id"]}"' not in h and "Sous-étapes" in h, "le propriétaire voit le détail, replié, sans rien modifier")
code, h = page(ami, f"/chantiers/{villa['id']}?onglet=etapes")
check('class="sx-prog' in h, "barre et % sur l'étape en cours, côté propriétaire")
val = one("SELECT * FROM steps WHERE project_id = ? AND status IN ('versement', 'paye') ORDER BY position", villa["id"])
if val:
    code, h = page(kof, f"/chantiers/{villa['id']}/etapes/{val['id']}")
    check("Validée par le propriétaire" in h and 'name="pct"' not in h, "étape validée : 100 %, plus modifiable")
code, h = page(ami, f"/chantiers/{villa['id']}/pilotage")
check("Par étape" in h and "Structure" in h, "la villa est rangée par corps d'état (démo)")

# l'IA lit les photos du jour : % des étapes en cours, jamais à la baisse
from services import vision as V
pf = one("SELECT * FROM proofs WHERE project_id = ? AND ok = 1 AND filename LIKE '%.jpg' ORDER BY id DESC", villa["id"])
s.execute("UPDATE proofs SET created_at = ? WHERE id = ?", (A.now_iso(), pf["id"])); s.commit()
os.environ["ANTHROPIC_API_KEY"] = "test"
p_sub = one("SELECT progress FROM steps WHERE id = ?", cur["id"])[0]
V._call = lambda content, max_tokens=1500: {"lots": [], "etapes": [{"id": cur["id"], "pct": 99}]}
with A.app.test_request_context():
    PG.run_ai(s, villa)
check(one("SELECT progress FROM steps WHERE id = ?", cur["id"])[0] == p_sub, "l'IA ne remplace pas le % calculé par sous-étapes")
s.execute("DELETE FROM substeps WHERE step_id = ?", (cur["id"],))
s.execute("UPDATE steps SET progress = 60, progress_src = 'chef' WHERE id = ?", (cur["id"],)); s.commit()
V._call = lambda content, max_tokens=1500: {"lots": [], "etapes": [{"id": cur["id"], "pct": 72}, {"id": 999999, "pct": 50}]}
with A.app.test_request_context():
    n, msg = PG.run_ai(s, villa)
check(one("SELECT progress, progress_src FROM steps WHERE id = ?", cur["id"])[:] == (72, "ia"), "l'IA met l'étape en cours à 72 % d'après les photos")
V._call = lambda content, max_tokens=1500: {"lots": [], "etapes": [{"id": cur["id"], "pct": 40}]}
with A.app.test_request_context():
    PG.run_ai(s, villa)
check(one("SELECT progress FROM steps WHERE id = ?", cur["id"])[0] == 72, "elle ne fait jamais reculer une étape")
os.environ.pop("ANTHROPIC_API_KEY", None)
code, h = page(ami, SU)
check("par l'IA, d'après les photos" in h, "la source du % est affichée")
s.execute("UPDATE steps SET progress = 60, progress_src = 'chef' WHERE id = ?", (cur["id"],)); s.commit()
with A.app.app_context():
    SUB.demo(s, lambda *a, **k: A.now_iso()); s.commit()
s.execute("UPDATE step_checks SET status = 'conforme' WHERE step_id = ?", (cur["id"],)); s.commit()
subs = {r["name"]: r for r in s.execute("SELECT * FROM substeps WHERE step_id = ?", (cur["id"],))}
mu, co = subs["Murs en agglos"], subs["Coulage des poteaux"]

print("Objectifs du jour du chef")
G = f"/chantiers/{villa['id']}/objectifs"
code, h = page(kof, G)
check(code == 200 and "Objectifs du jour" in h and "Sur 7 jours" in h and 'class="og-hist"' in h, "page : jour, taux sur 7 et 14 jours, historique")
tday = OB.today().isoformat()
n0 = one("SELECT COUNT(*) FROM daily_goals WHERE project_id = ? AND day = ?", villa["id"], tday)[0]
check(n0 == 3, "objectifs du jour de la démo")
check(f'value="{cur["id"]}:{mu["id"]}"' in h, "objectif : on choisit l'étape ou une sous-étape")
post(kof, G, {"action": "add", "jour": tday, "label": "Couler les poteaux de la chambre 3", "qty": "2", "unit": "u", "step_id": f"{cur['id']}:{co['id']}"})
gl = one("SELECT * FROM daily_goals WHERE project_id = ? AND label LIKE 'Couler les poteaux de la chambre 3'", villa["id"])
check(gl and gl["qty"] == 2 and gl["step_id"] == cur["id"] and gl["substep_id"] == co["id"], "objectif ajouté, avec quantité, étape et sous-étape")
check(post(awa, G, {"action": "add", "jour": tday, "label": "x"}).status_code == 403, "le bureau de contrôle n'en ajoute pas")
goals = s.execute("SELECT * FROM daily_goals WHERE project_id = ? AND day = ? ORDER BY id", (villa["id"], tday)).fetchall()
form = {"action": "close", "jour": tday}
for x in goals:
    form[f"r{x['id']}"] = "fait"
form[f"r{goals[1]['id']}"] = "partiel"
post(kof, G, form)
check(one("SELECT closed_at FROM daily_goals WHERE id = ?", goals[0]["id"])[0] is None, "en partie sans % ni raison : refusé")
form[f"p{goals[1]['id']}"] = "50"; form[f"w{goals[1]['id']}"] = "Pluie à 15 h"
form[f"r{goals[2]['id']}"] = "non_fait"; form[f"w{goals[2]['id']}"] = "Appareil photo en panne"
q_mu, q_co = mu["qty_done"], co["qty_done"]
post(kof, G, form)
cl = s.execute("SELECT * FROM daily_goals WHERE project_id = ? AND day = ? ORDER BY id", (villa["id"], tday)).fetchall()
check(all(x["closed_at"] for x in cl), "journée close")
exp = (100 + 50 + 0 + 100) / 4
with A.app.test_request_context():
    rate = OB.day_rate(cl)
check(abs(rate - exp) < 0.01, f"taux du jour : {rate:.0f} % (fait 100, en partie son %, pas fait 0)")
check(one("SELECT qty_done FROM substeps WHERE id = ?", mu["id"])[0] == q_mu + 15, "30 m² prévus, faits à 50 % : 15 m² ajoutés aux murs")
check(one("SELECT qty_done FROM substeps WHERE id = ?", co["id"])[0] == q_co + 2, "2 poteaux coulés ajoutés à leur sous-étape")
rows = s.execute("SELECT * FROM substeps WHERE step_id = ?", (cur["id"],)).fetchall()
check(abs(one("SELECT progress FROM steps WHERE id = ?", cur["id"])[0] - SUB.pct_of(rows)) < 0.01, "le % de l'étape est recalculé à la clôture")
check(one("SELECT 1 FROM notifications WHERE user_id = ? AND body LIKE '%objectifs tenus%'", villa["owner_id"]) is not None, "le propriétaire est prévenu")
code, h = page(ami, G)
check("Bilan de la journée" in h and "Pluie à 15 h" in h and "Appareil photo en panne" in h, "le propriétaire voit le bilan et les raisons")
check(post(kof, G, {"action": "add", "jour": tday, "label": "Encore"}).status_code == 403, "journée close : plus d'ajout")
tom = (OB.today() + timedelta(days=1)).isoformat()
post(kof, G, {"action": "carry", "jour": tom})
carried = s.execute("SELECT * FROM daily_goals WHERE project_id = ? AND day = ?", (villa["id"], tom)).fetchall()
check(len(carried) == 2 and any(x["qty"] == 15 for x in carried), "demain : les objectifs non tenus sont repris (reste à faire calculé)")
with A.app.test_request_context():
    sm = OB.summary(s, villa["id"])
check(sm["avg7"] is not None and sm["avg14"] is not None and len(sm["hist"]) == 14, "moyennes sur 7 et 14 jours")
# alerte : trois journées sous 70 %
for k in (1, 2, 3):
    s.execute("UPDATE daily_goals SET result = 'non_fait', pct = 0, reason = 'test', closed_at = COALESCE(closed_at, ?) WHERE project_id = ? AND day = ?",
              (A.now_iso(), villa["id"], (OB.today() - timedelta(days=k)).isoformat()))
s.commit()
with A.app.test_request_context():
    al = OB.alerts(s, villa, None)
check(al and "Objectifs du chef tenus à" in al[0][0], "alerte : moins de 70 % trois journées de suite")
code, h = page(kof, f"/chantiers/{villa['id']}")
check('class="card og-card' in h, "carte « Objectifs du jour » sur l'accueil du chef")
with A.app.test_request_context():
    s.execute("DELETE FROM daily_goals WHERE project_id = ? AND day = ?", (villa["id"], tday)); s.commit()
    t = OB.todo(s, villa, one("SELECT * FROM users WHERE id = ?", villa["chef_id"]))
check(any("Fixer les objectifs du jour" in x["title"] for x in t) or not one("SELECT 1 FROM steps WHERE project_id = ? AND status = 'en_cours'", villa["id"]),
      "à faire du chef : fixer les objectifs du jour")
code, h = page(kof, f"/chantiers/{villa['id']}?onglet=plus")
check("Objectifs du jour" in h, "chef : dans « Plus » → Pilotage du chantier")
code, h = page(ami, f"/chantiers/{villa['id']}")
check("Objectifs du chef" in h or "de ses objectifs de la semaine" in h, "propriétaire : le taux de tenue sur la carte d'avancement")


print("Ancien chantier : passer au plan détaillé")
AMI = one("SELECT id FROM users WHERE email = 'aminata@demo.fondarox.ci'")[0]
with A.app.test_request_context():
    old_pid = A.create_project(s, AMI, "Ancien chantier", "Cocody", 5.35, -3.99, 100, [(n, a, d) for n, a, d in A.DEFAULT_STEPS], A.date.today().isoformat())
    s.commit()
code, h = page(ami, f"/chantiers/{old_pid}?onglet=etapes")
check("Passer au plan détaillé" in h, "un chantier à l'ancien plan, pas commencé : la mise à niveau est proposée")
tot0 = one("SELECT SUM(amount) FROM steps WHERE project_id = ?", old_pid)[0]
check(post(kof, f"/chantiers/{old_pid}/plan-detaille", {}, "/").status_code in (403, 404), "seul le propriétaire la fait")
post(ami, f"/chantiers/{old_pid}/plan-detaille", {}, f"/chantiers/{old_pid}?onglet=etapes")
n_new, tot1 = one("SELECT COUNT(*), SUM(amount) FROM steps WHERE project_id = ?", old_pid)
check(n_new >= 16 and tot1 == tot0, f"plan détaillé : {n_new} étapes, même budget ({tot1} FCFA)")
check(one("SELECT COUNT(*) FROM step_checks WHERE project_id = ?", old_pid)[0] > 0, "contrôles posés sur les nouvelles étapes")
code, h = page(ami, f"/chantiers/{old_pid}?onglet=etapes")
check("Passer au plan détaillé" not in h and "Second œuvre" in h, "plus de proposition ensuite, les familles s'affichent")
code, h = page(ami, f"/chantiers/{villa['id']}?onglet=etapes")
check("Passer au plan détaillé" not in h, "un chantier commencé ne se remplace pas")
print(f"\n{ok} vérifications : étapes détaillées et objectifs du jour OK")
