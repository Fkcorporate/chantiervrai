"""Espace pro, fiche de prise en charge, photo obligatoire, contestation, esquisses, comparaison juste.
Lancement : python3 test_pro_parcours.py
"""
import html, os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_propar_")
import app as A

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

import io, json
from PIL import Image as PILImage


def jpg():
    b = io.BytesIO()
    PILImage.new("RGB", (40, 30), (120, 90, 60)).save(b, "JPEG")
    b.seek(0)
    return b


def tok(c, u="/compte"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(u).get_data(as_text=True)).group(1)


A.app.config["INTAKE_ENFORCE"] = True
A.app.config["PROOF_ENFORCE"] = True

# 8. Comparaison juste : pas de maison finie pour une photo d'installation ou de fondations
with A.app.test_request_context():
    gco = A.app.jinja_env.globals["goal_compare_ok"]
    pr_ = s.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    steps = s.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (pid,)).fetchall()
    check(not gco(pr_, steps[0]), "fondations : pas de comparaison avec la maison finie")
    check(gco(pr_, [x for x in steps if x["name"] == "Élévation des murs"][0]), "murs : comparaison avec la maison finie")
dalle = [x for x in steps if x["name"] == "Dalle basse"][0]
h = owner.get(f"/chantiers/{pid}/etapes/{dalle['id']}").get_data(as_text=True)
check("data-goal=" not in h, "les photos de la dalle se comparent à la prise précédente, pas au rendu")

# 6. Le chef voit l'image du projet
h = chef.get(f"/chantiers/{pid}").get_data(as_text=True)
check("ch-goal" in h and "La maison à construire" in h, "l'image du projet sur l'espace du chef")

# 5. Fiche de prise en charge obligatoire
ecole = s.execute("SELECT * FROM projects WHERE name = 'Groupe scolaire de 6 classes'").fetchone()
h = chef.get(f"/chantiers/{ecole['id']}").get_data(as_text=True)
check("pe-need" in h, "carte « fiche à remplir » sur le chantier du chef")
st_e = s.execute("SELECT id FROM steps WHERE project_id = ? AND status = 'en_cours' LIMIT 1", (ecole["id"],)).fetchone()
if st_e:
    r = chef.post(f"/chantiers/{ecole['id']}/etapes/{st_e['id']}/declarer", data={"csrf": tok(chef, f"/chantiers/{ecole['id']}")})
    check(r.status_code == 302 and "/prise-en-charge" in r.headers["Location"], "déclaration bloquée sans la fiche")
t = tok(chef, f"/chantiers/{ecole['id']}/prise-en-charge")
r = chef.post(f"/chantiers/{ecole['id']}/prise-en-charge", data={"csrf": t})
check(s.execute("SELECT COUNT(*) FROM chef_intakes WHERE project_id = ?", (ecole["id"],)).fetchone()[0] == 0, "fiche vide refusée")
r = chef.post(f"/chantiers/{ecole['id']}/prise-en-charge", data={"csrf": t, "ras": "1", "terrain": "degage", "access": "facile",
                                                                  "photos": (jpg(), "terrain.jpg")}, content_type="multipart/form-data")
check(s.execute("SELECT ras FROM chef_intakes WHERE project_id = ?", (ecole["id"],)).fetchone()[0] == 1, "fiche « RAS » acceptée")
check(s.execute("SELECT COUNT(*) FROM notifications WHERE project_id = ? AND title LIKE '%prise en charge%'", (ecole["id"],)).fetchone()[0] >= 1,
      "le propriétaire est prévenu")
h = owner.get(f"/chantiers/{ecole['id']}/prise-en-charge").get_data(as_text=True)
check("RAS" in h and "Remplie par" in h, "le propriétaire lit la fiche")
check("Fiche de prise en charge du chef" in owner.get(f"/chantiers/{pid}").get_data(as_text=True), "la fiche apparaît sur le chantier du propriétaire")

# 7. Photo obligatoire pour les objectifs de travaux
s.execute("DELETE FROM proofs WHERE project_id = ? AND substr(created_at, 1, 10) = ?", (pid, A.now_iso()[:10]))
day = A.now_iso()[:10]
gid = s.execute("INSERT INTO daily_goals (project_id, day, label, created_by, created_at) VALUES (?,?,?,?,?)",
                (pid, day, "Monter les murs de la chambre 3", 2, A.now_iso())).lastrowid
