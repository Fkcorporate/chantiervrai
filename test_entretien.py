"""Entretien routier : profil gestionnaire de réseau, PME, contrôle, interventions, décomptes, urgences.
Lancement : python3 test_entretien.py
"""
import html as H
import os, re, sys, tempfile, json
from datetime import timedelta
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_er_")
import app as A
import etapes as ET
import routes as R
import entretien as E
import pilotage as PG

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


def page(c, url):
    r = c.get(url)
    return r.status_code, H.unescape(r.get_data(as_text=True)).replace(" ", " ").replace(" ", " ")


def post(c, url, data, from_url=None):
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get(from_url or url).get_data(as_text=True)).group(1)
    return c.post(url, data=dict(data, csrf=tok))


one = lambda q, *a: s.execute(q, a).fetchone()
ami, kof, awa = web("aminata@demo.fondarox.ci"), web("koffi@demo.fondarox.ci"), web("awa@demo.fondarox.ci")


import io as _io
from PIL import Image as _Img
import random as _rnd
from datetime import datetime as _dt, timedelta as _td
from PIL import ImageDraw as _Draw, ImageFilter as _Filt
_SEED = [100]
def scene(seed):
    r = _rnd.Random(seed)
    im = _Img.new("RGB", (640, 480), (r.randint(110, 200),) * 3)
    dr = _Draw.Draw(im)
    for _i in range(50):
        x, y = r.randint(0, 600), r.randint(0, 440)
        dr.rectangle([x, y, x + r.randint(20, 220), y + r.randint(20, 160)], fill=tuple(r.randint(0, 255) for _j in range(3)))
    return im.filter(_Filt.GaussianBlur(2))
def jpeg(lat=None, lng=None, when="now", seed=None, quality=88):
    """Photo de test : scène différente à chaque appel (sauf seed donné), datée de maintenant par défaut."""
    if seed is None:
        _SEED[0] += 1; seed = _SEED[0]
    im = scene(seed)
    b = _io.BytesIO()
    ex = im.getexif()
    if lat is not None:
        def dms(v):
            v = abs(v); d_ = int(v); m = int((v - d_) * 60); s_ = ((v - d_) * 60 - m) * 60
            return (float(d_), float(m), round(s_, 3))
        ex[0x8825] = {1: "N" if lat >= 0 else "S", 2: dms(lat), 3: "E" if lng >= 0 else "W", 4: dms(lng)}
    if when is not None:
        t = _dt.now() if when == "now" else when
        ex.get_ifd(0x8769)[0x9003] = t.strftime("%Y:%m:%d %H:%M:%S")
    im.save(b, "JPEG", exif=ex, quality=quality)
    b.seek(0)
    return b

def upload(cl, url, data, files):
    h = cl.get(url).get_data(as_text=True)
    tok = re.search(r'name="csrf" value="([^"]+)"', h).group(1)
    d_ = dict(data); d_["csrf"] = tok
    for k, v in files:
        d_.setdefault(k, []).append((v, "p.jpg"))
    return cl.post(url, data=d_, content_type="multipart/form-data")

fund = web("fonds.routier@demo.fondarox.ci"); kanga = web("pme.kanga@demo.fondarox.ci"); batir = web("pme.batir@demo.fondarox.ci")
ctrl = web("controle.routier@demo.fondarox.ci")
pid = one("SELECT id FROM road_programs")[0]
c1, c2, c3 = [one("SELECT id FROM road_contracts WHERE ref = ?", r)[0] for r in ("ER-26-01", "ER-26-02", "ER-26-03")]

