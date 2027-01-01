"""Entretien routier, synthèse direction : accès réservé aux rôles qui voient le budget, chiffres de l'année cohérents avec
les interventions, contrôles, décomptes et urgences, ce que le contrôle a protégé, calcul du gain.
Lancement : python3 test_entretien_direction.py
"""
import html as H
import io, os, re, sys, tempfile, random
from datetime import date, datetime, timedelta
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["CV_INSTANCE"] = os.environ.get("CV_TEST_DIR") or tempfile.mkdtemp(prefix="cv_dir_")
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


import entretien_direction as ED

print("Accès")
code, h = html(fund, "/reseau/direction")
check(code == 200 and "Synthèse direction" in h, "le gestionnaire ouvre la synthèse direction")
for who, name in ((kanga, "la PME"), (ctrl, "le contrôle"), (sub, "le sous-traitant")):
    check(who.get("/reseau/direction").status_code == 403, f"{name} n'y a pas accès (budget et notes des PME)")
code, hh = html(fund, "/reseau")
check("Synthèse direction et calcul du gain" in hh, "le lien est sur la page Réseau du gestionnaire")
code, hh = html(kanga, "/reseau")
check("Synthèse direction et calcul du gain" not in hh, "pas de lien pour la PME")

print("Chiffres de l'année")
user = one("SELECT * FROM users WHERE email = 'fonds.routier@demo.fondarox.ci'")
# l'année des contrôles de la démo (le 1er janvier, elle est encore sur l'année écoulée)
YR = int(s.execute("SELECT MAX(substr(controlled_at, 1, 4)) FROM maint_works WHERE status = 'rejete'").fetchone()[0] or date.today().year)
with A.app.test_request_context():
    D = ED.data(s, user, YR)
K = D["k"]
rej = s.execute("SELECT SUM(w.qty * b.price) FROM maint_works w JOIN maint_bq b ON b.id = w.bq_id WHERE w.status = 'rejete' AND substr(w.controlled_at, 1, 4) = ?",
                (str(YR),)).fetchone()[0] or 0
check(abs(K["rej_value"] - rej) < 1 and K["rej_n"] >= 3, "la valeur refusée au contrôle est celle des interventions rejetées de l'année")
check(K["protected"] == K["rej_value"] + K["penalties"] + K["sla_amount"], "le total protégé additionne refus, pénalités et retenues d'urgence")
check(0 < K["rej_rate"] < 0.2, "la part refusée est mesurée sur la valeur contrôlée")
check(abs(sum(D["months"]) - K["certified"]) < 1, "le graphique mois par mois retombe sur le total certifié")
check(abs(sum(r["certified"] for r in D["regions"]) - K["certified"]) < 1 and abs(sum(r["engaged"] for r in D["regions"]) - K["engaged"]) < 1,
      "les régions retombent sur les totaux")
check(0 < K["km_done"] <= K["km_total"] and K["cost_km"] and abs(K["cost_km"] - K["certified"] / K["km_done"]) < 1, "coût au km = certifié / km entretenus")
check(K["control_days"] is not None and K["pay_days"] is not None, "délais moyens de contrôle et de paiement calculés")
check(K["inc_judged"] >= 1 and 0 <= K["inc_ok"] <= K["inc_judged"], "urgences dans les délais comptées sur celles dont le délai est échu")
check(fcfa_ok := ("n'ont pas été payés pour des travaux non faits" in h), "la page dit en une phrase ce que le contrôle a protégé")
check("Calcul du gain pour le fonds" in h and 'id="g-rate"' in h and "mesurée dans l'outil" in h, "le calcul du gain part du taux mesuré dans l'outil")
check("," in re.search(r'id="g-rate" inputmode="decimal" value="([^"]+)"', h).group(1), "le taux s'écrit à la française")

print("Autre année, autre programme")
code, h = html(fund, f"/reseau/direction?annee={date.today().year - 3}")
check(code == 200 and "Aucune intervention certifiée sur la période." in h, "une année sans travaux s'affiche sans erreur")
p1 = one("SELECT id FROM road_programs ORDER BY id LIMIT 1")[0]
code, h = html(fund, f"/reseau/direction?programme={p1}")
check(code == 200, "filtre par programme")

print(f"\n{ok} vérifications : synthèse direction OK")
