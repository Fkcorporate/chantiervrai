"""Boutons animés et gestes : entourer un défaut, double toucher, jour après jour, maintenir pour déclarer, case animée.
Lancement : python3 test_gestes.py
"""
import io, json, html, os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_gestes_")
import app as A
from PIL import Image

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


def tok(c, url="/"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


own, chef = login("aminata@demo.fondarox.ci"), login("koffi@demo.fondarox.ci")
pr = s.execute("SELECT pr.* FROM proofs pr JOIN steps st ON st.id = pr.step_id WHERE pr.project_id = 1 AND pr.ok = 1 "
               "AND st.status NOT IN ('paye', 'versement') ORDER BY pr.id DESC LIMIT 1").fetchone()
s.execute("UPDATE proofs SET created_at = ?, contested_at = NULL, owner_ok_at = NULL WHERE id = ?", (A.now_iso(), pr["id"])); s.commit()
st = s.execute("SELECT * FROM steps WHERE id = ?", (pr["step_id"],)).fetchone()
page = f"/chantiers/1/etapes/{st['id']}"

# 1. la fiche de la photo dans la visionneuse
h = own.get(page).get_data(as_text=True)
trust = [json.loads(html.unescape(x)) for x in re.findall(r"data-trust='([^']*)'", h)]
mine = next((t for t in trust if str(t.get("ok_url", "")).endswith(f"/decider/photo/{pr['id']}/ok")), None)
check(mine and mine.get("mark_to", "").endswith(f"/preuves/{pr['id']}/annoter"), "propriétaire : la visionneuse peut approuver (double toucher) et entourer un défaut")
hc = chef.get(page).get_data(as_text=True)
check("/annoter" not in hc and "/decider/photo/" not in hc, "chef : ni approbation ni dessin à sa place")
# 2. double toucher = approuver
t = tok(own, page)
check(own.post(f"/decider/photo/{pr['id']}/ok", data={"csrf": t}).status_code == 200, "double toucher : photo approuvée")
h = own.get(page).get_data(as_text=True)
check('"okd": true' in html.unescape(h), "la visionneuse sait qu'elle est déjà approuvée")
own.post(f"/decider/photo/{pr['id']}/annuler", data={"csrf": t})
# 3. entourer le défaut
buf = io.BytesIO(); Image.new("RGB", (800, 600), (200, 80, 60)).save(buf, "JPEG"); buf.seek(0)
r = own.post(f"/preuves/{pr['id']}/annoter", data={"csrf": t, "note": "Fer apparent ici", "image": (buf, "defaut.jpg")}, content_type="multipart/form-data")
j = r.get_json()
check(r.status_code == 200 and j["ok"] and "/annotations/" in j["mark"], "défaut entouré : image gardée")
row = s.execute("SELECT contested_at, contest_reason FROM proofs WHERE id = ?", (pr["id"],)).fetchone()
check(row["contested_at"] and "Fer apparent ici" in row["contest_reason"], "la photo est contestée avec le mot du propriétaire")
check(s.execute("SELECT COUNT(*) FROM notifications n JOIN projects p ON p.chef_id = n.user_id WHERE p.id = 1 AND n.title LIKE '%Défaut signalé%'").fetchone()[0],
      "le chef est prévenu")
check(chef.get(j["mark"]).status_code == 200 and chef.get(j["mark"]).mimetype.startswith("image/"), "le chef voit l'image annotée")
check(A.app.test_client().get(j["mark"]).status_code in (302, 401, 403), "image protégée hors du chantier")
ho = html.unescape(own.get(page).get_data(as_text=True))
check('"mark": "/annotations/' in ho and '"mark_to"' not in ho.split(f'/photos/{pr["id"]}')[1][:400], "visionneuse : « Voir le défaut entouré », plus de second dessin")
buf = io.BytesIO(); Image.new("RGB", (80, 60)).save(buf, "JPEG"); buf.seek(0)
r = own.post(f"/preuves/{pr['id']}/annoter", data={"csrf": t, "image": (buf, "d.jpg")}, content_type="multipart/form-data")
check(r.status_code == 409, "pas deux contestations de la même photo")
check(chef.post(f"/preuves/{pr['id']}/annoter", data={"csrf": tok(chef)}).status_code in (403, 404), "le chef ne peut pas annoter")
# 4. jour après jour
d = own.get("/chantiers/1/jour-apres-jour").get_data(as_text=True)
fr = json.loads(html.unescape(re.search(r"data-frames='([^']*)'", d).group(1)))
n = s.execute("SELECT COUNT(*) FROM proofs WHERE project_id = 1 AND ok = 1 AND (kind IS NULL OR kind = 'photo')").fetchone()[0]
check(len(fr) == n and 'id="tl5-r"' in d and 'type="range"' in d, f"jour après jour : {n} photos dans l'ordre, une frise à glisser")
check(all(fr[i]["day"] <= fr[i + 1]["day"] for i in range(len(fr) - 1) if fr[i]["day"] and fr[i + 1]["day"]), "du plus ancien au plus récent")
d2 = own.get(f"/chantiers/1/jour-apres-jour?etape={st['id']}").get_data(as_text=True)
check(len(json.loads(html.unescape(re.search(r"data-frames='([^']*)'", d2).group(1)))) <= len(fr), "filtre par étape")
check("jour-apres-jour" in own.get("/chantiers/1?onglet=preuves").get_data(as_text=True), "accessible depuis les preuves")
check(chef.get("/chantiers/1/jour-apres-jour").status_code == 200, "le chef aussi")
# 5. boutons animés
check('data-hold="1000"' in chef.get(page).get_data(as_text=True) or st["status"] != "en_cours", "maintenir pour déclarer l'étape terminée (chef)")
ui = open(os.path.join(BASE, "static", "ui.js"), encoding="utf-8").read()
check("button[data-hold]" in ui and "morphing" in ui and "sp-conf" in ui and "ptr-brick" in ui,
      "maintenir, bouton qui se transforme, paillettes du paiement, tirer pour actualiser")
lb = open(os.path.join(BASE, "static", "lightbox.js"), encoding="utf-8").read()
check("function dbl" in lb and "function startMark" in lb and "lb-sheet" in lb, "visionneuse : double toucher, entourer, fiche en glissant vers le haut")
dj = open(os.path.join(BASE, "static", "decider.js"), encoding="utf-8").read()
check("stamp-ok" in dj, "pile : le tampon « C'est bon » se pose avant l'envol")
m3 = open(os.path.join(BASE, "static", "maison3d.js"), encoding="utf-8").read()
check("deviceorientation" in m3 and "requestPermission" in m3, "3D : relief en penchant le téléphone")
g = s.execute("SELECT day FROM daily_goals WHERE project_id = 1 AND closed_at IS NULL LIMIT 1").fetchone()
if g:
    dg = chef.get(f"/chantiers/1/objectifs?jour={g['day']}").get_data(as_text=True)
    check('id="og-live"' in dg and "og-ck" in dg, "objectifs du jour : compteur vivant et coche tracée")
# 6. image du projet envoyée en PDF (vue de l'architecte)
from reportlab.pdfgen import canvas as rl
pb = io.BytesIO(); cv = rl.Canvas(pb, pagesize=(600, 400)); cv.setFillColorRGB(.8, .5, .3); cv.rect(50, 50, 500, 300, fill=1); cv.save(); pb.seek(0)
r = own.post("/chantiers/1/image-projet", data={"csrf": tok(own, "/chantiers/1"), "image": (pb, "vue-architecte.pdf")}, content_type="multipart/form-data")
gi = s.execute("SELECT goal_image FROM projects WHERE id = 1").fetchone()[0]
check(r.status_code in (302, 303) and gi and gi.lower().endswith((".jpg", ".jpeg", ".png", ".webp")), "image du projet en PDF : la première page devient l'image")
check(own.get("/chantiers/1/image-projet/fichier").mimetype.startswith("image/"), "et s'affiche comme une image")
r = own.post("/chantiers/1/image-projet", data={"csrf": tok(own, "/chantiers/1"), "image": (io.BytesIO(b"%PDF-1.4 abime"), "x.pdf")}, content_type="multipart/form-data", follow_redirects=True)
check("ne se lit pas" in r.get_data(as_text=True), "un PDF abîmé est refusé avec un message clair")
# 7. 3D : vue par niveau
h3 = own.get("/chantiers/1").get_data(as_text=True)
check('data-floor="-1"' in h3 and "Toute la maison" in h3 and "Fondations" in h3, "3D : Toute la maison, étages, RDC, Fondations")
print(f"\n{ok} vérifications OK")
