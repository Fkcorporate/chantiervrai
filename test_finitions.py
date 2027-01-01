"""Finitions : frise des étapes, décompte, qualité en tuiles, inscription, mouvements.
Lancement : python3 test_finitions.py
"""
import os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_finitions_")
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

# 1. Frise des étapes
h = owner.get(f"/chantiers/{pid}?onglet=etapes").get_data(as_text=True)
check('class="sx-flt"' in h, "filtres de la frise")
for f in ('data-f=""', 'data-f="declare"', 'data-f="en_cours"', 'data-f="paye"'):
    check(f in h, "filtre " + f)
n_steps = s.execute("SELECT COUNT(*) FROM steps WHERE project_id = ?", (pid,)).fetchone()[0]
check(h.count('class="sx-st st-') == n_steps, "une ligne de frise par étape")
check(h.count('class="sx-node"') == n_steps, "un point par étape")
check('class="sx-hero"' in h, "photo en grand pour l'étape à valider")
check(h.count('class="sx-amt"') == n_steps, "montant sur chaque étape, une seule fois")
check("Vérifier et payer" in h and "#refuser" in h, "les boutons payer / refuser restent")
with A.app.test_request_context():
    st = s.execute("SELECT id FROM steps WHERE project_id = ? AND status = 'paye' ORDER BY position LIMIT 1", (pid,)).fetchone()
    th = A.app.jinja_env.globals["step_thumbs"](st[0], 3)
check(1 <= len(th) <= 3 and all("/vignette" in u or "thumb" in u or "/preuves/" in u for u in th), "step_thumbs donne au plus 3 vignettes")

# 2. Décompte
h = owner.get(f"/chantiers/{pid}/decompte").get_data(as_text=True)
check('class="ag-wal dc-wal"' in h, "relevé sombre en tête du décompte")
check(h.count('class="card dc-ln') == n_steps, "une ligne par étape")
check('class="card table-wrap dc-table"' in h, "le tableau complet reste pour l'impression")
check("data-share-page" in h and "window.print()" in h, "PDF et partage")
check("Reste à payer" in h and "à valider" in h, "reste et à valider")

# 3. Qualité en tuiles
h = owner.get(f"/chantiers/{pid}/qualite").get_data(as_text=True)
check('class="ql-tiles"' in h, "ouvrages en tuiles")
check('type="radio" name="ouvrage"' in h and '<select name="ouvrage"' not in h, "même champ ouvrage, en tuiles")
check('class="card ag-sum ql-sum"' in h and "ag-ring" in h, "anneau de score")
check('class="card ql-res' in h, "résultats avec pastille")
tok = re.search(r'name="csrf" value="([^"]+)"', h).group(1)
slug = re.search(r'name="ouvrage" value="([^"]+)"', h).group(1)
st_id = re.search(r'name="step_id"><option value="(\d+)"', h).group(1)
before = s.execute("SELECT COUNT(*) FROM quality_reviews WHERE project_id = ?", (pid,)).fetchone()[0]
r = owner.post(f"/chantiers/{pid}/qualite", data=dict(csrf=tok, ouvrage=slug, step_id=st_id, label=""))
check(r.status_code in (302, 303), "un contrôle s'ouvre avec la tuile choisie")
check(s.execute("SELECT COUNT(*) FROM quality_reviews WHERE project_id = ?", (pid,)).fetchone()[0] == before + 1, "contrôle enregistré")

# 4. Inscription
c = A.app.test_client()
h = c.get("/inscription").get_data(as_text=True)
check('name="role" value="proprio"' in h and 'name="residence"' in h, "particulier : diaspora ou sur place")
for v in ("chef", "reseau", "inspecteur", "fournisseur", "pro"):
    check(f'name="role" value="{v}"' in c.get(f"/inscription?role={v}").get_data(as_text=True), "profil pro par son lien : " + v)
css = open(os.path.join(BASE, "static", "style.css"), encoding="utf-8").read()
check(".auth-page .auth-side{background:linear-gradient" in css and "objectif-villa.jpg" in css, "photo plein cadre à l'inscription")
check(os.path.exists(os.path.join(BASE, "static", "demo", "objectif-villa.jpg")), "la photo existe")

# 5. Mouvements
js = open(os.path.join(BASE, "static", "ui.js"), encoding="utf-8").read()
check(".tl-flt" in js and "versement" in js, "filtre de frise (payé compte aussi le versement)")
check("IntersectionObserver" in js and "requestAnimationFrame" in js, "chiffres qui défilent")
check("pointerdown" in js and "sw-focus" in js and "value=refuse" in js, "glisser une demande d'achat")
check("prefers-reduced-motion" in js, "mouvements coupés si l'utilisateur le demande")
h = owner.get(f"/chantiers/{pid}/achats").get_data(as_text=True)
check("by-todo" in h, "demande à décider côté propriétaire")
check("Glissez une demande" in open(os.path.join(BASE, "app.py"), encoding="utf-8").read(), "texte d'aide envoyé au téléphone")
dec = s.execute("SELECT id FROM steps WHERE project_id = ? AND status = 'declare' LIMIT 1", (pid,)).fetchone()[0]
h = owner.get(f"/chantiers/{pid}/etapes/{dec}").get_data(as_text=True)
check("view-transition-name:step-" in h, "transition vers la page de l'étape")
sw = open(os.path.join(BASE, "static", "sw.js"), encoding="utf-8").read()
check("fondarox-v58" in sw, "cache du téléphone renouvelé")

# 6. Anglais
import json
en = json.load(open(os.path.join(BASE, "translations", "en.json"), encoding="utf-8"))
for k in ("Ligne par ligne", "PDF ou impression", "conseillé", "Glissez une demande : à droite pour accepter, à gauche pour refuser", "rien à reprendre pour l'instant"):
    check(k in en, "traduit : " + k)
h = A.app.test_client().get("/inscription", headers={"Accept-Language": "en-GB,en;q=0.9"}).get_data(as_text=True)
check("Create an account" in h, "inscription en anglais")
print(f"\n{ok} vérifications OK")
