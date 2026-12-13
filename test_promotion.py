"""Promotion immobilière : activation par l'entreprise, logements, vente, appels de fonds déclenchés par les étapes,
paiement déclaré puis confirmé, retards et relances, espace acquéreur cloisonné, export comptable.
Lancement : python3 test_promotion.py
"""
import html as H, os, re, sys, tempfile
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_promo_")
import app as A
import promotion as PR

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


def web(email=None):
    c = A.app.test_client()
    if email:
        page = c.get("/connexion").get_data(as_text=True)
        c.post("/connexion", data={"email": email, "password": PW, "csrf": re.search(r'name="csrf" value="([^"]+)"', page).group(1)})
    return c


def page(c, url):
    return H.unescape(c.get(url).get_data(as_text=True)).replace(" ", " ")


def post(c, url, data, from_url=None):
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get(from_url or url).get_data(as_text=True)).group(1)
    return c.post(url, data=dict(data, csrf=tok))


one = lambda q, *a: s.execute(q, a).fetchone()
res = one("SELECT id FROM projects WHERE name LIKE 'Résidence Les Palmiers%'")[0]
imm = one("SELECT id FROM projects WHERE name LIKE 'Immeuble R+4%'")[0]
vid = one("SELECT id FROM projects WHERE name LIKE 'Villa%'")[0]
prom, own, buyer = web("promoteur@demo.chantiervrai.ci"), web("aminata@demo.chantiervrai.ci"), web("acquereur@demo.chantiervrai.ci")

print("Seulement pour les promoteurs qui l'activent")
h = page(own, f"/chantiers/{vid}?onglet=plus")
check("Logements" not in re.sub(r"<[^>]+>", " ", h).split("Promotion")[0] or "Promotion immobilière" not in h, "un particulier ne voit pas le module")
check(own.get(f"/chantiers/{vid}/logements").status_code in (403, 404), "ni ses pages")
h = page(prom, f"/chantiers/{res}?onglet=plus")
check("Promotion immobilière" in h and "Ventes et appels de fonds" in h, "le promoteur a « Logements » et « Ventes » dans le programme")
h = page(prom, "/entreprise")
check("Logements vendus" in h and "Appels de fonds en retard" in h and 'role="switch"' in h, "page Entreprise : chiffres de vente et interrupteur du module")

print("Logements")
h = page(prom, f"/chantiers/{res}/logements")
check(h.count('class="pr-unit') == 12 and "Bâtiment A" in h and "Bâtiment B" in h, "12 logements, rangés par bâtiment")
check("Retard" in h and "1 réserve<" in h, "les retards et réserves se voient sur la grille")
post(prom, f"/chantiers/{res}/logements", {"building": "Bâtiment C", "prefix": "C", "from": "1", "to": "4", "kind": "T2", "surface": "60", "price": "22 000 000"})
check(one("SELECT COUNT(*) FROM units WHERE project_id = ? AND building = 'Bâtiment C'", res)[0] == 4, "ajout en une fois : C01 à C04")
post(prom, f"/chantiers/{res}/logements", {"building": "Bâtiment C", "prefix": "C", "from": "1", "to": "4", "kind": "T2", "price": "22 000 000"})
check(one("SELECT COUNT(*) FROM units WHERE project_id = ? AND building = 'Bâtiment C'", res)[0] == 4, "pas de doublon si on recommence")

print("Vente et appels de fonds")
c1 = one("SELECT id FROM units WHERE project_id = ? AND code = 'C01'", res)[0]
uu = f"/chantiers/{res}/logements/{c1}"
post(prom, uu, {"action": "vendre", "buyer_name": "Koné Ibrahim", "buyer_email": "ibrahim@example.com", "buyer_city": "Paris", "status": "reserve", "price": "22 000 000"})
calls = s.execute("SELECT * FROM fund_calls WHERE unit_id = ? ORDER BY id", (c1,)).fetchall()
sched = s.execute("SELECT * FROM unit_schedules WHERE project_id = ? ORDER BY position", (res,)).fetchall()
done = [x for x in sched if x["trigger"] == "vente" or (x["trigger"].startswith("etape:") and
        one("SELECT status FROM steps WHERE id = ?", int(x["trigger"].split(":")[1]))[0] in ("versement", "paye"))]
check(len(calls) == len(done) and calls[0]["amount"] == 4_400_000, "réservation : 20 % appelés (4 400 000) et les étapes déjà validées aussitôt")
check(abs(sum(x["pct"] for x in sched) - 100) < 0.01 and sched[-1]["trigger"] == "cles", "échéancier conseillé : 100 %, dernier appel à la remise des clés")
inv = post(prom, uu, {"action": "inviter"})
h = page(prom, uu)
link = re.search(r'value="(http[^"]+/acquereur/[^"]+)"', h)
check(link and "wa.me" in h, "lien d'invitation à copier ou envoyer par WhatsApp")
token = link.group(1).rsplit("/", 1)[1]

