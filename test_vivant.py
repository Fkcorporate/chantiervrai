"""Le chantier en direct : accueil du propriétaire, étape plein écran, ma journée du chef.
Lancement : python3 test_vivant.py
"""
import os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_vivant_")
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


# 1. Accueil en direct
h = owner.get(f"/chantiers/{pid}").get_data(as_text=True)
n_ok = s.execute("SELECT COUNT(*) FROM proofs WHERE project_id = ? AND ok = 1 AND (kind IS NULL OR kind = 'photo')", (pid,)).fetchone()[0]
check('class="lv-strip"' in h, "frise du temps sur la photo")
check(h.count('class="lv-th') == min(6, n_ok), "au plus 6 photos dans la frise")
check(h.count('class="lv-th on"') == 1 and 'aria-pressed="true"' in h, "la plus récente est sélectionnée")
check('data-full="/' in h and 'data-ago="' in h, "chaque vignette ouvre la photo en grand et dit sa date")
check('class="lv-when"' in h and "Photo vérifiée" in h, "fraîcheur de la photo")
check("du point" in h, "distance au point GPS")
check('class="fp-answers fp-bento' in h and 'class="fb-ring"' in h, "tuiles avec anneau")
check("Avancement validé" in h and "à valider" in h, "les trois réponses restent")
with A.app.test_request_context():
    lv = A.app.jinja_env.globals["live_of"](s.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone())
check(lv and lv["strip"][-1]["id"] > lv["strip"][0]["id"], "frise de la plus ancienne à la plus récente")
s.execute("UPDATE proofs SET created_at = ? WHERE id = ?", (A.now_iso(), lv["strip"][-1]["id"])); s.commit()
h = owner.get(f"/chantiers/{pid}").get_data(as_text=True)
check("lv-on" in h and "En direct" in h, "« En direct » quand la dernière photo a moins de 24 h")
js = open(os.path.join(BASE, "static", "parcours.js"), encoding="utf-8").read()
check(".lv-strip" in js and "pointermove" in js, "on parcourt la frise du doigt")

# 2. Étape plein écran
dec = s.execute("SELECT id FROM steps WHERE project_id = ? AND status = 'declare' LIMIT 1", (pid,)).fetchone()[0]
h = owner.get(f"/chantiers/{pid}/etapes/{dec}").get_data(as_text=True)
check('class="st-imm"' in h and "top-photo st-imm-page" in h, "photo de l'étape en plein écran")
check('<h1 id="st-h1">' in h, "titre de l'étape sur la photo")
check('class="st-pins"' in h and "Sur la parcelle" in h, "preuves posées sur la photo")
check(h.count("view-transition-name:step-") == 1, "une seule photo partagée avec la frise")
check(h.index('id="decision"') < h.index("Avancement de l") if "Avancement de l" in h else True, "la décision vient juste sous la photo")
check('data-slide=' in h, "on paie en faisant glisser")
h2 = chef.get(f"/chantiers/{pid}/etapes/{dec}").get_data(as_text=True)
check('class="st-imm"' not in h2 and "<h1>" in h2, "le chef garde sa page de travail")
with A.app.test_request_context():
    pr = s.execute("SELECT id FROM proofs WHERE step_id = ? AND ok = 1 ORDER BY id DESC LIMIT 1", (dec,)).fetchone()[0]
    pins = A.app.jinja_env.globals["photo_pins"](pr)
check(pins and all("t" in x for x in pins), "pastilles de preuve calculées")
with A.app.test_request_context():
    check(A.app.jinja_env.globals["photo_pins"](999999) == [], "photo inconnue : aucune pastille")

# 3. Ma journée du chef
h = chef.get("/").get_data(as_text=True)
check("greet-chef" in h and "Koffi" in h, "bonjour au chef")
check('class="today-voice"' in h and "#dicter" in h, "journal à dicter")
check('class="today-nums"' in h and "photos aujourd" in h, "chiffres du jour")
check("today-shot" in h and "today-ghost" in h, "la prochaine photo sur fond de la dernière prise")
h = chef.get(f"/chantiers/{pid}/journal").get_data(as_text=True)
check("#dicter" in h, "le journal ouvre la dictée")
h = owner.get("/").get_data(as_text=True)
check("today-voice" not in h, "le propriétaire n'a pas l'écran du chef")
print(f"\n{ok} vérifications OK")