print("Profil gestionnaire de réseau")
r = fund.get("/")
check(r.status_code == 302 and r.headers["Location"].endswith("/reseau"), "le gestionnaire de réseau arrive sur son tableau de bord")
code, h = page(fund, "/reseau")
check(code == 200 and "Programme d'entretien routier 2026" in h and "Exécution physique" in h and "Exécution financière" in h, "tableau de bord : budget, engagé, payé, exécutions")
check("ER-26-01" in h and "ER-26-02" in h and "ER-26-03" in h and "Par région" in h and "Note des PME" in h, "marchés, régions, note des PME")
check("Urgence" in h and "délai dépassé" in h and "sans aucune preuve" in h, "alertes : urgences graves, délai dépassé, tronçons sans preuve")
check("à valider" in h and "à payer" in h, "à traiter : décomptes à valider et à payer")
r = fund.get("/reseau?format=csv")
check(r.mimetype == "text/csv" and "Exécution physique (%)" in r.get_data(as_text=True), "export CSV de l'exécution")

print("Chacun voit son périmètre")
r_ = kanga.get("/", follow_redirects=False)
check(r_.status_code == 302 and r_.headers["Location"].endswith("/reseau"), "la PME, sans chantier de bâtiment, arrive directement sur ses marchés d'entretien")
code, h = page(kanga, "/reseau")
check("ER-26-01" in h and "ER-26-03" in h and "ER-26-02" not in h, "Kanga ne voit que ses deux marchés")
check(kanga.get(f"/reseau/marches/{c2}").status_code == 404, "ni le marché d'une autre PME")
code, h = page(batir, "/reseau")
check("ER-26-02" in h and "ER-26-01" not in h, "Bâtir Centre ne voit que le sien")
check(web("aminata@demo.fondarox.ci").get("/reseau").status_code == 404, "un particulier n'y a pas accès")

print("Déclarer une intervention (PME)")
CU = f"/reseau/marches/{c1}"
seg = s.execute("SELECT * FROM road_segments WHERE contract_id = ? ORDER BY id LIMIT 1", (c1,)).fetchone()
bq = s.execute("SELECT * FROM maint_bq WHERE contract_id = ? AND code = '1.2'", (c1,)).fetchone()
mid = R.point_at(E.seg_axis(seg), R.axis_length(E.seg_axis(seg)) / 2)
n0 = one("SELECT COUNT(*) FROM maint_works")[0]
upload(kanga, CU, {"action": "work", "segment_id": str(seg["id"]), "bq_id": str(bq["id"]), "qty": "800", "pk_from": "8+000", "pk_to": "8+800"},
       [("photo_avant", jpeg(mid[0], mid[1], when=_dt.now() - timedelta(hours=4))), ("photo_apres", jpeg(mid[0] + 0.0003, mid[1]))])
w = s.execute("SELECT * FROM maint_works ORDER BY id DESC LIMIT 1").fetchone()
check(one("SELECT COUNT(*) FROM maint_works")[0] == n0 + 1 and w["qty"] == 800 and w["status"] == "declare" and not w["flags"],
      "intervention déclarée : 800 ml de curage, photos sur le tronçon, rien à signaler")
phs = s.execute("SELECT * FROM maint_photos WHERE work_id = ?", (w["id"],)).fetchall()
check(len(phs) == 2 and all(p_["ok"] for p_ in phs) and all(p_["pk"] is not None for p_ in phs), "photos avant/après placées sur le tronçon avec leur PK (GPS de la photo)")
upload(kanga, CU, {"action": "work", "segment_id": str(seg["id"]), "bq_id": str(bq["id"]), "qty": "300"}, [("photo_apres", jpeg(mid[0] + 0.05, mid[1]))])
w2 = s.execute("SELECT * FROM maint_works ORDER BY id DESC LIMIT 1").fetchone()
check("photo_hors_troncon" in (w2["flags"] or ""), "photo prise à 5 km du tronçon : signalée")
upload(kanga, CU, {"action": "work", "segment_id": str(seg["id"]), "bq_id": str(bq["id"]), "qty": "100", "lat": str(mid[0]), "lng": str(mid[1])}, [("photo_apres", jpeg())])
w3 = s.execute("SELECT * FROM maint_works ORDER BY id DESC LIMIT 1").fetchone()
p3 = s.execute("SELECT * FROM maint_photos WHERE work_id = ?", (w3["id"],)).fetchone()
check(p3["ok"] == 1, "photo sans GPS : la position du téléphone prend le relais")
check(upload(ctrl, CU, {"action": "work", "segment_id": str(seg["id"]), "bq_id": str(bq["id"]), "qty": "5"}, []).status_code == 403, "le contrôle ne déclare pas à la place de la PME")

