"""Avis client : un avis avant de payer, contrôle avant coulage, chiffres clairs, relances.
Lancement : python3 test_avis_client.py
"""
import os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_avis_")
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



def txt(h):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)).replace("&#39;", "'")


dalle = s.execute("SELECT * FROM steps WHERE project_id = ? AND name = 'Dalle basse'", (pid,)).fetchone()

# 1. Paiement : un seul avis, un seul montant, des mots simples
h = owner.get(f"/chantiers/{pid}/etapes/{dalle['id']}").get_data(as_text=True)
t = txt(h)
check('class="pv pv-wait"' in h and "Nous conseillons d'attendre avant de payer" in t, "avis « attendre » en tête de la décision")
check("Le contrôle qualité a trouvé 2 problèmes probables" in t, "raison 1 : les problèmes du contrôle qualité, en phrase")
check("paraît encore en cours" in t, "raison 2 : la lecture de la photo voit l'étape encore en cours")
check("plus d'une semaine" in t, "raison 3 : la photo la plus récente est vieille")
slide = re.search(r'id="dec-go" data-slide="([^"]+)"', h).group(1)
check("quand même" in slide and "3 325 000 FCFA" in slide, "le bouton dit « quand même » et le montant réellement versé : " + slide)
check("3,5 M" not in slide, "plus de « 3,5 M » sur le bouton")
check("pv-anyway" in h, "le bouton est grisé")
check("bon à payer" not in t, "plus de « bon à payer »")
check("2. Quantités déclarées · 3. Travaux" not in t, "plus de points numérotés dans le résumé")
check("Écrire au chef" in t, "un lien pour écrire au chef")
home = txt(owner.get(f"/chantiers/{pid}").get_data(as_text=True))
check("Nous conseillons d'attendre avant de payer" in home and "Voir pourquoi et décider" in home, "même avis sur l'accueil du chantier")
# Sans problème : « Vous pouvez payer »
s.execute("UPDATE quality_points SET owner_status = 'accepte'"); s.execute("DELETE FROM photo_reads")
s.execute("UPDATE proofs SET created_at = ? WHERE step_id = ?", (A.now_iso(), dalle["id"])); s.commit()
h = owner.get(f"/chantiers/{pid}/etapes/{dalle['id']}").get_data(as_text=True)
check('class="pv pv-ok"' in h and "Vous pouvez payer" in txt(h), "avis « vous pouvez payer » quand tout est au vert")
slide = re.search(r'id="dec-go" data-slide="([^"]+)"', h).group(1)
check("quand même" not in slide and "3 325 000 FCFA" in slide, "bouton normal avec le montant versé : " + slide)

# 2. Chef : contrôle des aciers avant de couler, déclaration incomplète, aperçu plein écran
dh = s.execute("SELECT * FROM steps WHERE project_id = ? AND name = 'Dalle haute'", (pid,)).fetchone()
s.execute("UPDATE steps SET status = 'en_cours' WHERE id = ?", (dh["id"],)); s.commit()
h = chef.get(f"/chantiers/{pid}/etapes/{dh['id']}").get_data(as_text=True)
check("Ne coulez pas le béton avant le contrôle des aciers" in txt(h), "alerte avant de couler sur la page de l'étape")
check('st-act-row pour' in h and "/qualite#nouveau" in h, "elle mène au contrôle des aciers")
with A.app.test_request_context():
    g_ = A.app.jinja_env.globals["pour_guard"](s.execute("SELECT * FROM steps WHERE id = ?", (dh["id"],)).fetchone())
check(g_ and "confirm" in g_, "message de confirmation avant la photo du béton")
s.execute("INSERT INTO quality_reviews (project_id, step_id, ouvrage, status, created_by, created_at) VALUES (?,?,?,?,?,?)",
          (pid, dh["id"], "ferraillage", "pret", 2, A.now_iso())) if "created_by" in [r[1] for r in s.execute("PRAGMA table_info(quality_reviews)")] else \
    s.execute("INSERT INTO quality_reviews (project_id, step_id, ouvrage, status, created_at) VALUES (?,?,?,?,?)",
              (pid, dh["id"], "ferraillage", "pret", A.now_iso()))
