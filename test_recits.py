"""La semaine en story, le film du chantier, la photo automatique du chef.
Lancement : python3 test_recits.py
"""
import os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_recits_")
import app as A
import recits as R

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
other = s.execute("SELECT id FROM projects WHERE id != ? AND owner_id != (SELECT owner_id FROM projects WHERE id = ?) LIMIT 1", (pid, pid)).fetchone()

# 1. La story
with A.app.test_request_context():
    A.g.lang = "fr"
    p = A.get_db().execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    sl = R.story(p)
check(len(sl) >= 3, f"{len(sl)} jours dans la story")
check(any("Coulage de la dalle basse" in x["title"] for x in sl), "le texte du journal devient le titre du jour")
check(any(x["title"].startswith("Chantier arrêté") for x in sl), "un jour d'arrêt est dit clairement")
nophoto = [x for x in sl if not x["photo"]]
check(all(x["old_photo"] and x["old_date"] for x in nophoto), "sans photo ce jour-là : la dernière photo d'avant, floutée et datée")
check(all(any(c in ("Soleil", "Nuageux", "Pluie", "Forte pluie") for c in x["chips"]) for x in sl if x["weather"]), "la météo du jour en pastille")
h = owner.get(f"/chantiers/{pid}/semaine").get_data(as_text=True)
check(h.count('<section class="sty-sl') == len(sl) + 1 and "sty-end" in h and "Voir les photos et valider" in h, "un écran par jour, puis la décision qui attend")
check("recits.js" in h and 'class="sty-bars"' in h, "barres de progression et défilement")
h = chef.get(f"/chantiers/{pid}/semaine").get_data(as_text=True)
check("sty-end" not in h, "pas de décision de paiement dans la story du chef")
if other:
    check(owner.get(f"/chantiers/{other[0]}/semaine").status_code in (403, 404), "la story d'un autre chantier reste fermée")

# 2. Le film
with A.app.test_request_context():
    A.g.lang = "fr"
    fm = R.film(p)
check(fm["same"] and len(fm["frames"]) >= 3, "le film suit la même prise, d'étape en étape")
check([m["step"] for m in fm["marks"]][:2] == ["Fondations", "Soubassement"], "repères d'étapes sous le curseur")
h = owner.get(f"/chantiers/{pid}/film").get_data(as_text=True)
check('id="fm-range"' in h and 'id="fm-make"' in h and "data-frames=" in h, "curseur, lecture et création du film")
check("ni montant ni document" in h, "le film ne montre ni montant ni document")
js = open(os.path.join(BASE, "static", "recits.js"), encoding="utf-8").read()
check("MediaRecorder" in js and "video/mp4" in js and "navigator.share" in js, "assemblé dans le téléphone, en MP4 si possible, partagé directement")

# 3. Entrées depuis l'accueil et le terrain
h = owner.get(f"/chantiers/{pid}").get_data(as_text=True)
check(f"/chantiers/{pid}/semaine" in h and f"/chantiers/{pid}/film" in h, "la semaine et le film en tête des étapes")
h = owner.get(f"/chantiers/{pid}?onglet=preuves").get_data(as_text=True)
check(f"/chantiers/{pid}/film" in h, "le film depuis le plan du terrain")

# 4. Photo automatique du chef
h = chef.get(f"/chantiers/{pid}").get_data(as_text=True)
check('id="cam-checks"' in h and 'id="cam-auto"' in h and 'id="cam-level"' in h, "voyants, niveau et bouton Auto dans la caméra")
g = open(os.path.join(BASE, "static", "guide.js"), encoding="utf-8").read()
check("up === true" in g and "openedAt > 1000" in g, "jamais de photo automatique sans capteur d'inclinaison ni dans la première seconde")
check("1500" in g and "cam-snap" in g, "déclenchée après 1,5 s de voyants verts, par le même bouton")

print(f"\n{ok} vérifications OK")