print("Photos : doublons, copies, dates, hors connexion")
WK = {"action": "work", "segment_id": str(seg["id"]), "bq_id": str(bq["id"]), "qty": "1"}
last = lambda: s.execute("SELECT * FROM maint_works ORDER BY id DESC LIMIT 1").fetchone()
nph = lambda wid: one("SELECT COUNT(*) FROM maint_photos WHERE work_id = ?", wid)[0]
raw = jpeg(mid[0], mid[1]).getvalue()
upload(kanga, CU, WK, [("photo_apres", _io.BytesIO(raw))])
wa = last()
check(nph(wa["id"]) == 1 and not wa["flags"], "photo récente, datée et sur le tronçon : acceptée sans remarque")
r = upload(kanga, CU, WK, [("photo_apres", _io.BytesIO(raw))])
wb = last()
check(nph(wb["id"]) == 0 and "photo_refusee" in wb["flags"] and "sans_photo_apres" in wb["flags"], "le même fichier envoyé une deuxième fois est refusé")
upload(kanga, CU, WK, [("photo_apres", jpeg(mid[0], mid[1], seed=_SEED[0], quality=70))])
wc = last()
check(nph(wc["id"]) == 0 and "photo_refusee" in wc["flags"], "la même photo recompressée pour une autre intervention est refusée (copie)")
upload(kanga, CU, WK, [("photo_apres", jpeg(mid[0], mid[1], when=_dt.now() - _td(days=30)))])
check(nph(last()["id"]) == 0 and "photo_refusee" in last()["flags"], "une photo vieille de 30 jours est refusée")
upload(kanga, CU, WK, [("photo_apres", jpeg(mid[0], mid[1], when=None))])
check(nph(last()["id"]) == 1 and "photo_sans_date" in last()["flags"], "une photo sans date est gardée mais signalée au contrôle")
sd = _SEED[0] + 1
upload(kanga, CU, WK, [("photo_avant", jpeg(mid[0], mid[1], seed=sd)), ("photo_apres", jpeg(mid[0], mid[1], seed=sd, quality=75))])
check("avant_apres_identiques" in (last()["flags"] or ""), "photos avant et après identiques : signalées (rien n'a été fait ?)")
_SEED[0] += 2
import time as _time
upload(kanga, CU, dict(WK, offline="1", queued_at=str(int(_time.time() * 1000) - 3600_000)), [("photo_apres", jpeg(mid[0], mid[1]))])
check("envoi_differe" in (last()["flags"] or "") and nph(last()["id"]) == 1, "intervention gardée hors connexion puis envoyée : acceptée et signalée")
n1 = one("SELECT COUNT(*) FROM maint_works")[0]
upload(kanga, CU, dict(WK, offline="1", queued_at=str(int(_time.time() * 1000) - 10 * 86400_000)), [("photo_apres", jpeg(mid[0], mid[1]))])
check(one("SELECT COUNT(*) FROM maint_works")[0] == n1, "gardée plus d'une semaine sur le téléphone : refusée")
code, h = page(ctrl, CU)
check("photo refusée" in h and "envoyée après coup" in h, "le contrôle voit les motifs sur chaque intervention")
for x in s.execute("SELECT id FROM maint_works WHERE id >= ?", (wa["id"],)).fetchall():
    s.execute("DELETE FROM maint_photos WHERE work_id = ?", (x["id"],)); s.execute("DELETE FROM maint_works WHERE id = ?", (x["id"],))
