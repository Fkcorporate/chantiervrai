"""Travaux en parallèle et photos du chef : plusieurs étapes en cours, photo rattachée à une étape ou une sous-étape,
photo du jour sans étape (journal), contrôles de lieu et de doublon, réception bloquée tant que tout n'est pas fini.
Lancement : CV_SYNC=1 python3 test_parallele.py
"""
import io, os, random, re, sys, tempfile
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = os.environ.get("CV_TEST_DIR") or tempfile.mkdtemp(prefix="cv_test_")

import app as A
import parallele as PAR
from PIL import Image, ImageDraw, ImageFilter

A.app.config["TESTING"] = True
own, chef, other = A.app.test_client(), A.app.test_client(), A.app.test_client()
SITE = (5.3521, -3.8892)
ok = 0


def check(cond, msg):
    global ok
    assert cond, msg
    ok += 1
    print("  ✓", msg)


def tok(c, url="/"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


def post(c, url, data, page="/", files=False):
    data = dict(data); data["csrf"] = tok(c, page)
    return c.post(url, data=data, follow_redirects=True, content_type="multipart/form-data" if files else None)


def scene(seed):
    rnd = random.Random(seed)
    im = Image.new("RGB", (1000, 750), (rnd.randint(120, 200),) * 3)
    d = ImageDraw.Draw(im)
    for _ in range(60):
        x, y = rnd.randint(0, 900), rnd.randint(0, 650)
        d.rectangle([x, y, x + rnd.randint(30, 300), y + rnd.randint(30, 220)], fill=tuple(rnd.randint(0, 255) for _ in range(3)))
    return im.filter(ImageFilter.GaussianBlur(3))


def jpg(seed, lat=SITE[0], lng=SITE[1]):
    ex = Image.Exif()
    dms = lambda x: (float(int(abs(x))), float(int((abs(x) % 1) * 60)), round(((abs(x) % 1) * 60 % 1) * 60, 4))
    ex[0x8825] = {1: "N" if lat >= 0 else "S", 2: dms(lat), 3: "E" if lng >= 0 else "W", 4: dms(lng)}
    ex.get_ifd(0x8769)[0x9003] = datetime.now(timezone.utc).strftime("%Y:%m:%d %H:%M:%S")
    b = io.BytesIO(); scene(seed).save(b, "JPEG", quality=90, exif=ex.tobytes()); return b.getvalue()


def up(raw, **extra):
    d = dict(tz_offset="0", note="test", photo=(io.BytesIO(raw), "p.jpg")); d.update(extra)
    return post(chef, f"/chantiers/{pid}/preuves", d, f"/chantiers/{pid}", files=True).get_data(as_text=True)


db = lambda: A.connect()

for c, role, email in [(own, "proprio", "po@x.ci"), (chef, "chef", "ch@x.ci"), (other, "proprio", "zz@x.ci")]:
    post(c, "/inscription", dict(terms="1", role=role, name=email[:2].upper(), email=email, password="Bingerville-2026",
                                 phone="0700000000"), "/inscription")
data = dict(name="Maison parallèle", address="Bingerville", lat=str(SITE[0]), lng=str(SITE[1]), radius="100",
            start_date=(datetime.now().date() - timedelta(days=20)).isoformat(), pay_mode="suivi", kind="prive")
plan = A.default_plan()
for i, row in enumerate(plan):
    data[f"step_name_{i}"], data[f"step_amount_{i}"], data[f"step_days_{i}"] = row[0], str(row[1] or 1000000), str(row[2])
r = own.post("/chantiers/nouveau", data={**data, "csrf": tok(own, "/chantiers/nouveau")})
pid = int(r.headers["Location"].rstrip("/").split("/")[-1])
code = re.search(r'class="code">(\w+)<', own.get(f"/chantiers/{pid}").get_data(as_text=True)).group(1)
post(chef, "/rejoindre", dict(code=code))
steps = db().execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (pid,)).fetchall()
first = steps[0]