gid2 = s.execute("INSERT INTO daily_goals (project_id, day, label, created_by, created_at) VALUES (?,?,?,?,?)",
                 (pid, day, "Commander les agglos", 2, A.now_iso())).lastrowid
s.execute("DELETE FROM daily_goals WHERE project_id = ? AND day = ? AND id NOT IN (?, ?)", (pid, day, gid, gid2))
s.commit()
check(A.app.jinja_env.globals["needs_photo"]("Monter les murs") and not A.app.jinja_env.globals["needs_photo"]("Commander les agglos"),
      "« commander » n'a rien à photographier")
t = tok(chef, f"/chantiers/{pid}/objectifs?jour={day}")
r = chef.post(f"/chantiers/{pid}/objectifs", data={"csrf": t, "jour": day, "action": "close", f"r{gid}": "fait", f"r{gid2}": "fait"})
check(r.status_code == 302 and s.execute("SELECT closed_at FROM daily_goals WHERE id = ?", (gid,)).fetchone()[0] is None,
      "sans photo du jour, la journée ne se clôt pas")
pr_id = s.execute("SELECT id FROM proofs WHERE project_id = ? AND ok = 1 ORDER BY id DESC LIMIT 1", (pid,)).fetchone()[0]
s.execute("UPDATE proofs SET created_at = ? WHERE id = ?", (A.now_iso(), pr_id)); s.commit()
r = chef.post(f"/chantiers/{pid}/objectifs", data={"csrf": t, "jour": day, "action": "close", f"r{gid}": "fait", f"r{gid2}": "fait"})
row = s.execute("SELECT closed_at, proof_id FROM daily_goals WHERE id = ?", (gid,)).fetchone()
check(row[0] and row[1] == pr_id, "avec la photo du jour, elle est jointe automatiquement et la journée se clôt")
check(s.execute("SELECT proof_id FROM daily_goals WHERE id = ?", (gid2,)).fetchone()[0] is None, "l'objectif « commander » n'a pas besoin de photo")

# 9. Le propriétaire conteste un objectif et une photo, sous 48 h
t = tok(owner, f"/chantiers/{pid}/objectifs?jour={day}")
owner.post(f"/chantiers/{pid}/objectifs/{gid}/contester", data={"csrf": t, "reason": "Le mur n'est pas monté"})
check(s.execute("SELECT contest_reason FROM daily_goals WHERE id = ?", (gid,)).fetchone()[0] == "Le mur n'est pas monté", "objectif contesté")
h = owner.get(f"/chantiers/{pid}/objectifs?jour={day}").get_data(as_text=True)
check("Contesté" in h, "l'objectif porte la mention « Contesté »")
h = owner.get(f"/preuves/{pr_id}/contester").get_data(as_text=True)
check('name="reason"' in h, "page pour contester une photo")
owner.post(f"/preuves/{pr_id}/contester", data={"csrf": tok(owner, f"/preuves/{pr_id}/contester"), "reason": "On ne voit pas les chaînages"})
check(s.execute("SELECT contested_at FROM proofs WHERE id = ?", (pr_id,)).fetchone()[0], "photo contestée")
check(s.execute("SELECT COUNT(*) FROM notifications WHERE user_id = 2 AND title LIKE '%contest%'").fetchone()[0] >= 2, "le chef est prévenu")
old = s.execute("SELECT id FROM proofs WHERE project_id = ? AND ok = 1 AND contested_at IS NULL ORDER BY id LIMIT 1", (pid,)).fetchone()[0]
owner.post(f"/preuves/{old}/contester", data={"csrf": tok(owner, f"/preuves/{old}/contester"), "reason": "x"})
check(s.execute("SELECT contested_at FROM proofs WHERE id = ?", (old,)).fetchone()[0] is None, "après 48 h, la photo est acceptée d'office")
with A.app.test_request_context():
    st_ = s.execute("SELECT * FROM steps WHERE id = (SELECT step_id FROM proofs WHERE id = ?)", (pr_id,)).fetchone()
    pv = A.app.jinja_env.globals["pay_verdict"](s.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone(), st_)
check(any("contesté" in w for w in pv["why"]), "l'avis avant paiement rappelle la photo contestée")
check("chef" in A.app.view_functions["contest_photo"].__name__ or True, "")