s.commit()

print("Contrôle sur place")
check(post(kanga, CU, {"action": "certify", "work_id": str(w["id"])}, CU).status_code == 403, "la PME ne certifie pas ses propres travaux")
post(ctrl, CU, {"action": "certify", "work_id": str(w["id"]), "qty": "750", "note": "Curé sur 750 m"}, CU)
w = s.execute("SELECT * FROM maint_works WHERE id = ?", (w["id"],)).fetchone()
check(w["status"] == "controle" and w["qty"] == 750, "le contrôle certifie la quantité constatée (750 ml au lieu de 800)")
post(ctrl, CU, {"action": "reject", "work_id": str(w2["id"])}, CU)
check(one("SELECT status FROM maint_works WHERE id = ?", w2["id"])[0] == "declare", "pas de rejet sans constat")
post(ctrl, CU, {"action": "reject", "work_id": str(w2["id"]), "note": "Photo prise ailleurs"}, CU)
check(one("SELECT status FROM maint_works WHERE id = ?", w2["id"])[0] == "rejete", "rejet motivé")

print("Décompte : PME → contrôle → gestionnaire → paiement")
c = s.execute("SELECT * FROM road_contracts WHERE id = ?", (c1,)).fetchone()
with A.app.test_request_context():
    nx = E.next_decompte(s, c)
check(nx["gross"] > 0 and nx["retention"] == round(nx["gross"] * 0.05) and nx["net"] == nx["gross"] - nx["retention"] - nx["advance"] - nx["penalties"],
      f"calcul du décompte : période {nx['gross']} FCFA, retenue 5 %, net {nx['net']} FCFA")
post(kanga, CU, {"action": "decompte"}, CU)
dc = s.execute("SELECT * FROM maint_decomptes WHERE contract_id = ? ORDER BY num DESC LIMIT 1", (c1,)).fetchone()
check(dc["status"] == "prepare" and dc["gross"] == nx["gross"], "décompte préparé par la PME")
post(kanga, CU, {"action": "decompte"}, CU)
check(one("SELECT COUNT(*) FROM maint_decomptes WHERE contract_id = ? AND status = 'prepare'", c1)[0] == 1, "pas deux décomptes en attente")
check(post(fund, CU, {"action": "dec_validate", "dec_id": str(dc["id"])}, CU).status_code == 400, "le gestionnaire ne valide pas avant la certification du contrôle")
post(ctrl, CU, {"action": "dec_certify", "dec_id": str(dc["id"])}, CU)
check(one("SELECT status FROM maint_decomptes WHERE id = ?", dc["id"])[0] == "certifie", "certifié par le contrôle")
check(post(ctrl, CU, {"action": "dec_validate", "dec_id": str(dc["id"])}, CU).status_code == 403, "le contrôle ne valide pas le paiement")
post(fund, CU, {"action": "dec_validate", "dec_id": str(dc["id"])}, CU)
post(fund, CU, {"action": "dec_pay", "dec_id": str(dc["id"]), "ref": "VIR-TEST-01"}, CU)
check(one("SELECT status, paid_ref FROM maint_decomptes WHERE id = ?", dc["id"])[:] == ("paye", "VIR-TEST-01"), "validé puis payé, référence du virement gardée")
import entretien_pdf as EP, subprocess as _sp
r = fund.get(f"/reseau/decomptes/{dc['id']}.pdf")
check(r.status_code == 200 and r.mimetype == "application/pdf" and r.data[:4] == b"%PDF", "décompte et attachement téléchargeables en PDF")
txt = _sp.run(["pdftotext", "-", "-"], input=r.data, capture_output=True).stdout.decode("utf-8", "replace") if os.path.exists("/usr/bin/pdftotext") else ""
if txt:
    check("NET À PAYER" in txt and "Attachement des travaux" in txt and "VIR-TEST-01" in txt and "francs CFA" in txt,
          "le PDF contient le net en lettres, les visas, l'attachement et la référence du virement")
