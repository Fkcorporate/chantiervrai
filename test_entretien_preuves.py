"""Entretien routier, preuves suspectes : données d'appareil, retouche, avant et après rapprochés, position d'envoi,
appareil partagé entre entreprises, note de risque, page Preuves suspectes.
Lancement : python3 test_entretien_preuves.py
"""
import html as H
import io, os, re, sys, tempfile, random
from datetime import date, datetime, timedelta, timezone
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["CV_INSTANCE"] = os.environ.get("CV_TEST_DIR") or tempfile.mkdtemp(prefix="cv_prv_")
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
fund.post(f"/reseau/programmes/{prog['id']}", data=dict(csrf=tok, action="contract", ref="ER-T-11", name="Marché brousse", kind="courant", region="Sud-Comoé",
                                                         pme="Kanga Travaux (démo)", control="Bureau de contrôle routier (démo)", amount="100000000",
                                                         os_date=(date.today() - timedelta(days=5)).isoformat(), duration="300", retention="5", advance="0", penalty="1",
                                                         bpu_type="1", pme_email="pme.kanga@demo.fondarox.ci", control_email="controle.routier@demo.fondarox.ci"))
cid = one("SELECT id FROM road_contracts WHERE ref = 'ER-T-11'")[0]
s.execute("INSERT INTO road_segments (program_id, contract_id, road_code, name, region, surface, pk_from, pk_to, lat_a, lng_a, lat_b, lng_b, created_at) "
          "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (prog["id"], cid, "T-9", "Piste C – D", "Sud-Comoé", "terre", 0, 10_000, 5.46, -3.20, 5.55, -3.26, A.now_iso()))
s.execute("UPDATE maint_bq SET qty = 1000 WHERE contract_id = ?", (cid,)); s.commit()
seg = one("SELECT * FROM road_segments WHERE contract_id = ?", cid)
mid = R.point_at(E.seg_axis(seg), R.axis_length(E.seg_axis(seg)) / 2)
bq = one("SELECT * FROM maint_bq WHERE contract_id = ? ORDER BY position LIMIT 1", cid)
ms = lambda hours: str(int((time.time() - hours * 3600) * 1000))

import entretien_preuves as EP


def photo(lat=None, lng=None, when=None, make="TECNO", model="Spark 10", soft=None, serial=None, exif=True):
    _seed[0] += 1
    r = random.Random(_seed[0])
    im = Image.new("RGB", (640, 480), (r.randint(110, 200),) * 3)
    dr = ImageDraw.Draw(im)
    for _i in range(50):
        x, y = r.randint(0, 600), r.randint(0, 440)
        dr.rectangle([x, y, x + r.randint(20, 220), y + r.randint(20, 160)], fill=tuple(r.randint(0, 255) for _j in range(3)))
    im = im.filter(ImageFilter.GaussianBlur(2))
    b = io.BytesIO()
    if not exif:
        im.save(b, "JPEG", quality=88); b.seek(0); return b
    ex = im.getexif()
    if lat is not None:
        dms = lambda v: (float(int(abs(v))), float(int(abs(v) % 1 * 60)), round(abs(v) % 1 * 60 % 1 * 60, 3))
        ex[0x8825] = {1: "N" if lat >= 0 else "S", 2: dms(lat), 3: "E" if lng >= 0 else "W", 4: dms(lng)}
    ex.get_ifd(0x8769)[0x9003] = (when or datetime.now()).strftime("%Y:%m:%d %H:%M:%S")
    if make: ex[0x010F] = make
    if model: ex[0x0110] = model
    if soft: ex[0x0131] = soft
    if serial: ex.get_ifd(0x8769)[0xA431] = serial
    im.save(b, "JPEG", exif=ex, quality=88); b.seek(0)
    return b


def declare(who, files, **extra):
    data = dict(action="work", segment_id=seg["id"], bq_id=bq["id"], qty="3", **extra)
    code, h = act(who, cid, data, files)
    return one("SELECT * FROM maint_works WHERE contract_id = ? ORDER BY id DESC LIMIT 1", cid), h

flags = lambda w: set((w["flags"] or "").split(","))
lat, lng = mid
now = datetime.now()

print("Photo honnête")
w, h = declare(kanga, [("photo_avant", photo(lat, lng, now - timedelta(hours=3))), ("photo_apres", photo(lat, lng, now - timedelta(minutes=5)))],
               lat=str(lat), lng=str(lng))
check(not (flags(w) & {"photo_sans_appareil", "photo_retouchee", "avant_apres_minutes", "photo_position_ecart", "appareil_autre_pme"}),
      "une photo d'appareil, sur place, avant et après à 3 h d'écart : aucun signal")
check(EP.risk(w)[1] == "", "note de risque nulle")
ph = one("SELECT * FROM maint_photos WHERE work_id = ? AND kind = 'apres'", w["id"])
check(ph["device"] == "TECNO|Spark 10", "l'appareil est noté sur la photo")

print("Capture d'écran ou image téléchargée")
w, h = declare(kanga, [("photo_apres", photo(exif=False))], lat=str(lat), lng=str(lng))
check("photo_sans_appareil" in flags(w), "photo sans aucune donnée d'appareil : signalée")
check("photo sans données d'appareil" in h, "le contrôle voit le motif")

print("Photo retouchée")
w, h = declare(kanga, [("photo_apres", photo(lat, lng, soft="PicsArt Photo Studio"))])
check("photo_retouchee" in flags(w), "photo passée par PicsArt : signalée")
w2, h = declare(kanga, [("photo_apres", photo(lat, lng, soft="HDR+ 1.0.540104767zd"))])
check("photo_retouchee" not in flags(w2), "le logiciel de l'appareil photo lui-même n'est pas une retouche")

print("Avant et après rapprochés")
w, h = declare(kanga, [("photo_avant", photo(lat, lng, now - timedelta(minutes=12))), ("photo_apres", photo(lat, lng, now - timedelta(minutes=4)))])
check("avant_apres_minutes" in flags(w), "avant et après à 8 minutes d'intervalle : signalé")

print("Envoyée loin de l'endroit de la photo")
w, h = declare(kanga, [("photo_apres", photo(lat, lng, now - timedelta(minutes=3)))], lat="5.3600", lng="-4.0083")
check("photo_position_ecart" in flags(w), "photo prise il y a 3 minutes sur le tronçon, envoyée depuis Abidjan : signalée")
w, h = declare(kanga, [("photo_apres", photo(lat, lng, now - timedelta(hours=5)))], lat="5.3600", lng="-4.0083")
check("photo_position_ecart" not in flags(w), "photo prise sur place il y a 5 h, envoyée du bureau : normal")

print("Un appareil pour deux entreprises")
w, h = declare(kanga, [("photo_apres", photo(lat, lng, serial="SN-4471-AX"))])
check("appareil_autre_pme" not in flags(w), "premier usage de l'appareil : rien")
other = one("SELECT id FROM road_contracts WHERE pme != 'Kanga Travaux (démo)' AND pme IS NOT NULL LIMIT 1")[0]
s.execute("UPDATE maint_works SET contract_id = ? WHERE id = ?", (other, w["id"])); s.commit()     # cette photo devient celle d'une autre entreprise
w, h = declare(kanga, [("photo_apres", photo(lat, lng, serial="SN-4471-AX"))])
check("appareil_autre_pme" in flags(w), "le même appareil a servi à une autre entreprise : signalé")

print("Note de risque et page Preuves suspectes")
w, h = declare(kanga, [("photo_avant", photo(exif=False)), ("photo_apres", photo(lat, lng, now - timedelta(minutes=2), soft="Snapseed"))],
               lat="5.3600", lng="-4.0083")
pts, lvl = EP.risk(w)
check(lvl == "haut" and pts >= EP.HIGH, f"plusieurs signaux : déclaration très douteuse ({pts} points)")
code, h = html(ctrl, f"/reseau/marches/{cid}")
check("Très douteuse : à vérifier en priorité sur place" in h, "le contrôle voit la priorité sur la fiche du marché")
code, h = html(kanga, f"/reseau/marches/{cid}")
check("à vérifier en priorité sur place" not in h, "la PME ne voit pas la note de risque")
code, h = html(ctrl, "/reseau/preuves")
check(code == 200 and "Preuves suspectes" in h and "Kanga Travaux (démo)" in h and "attendent le contrôle" in h, "le contrôle ouvre la page Preuves suspectes")
check(h.find("très douteuse ·") < h.find("douteuse · 1") if "douteuse · 1" in h else True, "les plus douteuses d'abord")
code, h = html(fund, "/reseau/preuves")
check(code == 200, "le gestionnaire aussi")
check(kanga.get("/reseau/preuves").status_code == 403, "pas la PME")
code, h = html(fund, "/reseau")
check("Preuves suspectes" in h, "lien depuis la page Réseau")
code, h = html(fund, "/reseau/direction")
check("Voir les preuves suspectes" in h, "lien depuis la synthèse direction")

print(f"\n{ok} vérifications : preuves suspectes OK")