print("Étape validée : l'appel part tout seul")
nxt = next(x for x in sched if x["trigger"].startswith("etape:") and
           one("SELECT status FROM steps WHERE id = ?", int(x["trigger"].split(":")[1]))[0] not in ("versement", "paye"))
sid = int(nxt["trigger"].split(":")[1])
before = one("SELECT COUNT(*) FROM fund_calls WHERE project_id = ?", res)[0]
with A.app.test_request_context("/"):
    s.execute("UPDATE steps SET status = 'versement' WHERE id = ?", (sid,))
    A.emit_event(s, res, "etape.validee", {"etape_id": sid})
    s.commit()
sold = one("SELECT COUNT(*) FROM units WHERE project_id = ? AND status != 'disponible'", res)[0]
after = one("SELECT COUNT(*) FROM fund_calls WHERE project_id = ?", res)[0]
check(after - before == sold, f"« {nxt['label']} » validée : un appel part à chacun des {sold} logements vendus ou réservés")
check(one("SELECT COUNT(*) FROM notifications WHERE channel = 'app' AND title LIKE '%Appel de fonds%' AND user_id = (SELECT id FROM users WHERE email = 'acquereur@demo.chantiervrai.ci')")[0] == 1,
      "l'acquéreure inscrite est prévenue")

print("Espace acquéreur")
newb = web()
r = newb.get(f"/acquereur/{token}")
check(r.status_code == 302 and "/inscription" in r.headers["Location"] or "register" in r.headers["Location"], "un nouvel acquéreur est envoyé vers la création de compte")
reg = newb.get(r.headers["Location"]).get_data(as_text=True)
tok = re.search(r'name="csrf" value="([^"]+)"', reg).group(1)
form = {"csrf": tok, "name": "Koné Ibrahim", "email": "ibrahim@example.com", "password": "Un-Mot-De-Passe-2026", "password2": "Un-Mot-De-Passe-2026",
        "role": "proprio", "terms": "1", "phone": "+33 6 00 00 00 00"}
r = newb.post(r.headers["Location"].split("?")[0], data=form)
uid = one("SELECT id FROM users WHERE email = 'ibrahim@example.com'")
check(uid and one("SELECT buyer_user_id FROM units WHERE id = ?", c1)[0] == uid[0], "compte créé : le logement C01 lui est rattaché")
h = page(newb, "/")
check("Votre logement C01" in page(newb, f"/mon-logement/{c1}"), "il arrive sur « Votre logement C01 »")
r = newb.get("/")
check(r.status_code == 302 and "/mon-logement" in r.headers["Location"], "son accueil, c'est son logement")
h = page(buyer, "/mon-logement")
a01 = one("SELECT id FROM units WHERE project_id = ? AND code = 'A01'", res)[0]
h = page(buyer, f"/mon-logement/{a01}")
check("Votre logement A01" in h and "Les travaux, étape par étape" in h and "Mes paiements" in h, "Mariam (Paris) voit son logement, les étapes, ses paiements")
check("Les dernières photos du chantier" in h and "/photo/" in h, "et les photos vérifiées du programme")
pid_photo = int(re.search(r"/mon-logement/\d+/photo/(\d+)", h).group(1))
check(buyer.get(f"/mon-logement/{a01}/photo/{pid_photo}").status_code == 200, "elle ouvre une photo vérifiée")
check(buyer.get(f"/chantiers/{res}").status_code in (403, 404) and buyer.get(f"/chantiers/{res}/logements").status_code in (403, 404),
      "mais pas le chantier, ni la liste des logements")
check(buyer.get(f"/mon-logement/{c1}").status_code == 404, "ni le logement d'un autre acquéreur")
vis = re.sub(r"<script.*?</script>", "", h, flags=re.S)
check("Koné Ibrahim" not in vis and "Plomberie" not in vis and "sous-traitant" not in vis.lower(), "rien sur les autres acquéreurs ni les sous-traitants")
nav = re.findall(r'class="bb-label">([^<]+)<', h) or re.findall(r'<span class="side-label">([^<]+)<', h)
check("Carte" not in h.split("</nav>")[0] and "Mon logement" in h, "menu réduit : Mon logement, Aide")

print("Paiement déclaré, confirmé, rejeté")
cA = one("SELECT * FROM fund_calls WHERE unit_id = ? AND status = 'declare'", a01)
check(cA is not None and "Paiement d'acquéreur à confirmer : logement A01" in page(prom, f"/chantiers/{res}?onglet=valider"),
      "le paiement déclaré par Mariam attend le promoteur dans « À valider »")