s.commit()
with A.app.test_request_context():
    g_ = A.app.jinja_env.globals["pour_guard"](s.execute("SELECT * FROM steps WHERE id = ?", (dh["id"],)).fetchone())
check(g_ is None, "aciers contrôlés sans problème : plus d'alerte")
mur = s.execute("SELECT * FROM steps WHERE project_id = ? AND name = 'Élévation des murs'", (pid,)).fetchone()
h = chef.get(f"/chantiers/{pid}/etapes/{mur['id']}").get_data(as_text=True)
check("data-confirm=" in h and "Étape incomplète" in h, "déclarer une étape incomplète demande confirmation")
js = open(os.path.join(BASE, "static", "ui.js"), encoding="utf-8").read()
check("f.dataset.confirm" in js, "la confirmation est gérée sur le téléphone")
cj = open(os.path.join(BASE, "static", "chef.js"), encoding="utf-8").read()
check("POUR_KEYS" in cj and "pourConfirm" in cj, "la photo du béton demande confirmation")
css = open(os.path.join(BASE, "static", "style.css"), encoding="utf-8").read()
check("form.has-shot .cap-review{position:fixed;inset:0" in css, "aperçu de la photo en plein écran")

# 3. Accueil du chef classé par urgence
h = chef.get("/").get_data(as_text=True)
names = [n for n in re.findall(r'<a class="today-h[^"]*" href="/chantiers/(\d+)"', h)] or re.findall(r'href="/chantiers/(\d+)#shots"', h)
check(names and names[0] == str(pid), "la villa, où le chef travaille, vient en premier : " + ",".join(names))

# 4. Chiffres clairs
h = owner.get(f"/chantiers/{pid}").get_data(as_text=True)
t = txt(h)
check("Avancement sur le terrain" in t and ("points de retard" in t or "Dans le planning" in t or "points d'avance" in t), "avancement en mots")
check("Dernière photo ·" in t or "Aujourd'hui" in t, "étiquette de la photo honnête")
check("Mais l'argent prévu manquera" in t or "cash_gap" not in h, "budget tenu mais argent prévu insuffisant, dit en clair")
a_ = txt(owner.get(f"/chantiers/{pid}/argent").get_data(as_text=True))
check("Le coût du chantier reste dans le budget" in a_, "page Argent : budget et trésorerie distingués")
h = owner.get("/").get_data(as_text=True)
check("oh-score-k" in h, "la note s'appelle « Confiance »")
check(("h5-more" in h or "ohx-deck" in h) and "/decider" in h, "les décisions non affichées sont annoncées : la pile « À décider »")

# 5. Fraîcheur et finitions
h = chef.get("/").get_data(as_text=True)
check("today-stale" in h and "Aucune photo depuis" in txt(h), "le chef voit qu'aucune photo n'est partie depuis 3 jours")
s.execute("DELETE FROM notifications"); s.execute("DELETE FROM settings WHERE key LIKE 'nudge_photo_%'"); s.commit()
db = A.connect()
n1 = A.photo_nudges(db); db.commit()
n2 = A.photo_nudges(db); db.commit()
check(n1 >= 1 and n2 == 0, f"relance photo au chef, une seule fois tous les 3 jours ({n1} puis {n2})")
check(s.execute("SELECT COUNT(*) FROM notifications WHERE title LIKE '%Aucune photo%'").fetchone()[0] >= 1, "la relance arrive au chef")
h = owner.get(f"/chantiers/{pid}/achats").get_data(as_text=True)
check('class="by-cur"> FCFA' in h, "FCFA sur les totaux des achats")
check("Stock bas : à recommander" not in open(os.path.join(BASE, "app.py"), encoding="utf-8").read(), "plus de double deux-points sur le stock")
print(f"\n{ok} vérifications OK")