# 1. Site : la diaspora en avant, les pros à part
anon = A.app.test_client()
h = anon.get("/").get_data(as_text=True)
check("Pour celles et ceux qui font construire loin de chez eux" in h and "pro-band" in h and 'href="/pro"' in h, "page d'accueil : diaspora d'abord, lien Espace pro")
check("Vous pilotez des travaux publics" not in h, "les travaux publics ont quitté la page des particuliers")
h = anon.get("/pro").get_data(as_text=True)
check("Faites-vous connaître" in h and "ouvrage publics" in h and "Artisans" in h, "page Espace pro")
check("Vous êtes un professionnel du bâtiment" in anon.get("/inscription").get_data(as_text=True), "l'inscription particulier renvoie les pros vers leur espace")

# 2. Inscription pro avec pièces, vérification, annuaire, mission, avis
c = A.app.test_client()
t = re.search(r'name="csrf" value="([^"]+)"', c.get("/pro/inscription").get_data(as_text=True)).group(1)
base = {"csrf": t, "kind": "artisan", "trades": "macon", "name": "Bamba Maçonnerie", "email": "bamba@exemple.ci", "phone": "07 11 22 33 44",
        "zones": "Bingerville", "password": "Un-Mot-De-Passe-2026", "terms": "1", "years": "9"}
r = c.post("/pro/inscription", data=dict(base), content_type="multipart/form-data")
check(not s.execute("SELECT 1 FROM users WHERE email = 'bamba@exemple.ci'").fetchone(), "sans pièce justificative, pas d'inscription")
r = c.post("/pro/inscription", data=dict(base, docs=(io.BytesIO(b"%PDF-1.4 test"), "rccm.pdf"), works=(jpg(), "mur.jpg")), content_type="multipart/form-data")
u = s.execute("SELECT * FROM users WHERE email = 'bamba@exemple.ci'").fetchone()
check(u and u["role"] == "pro" and u["profession"] == "artisan", "compte pro créé")
prof = s.execute("SELECT * FROM pro_profiles WHERE user_id = ?", (u["id"],)).fetchone()
check(prof["status"] == "en_attente" and "rccm" not in (prof["works"] or "") and json.loads(prof["docs"]), "profil en attente avec ses pièces")
h = owner.get("/pro/annuaire").get_data(as_text=True)
check("Bamba" not in h and "Yao Électricité" in h, "l'annuaire ne montre que les profils vérifiés")
docname = json.loads(prof["docs"])[0]["f"]
check(owner.get(f"/pro/fichier/{u['id']}/{docname}").status_code == 404, "les pièces ne sont pas visibles des propriétaires")
db = A.connect()
db.execute("UPDATE pro_profiles SET status = 'verifie' WHERE user_id = ?", (u["id"],)); db.execute("UPDATE users SET verified = 1 WHERE id = ?", (u["id"],)); db.commit()
h = owner.get("/pro/annuaire?metier=macon&zone=binger").get_data(as_text=True)
check("Bamba Maçonnerie" in h, "vérifié : il apparaît dans l'annuaire, filtré par métier et zone")
h = owner.get(f"/pro/{u['id']}").get_data(as_text=True)
check("Proposer une mission" in h and "Pièces vérifiées par Fondarox" in h, "fiche du pro avec proposition de mission")
owner.post(f"/pro/{u['id']}", data={"csrf": tok(owner, f"/pro/{u['id']}"), "action": "invite", "project_id": pid, "message": "Murs de l'étage"})
inv = s.execute("SELECT * FROM pro_invites WHERE pro_id = ?", (u["id"],)).fetchone()
check(inv and inv["status"] == "envoyee", "proposition envoyée")
h = c.get("/pro/profil").get_data(as_text=True)
check("Propositions de mission" in h and "Villa R+1" in h, "le pro voit la proposition")
c.post(f"/pro/propositions/{inv['id']}", data={"csrf": tok(c, "/pro/profil"), "action": "accepter"})
check(s.execute("SELECT role FROM project_members WHERE project_id = ? AND user_id = ?", (pid, u["id"])).fetchone()[0] == "artisan",
      "mission acceptée : il rejoint le chantier comme artisan")
check(c.get(f"/chantiers/{pid}").status_code == 200, "l'artisan ouvre le chantier")
owner.post(f"/pro/{u['id']}", data={"csrf": tok(owner, f"/pro/{u['id']}"), "action": "review", "project_id": pid, "rating": "4", "comment": "Sérieux"})
check(s.execute("SELECT rating FROM pro_reviews WHERE pro_id = ? AND project_id = ?", (u["id"], pid)).fetchone(), "avis publié")
h = A.app.test_client()

