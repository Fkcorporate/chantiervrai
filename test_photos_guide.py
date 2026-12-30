"""Photos guidées : prises attendues par étape, repère dans la caméra, revue en un geste, visionneuse du propriétaire.
Lancement : python3 test_photos_guide.py
"""
import os, re, sys, tempfile, html as H
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_shots_")
import app as A
import photos_guide as PG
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

# 1. Les prises attendues se déduisent du nom de l'étape
with A.app.test_request_context():
    A.g.lang = "fr"
    k = lambda n: [x[0] for x in PG.shots_of_name(n)]
    check(k("Élévation des murs") == ["ensemble", "angle", "ouvertures"], "murs : façade, angle, ouvertures")
    check(k("Dalle basse") == ["ensemble", "ferraillage", "beton"], "dalle : vue d'ensemble, ferraillage, béton")
    check(k("Fondations") == ["ensemble", "ferraillage", "beton"], "fondations")
    check(k("Toiture") == ["ensemble", "structure", "couverture"], "toiture")
    check(k("Étape au nom libre") == ["ensemble", "detail"], "nom libre : vue d'ensemble et détail")

# 2. Le chef : liste des photos attendues, caméra sur la prise suivante, repère, revue en un geste
h = H.unescape(chef.get("/chantiers/1").get_data(as_text=True))
check('id="shots"' in h and "Photos attendues" in h and "Façade avant" in h, "chef : liste « Photos attendues » de l'étape en cours")
check('data-kind="shot"' in h and 'data-v="ensemble"' in h and 'id="f-shot" value="ensemble"' in h, "caméra : les prises en choix, la première à faire présélectionnée")
check('data-ghosts=' in h and '"k": "last"' in h, "caméra : repères disponibles (dernière photo, image du projet)")
check('id="cap-review"' in h and 'id="retake"' in h and "Préciser (facultatif)" in h, "revue en un geste : Reprendre, Envoyer, précisions repliées")
check('class="shoot-big" data-shoot="ensemble"' in h and "Prochaine :" in h, "gros bouton Photo : ouvre directement la prochaine prise")
check(h.count('id="photo"') == 1, "un seul élément id=photo (le champ fichier)")

# 3. La prise choisie est enregistrée avec la preuve
cur = s.execute("SELECT * FROM steps WHERE project_id = 1 AND status = 'en_cours' ORDER BY position LIMIT 1").fetchone()
me = s.execute("SELECT id FROM users WHERE email = 'koffi@demo.fondarox.ci'").fetchone()[0]


def fake(project_id):
    db = A.get_db()
    db.execute("INSERT INTO proofs (project_id, step_id, user_id, filename, sha256, created_at, ok, kind) VALUES (?,?,?,?,?,?,1,'photo')",
               (project_id, cur["id"], me, "x.jpg", "h" + str(datetime.now().timestamp()), datetime.now(timezone.utc).isoformat()))
    db.commit()
    return redirect("/chantiers/%d" % project_id)


real = A.app.view_functions["upload_proof"]
A.app.view_functions["upload_proof"] = A.login_required(PG._wrap_upload(fake))
chef.post("/chantiers/1/preuves", data={"csrf": tok(chef), "shot": "angle"})
check(s.execute("SELECT shot FROM proofs ORDER BY id DESC LIMIT 1").fetchone()[0] == "angle", "la prise « angle » est notée sur la preuve")
chef.post("/chantiers/1/preuves", data={"csrf": tok(chef), "shot": "x'; DROP"})
check(s.execute("SELECT shot FROM proofs ORDER BY id DESC LIMIT 1").fetchone()[0] is None, "une prise invalide est ignorée")
A.app.view_functions["upload_proof"] = real
with A.app.test_request_context():
    A.g.lang = "fr"
    sh = PG.shots_for(s.execute("SELECT * FROM steps WHERE id = ?", (cur["id"],)).fetchone())
check(sh["done"] >= 1 and any(i["k"] == "angle" and i["done"] and i["thumb"] for i in sh["items"]), "la prise se coche, avec sa vignette")
check(sh["next"] != "angle", "la prochaine prise passe à la suivante")
h = H.unescape(chef.get("/chantiers/1").get_data(as_text=True))
check(re.search(r'data-v="angle" data-hint="[^"]+" data-ghost="/photos/\d+"', h) is not None, "repère « même prise, la dernière fois » pour la prise déjà faite")

# 4. Le propriétaire : photos en grand, prises attendues au moment de valider
dec = s.execute("SELECT id FROM steps WHERE project_id = 1 AND status = 'declare' ORDER BY position LIMIT 1").fetchone()[0]
h = H.unescape(owner.get(f"/chantiers/1/etapes/{dec}").get_data(as_text=True))
check('data-lb="step"' in h and "lightbox.js" in h and "Touchez une photo pour la voir en grand" in h, "visionneuse plein écran des preuves")
check('data-goal="' not in h and 'id="lb-t"' in h, "dalle : la visionneuse compare à la prise précédente, pas à la maison finie (avant les murs)")
check("Photos attendues" in h and "dec-exp" in h, "prises attendues affichées dans la décision")
check(re.search(r'data-meta="[^"]*du point GPS', h) is not None, "date et distance au point GPS sous chaque photo")

print(f"\n{ok} vérifications : photos guidées")