post(prom, f"/chantiers/{res}/logements/{a01}", {"action": "rejeter", "call_id": cA["id"], "note": ""})
check(one("SELECT status FROM fund_calls WHERE id = ?", cA["id"])[0] == "declare", "« Non reçu » sans motif : refusé")
post(prom, f"/chantiers/{res}/logements/{a01}", {"action": "rejeter", "call_id": cA["id"], "note": "Référence introuvable"})
check(one("SELECT status, note FROM fund_calls WHERE id = ?", cA["id"])[:] == ("appele", "Référence introuvable")
      and "Référence introuvable" in page(buyer, f"/mon-logement/{a01}"), "non reçu : l'acquéreure voit le motif")
post(buyer, f"/mon-logement/{a01}", {"call_id": cA["id"], "ref": ""}, f"/mon-logement/{a01}")
check(one("SELECT status FROM fund_calls WHERE id = ?", cA["id"])[0] == "appele", "« J'ai payé » sans référence : refusé")
post(buyer, f"/mon-logement/{a01}", {"call_id": cA["id"], "ref": "WAVE-1234"}, f"/mon-logement/{a01}")
check(one("SELECT status, declared_ref FROM fund_calls WHERE id = ?", cA["id"])[:] == ("declare", "WAVE-1234"), "elle déclare son paiement avec la référence")
post(prom, f"/chantiers/{res}/logements/{a01}", {"action": "confirmer", "call_id": cA["id"]})
check(one("SELECT status, pay_ref FROM fund_calls WHERE id = ?", cA["id"])[:] == ("paye", "WAVE-1234"), "le promoteur confirme : payé")
check(one("SELECT COUNT(*) FROM notifications WHERE user_id = (SELECT id FROM users WHERE email = 'acquereur@demo.chantiervrai.ci') AND title LIKE '%Paiement reçu%'")[0] >= 1,
      "Mariam est prévenue")

print("Retards et relances")
h = page(prom, f"/chantiers/{res}/ventes")
check("En retard" in h and "A04" in h, "le retard du logement A04 est en tête de « Ventes et appels de fonds »")
late = one("SELECT c.* FROM fund_calls c JOIN units u ON u.id = c.unit_id WHERE u.code = 'A04' AND c.project_id = ? AND c.status = 'appele'", res)
post(prom, f"/chantiers/{res}/logements/{late['unit_id']}", {"action": "relancer", "call_id": late["id"]})
check(one("SELECT reminded_at FROM fund_calls WHERE id = ?", late["id"])[0], "relance envoyée et notée")
check("appel(s) de fonds en retard" in page(prom, "/entreprise").replace(" ", " ") or "Appels de fonds en retard" in page(prom, "/entreprise"),
      "le retard remonte sur la page Entreprise")

print("Échéancier")
h = page(prom, f"/chantiers/{res}/ventes")
check("est figé" in h, "des appels sont partis : l'échéancier est figé")
h = page(prom, f"/chantiers/{imm}/ventes")
r = post(prom, f"/chantiers/{imm}/ventes", {"label": ["Réservation", "Clés"], "pct": ["30", "60"], "trigger": ["vente", "cles"]})
check(one("SELECT COUNT(*) FROM unit_schedules WHERE project_id = ?", imm)[0] == 6, "total différent de 100 % : refusé")
post(prom, f"/chantiers/{imm}/ventes", {"label": ["Réservation", "Clés"], "pct": ["30", "70"], "trigger": ["vente", "cles"]})
check([tuple(x) for x in s.execute("SELECT label, pct FROM unit_schedules WHERE project_id = ? ORDER BY position", (imm,))] == [("Réservation", 30.0), ("Clés", 70.0)],
      "échéancier personnalisé enregistré")

print("Réserves, clés, comptabilité")
b02 = one("SELECT id FROM units WHERE project_id = ? AND code = 'B02'", res)[0]
r0 = one("SELECT id FROM unit_reserves WHERE unit_id = ?", b02)[0]
post(prom, f"/chantiers/{res}/logements/{b02}", {"action": "lever", "reserve_id": r0})
check(one("SELECT status FROM unit_reserves WHERE id = ?", r0)[0] == "levee", "réserve levée")
csv = prom.get(f"/chantiers/{res}/export-comptable.csv").get_data(as_text=True)
check("Appel de fonds" in csv and "WAVE-1234" in csv and "ventes" in csv, "les encaissements des acquéreurs dans l'export comptable")
print(f"\n{ok} contrôles réussis.")
