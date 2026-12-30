"""Parcours du chantier : terrain vu du ciel, preuve en grand, photo guidée, précision du GPS.
Lancement : python3 test_parcours.py
"""
import os, re, sys, tempfile, json
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_parcours_")
import app as A
import parcours as PC
from flask import redirect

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
p = s.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
dec = s.execute("SELECT id FROM steps WHERE project_id = ? AND status = 'declare' LIMIT 1", (pid,)).fetchone()[0]

# 1. Géométrie
check(abs(PC.bearing(0, 0, 1, 0) - 0) < 0.5 and abs(PC.bearing(0, 0, 0, 1) - 90) < 0.5, "cap : nord = 0°, est = 90°")
check(PC._side(10) == "n" and PC._side(100) == "e" and PC._side(190) == "s" and PC._side(280) == "o", "côtés de la maison")
sq = [(-10, -10), (10, -10), (10, 10), (-10, 10)]
check(PC._inside(sq, 0, 0) and not PC._inside(sq, 20, 0), "point dans la parcelle")

# 2. Le terrain vu du ciel
with A.app.test_request_context():
    A.g.lang = "fr"
    t = PC.terrain(p)
check(t and t["poly"] and len(t["pins"]) >= 9, "plan : contour et points des photos")
check(t["focus"] == dec, "le plan s'ouvre sur l'étape à valider")
st3 = next(x for x in t["steps"] if x["id"] == dec)
check(st3["ok"] == 3 and st3["bad"] == 1, "3 photos vérifiées et 1 refusée pour la dalle basse")
check(set(st3["cov"]) == {"e", "s", "o"} and st3["miss"] == ["n"], "côtés couverts : est, sud, ouest ; il manque le nord")
bad = [q for q in t["pins"] if not q["ok"]][0]
check(bad["out"] and not bad["inside"] and bad["dist"] > 90, "la photo refusée est hors parcelle, à une centaine de mètres")
check(all(q["head"] is not None for q in t["pins"] if q["ok"]), "chaque photo vérifiée a sa direction")
with A.app.test_request_context():
    check(PC.cone(t["pins"][0]).startswith("M"), "cône de prise de vue")

h = owner.get(f"/chantiers/{pid}?onglet=preuves").get_data(as_text=True)
check('class="tz"' in h and h.count('class="tz-pin ') >= 9, "l'onglet Preuves du propriétaire montre le terrain")
check("3 côtés sur 4" in h or "3 côté(s) sur 4" in h, "le compas des côtés photographiés")
check("terrain/demander" in h, "le propriétaire peut demander le côté qui manque")
check("data-lapse" in h, "revoir le chantier en accéléré")
check('class="card tz-detail"' in h and 'id="pv-list"' in h, "l'ancienne liste détaillée reste, repliée")
h = chef.get(f"/chantiers/{pid}?onglet=preuves").get_data(as_text=True)
check('class="tz"' in h and "terrain/demander" not in h, "le chef voit le terrain, sans le bouton de demande")

# 2 bis. Fond satellite : Esri sans clé (Google si GOOGLE_MAPS_TILES_KEY est posée)
check(t["sat"] and 1 <= len(t["sat"]["tiles"]) <= 41 and "arcgisonline" in t["sat"]["tiles"][0]["href"], "fond satellite Esri sous le plan")
check(t["sat"]["z"] == 19, "niveau de détail le plus fin d'Esri pour une parcelle de maison")
x0, y0 = PC._tile_xy(5.35210, -3.88919, 19)
la, ln = PC._tile_ll(x0, y0, 19)
check(abs(la - 5.35210) < 1e-9 and abs(ln + 3.88919) < 1e-9, "tuiles : aller-retour position ↔ tuile exact")
h = owner.get(f"/chantiers/{pid}?onglet=preuves").get_data(as_text=True)
check('<g class="tz-sat"><image href="https://server.arcgisonline.com/' in h and "Esri, Maxar" in h, "le plan affiche les tuiles et le crédit")

# 3. Demander le côté qui manque
before = s.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] if s.execute("SELECT name FROM sqlite_master WHERE name='notifications'").fetchone() else None
r = owner.post(f"/chantiers/{pid}/terrain/demander", data=dict(csrf=tok(owner), step_id=dec, side="n"))
check(r.status_code == 302 and "terrain" in r.headers["Location"], "demande envoyée")
s = A.connect()
check(s.execute("SELECT COUNT(*) FROM activity WHERE project_id = ? AND text LIKE '%nord%'", (pid,)).fetchone()[0] >= 1,
      "la demande est notée dans le fil du chantier")
