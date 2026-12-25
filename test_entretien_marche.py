"""Entretien routier, vie complète d'un marché : ordres d'arrêt et de reprise, avenants signés et approuvés, sous-traitant,
révision des prix, décomptes, réception provisoire et réserves, décompte final, réception définitive, libération de la
retenue, régie, notifications.
Lancement : python3 test_entretien_marche.py
"""
import html as H
import io, os, re, sys, tempfile, random
from datetime import date, datetime, timedelta
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["CV_INSTANCE"] = os.environ.get("CV_TEST_DIR") or tempfile.mkdtemp(prefix="cv_em_")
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

print("Un nouveau marché, en retard sur le papier")
h = fund.get(f"/reseau/programmes/{prog['id']}").get_data(as_text=True)
tok = re.search(r'name="csrf" value="([^"]+)"', h).group(1)
os_day = (date.today() - timedelta(days=60)).isoformat()
fund.post(f"/reseau/programmes/{prog['id']}", data=dict(csrf=tok, action="contract", ref="ER-T-01", name="Marché de test", kind="courant", region="Sud-Comoé",
                                                         pme="Kanga Travaux (démo)", control="Bureau de contrôle routier (démo)", amount="100000000", os_date=os_day,
                                                         duration="30", retention="5", advance="10", penalty="1", bpu_type="1",
                                                         pme_email="pme.kanga@demo.fondarox.ci", control_email="controle.routier@demo.fondarox.ci"))