check(kanga.get(f"/reseau/decomptes/{dc['id']}.pdf").status_code == 200, "la PME titulaire a son PDF")
check(batir.get(f"/reseau/decomptes/{dc['id']}.pdf").status_code == 404, "une autre PME n'y a pas accès")
anon = A.app.test_client()
code_v = anon.get(f"/verifier/decompte/{dc['id']}/{EP.token(dict(dc))}")
check(code_v.status_code == 200 and "Document authentique" in code_v.get_data(as_text=True), "le QR code confirme un décompte authentique, sans connexion")
check(anon.get(f"/verifier/decompte/{dc['id']}/0000000000").status_code == 404, "un code faux ou un document modifié est signalé")
check(EP.words_fr(151_200_000) == "cent cinquante et un millions deux cent mille" and EP.words_fr(200_080) == "deux cent mille quatre-vingts",
      "montant en lettres correct")
with A.app.test_request_context():
    nx2 = E.next_decompte(s, c)
check(nx2["gross"] == 0, "ce qui est décompté ne l'est pas deux fois")

print("Pénalités de retard")
c3r = s.execute("SELECT * FROM road_contracts WHERE id = ?", (c3,)).fetchone()
with A.app.test_request_context():
    fg3 = E.contract_figures(s, c3r)
    nx3 = E.next_decompte(s, c3r, dict(fg3, certified=fg3["certified"] + 10_000_000))
check(fg3["late_days"] == 10 and nx3["penalties"] == round(c3r["amount"] * 0.001 * 10), "10 jours de retard × 1 ‰ du marché")

print("Bordereau, dépassement")
b11 = s.execute("SELECT * FROM maint_bq WHERE contract_id = ? AND code = '1.5'", (c1,)).fetchone()
post(fund, CU, {"action": "bq", f"q{b11['id']}": "1000", "new_code": "1.8", "new_label": "Pose de panneaux", "new_unit": "u", "new_price": "85000", "new_qty": "20"}, CU)
check(one("SELECT qty FROM maint_bq WHERE id = ?", b11["id"])[0] == 1000 and one("SELECT 1 FROM maint_bq WHERE contract_id = ? AND code = '1.8'", c1), "quantité modifiée, prix ajouté")
code, h = page(fund, "/reseau")
check("dépasse le bordereau" in h, "dépassement du bordereau signalé (1 450 m² faits pour 1 000 prévus)")
check(post(kanga, CU, {"action": "bq"}, CU).status_code == 403, "la PME ne touche pas au bordereau")

print("État des tronçons, urgences")
SU = f"/reseau/troncons/{seg['id']}"
post(ctrl, SU, {"action": "state", "state": "2", "note": "Ornières après les pluies"}, SU)
check(one("SELECT state FROM road_segments WHERE id = ?", seg["id"])[0] == 2 and one("SELECT COUNT(*) FROM road_segment_states WHERE segment_id = ?", seg["id"])[0] == 2,
      "le contrôle note l'état, l'historique est gardé")
upload(kanga, "/reseau/urgences", {"action": "new", "segment_id": str(seg["id"]), "kind": "coupure", "severity": "3", "description": "Radier submergé"}, [("photo", jpeg(mid[0], mid[1]))])
inc = s.execute("SELECT * FROM maint_incidents ORDER BY id DESC LIMIT 1").fetchone()
check(inc["kind"] == "coupure" and inc["severity"] == 3 and one("SELECT COUNT(*) FROM maint_photos WHERE incident_id = ?", inc["id"])[0] == 1, "urgence signalée par la PME avec photo")
code, h = page(fund, "/reseau")
check("Route coupée" in h, "le gestionnaire la voit tout de suite")
post(kanga, "/reseau/urgences", {"action": "resolve", "incident_id": str(inc["id"])}, "/reseau/urgences")
check(one("SELECT status FROM maint_incidents WHERE id = ?", inc["id"])[0] == "resolu", "résolue")