print("Ce que montre la photo")
h = chef.get(f"/chantiers/{pid}").get_data(as_text=True)
check('name="target"' in h and f'value="{first["id"]}"' in h, "le chef choisit l'étape de la photo, l'étape en cours est proposée")
check('value="journal"' in h and "Photo du jour" in h, "le chef peut envoyer une photo du jour, sans étape")
sub = db().execute("SELECT * FROM substeps WHERE step_id = ? ORDER BY position", (first["id"],)).fetchall()
check(sub and f'value="{first["id"]}:{sub[0]["id"]}"' in h, "les sous-étapes de l'étape en cours sont proposées")

print("Démarrer une étape en parallèle")
rec = [s for s in steps if PAR.fam_of(s) == "rec"]
check(rec, "le plan détaillé a une famille Réception")
h = post(own, f"/chantiers/{pid}/etapes/demarrer", dict(step_id=rec[0]["id"]), f"/chantiers/{pid}?onglet=etapes").get_data(as_text=True)
check(db().execute("SELECT status FROM steps WHERE id = ?", (rec[0]["id"],)).fetchone()[0] == "attente"
      and "La réception démarre quand" in h, "la réception ne démarre pas tant que les travaux ne sont pas finis")
go_later = [s for s in steps if s["status"] == "attente" and PAR.fam_of(s) == "go"]
h = post(own, f"/chantiers/{pid}/etapes/demarrer", dict(step_id=go_later[1]["id"]), f"/chantiers/{pid}?onglet=etapes").get_data(as_text=True)
check(db().execute("SELECT status FROM steps WHERE id = ?", (go_later[1]["id"],)).fetchone()[0] == "attente" and "doit d" in h,
      "le gros œuvre reste dans l'ordre : pas d'étape de structure avant la précédente")
par = next(s for s in steps if s["status"] == "attente" and PAR.fam_of(s) == "so")
h = own.get(f"/chantiers/{pid}?onglet=etapes").get_data(as_text=True)
check("En ce moment" in h and f'<option value="{par["id"]}">' in h, "le propriétaire voit « En ce moment » et peut démarrer une étape en parallèle")
check(f'<option value="{rec[0]["id"]}">' not in h, "la réception n'est pas proposée au démarrage")
post(chef, f"/chantiers/{pid}/etapes/demarrer", dict(step_id=par["id"]), f"/chantiers/{pid}")
check(db().execute("SELECT status FROM steps WHERE id = ?", (par["id"],)).fetchone()[0] == "en_cours", "le chef démarre une étape du second œuvre en parallèle")
check(db().execute("SELECT COUNT(*) FROM notifications WHERE title LIKE '%Étape démarrée%'").fetchone()[0] >= 1, "le propriétaire est prévenu")
check(db().execute("SELECT status FROM steps WHERE id = ?", (first["id"],)).fetchone()[0] == "en_cours", "la première étape reste en cours")
h = chef.get(f"/chantiers/{pid}").get_data(as_text=True)
check("En ce moment" in h and par["name"] in h and f'value="{par["id"]}"' in h, "le chef voit les deux étapes ouvertes et peut viser la seconde")
r = other.post(f"/chantiers/{pid}/etapes/demarrer", data=dict(step_id=steps[3]["id"], csrf=tok(other)))
check(r.status_code in (403, 404), "un inconnu ne peut pas démarrer d'étape")

print("Photo rattachée à une étape ou une sous-étape")
up(jpg(1), target=str(par["id"]))
pr = db().execute("SELECT * FROM proofs ORDER BY id DESC LIMIT 1").fetchone()
check(pr["step_id"] == par["id"] and pr["ok"] == 1, "la preuve va à l'étape choisie (pas seulement à la première)")
up(jpg(2), target=f"{first['id']}:{sub[0]['id']}")
pr = db().execute("SELECT * FROM proofs ORDER BY id DESC LIMIT 1").fetchone()
check(pr["step_id"] == first["id"] and pr["substep_id"] == sub[0]["id"], "la preuve est rattachée à la sous-étape")
h = own.get(f"/chantiers/{pid}?onglet=preuves").get_data(as_text=True)
check("↳ " + sub[0]["name"] in h, "le propriétaire voit la sous-étape sous la photo")
up(jpg(3), target=f"{par['id']}:{sub[0]['id']}")
pr = db().execute("SELECT * FROM proofs ORDER BY id DESC LIMIT 1").fetchone()
check(pr["step_id"] == par["id"] and not pr["substep_id"], "une sous-étape d'une autre étape est ignorée")
up(jpg(4))
check(db().execute("SELECT step_id FROM proofs ORDER BY id DESC LIMIT 1").fetchone()[0] == first["id"], "sans choix, la photo va à la première étape en cours")