check(owner.post(f"/chantiers/{pid}/terrain/demander", data=dict(csrf=tok(owner), step_id=dec, side="x")).status_code == 400, "côté invalide refusé")
check(chef.post(f"/chantiers/{pid}/terrain/demander", data=dict(csrf=tok(chef), step_id=dec, side="n")).status_code == 403, "le chef ne peut pas demander")

# 4. La preuve en grand
pr9 = s.execute("SELECT id FROM proofs WHERE step_id = ? AND ok = 1 AND shot = 'beton'", (dec,)).fetchone()[0]
with A.app.test_request_context():
    A.g.lang = "fr"
    tr = json.loads(PC.trust(pr9))
check(tr["in"] and tr["acc"] == 5 and tr["app"] and tr["map"]["poly"], "preuves de lieu : dans la parcelle, GPS à 5 m, caméra Fondarox, mini-plan")
check(tr.get("prev"), "la photo d'avant au même angle est proposée")
h = owner.get(f"/chantiers/{pid}/etapes/{dec}").get_data(as_text=True)
check("data-trust=" in h and 'data-validate="#dec-go"' in h, "la visionneuse de l'étape a les preuves et le bouton Valider")

# 5. Accueil du propriétaire
h = owner.get(f"/chantiers/{pid}").get_data(as_text=True)
check('class="pc-stories"' in h and h.count('class="pc-sc st-') == 6, "les 6 étapes en vignettes")
check('class="pc-dec"' in h and ("Vérifiez et payez" in h or "a déclaré" in h), "la décision en une phrase")
check('class="pc-range"' not in h, "dernière photo sur la dalle : pas encore de comparaison avec la maison finie (seulement à partir des murs)")

# 6. Photo guidée côté chef
h = chef.get(f"/chantiers/{pid}").get_data(as_text=True)
check('id="cam-guide"' in h and "data-site=" in h and "guide.js" in h, "la caméra du chef a le guidage")
check("data-target=" in h, "la dernière position de la même prise sert de repère")
check('name="heading"' in h, "la direction de prise part avec la photo")

# 7. GPS trop imprécis : refusé
m = {"lat": None, "lng": None}
with A.app.test_request_context():
    A.g.lang = "fr"
    ref, _d = A.check_place(p, m, {"lat": str(p["lat"]), "lng": str(p["lng"]), "acc": "120"})
    check(any("imprécise" in str(x) or "impr" in A.I18N.render(x, "fr") for x in ref), "précision de 120 m : photo refusée")
    ref, _d = A.check_place(p, m, {"lat": str(p["lat"]), "lng": str(p["lng"]), "acc": "8"})
    check(not any("imprécise" in str(x) or "impr" in A.I18N.render(x, "fr") for x in ref), "précision de 8 m : acceptée")

# 8. Direction de prise enregistrée
cur = s.execute("SELECT * FROM steps WHERE project_id = ? AND status = 'en_cours' LIMIT 1", (pid,)).fetchone()
me = s.execute("SELECT id FROM users WHERE email = 'koffi@demo.fondarox.ci'").fetchone()[0]


def fake(project_id):
    db = A.get_db()
    db.execute("INSERT INTO proofs (project_id, step_id, user_id, filename, sha256, created_at, ok, kind) VALUES (?,?,?,?,?,?,1,'photo')",
               (project_id, cur["id"], me, "x.jpg", "h" + str(datetime.now().timestamp()), datetime.now(timezone.utc).isoformat()))
    db.commit()
    return redirect("/chantiers/%d" % project_id)


real = A.app.view_functions["upload_proof"]
A.app.view_functions["upload_proof"] = A.login_required(PC._wrap_upload(fake))
chef.post(f"/chantiers/{pid}/preuves", data={"csrf": tok(chef), "heading": "137.4"})
check(s.execute("SELECT heading FROM proofs ORDER BY id DESC LIMIT 1").fetchone()[0] == 137.4, "la direction 137° est notée")
chef.post(f"/chantiers/{pid}/preuves", data={"csrf": tok(chef), "heading": "999"})
check(s.execute("SELECT heading FROM proofs ORDER BY id DESC LIMIT 1").fetchone()[0] is None, "une direction impossible est ignorée")
A.app.view_functions["upload_proof"] = real

print(f"\n{ok} vérifications OK")
