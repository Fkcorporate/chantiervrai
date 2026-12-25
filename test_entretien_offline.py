"""Entretien routier sans réseau : déclaration d'intervention et signalement d'urgence gardés sur le téléphone puis envoyés
au retour du réseau, avec l'heure de la saisie sur place ; pages gardées pour chaque membre du réseau.
Lancement : python3 test_entretien_offline.py
"""
import html as H
import io, os, re, sys, tempfile, random
from datetime import date, datetime, timedelta, timezone
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["CV_INSTANCE"] = os.environ.get("CV_TEST_DIR") or tempfile.mkdtemp(prefix="cv_off_")
import app as A
import routes as R
import entretien as E
import entretien_marche as EM
from PIL import Image, ImageDraw, ImageFilter

A.app.config["TESTING"] = True
A.app.test_cli_runner().invoke(args=["demo"])
PW = "Demo-Chantier-2026"
s = A.connect()
ok = 0


def check(cond, msg):
    global ok
    assert cond, msg
    ok += 1
    print("  ✓", msg)


def web(email):
    c = A.app.test_client()
    pg = c.get("/connexion").get_data(as_text=True)
    c.post("/connexion", data={"email": email, "password": PW, "csrf": re.search(r'name="csrf" value="([^"]+)"', pg).group(1)})
    return c


def html(c, url):
    r = c.get(url)
    return r.status_code, H.unescape(r.get_data(as_text=True)).replace("\u202f", " ").replace("\u00a0", " ")


def act(c, cid, data, files=None):
    h = c.get(f"/reseau/marches/{cid}").get_data(as_text=True)
    tok = re.search(r'name="csrf" value="([^"]+)"', h).group(1)
    d_ = dict(data, csrf=tok)
    if files:
        for k, v in files:
            d_[k] = (v, "p.jpg")
        r = c.post(f"/reseau/marches/{cid}", data=d_, content_type="multipart/form-data", follow_redirects=True)
    else:
        r = c.post(f"/reseau/marches/{cid}", data=d_, follow_redirects=True)
    return r.status_code, H.unescape(r.get_data(as_text=True)).replace("\u202f", " ").replace("\u00a0", " ")


_seed = [500]


def jpeg(lat, lng):
    _seed[0] += 1
    r = random.Random(_seed[0])
    im = Image.new("RGB", (640, 480), (r.randint(110, 200),) * 3)
    dr = ImageDraw.Draw(im)
    for _i in range(50):
        x, y = r.randint(0, 600), r.randint(0, 440)
        dr.rectangle([x, y, x + r.randint(20, 220), y + r.randint(20, 160)], fill=tuple(r.randint(0, 255) for _j in range(3)))
    im = im.filter(ImageFilter.GaussianBlur(2))
    ex = im.getexif()
    dms = lambda v: (float(int(abs(v))), float(int(abs(v) % 1 * 60)), round(abs(v) % 1 * 60 % 1 * 60, 3))
    ex[0x8825] = {1: "N" if lat >= 0 else "S", 2: dms(lat), 3: "E" if lng >= 0 else "W", 4: dms(lng)}
    ex.get_ifd(0x8769)[0x9003] = datetime.now().strftime("%Y:%m:%d %H:%M:%S")
    b = io.BytesIO(); im.save(b, "JPEG", exif=ex, quality=88); b.seek(0)
    return b


one = lambda q, *a: s.execute(q, a).fetchone()
fig = lambda: EM.figures(s, one("SELECT * FROM road_contracts WHERE id = ?", cid))
notif = lambda title: one("SELECT COUNT(*) FROM notifications WHERE title LIKE ?", f"%{title}%")[0]

fund, kanga, batir, ctrl = (web(e + "@demo.fondarox.ci") for e in ("fonds.routier", "pme.kanga", "pme.batir", "controle.routier"))
sub = web("soustraitant.routier@demo.fondarox.ci")
prog = one("SELECT * FROM road_programs WHERE owner_id = (SELECT id FROM users WHERE email = 'fonds.routier@demo.fondarox.ci')")

import time
h = fund.get(f"/reseau/programmes/{prog['id']}").get_data(as_text=True)
tok = re.search(r'name="csrf" value="([^"]+)"', h).group(1)
fund.post(f"/reseau/programmes/{prog['id']}", data=dict(csrf=tok, action="contract", ref="ER-T-09", name="Marché brousse", kind="courant", region="Sud-Comoé",
                                                         pme="Kanga Travaux (démo)", control="Bureau de contrôle routier (démo)", amount="100000000",
                                                         os_date=(date.today() - timedelta(days=5)).isoformat(), duration="300", retention="5", advance="0", penalty="1",
                                                         bpu_type="1", pme_email="pme.kanga@demo.fondarox.ci", control_email="controle.routier@demo.fondarox.ci"))
