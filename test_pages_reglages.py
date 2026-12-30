"""Achats, Budget, Mon compte modernisés : mêmes actions, nouvelle présentation.
Lancement : python3 test_pages_reglages.py
"""
import os, re, sys, tempfile, io

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_reglages_")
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


def tok(c, url="/compte"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


owner = login("aminata@demo.fondarox.ci")
chef = login("koffi@demo.fondarox.ci")
pid = s.execute("SELECT id FROM projects WHERE name = 'Villa R+1 à Bingerville'").fetchone()[0]

# 1. Achats côté chef : la liste d'abord, la nouvelle demande en un geste
h = chef.get(f"/chantiers/{pid}/achats").get_data(as_text=True)
check('<details class="by-new" id="nouvelle"' in h and h.index('id="nouvelle"') < h.index('class="card stack buy'), "« Nouvelle demande » en tête, repliée")
check('class="by-quote"' in h and 'capture="environment"' in h, "le devis se photographie directement")
check('name="step_id"' in h and 'type="radio"' in h, "l'étape se choisit d'un toucher")
check("Terminées" in h and "En cours" in h, "demandes rangées : en cours, puis terminées")
n0 = s.execute("SELECT COUNT(*) FROM purchase_requests WHERE project_id = ?", (pid,)).fetchone()[0]
cur = s.execute("SELECT id FROM steps WHERE project_id = ? AND status = 'en_cours' LIMIT 1", (pid,)).fetchone()[0]
r = chef.post(f"/chantiers/{pid}/achats", data={"csrf": tok(chef), "action": "create", "title": "10 sacs de ciment", "amount": "52 000",
                                                  "step_id": str(cur), "quote": (io.BytesIO(b"%PDF-1.4 devis"), "devis.pdf")},
              content_type="multipart/form-data")
s = A.connect()
check(r.status_code in (302, 303) and s.execute("SELECT COUNT(*) FROM purchase_requests WHERE project_id = ?", (pid,)).fetchone()[0] == n0 + 1,
      "une demande s'envoie comme avant")
h = owner.get(f"/chantiers/{pid}/achats").get_data(as_text=True)
check("by-todo" in h and "Accepter et marquer payé" in h and 'id="nouvelle"' not in h, "le propriétaire voit ce qu'il a à décider, sans formulaire")

# 2. Budget
h = owner.get(f"/chantiers/{pid}/budget").get_data(as_text=True)
check('class="ag-wal bg-wal"' in h and "Budget actuel" in h and "15,5 M" in h, "le budget actuel en grand")
check('class="bg-track"' in h and "Réserve pour imprévus" in h and "Ce qui a changé depuis le départ" in h, "barre, réserve et changements gardés")

# 3. Mon compte
h = owner.get("/compte").get_data(as_text=True)
check('class="acct-me"' in h and "Aminata Koné" in h and ">AK<" in h, "en-tête avec les initiales")
check(h.count('class="set-grp') >= 2 and "Être prévenu" in h, "réglages rangés par groupe")
check('id="acct-form"' in h and 'name="name"' in h and 'name="phone"' in h, "un seul formulaire, un seul « Enregistrer »")
r = owner.post("/compte", data={"csrf": tok(owner), "name": "Aminata Koné", "phone": "+225 07 11 22 33 44"})
s = A.connect()
check(r.status_code in (200, 302) and s.execute("SELECT phone FROM users WHERE email = 'aminata@demo.fondarox.ci'").fetchone()[0].replace(" ", "").endswith("0711223344"),
      "le téléphone s'enregistre comme avant")
h = chef.get("/compte").get_data(as_text=True)
check("Profil professionnel" in h and 'name="company"' in h, "le chef a son profil d'entrepreneur dans un groupe")

print(f"\n{ok} vérifications OK")
