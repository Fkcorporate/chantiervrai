"""Corrections de la recette experte : avis publics discrets, champs nommés, rien ne déborde, carte hors ligne.
Lancement : python3 test_recette_experte.py
"""
import os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_recx_")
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


# 1. Avis publics sur un entrepreneur : ni nom de chantier, ni nom complet, pour qui n'est pas sur le chantier
chef = s.execute("SELECT id FROM users WHERE email = 'koffi@demo.fondarox.ci'").fetchone()[0]
pid = s.execute("SELECT id FROM projects WHERE name = 'Villa R+1 à Bingerville'").fetchone()[0]
owner = s.execute("SELECT id FROM users WHERE email = 'aminata@demo.fondarox.ci'").fetchone()[0]
if not s.execute("SELECT 1 FROM contractor_reviews WHERE contractor_id = ? AND project_id = ?", (chef, pid)).fetchone():
    s.execute("INSERT INTO contractor_reviews (contractor_id, project_id, author_id, rating, comment, created_at) VALUES (?,?,?,?,?,?)",
              (chef, pid, owner, 5, "Travail propre", A.now_iso()))
s.execute("UPDATE users SET verified = 1, verify_requested = 1 WHERE id = ?", (chef,))
s.execute("UPDATE projects SET commune = 'Bingerville' WHERE id = ?", (pid,))
s.commit()
h = login("quincaillerie@demo.fondarox.ci").get(f"/entrepreneurs/{chef}").get_data(as_text=True)
check("Villa R+1 à Bingerville" not in h, "un inconnu ne voit pas le nom du chantier")
check("Chantier à Bingerville" in h, "il voit seulement la commune")
name = s.execute("SELECT name FROM users WHERE id = ?", (owner,)).fetchone()[0]
check(name not in h and name.split()[0] in h, "il voit le prénom de l'auteur, pas son nom complet")
h = login("aminata@demo.fondarox.ci").get(f"/entrepreneurs/{chef}").get_data(as_text=True)
check("Villa R+1 à Bingerville" in h, "la propriétaire du chantier voit son chantier")

# 2. Champs sans nom pour les lecteurs d'écran
for path, needle in (("templates/journal.html", 'name="day" aria-label'), ("templates/journal.html", 'aria-label="{{ _("Nombre d\'ouvriers") }}"'),
                     ("templates/daily_goals.html", 'name="unit" maxlength="12" placeholder="m²" list="og-units" aria-label'),
                     ("templates/reseau_program.html", 'name="lng_a" aria-label'), ("templates/reseau_program.html", 'name="lng_b" aria-label'),
                     ("templates/reseau_program.html", 'name="csv" accept=".csv,text/csv" required aria-label'),
                     ("templates/reseau_segment.html", 'name="note" aria-label'), ("templates/reseau_segment.html", 'name="photo" aria-label'),
                     ("templates/reseau_contract.html", 'name="ref" aria-label'), ("templates/bim.html", 'accept=".ifc" required aria-label')):
    check(needle in open(os.path.join(BASE, path), encoding="utf-8").read(), "champ nommé : " + path.split("/")[-1] + " " + needle.split('"')[1])

# 3. Rien ne déborde sur un petit téléphone
css = open(os.path.join(BASE, "static", "style.css"), encoding="utf-8").read()
for rule in (".fm-marks span.r{transform:translateX(-100%)}", ".tag{max-width:100%;white-space:normal}", "pre{max-width:100%;overflow-x:auto}", "main{overflow-wrap:break-word}"):
    check(rule in css, "règle : " + rule)
h = login("aminata@demo.fondarox.ci").get(f"/chantiers/{pid}/film").get_data(as_text=True)
check('class="r"' in h or "fm-marks" not in h, "les repères de fin du film s'alignent à droite")

# 4. Carte sans connexion
js = open(os.path.join(BASE, "static", "ui.js"), encoding="utf-8").read()
check("typeof window.L !== 'undefined'" in js and "map-off" in js, "message si la carte ne peut pas se charger")
check("Carte indisponible sans connexion" in open(os.path.join(BASE, "app.py"), encoding="utf-8").read(), "texte envoyé au téléphone")
print(f"\n{ok} vérifications OK")