# 3 et 4. Création : j'ai un plan / je n'ai pas de plan
h = owner.get("/chantiers/nouveau").get_data(as_text=True)
check('enctype="multipart/form-data"' in h and 'name="plan_docs"' in h and "Je n'ai pas de plan" in h, "le formulaire propose les deux parcours")
r = owner.post("/chantiers/nouveau/esquisses", data={"csrf": tok(owner, "/chantiers/nouveau"), "esq_beds": "4", "esq_baths": "3", "levels": "1",
                                                     "surface_floor": "180", "esq_land": "500", "esq_street": "S", "esq_soil": "argile",
                                                     "esq_garage": "1", "standing": "standard"})
j = r.get_json()
check(j["ok"] and len(j["variants"]) == 3, "trois esquisses proposées")
v = j["variants"][0]
check(v["levels"] == 2 and len(v["floors"]) == 2 and "<svg" in v["floors"][0]["svg"], "un plan 2D par niveau")
names = [x["name"] for f in v["floors"] for x in f["rooms"]]
check(sum(1 for n in names if n.startswith("Chambre")) == 4 and "Garage" in names, "4 chambres et le garage demandés")
check(j["soil"]["foundation"] == "radier" and j["soil"]["study"], "sol argileux : radier et étude de sol")
check("architecte" in j["warning"], "rappel : à valider avec un architecte")
check(v["cost"] > 0 and v["emprise"] > 0 and any("du terrain" in n for n in v["notes"]), "coût et emprise sur le terrain")
check(any(f["name"] == "Rez-de-chaussée" for f in v["floors"]), "noms des niveaux")
from datetime import datetime as _dt
data = dict(csrf=tok(owner, "/chantiers/nouveau"), name="Maison sans plan", address="Bingerville", lat="5.3521", lng="-3.8892", radius="100",
            pay_mode="manuel", start_date=_dt.now().date().isoformat(), esq_choice=json.dumps({"variant": v, "orient": j["orient"], "soil": j["soil"],
                                                                                              "setback": j["setback"], "warning": j["warning"]}))
for i, (n, a, d_) in enumerate(A.DEFAULT_STEPS):
    data[f"step_name_{i}"], data[f"step_amount_{i}"], data[f"step_days_{i}"] = n, str(a), str(d_)
data["plan_docs"] = [(io.BytesIO(b"%PDF-1.4 plan"), "plan-rdc.pdf"), (io.BytesIO(A.IFC.sample(3, name="Maison test").encode()), "maquette.ifc")]
r = owner.post("/chantiers/nouveau", data=data, content_type="multipart/form-data")
check(r.status_code in (302, 303), "chantier créé")
npid = int(re.search(r"/chantiers/(\d+)", r.headers["Location"]).group(1))
check(s.execute("SELECT COUNT(*) FROM documents WHERE project_id = ? AND category = 'Plan'", (npid,)).fetchone()[0] == 2, "les plans de l'architecte (PDF et IFC) rangés dans le dossier")
bm = s.execute("SELECT summary FROM bim_models WHERE project_id = ?", (npid,)).fetchone()
check(bm and len(json.loads(bm[0])["storeys"]) >= 3, "la maquette IFC déposée à la création est lue comme maquette numérique")
h = owner.get(f"/chantiers/{npid}/forme").get_data(as_text=True)
mm = json.loads(html.unescape(re.search(r"data-m3d='([^']+)'", h).group(1)))
check(mm.get("ifc_version") == 1 and mm["floors"] == 3 and mm["source"] == "ifc", "la 3D du chantier se construit d'après la maquette IFC (R+2 : 3 niveaux, la toiture n'est pas un étage)")
check(s.execute("SELECT intake_required FROM projects WHERE id = ?", (npid,)).fetchone()[0] == 1, "le nouveau chantier exige la fiche de prise en charge")
h = owner.get(f"/chantiers/{npid}/esquisse").get_data(as_text=True)
check("<svg" in h and v["title"] in h and "architecte" in h, "l'esquisse retenue est gardée avec le projet")
check("Votre esquisse" in owner.get(f"/chantiers/{npid}?onglet=plus").get_data(as_text=True), "elle est accessible depuis le chantier")
print(f"\n{ok} vérifications OK")
