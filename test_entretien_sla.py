"""Entretien routier, urgences au niveau de service : délais fixés par le marché, retenue sur décompte pour une urgence
réglée hors délai (que le gestionnaire peut écarter), note des PME.
Lancement : python3 test_entretien_sla.py
"""
import html as H
import io, os, re, sys, tempfile, random
from datetime import date, datetime, timedelta
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["CV_INSTANCE"] = os.environ.get("CV_TEST_DIR") or tempfile.mkdtemp(prefix="cv_sla_")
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


c3 = one("SELECT * FROM road_contracts WHERE ref = 'ER-26-03'")
c1 = one("SELECT * FROM road_contracts WHERE ref = 'ER-26-01'")
cid = c3["id"]

print("Délais du cahier des charges")
check(EM.sla_table(None)[3] == [24, 72] and EM.sla_table(c1)[3] == [12, 48] and EM.sla_table(c1)[2] == [72, 168],
      "délais par défaut, et délai resserré pour les urgences graves de ER-26-01")
code, h = html(fund, f"/reseau/marches/{c1['id']}")
check('name="sla_take3" inputmode="numeric" value="12"' in h and "Retenue par urgence et par jour de retard" in h, "le gestionnaire voit et règle les délais du marché")
code, h = html(kanga, f"/reseau/marches/{c1['id']}")
check('name="sla_take3"' not in h, "la PME ne peut pas changer les délais")
code, h = act(fund, cid, dict(action="settings", anchor="#parametres", guarantee_months="12", sla_take3="48", sla_fix3="1", sla_penalty="150000"))
check("la prise en charge (en heures) doit venir avant la résolution" in h, "un délai de prise en charge plus long que la résolution est refusé")
code, h = act(fund, cid, dict(action="settings", anchor="#parametres", guarantee_months="12", sla_take3="24", sla_fix3="3", sla_take2="72", sla_fix2="7",
                              sla_take1="168", sla_fix1="30", sla_penalty="150000"))
c3 = one("SELECT * FROM road_contracts WHERE id = ?", cid)
check(c3["sla_penalty"] == 150000 and EM.sla_table(c3)[3] == [24, 72], "les délais et la retenue sont enregistrés sur le marché")

print("Retenue sur le décompte")
due = EM.sla_due(s, c3)
check(len(due) == 1 and due[0]["days"] == 1 and due[0]["amount"] == 150000, "une urgence grave non réglée en 72 h : 1 jour de retard, 150 000 FCFA")
code, h = html(kanga, f"/reseau/marches/{cid}")
check("Retenues d'urgence : 150 000 FCFA pour 1 urgence hors délai." in h, "la PME voit la retenue avant de préparer son décompte")
check('name="sla_skip"' not in h, "seul le gestionnaire peut écarter la retenue")
code, h = act(kanga, cid, dict(action="decompte", dec_kind="situation", anchor="#decomptes", sla_skip="1"))
dc = one("SELECT * FROM maint_decomptes WHERE contract_id = ? ORDER BY id DESC LIMIT 1", cid)
check(dc["sla_amount"] == 150000 and dc["sla_count"] == 1, "décompte préparé par la PME : la retenue s'applique, même si elle tente de l'écarter")
check(dc["net"] == dc["gross"] - dc["retention"] - dc["advance"] - dc["penalties"] - 150000, "le net tient compte de la retenue d'urgence")
check(one("SELECT sla_dec_id FROM maint_incidents WHERE id = ?", due[0]["id"])[0] == dc["id"], "l'urgence est marquée comme retenue")
check(EM.next_dec(s, c3)["sla_due"] == 0, "une urgence n'est jamais retenue deux fois")
code, h = html(fund, f"/reseau/marches/{cid}")
check("dont urgences hors délai 150 000" in h, "le tableau des décomptes montre la part des urgences")
r = fund.get(f"/reseau/decomptes/{dc['id']}.pdf")
check(r.status_code == 200 and r.data[:4] == b"%PDF", "le PDF du décompte se génère avec la retenue")
code, h = act(ctrl, cid, dict(action="dec_reject", dec_id=dc["id"], anchor="#decomptes"))
check(one("SELECT sla_dec_id FROM maint_incidents WHERE id = ?", due[0]["id"])[0] is None, "décompte renvoyé : l'urgence redevient à retenir")
code, h = html(fund, f"/reseau/marches/{cid}")
check('name="sla_skip"' in h, "le gestionnaire peut écarter la retenue")
code, h = act(fund, cid, dict(action="decompte", dec_kind="situation", anchor="#decomptes", sla_skip="1"))
dc = one("SELECT * FROM maint_decomptes WHERE contract_id = ? ORDER BY id DESC LIMIT 1", cid)
check(not dc["sla_amount"] and one("SELECT sla_dec_id FROM maint_incidents WHERE id = ?", due[0]["id"])[0] == dc["id"],
      "retenue écartée par le gestionnaire : rien n'est déduit et l'urgence n'est plus proposée")

print("Note des PME")
code, h = html(fund, "/reseau")
check("urgences à temps 1/2" in h, "la note de Kanga Travaux compte ses urgences réglées dans les délais")
sc = {x["pme"]: x for x in E.pme_scores(s, s.execute("SELECT * FROM road_contracts").fetchall())}
k = sc["Kanga Travaux (démo)"]
check(k["urg"] == 2 and k["urg_ok"] == 1 and k["score"] <= 90, "une urgence hors délai fait baisser la note")

print("Régie")
c4 = one("SELECT * FROM road_contracts WHERE ref = 'ER-26-04'")
check(EM.sla_due(s, c4) == [], "pas de retenue d'urgence sur un marché en régie")

print(f"\n{ok} vérifications : urgences au niveau de service OK")