print("Déclarer l'étape parallèle")
post(chef, f"/chantiers/{pid}/etapes/{par['id']}/declarer", {}, f"/chantiers/{pid}")
check(db().execute("SELECT status FROM steps WHERE id = ?", (par["id"],)).fetchone()[0] == "declare", "le chef déclare l'étape parallèle terminée")
h = up(jpg(5), target=str(par["id"]))
check("plus en cours : choisissez" in h, "plus de preuve sur une étape déclarée : le chef est invité à en choisir une autre")
post(own, f"/chantiers/{pid}/etapes/{par['id']}/valider", {}, f"/chantiers/{pid}?onglet=etapes")
check(db().execute("SELECT status FROM steps WHERE id = ?", (first["id"],)).fetchone()[0] == "en_cours",
      "valider l'étape parallèle ne touche pas à l'étape en cours")

print("Photo du jour")
n0 = db().execute("SELECT COUNT(*) FROM proofs").fetchone()[0]
raw6 = jpg(6)
h = up(raw6, target="journal", jtag="probleme", note="Fuite d'eau chez le voisin")
j = db().execute("SELECT * FROM journal_photos ORDER BY id DESC LIMIT 1").fetchone()
check(j and j["ok"] == 1 and j["tag"] == "probleme" and j["note"] == "Fuite d'eau chez le voisin", "la photo du jour est enregistrée au journal")
check(db().execute("SELECT COUNT(*) FROM proofs").fetchone()[0] == n0, "elle ne compte pas comme preuve d'étape")
check("ne compte pas pour valider" in h, "le chef sait qu'elle ne valide rien")
check(db().execute("SELECT COUNT(*) FROM notifications WHERE title LIKE '%Problème signalé sur le chantier%'").fetchone()[0] >= 1,
      "un problème en photo prévient le propriétaire")
h = own.get(f"/chantiers/{pid}/journal").get_data(as_text=True)
check("Photos du jour" in h and f"/journal/photos/{j['id']}/vignette" in h and "Problème" in h, "le journal montre la photo au propriétaire")
h = own.get(f"/chantiers/{pid}?onglet=preuves").get_data(as_text=True)
check(f"/journal/photos/{j['id']}" in h, "l'onglet Preuves du propriétaire montre les photos du jour")
check(own.get(f"/chantiers/{pid}/journal/photos/{j['id']}").status_code == 200
      and own.get(f"/chantiers/{pid}/journal/photos/{j['id']}/vignette").status_code == 200, "le propriétaire ouvre la photo")
check(other.get(f"/chantiers/{pid}/journal/photos/{j['id']}").status_code in (403, 404), "un inconnu ne voit pas la photo")
up(raw6, target="journal", jtag="ensemble")
check(db().execute("SELECT ok FROM journal_photos ORDER BY id DESC LIMIT 1").fetchone()[0] == 0, "la même photo envoyée deux fois est refusée")
up(jpg(1), target="journal", jtag="ensemble")
check(db().execute("SELECT ok FROM journal_photos ORDER BY id DESC LIMIT 1").fetchone()[0] == 0, "une photo déjà envoyée comme preuve est refusée")
up(jpg(7, lat=5.40, lng=-3.95), target="journal", jtag="livraison")
check(db().execute("SELECT ok FROM journal_photos ORDER BY id DESC LIMIT 1").fetchone()[0] == 0, "une photo prise loin du chantier est refusée")
h = chef.get(f"/chantiers/{pid}?onglet=preuves").get_data(as_text=True)
check("Photos du jour" in h, "le chef retrouve ses photos du jour")

print("\n%s vérifications : travaux en parallèle et photos OK" % ok)