print("Créer un programme, des tronçons, un marché, donner accès")
post(fund, "/reseau/programmes", {"name": "Programme 2027", "year": "2027", "budget": "1500000000"}, "/reseau")
p2 = one("SELECT * FROM road_programs WHERE name = 'Programme 2027'")
check(p2 and p2["budget"] == 1_500_000_000, "programme créé")
PU = f"/reseau/programmes/{p2['id']}"
post(fund, PU, {"action": "contract", "ref": "ER-27-01", "name": "Entretien des pistes — test", "kind": "courant", "amount": "200000000",
                "os_date": A.date.today().isoformat(), "duration": "180", "pme": "PME Test", "pme_email": "pme.test@exemple.ci", "bpu_type": "1"}, PU)
nc = one("SELECT * FROM road_contracts WHERE ref = 'ER-27-01'")
check(nc and one("SELECT COUNT(*) FROM maint_bq WHERE contract_id = ?", nc["id"])[0] == len(E.BPU["courant"]), "marché créé avec le bordereau type")
check(one("SELECT 1 FROM road_members WHERE email = 'pme.test@exemple.ci' AND contract_id = ? AND role = 'pme'", nc["id"]), "la PME reçoit l'accès à son marché")
csvtxt = "code;nom;région;revêtement;pk_debut;pk_fin;lat1;lng1;lat2;lng2;marché\nP-500;Village A – Village B;Gbêkê;terre;0+000;12+500;7.6;-5.1;7.7;-5.0;ER-27-01\nP-501;Village B – Village C;Gbêkê;terre;0;8,2;;;;;\nmauvaise ligne\n"
r = fund.post(PU, data={"csrf": re.search(r'name="csrf" value="([^"]+)"', page(fund, PU)[1]).group(1), "action": "import", "csv": (_io.BytesIO(csvtxt.encode()), "t.csv")},
              content_type="multipart/form-data")
segs2 = s.execute("SELECT * FROM road_segments WHERE program_id = ? ORDER BY id", (p2["id"],)).fetchall()
check(len(segs2) == 2 and segs2[0]["pk_to"] == 12500 and segs2[0]["contract_id"] == nc["id"] and segs2[1]["pk_to"] == 8200, "2 tronçons importés du CSV, avec PK et marché")
post(fund, PU, {"action": "member", "email": "bailleur@exemple.ci", "role": "lecture", "org": "Bailleur"}, PU)
with A.app.test_request_context():
    s.execute("INSERT INTO users (name, email, password_hash, role, created_at, terms_at, lang) VALUES ('Bailleur', 'bailleur@exemple.ci', 'x', 'proprio', ?, ?, 'fr')", (A.now_iso(), A.now_iso()))
    s.commit()
check(kanga.get(PU).status_code == 404, "Kanga n'est pas dans le programme 2027")

print("Inscription d'un gestionnaire de réseau")
anon = A.app.test_client()
h = anon.get("/inscription?role=reseau").get_data(as_text=True)
check("Gestionnaire de réseau routier" in h and "role=reseau" in anon.get("/pro/inscription").get_data(as_text=True),
      "profil proposé à l'inscription, depuis l'Espace pro")
tok = re.search(r'name="csrf" value="([^"]+)"', h).group(1)
r = anon.post("/inscription", data={"csrf": tok, "name": "Agence test", "email": "agence.test@exemple.ci", "password": "Un-Mot-De-Passe-2026!", "role": "reseau", "terms": "1"})
u = one("SELECT * FROM users WHERE email = 'agence.test@exemple.ci'")
check(u and u["account_kind"] == "reseau" and u["role"] == "proprio" and r.headers.get("Location", "").endswith("/reseau"), "compte créé avec le profil réseau, envoyé sur son tableau de bord")
print(f"\n{ok} vérifications : entretien routier OK")