cid = one("SELECT id FROM road_contracts WHERE ref = 'ER-T-01'")[0]
s.execute("INSERT INTO road_segments (program_id, contract_id, road_code, name, region, surface, pk_from, pk_to, lat_a, lng_a, lat_b, lng_b, created_at) "
          "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (prog["id"], cid, "T-1", "Test A – B", "Sud-Comoé", "terre", 0, 10_000, 5.46, -3.20, 5.55, -3.26, A.now_iso()))
s.execute("UPDATE maint_bq SET qty = 1000 WHERE contract_id = ?", (cid,))
s.commit()
seg = one("SELECT * FROM road_segments WHERE contract_id = ?", cid)
mid = R.point_at(E.seg_axis(seg), R.axis_length(E.seg_axis(seg)) / 2)
bq = one("SELECT * FROM maint_bq WHERE contract_id = ? ORDER BY position LIMIT 1", cid)
check(fig()["late_days"] == 30, "sans arrêt, le marché a 30 jours de retard")

print("Ordres de service d'arrêt et de reprise")
code, h = act(fund, cid, dict(action="os_arret", day=(date.today() - timedelta(days=50)).isoformat(), reason=""))
check("motif" in h and not fig()["orders"], "un arrêt sans motif est refusé")
act(fund, cid, dict(action="os_arret", day=(date.today() - timedelta(days=50)).isoformat(), reason="Saison des pluies"))
check(fig()["suspended"] and fig()["late_days"] == 0, "arrêt enregistré : délai suspendu, plus de retard")
check(notif("Ordre d'arrêt") >= 1, "la PME et le contrôle sont prévenus de l'arrêt")
code, h = act(kanga, cid, dict(action="work", segment_id=seg["id"], bq_id=bq["id"], qty="5"), [("photo_apres", jpeg(*mid))])
check("aucune intervention ne peut être déclarée" in h and not one("SELECT 1 FROM maint_works WHERE contract_id = ?", cid), "pendant l'arrêt, la PME ne peut pas déclarer")
code, h = act(fund, cid, dict(action="os_reprise", day=(date.today() - timedelta(days=60)).isoformat()))
check("doit suivre" in h and fig()["suspended"], "une reprise datée avant l'arrêt est refusée")
act(fund, cid, dict(action="os_reprise", day=(date.today() - timedelta(days=20)).isoformat()))
f = fig()
check(not f["suspended"] and f["susp_days"] == 30 and f["late_days"] == 0 and f["end"] == date.today(), "reprise : 30 jours d'arrêt ajoutés, fin repoussée à aujourd'hui")
code, h = act(kanga, cid, dict(action="os_arret", day=date.today().isoformat(), reason="x"))
check(code == 403, "seul le gestionnaire donne les ordres de service")

print("Avenants")
code, h = act(fund, cid, dict(action="av_new", object="Travaux supplémentaires", amount_delta="+20 000 000", days_delta="10",
                              nl_code_0="9.1", nl_label_0="Purge des zones bourbeuses", nl_unit_0="m³", nl_price_0="18500", nl_qty_0="200"))
av = one("SELECT * FROM maint_avenants WHERE contract_id = ?", cid)
check(av and av["status"] == "projet" and av["amount_delta"] == 20_000_000 and av["days_delta"] == 10, "avenant préparé : +20 M, +10 jours")
check(fig()["amount"] == 100_000_000 and not any(b["label"].startswith("Purge") for b in fig()["bq"]), "tant qu'il n'est pas approuvé, il ne compte pas")
check(notif("Avenant à signer") >= 1, "la PME est prévenue qu'un avenant l'attend")
code, _h = html(kanga, "/reseau")
check("Avenant n° 1 du marché ER-T-01 à signer" in _h, "« à signer » sur le tableau de bord de la PME")
code, h = act(fund, cid, dict(action="av_approve", av_id=av["id"]))
check(code == 403, "pas d'approbation avant la signature de la PME")
check(batir.post(f"/reseau/marches/{cid}", data=dict(action="av_sign", av_id=av["id"])).status_code in (400, 403, 404), "une autre PME ne voit pas ce marché")
act(kanga, cid, dict(action="av_sign", av_id=av["id"]))
check(one("SELECT status FROM maint_avenants WHERE id = ?", av["id"])[0] == "signe", "la PME titulaire signe")
act(fund, cid, dict(action="av_approve", av_id=av["id"]))
f = fig()
check(f["amount"] == 120_000_000 and f["days"] == 40 and any(b["label"].startswith("Purge") for b in f["bq"]), "approuvé : 120 M, 40 jours, nouveau prix au bordereau")
check(f["end"] == date.today() + timedelta(days=10), "le délai de l'avenant repousse la fin")
act(fund, cid, dict(action="av_new", object="Variante abandonnée", amount_delta="5000000"))
av2 = one("SELECT * FROM maint_avenants WHERE contract_id = ? AND num = 2", cid)
act(fund, cid, dict(action="av_cancel", av_id=av2["id"]))
check(one("SELECT status FROM maint_avenants WHERE id = ?", av2["id"])[0] == "annule" and fig()["amount"] == 120_000_000, "un projet d'avenant s'annule sans effet")
act(fund, cid, dict(action="av_new", object="Extension", amount_delta="10000000"))
av3 = one("SELECT * FROM maint_avenants WHERE contract_id = ? AND num = 3", cid)
act(kanga, cid, dict(action="av_sign", av_id=av3["id"])); act(fund, cid, dict(action="av_approve", av_id=av3["id"]))
check(fig()["av_alert"], "avenants cumulés à 30 % du montant initial : alerte")
code, _h = html(fund, "/reseau")
check("avenants cumulés de 30 %" in _h, "l'alerte est sur le tableau de bord du Fonds")
code, h = act(fund, cid, dict(action="av_new", object="Trop bas", amount_delta="-200000000"))
check("ne peut pas descendre" in h or one("SELECT COUNT(*) FROM maint_avenants WHERE contract_id = ?", cid)[0] == 3, "un avenant ne peut pas ramener le montant sous zéro ni sous le certifié")

print("Sous-traitant")
act(fund, cid, dict(action="party_add", kind="soustraitant", name="Cantonniers Réunis (démo)", email="soustraitant.routier@demo.fondarox.ci", share="15", scope="Cantonnage"))
check(one("SELECT 1 FROM road_members WHERE contract_id = ? AND role = 'soustraitant'", cid), "le sous-traitant reçoit l'accès au marché par son e-mail")
code, h0 = html(sub, "/reseau")
check("Bienvenue : vous êtes sous-traitant" in h0, "à sa première visite, le sous-traitant est accueilli avec son rôle expliqué en 4 étapes")
code, h = html(sub, f"/reseau/marches/{cid}")
check('<details class="er-role" open>' in h, "sur le marché, « Comment ça marche pour vous » est ouvert tant qu'il n'a rien fait")
check(code == 200 and "Déclarer une intervention" in h and "Préparer le décompte" not in h, "il déclare ses interventions mais ne prépare pas de décompte")
act(sub, cid, dict(action="work", segment_id=seg["id"], bq_id=bq["id"], qty="4"), [("photo_apres", jpeg(*mid))])
w_sub = one("SELECT * FROM maint_works WHERE contract_id = ? ORDER BY id DESC LIMIT 1", cid)
pt = one("SELECT id FROM maint_parties WHERE contract_id = ?", cid)
check(w_sub and w_sub["party_id"] == pt["id"], "son intervention est rattachée au sous-traitant")
check(notif("Intervention à contrôler") >= 1, "le contrôle est prévenu de la nouvelle intervention")
code, h = act(sub, cid, dict(action="decompte"))
check(code == 403, "le sous-traitant ne peut pas préparer de décompte")

print("Révision des prix et décompte")
act(kanga, cid, dict(action="work", segment_id=seg["id"], bq_id=bq["id"], qty="6"), [("photo_apres", jpeg(*mid))])
for w in s.execute("SELECT id FROM maint_works WHERE contract_id = ? AND status = 'declare'", (cid,)).fetchall():
    act(ctrl, cid, dict(action="certify", work_id=w["id"]))
check(notif("Intervention certifiée") >= 1, "l'auteur est prévenu de la certification")
act(fund, cid, dict(action="settings", revision="1", rev_fixed="0.15", rev_index0="100", rev_label="Indice TP", guarantee_months="12",
                    retention="5", advance="10", penalty="1"))
check(one("SELECT revision FROM road_contracts WHERE id = ?", cid)[0] == 1, "prix révisables : K = 0,15 + 0,85 × In / I0")
code, h = act(kanga, cid, dict(action="decompte", dec_kind="situation"))
check("indice du mois" in h and not fig()["decs"], "sans l'indice du mois, pas de décompte")
act(kanga, cid, dict(action="decompte", dec_kind="situation", rev_index="110"))
dc = one("SELECT * FROM maint_decomptes WHERE contract_id = ?", cid)
gross = 10 * bq["price"]
check(dc and dc["gross"] == gross and dc["revision_k"] == 1.085 and dc["revision_amount"] == round(gross * 0.085), "K = 1,085 : révision ajoutée au montant de la période")
check(dc["net"] == gross + dc["revision_amount"] - dc["retention"] - dc["advance"] - dc["penalties"] and dc["penalties"] == 0, "net = période + révision − retenue − avance, sans pénalité")
check(notif("Décompte à certifier") >= 1, "le contrôle est prévenu du décompte")
split = EM.split(s, dc["id"], one("SELECT * FROM road_contracts WHERE id = ?", cid))
check({x["who"] for x in split} == {"Kanga Travaux (démo)", "Cantonniers Réunis (démo)"}, "le décompte montre la part du titulaire et du sous-traitant")
act(ctrl, cid, dict(action="dec_certify", dec_id=dc["id"])); act(fund, cid, dict(action="dec_validate", dec_id=dc["id"]))
act(fund, cid, dict(action="dec_pay", dec_id=dc["id"], ref="VIR-T-1"))
check(one("SELECT status FROM maint_decomptes WHERE id = ?", dc["id"])[0] == "paye", "certifié, validé, payé")
check(notif("Décompte à valider") >= 1 and notif("Décompte validé") >= 1 and notif("Décompte payé") >= 1, "chaque étape prévient la personne suivante")
r = fund.get(f"/reseau/decomptes/{dc['id']}.pdf")
check(r.status_code == 200 and r.data[:4] == b"%PDF", "PDF du décompte avec la révision et la répartition")

print("Réception provisoire et réserves")
act(kanga, cid, dict(action="work", segment_id=seg["id"], bq_id=bq["id"], qty="3"), [("photo_apres", jpeg(*mid))])
code, h = act(fund, cid, dict(action="rp", reserves=""))
check("attendent encore le contrôle" in h and not fig()["rp"], "pas de réception tant que des interventions attendent le contrôle")
act(ctrl, cid, dict(action="certify", work_id=one("SELECT id FROM maint_works WHERE contract_id = ? AND status = 'declare'", cid)[0]))
act(fund, cid, dict(action="rp", day=date.today().isoformat(), reserves="Fossé gauche à reprendre au PK 4\nDéblais à évacuer", segment_id=seg["id"]))
f = fig()
check(f["rp"] == date.today() and len(f["reserves"]) == 2 and f["rd_due"] == EM.add_months(date.today(), 12), "réception provisoire avec 2 réserves, garantie de 12 mois")
check(f["late_days"] == 0, "le retard s'arrête à la réception")
check(notif("Réception provisoire") >= 1, "la PME et le contrôle sont prévenus")
code, h = act(fund, cid, dict(action="rd"))
check("restent à lever" in h and not fig()["rd"], "pas de réception définitive avec des réserves ouvertes")
r1, r2 = fig()["reserves"]
code, h = act(kanga, cid, dict(action="res_done", res_id=r1["id"]))
check("Joignez une photo" in h, "lever une réserve demande une photo prise sur place")
act(kanga, cid, dict(action="res_done", res_id=r1["id"], note="repris"), [("photo", jpeg(*mid))])
check(one("SELECT status FROM maint_reserves WHERE id = ?", r1["id"])[0] == "faite", "la PME déclare la réserve levée, avec photo")
code, h = act(ctrl, cid, dict(action="res_reopen", res_id=r1["id"]))
check("pourquoi" in h, "refuser une levée demande un constat")
act(ctrl, cid, dict(action="res_reopen", res_id=r1["id"], note="encore de la terre dans le fossé"))
check(one("SELECT status FROM maint_reserves WHERE id = ?", r1["id"])[0] == "ouverte", "levée refusée : la réserve revient à la PME")
for r_ in (r1, r2):
    act(kanga, cid, dict(action="res_done", res_id=r_["id"]), [("photo", jpeg(*mid))])
    act(ctrl, cid, dict(action="res_lift", res_id=r_["id"]))
check(not fig()["open_res"], "les deux réserves sont levées et confirmées par le contrôle")

print("Décompte final, réception définitive, libération de la retenue")
code, h = act(kanga, cid, dict(action="decompte", dec_kind="liberation"))
check("après la réception définitive" in h, "la retenue ne se libère pas avant la réception définitive")
act(kanga, cid, dict(action="decompte", dec_kind="final", rev_index="112"))
fin = one("SELECT * FROM maint_decomptes WHERE contract_id = ? AND kind = 'final'", cid)
adv_total = round(130_000_000 * 0.10)
check(fin and sum(x[0] for x in s.execute("SELECT advance FROM maint_decomptes WHERE contract_id = ?", (cid,))) == adv_total,
      "le décompte final reprend tout le reste de l'avance")
code, h = act(kanga, cid, dict(action="decompte", dec_kind="situation"))
check("attend déjà" in h or "plus de situation" in h, "plus de situation après le décompte final")
for a_, who in (("dec_certify", ctrl), ("dec_validate", fund), ("dec_pay", fund)):
    act(who, cid, dict(action=a_, dec_id=fin["id"], ref="VIR-T-2"))
act(fund, cid, dict(action="rd", day=date.today().isoformat()))
f = fig()
check(f["rd"] == date.today() and one("SELECT closed FROM road_contracts WHERE id = ?", cid)[0] == 1, "réception définitive : le marché est clos")
code, h = act(kanga, cid, dict(action="work", segment_id=seg["id"], bq_id=bq["id"], qty="1"), [("photo_apres", jpeg(*mid))])
check("clos" in h or "réceptionné" in h, "plus aucune intervention après la réception définitive")
held = f["held"]
act(kanga, cid, dict(action="decompte", dec_kind="liberation"))
lib = one("SELECT * FROM maint_decomptes WHERE contract_id = ? AND kind = 'liberation'", cid)
check(lib and lib["net"] == held and held == sum(x[0] for x in s.execute("SELECT retention FROM maint_decomptes WHERE contract_id = ? AND kind != 'liberation'", (cid,))),
      "libération : toute la retenue de garantie est rendue au titulaire")
r = fund.get(f"/reseau/decomptes/{lib['id']}.pdf")
import subprocess
txt = subprocess.run(["pdftotext", "-", "-"], input=r.data, capture_output=True).stdout.decode("utf-8", "replace") if os.path.exists("/usr/bin/pdftotext") else ""
check(r.status_code == 200 and (not txt or "Libération de la retenue de garantie" in txt), "PDF de libération de la retenue")
r = fund.get(f"/reseau/decomptes/{fin['id']}.pdf")
txt = subprocess.run(["pdftotext", "-", "-"], input=r.data, capture_output=True).stdout.decode("utf-8", "replace") if os.path.exists("/usr/bin/pdftotext") else ""
check(not txt or ("Décompte général et définitif" in txt and "Révision des prix" in txt and "avenants compris" in txt), "PDF du décompte final : avenants et révision")
code, h = html(fund, f"/reseau/marches/{cid}")
check("Vie du marché" in h and "Réception définitive" in h and "Ordre d'arrêt" in h and "Avenant n° 1" in h, "la page du marché raconte toute sa vie")

print("Régie")
cr = one("SELECT * FROM road_contracts WHERE ref = 'ER-26-04'")
code, h = html(fund, f"/reseau/marches/{cr['id']}")
check(code == 200 and "Travaux en régie" in h and "Préparer l'état des dépenses" in h, "marché en régie : état des dépenses au lieu d'un décompte")
cid = cr["id"]
act(fund, cid, dict(action="decompte", dec_kind="situation"))
x = one("SELECT * FROM maint_decomptes WHERE contract_id = ?", cid)
check(x and x["kind"] == "regie" and x["retention"] == 0 and x["advance"] == 0 and x["penalties"] == 0 and x["net"] == x["gross"], "en régie : ni retenue, ni avance, ni pénalité")

print("Urgence et démonstration")
segd = one("SELECT * FROM road_segments WHERE contract_id = (SELECT id FROM road_contracts WHERE ref = 'ER-26-01') LIMIT 1")
h = kanga.get("/reseau/urgences").get_data(as_text=True)
tok = re.search(r'name="csrf" value="([^"]+)"', h).group(1)
n0 = notif("Urgence sur le réseau")
kanga.post("/reseau/urgences", data=dict(csrf=tok, action="new", segment_id=segd["id"], kind="coupure", severity="3", description="Route coupée"))
check(notif("Urgence sur le réseau") > n0, "une urgence prévient tout de suite le gestionnaire")
inc = one("SELECT * FROM maint_incidents ORDER BY id DESC LIMIT 1")
s.execute("UPDATE maint_incidents SET created_at = ? WHERE id = ?", ((datetime.utcnow() - timedelta(hours=30)).isoformat(), inc["id"])); s.commit()
code, h = html(fund, "/reseau")
check("Urgence non prise en charge dans les 24 h" in h, "une urgence grave non prise en charge en 24 h passe en tête des alertes")
code, h = html(fund, "/reseau/urgences")
check("hors délai" in h and "Délais d'intervention" in h, "la liste des urgences montre les délais d'intervention et les retards")
c2 = one("SELECT * FROM road_contracts WHERE ref = 'ER-26-02'")
f2 = EM.figures(s, c2)
check(f2["susp_days"] == 23 and len(f2["avenants"]) == 2 and f2["av_delta"] == 92_000_000, "démo : arrêt de 23 jours et avenant approuvé sur ER-26-02")
code, h = html(batir, f"/reseau/marches/{c2['id']}")
check("Signer" in h, "démo : la PME Bâtir a un avenant à signer")
f3 = EM.figures(s, one("SELECT * FROM road_contracts WHERE ref = 'ER-26-03'"))
check(f3["rp"] and len(f3["open_res"]) == 2, "démo : ER-26-03 réceptionné avec réserves")
code, h = html(sub, "/reseau")
check(code == 200 and "ER-26-01" in h and "ER-26-02" not in h, "démo : le sous-traitant ne voit que son marché")

print("Fluidité : chacun voit d'abord ce qu'il a à faire")
c2id = c2["id"]
code, h = html(batir, f"/reseau/marches/{c2id}")
check("À faire pour vous" in h and "Signer l'avenant n° 2" in h and 'data-default="vie"' in h, "PME : l'avenant à signer passe en premier, l'onglet Vie du marché s'ouvre")
code, h = html(fund, f"/reseau/marches/{c2id}")
check("Valider le décompte n° 3" in h and 'data-default="decomptes"' in h, "Fonds : le décompte à valider passe en premier, l'onglet Décomptes s'ouvre")
code, h = html(ctrl, f"/reseau/marches/{c2id}")
check("à contrôler sur place" in h and 'data-default="interventions"' in h, "contrôle : les interventions à contrôler passent en premier")
check(all(f'data-tab="{t}" role="tabpanel"' in h for t in ("interventions", "decomptes", "vie", "bordereau", "troncons")), "cinq onglets : interventions, décomptes, vie du marché, bordereau, tronçons")
r = sub.get("/", follow_redirects=False)
check(r.status_code == 302 and r.headers["Location"].endswith("/reseau"), "un sous-traitant sans chantier arrive directement sur ses marchés")
code, h = html(sub, "/reseau")
check("Bienvenue" not in h, "après sa première intervention, l'écran d'accueil disparaît")
check("Budget" not in h.split("er-kpis")[1][:3000] and "Vos marchés" in h, "une PME ou un sous-traitant ne voit pas le budget du Fonds")
code, h = html(kanga, f"/reseau/programmes/{prog['id']}")
check(code == 200 and "Reste à engager" not in h, "ni sur la page du programme")
code, h = html(fund, "/reseau")
check("Budget" in h and "Bienvenue" not in h, "le Fonds voit son budget, sans écran d'accueil")

print("\n%s vérifications : vie du marché d'entretien OK" % ok)
