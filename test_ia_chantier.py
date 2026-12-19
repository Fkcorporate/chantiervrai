"""L'IA au service du chantier : coach du chef, explication des photos, journal dicté, plan de chantier proposé,
devis comparé, photos qui ne bougent pas, contrôles qualité proposés au bon moment, ferraillage et point d'arrêt
réunis. L'IA est simulée (aucun appel réseau).
Lancement : CV_SYNC=1 python3 test_ia_chantier.py
"""
import html as H, io, json, os, re, sys, tempfile
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = os.environ.get("CV_TEST_DIR") or tempfile.mkdtemp(prefix="cv_test_")
os.environ.pop("ANTHROPIC_API_KEY", None)

import numpy as np
from PIL import Image

import app as A
import ia_chantier as IACH

A.app.config["TESTING"] = True
SITE = (5.3521, -3.8892)
PW = "Bingerville-2026"
ok = 0


def check(cond, msg):
    global ok
    assert cond, msg
    ok += 1
    print("  ✓", msg)


def tok(c, url="/"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


def post(c, url, data, page="/", files=False, follow=True):
    data = dict(data); data["csrf"] = tok(c, page)
    return c.post(url, data=data, follow_redirects=follow, content_type="multipart/form-data" if files else None)


def html(r):
    return H.unescape(r.get_data(as_text=True)).replace("\u00a0", " ")   # espaces insécables d'affichage


db = A.connect()
one = lambda sql, *a: db.execute(sql, a).fetchone()


def jpg(seed, dark=False):
    arr = np.random.default_rng(seed).integers(0, 255, (240, 320, 3), dtype=np.uint8)
    if dark:
        arr = (arr // 12).astype(np.uint8)
    b = io.BytesIO(); Image.fromarray(arr).save(b, "JPEG"); return b.getvalue()


now_ms = lambda: datetime.now(timezone.utc).timestamp() * 1000
own, chef = A.app.test_client(), A.app.test_client()
for c, role, email, extra in [(own, "proprio", "ia-o@x.ci", {}), (chef, "chef", "ia-c@x.ci", {"phone": "0700000000"})]:
    post(c, "/inscription", dict(terms="1", role=role, name=email[:4].upper(), email=email, password=PW, **extra), "/inscription")
chef_id = one("SELECT id FROM users WHERE email = 'ia-c@x.ci'")[0]

print("Plan de chantier proposé")
page = "/chantiers/nouveau"
start = datetime.now().date().replace(month=4, day=1).isoformat()
r = post(own, "/chantiers/plan-propose", dict(budget="30 000 000", levels="1", surface="180", standing="standard",
                                              start_date=start, opt_cloture="1"), page)
plan = r.get_json()
names = [s["name"] for s in plan["steps"]]
check(r.status_code == 200 and sum(s["amount"] for s in plan["steps"]) == 30_000_000, "les montants proposés font exactement le budget")
check("Clôture et portail" in names and names.index("Clôture et portail") < len(names) - 1 and names[-1].startswith("Nettoyage, réception"),
      "l'option clôture devient une étape, avant la réception et la remise des clés")
texts = " ".join(a["text"] for a in plan["alerts"])
check("Coulages en saison des pluies" in texts and "Budget bas pour 180 m²" in texts and "15 % au plus" in texts,
      "alertes : coulages en saison des pluies, budget bas pour la surface, avance limitée")
check(all(s["checks"] for s in plan["steps"] if "Dalle" in s["name"]) and any("ferraillage vérifié" in c for s in plan["steps"] for c in s["checks"]),
      "chaque étape dit ce qui sera vérifié avant de la payer")
check(post(chef, "/chantiers/plan-propose", dict(budget="1"), "/").status_code in (302, 403), "réservé aux propriétaires")
os.environ["ANTHROPIC_API_KEY"] = "test"
IACH._call = lambda content, max_tokens=1500: {"ajouts": [{"etape": "Piscine", "part": 0.08, "jours": 30, "avant": "Toiture et finitions"}],
                                               "alertes": ["Une piscine demande une étude de sol."]}
plan = post(own, "/chantiers/plan-propose", dict(budget="30000000", levels="1", start_date=start, wish="Une villa avec piscine"), page).get_json()
pisc = next((s for s in plan["steps"] if s["name"] == "Piscine"), None)
check(plan["ai"] and pisc and pisc["source"] == "ia" and sum(s["amount"] for s in plan["steps"]) == 30_000_000,
      "l'IA ajoute la piscine demandée, marquée comme suggestion de l'IA, budget toujours respecté")
check(any(a.get("ia") for a in plan["alerts"]), "ses alertes sont marquées « IA »")
del os.environ["ANTHROPIC_API_KEY"]
check("Proposer mon plan de chantier" in html(own.get(page)) and "Comparez-le" in html(own.get(page)), "le parcours de création propose le plan et la comparaison du devis")

print("Devis comparé")
r = post(own, "/chantiers/plan-devis", dict(budget="30000000", steps=json.dumps(names), acompte_pct="40", total="40000000"), page).get_json()
lv = {f["level"] for f in r["findings"]}
txt = " ".join(f["text"] for f in r["findings"])
check(r["ok"] and "bad" in lv and "Avance demandée : 40 %" in txt and "33 % au-dessus de" in txt,
      "40 % d'avance : signalé comme risqué ; 33 % au-dessus du budget")
r = post(own, "/chantiers/plan-devis", dict(budget="30000000", file=(io.BytesIO(jpg(1)), "devis.jpg")), page, files=True).get_json()
check(not r["ok"] and "à la main" in r["message"], "sans IA, on propose la saisie à la main")
os.environ["ANTHROPIC_API_KEY"] = "test"
IACH.read_quote = lambda raw, mt: {"entreprise": "BTP Ivoire", "total": 29_000_000, "acompte_pct": 10,
                                   "echeancier": [{"etape": "Fondations", "pourcentage": 30}, {"etape": "Toiture", "pourcentage": 70}],
                                   "postes": ["Fondations", "Maçonnerie", "Dalle", "Toiture", "Électricité", "Plomberie", "Menuiserie", "Carrelage", "Peinture"]}
r = post(own, "/chantiers/plan-devis", dict(budget="30000000", steps=json.dumps(names), file=(io.BytesIO(jpg(2)), "devis.jpg")),
         page, files=True).get_json()
txt = " ".join(f["text"] for f in r["findings"])
check(r["ok"] and r["source"] == "ia" and "étanchéité" in txt and "raisonnable" in txt and "2 paiement" in txt,
      "devis lu par l'IA : avance raisonnable, étanchéité oubliée, trop peu d'échéances")
del os.environ["ANTHROPIC_API_KEY"]

print("Chantier, coach du chef")
data = dict(name="Villa IA", address="Bingerville", lat=str(SITE[0]), lng=str(SITE[1]), radius="100", pay_mode="manuel",
            start_date=datetime.now().date().isoformat(), csrf=tok(own, page))
for i, (n, a, d) in enumerate(A.DEFAULT_STEPS):
    data[f"step_name_{i}"], data[f"step_amount_{i}"], data[f"step_days_{i}"] = n, str(a), str(d)
pid = int(own.post(page, data=data).headers["Location"].rstrip("/").split("/")[-1])
post(chef, "/rejoindre", dict(code=one("SELECT invite_code FROM projects WHERE id = ?", pid)[0]))
steps = db.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (pid,)).fetchall()


def proof(seed, dark=False):
    tk = re.search(r'name="capture_token" value="([^"]+)"', html(chef.get(f"/chantiers/{pid}"))).group(1)
    d = dict(tz_offset="0", lat=str(SITE[0]), lng=str(SITE[1]), photo=(io.BytesIO(jpg(seed, dark)), f"p{seed}.jpg"), capture="app",
             capture_token=tk, captured_at=str(now_ms()), client_now=str(now_ms()))
    return html(post(chef, f"/chantiers/{pid}/preuves", d, f"/chantiers/{pid}", files=True))


h = proof(1, dark=True)
pr = one("SELECT * FROM proofs WHERE project_id = ? ORDER BY id DESC", pid)
check(pr["ok"] == 1 and pr["coach_level"] == "a_revoir" and "Conseil : Photo trop sombre" in h,
      "photo trop sombre : acceptée, mais le chef est invité tout de suite à la reprendre")
check("Conseil de l'IA" in html(own.get(f"/chantiers/{pid}?onglet=preuves")), "le conseil apparaît aussi sur la fiche de la preuve")
os.environ["ANTHROPIC_API_KEY"] = "test"
A.VISION.analyse_photo = lambda img, ref, names_, cur: {
    "construction": True, "same_site": None, "step": "Fondations", "confidence": 0.9,
    "description": "On voit des fers posés au fond de la fouille, sans cales visibles.",
    "photo": "a_reprendre", "conseil": "Les fers touchent la terre : posez des cales, puis reprenez la photo de près."}
proof(2)
pr = one("SELECT * FROM proofs WHERE project_id = ? ORDER BY id DESC", pid)
check(pr["coach_level"] == "a_revoir" and "cales" in pr["coach_tip"], "l'IA dit au chef quoi reprendre sur place")
check(one("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND title LIKE '%Conseil de l''IA%' AND channel = 'app'", chef_id)[0] == 1,
      "le chef reçoit le conseil en notification")
hp = html(own.get(f"/chantiers/{pid}?onglet=preuves"))
check("Ce que voit l'IA" in hp and "sans cales visibles" in hp, "Standard : le propriétaire lit ce que voit l'IA, en clair")
del os.environ["ANTHROPIC_API_KEY"]
A.VISION.analyse_photo = None

print("Le chef parle, le journal se remplit")
db.execute("INSERT INTO site_notes (project_id, user_id, step_id, channel, kind, transcript, status, created_at) VALUES (?,?,?,?,?,?,?,?)",
           (pid, chef_id, steps[0]["id"], "app", "texte", None, "en_cours", A.now_iso()))
nid = db.execute("SELECT MAX(id) FROM site_notes").fetchone()[0]; db.commit()
with A.app.test_request_context():
    A.finish_note(db, nid, "Bonjour. Aujourd'hui on était 7 ouvriers, il a plu le matin. On a fini le ferraillage des semelles.")
hj = html(chef.get(f"/chantiers/{pid}/journal"))
check("Pré-rempli d'après ce que vous avez dit" in hj and 'name="workers" inputmode="numeric" value="7"' in hj
      and 'value="pluie" checked' in hj and "ferraillage des semelles" in hj, "journal pré-rempli : 7 ouvriers, pluie, travaux faits")
check(one("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND title LIKE '%Journal du jour pré-rempli%'", chef_id)[0] == 1,
      "le chef est invité à vérifier et enregistrer")

print("Ferraillage : contrôle qualité et point d'arrêt réunis")
hub = f"/chantiers/{pid}/beton-reception"
post(chef, f"{hub}/beton", dict(action="demander", step_id=steps[0]["id"], element="Semelles"), hub)
po = one("SELECT * FROM pours WHERE project_id = ? ORDER BY id DESC", pid)
rv = one("SELECT * FROM quality_reviews WHERE id = ?", po["review_id"]) if po["review_id"] else None
check(rv and rv["ouvrage"] == "ferraillage" and one("SELECT COUNT(*) FROM quality_photos WHERE review_id = ?", rv["id"])[0] >= 1,
      "la demande de feu vert ouvre le contrôle « ferraillage » avec les mêmes photos")
check("Grille de contrôle du ferraillage" in html(own.get(hub)), "le propriétaire y accède depuis la carte du coulage")

print("Contrôles qualité proposés au bon moment")
last = steps[-1]
sp = html(own.get(f"/chantiers/{pid}/etapes/{last['id']}"))
check("Vérifier la qualité avant de payer" in sp and "Cuisine" in sp and "Salle de bain" in sp,
      "« Toiture et finitions » : cuisine, salle de bain… proposées sur la page de l'étape")
post(own, f"/chantiers/{pid}/qualite", dict(ouvrage="cuisine", step_id=last["id"]), f"/chantiers/{pid}/qualite")
check("Photos de contrôle à prendre : Cuisine" in html(chef.get(hub)), "le chef voit qu'il doit prendre les photos de la cuisine")

print("Photos qui ne bougent pas")
feat = json.loads(one("SELECT feat FROM proofs WHERE project_id = ? AND feat IS NOT NULL ORDER BY id LIMIT 1", pid)[0])
old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
for k in range(3):
    db.execute("INSERT INTO proofs (project_id, step_id, user_id, filename, sha256, created_at, ok, kind, source, feat) "
               "VALUES (?,?,?,?,?,?,?,?,?,?)", (pid, steps[0]["id"], chef_id, "x.jpg", f"old{k}", old, 1, "photo", "chef", json.dumps(feat)))
    db.execute("INSERT INTO proofs (project_id, step_id, user_id, filename, sha256, created_at, ok, kind, source, feat) "
               "VALUES (?,?,?,?,?,?,?,?,?,?)", (pid, steps[0]["id"], chef_id, "x.jpg", f"new{k}", A.now_iso(), 1, "photo", "chef", json.dumps(feat)))
db.execute("UPDATE proofs SET feat = ? WHERE project_id = ?", (json.dumps(feat), pid))      # même vue, semaine après semaine
db.execute("UPDATE steps SET status = 'paye', declared_at = ? WHERE id = ?", ((datetime.now(timezone.utc) - timedelta(days=10)).isoformat(), steps[0]["id"]))
db.commit()
check("ressemblent beaucoup à celles d'il y a 30 jours" in html(own.get(f"/chantiers/{pid}?onglet=valider")),
      "alerte : photos presque identiques depuis 30 jours alors qu'une étape a été déclarée")

print(f"\n{ok} vérifications réussies")