cid = one("SELECT id FROM road_contracts WHERE ref = 'ER-T-09'")[0]
s.execute("INSERT INTO road_segments (program_id, contract_id, road_code, name, region, surface, pk_from, pk_to, lat_a, lng_a, lat_b, lng_b, created_at) "
          "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (prog["id"], cid, "T-9", "Piste C – D", "Sud-Comoé", "terre", 0, 10_000, 5.46, -3.20, 5.55, -3.26, A.now_iso()))
s.execute("UPDATE maint_bq SET qty = 1000 WHERE contract_id = ?", (cid,)); s.commit()
seg = one("SELECT * FROM road_segments WHERE contract_id = ?", cid)
mid = R.point_at(E.seg_axis(seg), R.axis_length(E.seg_axis(seg)) / 2)
bq = one("SELECT * FROM maint_bq WHERE contract_id = ? ORDER BY position LIMIT 1", cid)
ms = lambda hours: str(int((time.time() - hours * 3600) * 1000))

print("Heure de saisie sur place")
with A.app.test_request_context():
    ok_t = E.offline_time({"offline": "1", "queued_at": ms(3)})
    check(ok_t and abs((datetime.now(timezone.utc) - datetime.fromisoformat(ok_t)).total_seconds() - 3 * 3600) < 120, "l'heure de saisie est reprise telle quelle")
    check(E.offline_time({"offline": "1", "queued_at": ms(-2)}) is None, "une heure dans le futur est ignorée")
    check(E.offline_time({"offline": "1", "queued_at": ms(24 * 8)}) is None, "au-delà d'une semaine, l'envoi n'est plus accepté")
    check(E.offline_time({"queued_at": ms(3)}) is None, "un envoi normal n'a pas d'heure de saisie différée")

print("Pages gardées sur le téléphone")
for who, url in ((kanga, f"/reseau/marches/{cid}"), (sub, "/reseau"), (ctrl, f"/reseau/marches/{cid}"), (fund, "/reseau/urgences"),
                 (fund, f"/reseau/programmes/{prog['id']}")):
    r = who.get(url)
    check(r.status_code == 200 and r.headers.get("X-CV-Offline") == "1", f"{url} est gardée pour travailler sans réseau")
anon = A.app.test_client()
check(anon.get("/reseau").headers.get("X-CV-Offline") != "1", "rien n'est gardé pour un visiteur non connecté")
code, h = html(kanga, f"/reseau/marches/{cid}")
uid = one("SELECT id FROM users WHERE email = 'pme.kanga@demo.fondarox.ci'")[0]
check('data-offline="er"' in h and f'data-uid="{uid}"' in h and "reseau.js" in h, "le formulaire d'intervention est prêt pour le travail sans réseau, rattaché au compte")
code, h = html(kanga, "/reseau/urgences")
check('id="er-inc" data-offline="er"' in h and "reseau.js" in h, "le signalement d'urgence marche aussi sans réseau")

print("Intervention déclarée sans réseau")
code, h = act(kanga, cid, dict(action="work", segment_id=seg["id"], bq_id=bq["id"], qty="7", offline="1", queued_at=ms(5)), [("photo_apres", jpeg(*mid))])
w = one("SELECT * FROM maint_works WHERE contract_id = ? ORDER BY id DESC LIMIT 1", cid)
check(w and w["done_at"] and "envoi_differe" in (w["flags"] or ""), "l'intervention garde son heure de saisie et est marquée envoyée après coup")
check("faite le" in h and "envoyée le" in h, "la liste des interventions montre quand elle a été faite et quand elle est arrivée")
n = one("SELECT COUNT(*) FROM maint_works WHERE contract_id = ?", cid)[0]
code, h = act(kanga, cid, dict(action="work", segment_id=seg["id"], bq_id=bq["id"], qty="7", offline="1", queued_at=ms(24 * 9)), [("photo_apres", jpeg(*mid))])
check(one("SELECT COUNT(*) FROM maint_works WHERE contract_id = ?", cid)[0] == n and "gardée trop longtemps" in h, "une intervention gardée plus d'une semaine est refusée")

print("Urgence signalée sans réseau")
def signal(who, hours, sev="3"):
    h = who.get("/reseau/urgences").get_data(as_text=True)
    tok = re.search(r'name="csrf" value="([^"]+)"', h).group(1)
    r = who.post("/reseau/urgences", data=dict(csrf=tok, action="new", segment_id=seg["id"], kind="ouvrage", severity=sev, description="Buse emportée au PK 4",
                                               offline="1", queued_at=ms(hours), photo=(jpeg(*mid), "u.jpg")),
                 content_type="multipart/form-data", follow_redirects=True)
    return H.unescape(r.get_data(as_text=True)).replace("\u202f", " ").replace("\u00a0", " ")
h = signal(kanga, 30)
i = one("SELECT * FROM maint_incidents ORDER BY id DESC LIMIT 1")
age = (datetime.now(timezone.utc) - datetime.fromisoformat(i["created_at"])).total_seconds() / 3600
check(i["sent_at"] and 29.5 < age < 30.5, "le délai de l'urgence court depuis le moment où elle a été vue, pas depuis l'envoi")
check("signalée sans réseau, envoyée le" in h, "la liste des urgences dit qu'elle a été signalée sans réseau")
code, h = html(fund, "/reseau")
check("Urgence non prise en charge dans les 24 h" in h and "Piste C – D" in h, "gardée 30 h sans réseau, l'urgence grave est déjà hors délai chez le gestionnaire")
n = one("SELECT COUNT(*) FROM maint_incidents")[0]
h = signal(kanga, 24 * 8)
check(one("SELECT COUNT(*) FROM maint_incidents")[0] == n and "gardée trop longtemps" in h, "une urgence gardée plus d'une semaine est refusée")

print(f"\n{ok} vérifications : travail sans réseau OK")
