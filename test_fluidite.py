"""Fluidité : page Étape resserrée, accueil du chef par chantier, saisie rapide du stock et du journal, pages gardées sans réseau.
Lancement : python3 test_fluidite.py
"""
import os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_fluide_")
import app as A
import fluide as F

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


chef = login("koffi@demo.fondarox.ci")
owner = login("aminata@demo.fondarox.ci")
pid = s.execute("SELECT id FROM projects WHERE name = 'Villa R+1 à Bingerville'").fetchone()[0]
cur = s.execute("SELECT id FROM steps WHERE project_id = ? AND status = 'en_cours' ORDER BY position LIMIT 1", (pid,)).fetchone()[0]
dec = s.execute("SELECT id FROM steps WHERE project_id = ? AND status = 'declare' ORDER BY position LIMIT 1", (pid,)).fetchone()[0]

# 1. Page Étape du chef : l'essentiel en haut, le reste replié
h = chef.get(f"/chantiers/{pid}/etapes/{cur}").get_data(as_text=True)
check('class="card st-act"' in h, "le chef voit « À faire maintenant » en haut de l'étape")
check(h.index("st-act") < h.index('id="st-more"'), "les détails viennent après, repliés")
check("declarer" in h or "declare" in h, "le bouton « Déclarer l'étape terminée » est dans la carte")
check('href="/chantiers/%d#shots"' % pid in h, "les photos attendues renvoient à la liste de prises")

# 2. Page Étape du propriétaire (affichage Standard) : la décision d'abord, les détails repliés
h = owner.get(f"/chantiers/{pid}/etapes/{dec}").get_data(as_text=True)
check('id="st-more"' in h, "les détails de l'étape sont repliés pour le propriétaire")
check(h.index("dec-shots") < h.index('id="st-more"'), "la décision et ses photos restent au-dessus")
check("st-act" not in h, "pas de carte du chef chez le propriétaire")

# 3. Accueil du chef : une carte par chantier
h = chef.get("/").get_data(as_text=True)
n = h.count('<section class="today"')
check(n >= 2, f"une carte « Aujourd'hui » par chantier ({n})")
check("À faire sur vos chantiers" not in h, "la liste qui répétait les mêmes tâches a disparu")
check(h.count("today-todo") <= n, "au plus une petite liste par carte")

# 4. Stock : saisie rapide
h = chef.get(f"/chantiers/{pid}/stock").get_data(as_text=True)
check('id="sq"' in h and 'data-d="1"' in h, "le stock a la saisie rapide avec + et −")
check('class="card sq-more"' in h, "les formulaires détaillés sont repliés")
before = s.execute("SELECT COUNT(*) FROM stock_moves WHERE project_id = ?", (pid,)).fetchone()[0]
r = chef.post(f"/chantiers/{pid}/stock", data=dict(csrf=tok(chef), action="sortie", material="Ciment", qty="5", unit="sac", step_id=str(cur)))
check(r.status_code == 302, "un mouvement rapide s'enregistre")
s = A.connect()
m = s.execute("SELECT * FROM stock_moves WHERE project_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
check(s.execute("SELECT COUNT(*) FROM stock_moves WHERE project_id = ?", (pid,)).fetchone()[0] == before + 1
      and m["kind"] == "sortie" and m["qty"] == 5 and m["step_id"] == cur, "5 sacs de ciment comptés pour l'étape en cours")

# 5. Journal : dictée et ajouts rapides, nombre d'ouvriers repris de la veille
h = chef.get(f"/chantiers/{pid}/journal").get_data(as_text=True)
check('id="j-dict"' in h and "SpeechRecognition" in h, "le journal propose la dictée (si le téléphone la permet)")
check("data-add=" in h, "ajouts rapides des travaux courants")
check('class="j-more"' in h, "arrêt et problème repliés tant qu'il n'y en a pas")
check(not re.search(r'name="workers" inputmode="numeric" value="0"', h), "le nombre d'ouvriers reprend celui du dernier jour")

# 6. Pages gardées pour travailler sans réseau
check(chef.get("/").headers.get("X-CV-Offline") == "1", "l'accueil du chef est gardé par l'application")
check(chef.get(f"/chantiers/{pid}/etapes/{cur}").headers.get("X-CV-Offline") == "1", "la page Étape du chef aussi")
check(chef.get(f"/chantiers/{pid}/journal").headers.get("X-CV-Offline") == "1", "le journal aussi")
check(owner.get("/").headers.get("X-CV-Offline") != "1", "rien n'est gardé pour le propriétaire")
check(chef.get(f"/chantiers/{pid}?onglet=factures").headers.get("X-CV-Offline") != "1", "les autres onglets ne sont pas gardés")
sw = open(os.path.join(BASE, "static", "sw.js"), encoding="utf-8").read()
check("data-cv-cached" in sw and "unpkg.com" in sw, "le service worker marque la page gardée et garde Leaflet")

# 7. Leaflet : servi par Fondarox s'il est installé, sinon unpkg.com
with A.app.test_request_context():
    vend = os.path.exists(os.path.join(A.app.static_folder, "vendor", "leaflet", "leaflet.js"))
    url = F.leaflet_js()
    check(url.startswith("/static/vendor/") if vend else url.startswith("https://unpkg.com/leaflet@1.9.4/"), "lien Leaflet correct")
import glob
left = [f for f in glob.glob(os.path.join(BASE, "templates", "*.html")) if "unpkg.com/leaflet" in open(f, encoding="utf-8").read()]
check(not left, "plus aucune page n'écrit le lien unpkg.com de Leaflet en dur")
ui = open(os.path.join(BASE, "static", "ui.js"), encoding="utf-8").read()
check("cv-load" in ui, "barre de chargement en haut de l'écran")

print(f"\n{ok} vérifications OK")
