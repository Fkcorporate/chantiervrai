"""Pilotage par corps d'état : avancement réel/prévu, attachements → décomptes (certifié par le bureau de contrôle,
validé par le propriétaire, payé par bon à payer), validé = définitif sauf pour le propriétaire, avenants plafonnés,
provisions, estimation du jour, réunions de chantier, liens jamais refusés.
Lancement : python3 test_pilotage_chantier.py
"""
import html as H
import os, re, sys, tempfile
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_pilot_")
import app as A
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
uid = lambda e: one("SELECT id FROM users WHERE email = ?", e)[0]
pid = one("SELECT id FROM projects WHERE name LIKE 'Résidence Les Palmiers%'")[0]
P = f"/chantiers/{pid}"
promo, awa, sub, chef, ami, acq, four = (web(f"{x}@demo.fondarox.ci") for x in
                                        ("promoteur", "awa", "soustraitant", "koffi", "aminata", "acquereur", "quincaillerie"))
lot = {r["trade"]: r for r in s.execute("SELECT * FROM lots WHERE project_id = ?", (pid,))}

print("Corps d'état et tableau de pilotage")
check(set(lot) >= {"vrd", "gros_oeuvre", "electricite", "plomberie", "revetements", "menuiserie"}, "les six corps d'état de la démo")
code, h = page(promo, P + "/pilotage")
check(code == 200 and "Avancement du chantier" in h and "Réel validé" in h and "Prévu à ce jour" in h and "Écart" in h, "réel, prévu, écart")
check('class="pg-chart"' in h and "pg-planned" in h and "pg-real" in h and "pg-est" in h, "courbe en S : prévu, réel, estimation photo")
for t in ("VRD", "Gros œuvre", "Électricité", "Plomberie", "Revêtements", "Menuiserie"):
    assert t in h, t
check(True, "chaque corps d'état a sa carte")
check("Budget et exécution" in h and "Marché initial" in h and "Provisions (sommes à valoir)" in h and "Reste à payer" in h, "budget : marché, avenants, provisions, payé, reste")
for k in ("jour", "semaine", "mois"):
    code, hh = page(promo, P + f"/pilotage?periode={k}")
    assert code == 200 and "Prévu et réalisé par période" in hh, k
check(True, "par jour, par semaine, par mois")
with A.app.test_request_context():
    p = one("SELECT * FROM projects WHERE id = ?", pid)
    ov = PG.overview(s, p)
check(ov["real"] is not None and ov["planned"] is not None and 0 < ov["real"] < 100, f"avancement pondéré par les marchés ({ov['real']:.0f} % réel, {ov['planned']:.0f} % prévu)")
check(PG.scurve(PG.date(2026, 1, 1), PG.date(2026, 1, 11), PG.date(2026, 1, 6)) == 50, "courbe en S : la moitié du temps = la moitié du travail")
check(PG.scurve(PG.date(2026, 1, 1), PG.date(2026, 1, 11), PG.date(2026, 1, 3)) < 20, "lente au début")
f_go = next(f for f in ov["figs"] if f["trade"] == "gros_oeuvre")
check(f_go["has_bq"] and f_go["n_items"] >= 4 and f_go["provision"] > 0, "bordereau avec postes et somme à valoir")
code, h = page(promo, P)
check('class="card pgc"' in h and "Avancement par corps d'état" in h, "carte sur l'accueil du chantier")
code, h = page(chef, P)
check('class="card pgc"' in h, "et chez le chef")

print("Accès")
for who, c in (("bureau de contrôle", awa), ("sous-traitant", sub), ("chef", chef)):
    assert page(c, P + "/pilotage")[0] == 200, who
check(True, "promoteur, bureau de contrôle, sous-traitant, chef")
check(page(ami, P + "/pilotage")[0] == 403 and page(acq, P + "/pilotage")[0] == 403, "personne d'autre (autre propriétaire, acquéreur)")

print("Attachement : soumis → certifié → validé → payé")
el = lot["electricite"]
att = one("SELECT * FROM work_attachments WHERE lot_id = ? AND status = 'soumis'", el["id"])
U = f"{P}/attachements/{att['id']}"
code, h = page(awa, U)
check("Certifier les quantités" in h and "Décompte" in h and "Net à payer" in h, "le bureau de contrôle voit le décompte et peut certifier")
check(post(promo, U, {"action": "validate"}).status_code == 403, "le propriétaire ne valide pas avant la certification")
check(post(sub, U, {"action": "certify"}).status_code == 403, "le sous-traitant ne certifie pas")
post(awa, U, {"action": "certify", "review_note": "Gaines vérifiées au rez-de-chaussée"})
check(one("SELECT status FROM work_attachments WHERE id = ?", att["id"])[0] == "certifie", "certifié")
code, h = page(promo, U)
check("Valider le décompte" in h and "définitif" in h, "le propriétaire peut valider")
check("Gaines vérifiées" in h, "l'avis du bureau de contrôle est affiché")
post(promo, U, {"action": "validate"})
a2 = one("SELECT * FROM work_attachments WHERE id = ?", att["id"])
check(a2["status"] == "valide" and a2["net"] > 0 and a2["validated_at"], "validé, net figé")
check(a2["net"] == a2["period"] - a2["retention"] and a2["period"] == a2["gross"] - a2["previous"], "cumul − précédent − retenue = net")
rp = one("SELECT retention_pct FROM projects WHERE id = ?", pid)[0]
check(a2["retention"] == round(a2["period"] * rp / 100), f"retenue de garantie {rp:g} %")
check(one("SELECT progress FROM lots WHERE id = ?", el["id"])[0] > el["progress"], "l'avancement du lot suit l'attachement validé")
code, h = page(promo, U)
check("Validé par le propriétaire : définitif." not in h and "Rouvrir cet attachement" in h, "le propriétaire peut rouvrir tant que rien n'est payé")
code, h = page(chef, U)
check("Rouvrir" not in h and 'name="q' not in h, "les autres ne peuvent plus rien changer")
check(post(chef, U, {"action": "reopen"}).status_code == 403 and post(chef, U, {"action": "save"}).status_code == 403, "même en forçant")
# bon à payer
code, h = page(promo, f"/paiements/decompte/{att['id']}")
check(code == 200 and "Décompte n°" in h, "bon à payer du décompte")
payee = el["user_id"] or one("SELECT chef_id FROM projects WHERE id = ?", pid)[0]
post(promo, f"/paiements/decompte/{att['id']}", {"amount": str(a2["net"]), "method": "virement", "reference": "VIR-TEST-1"})
rec = one("SELECT * FROM payment_records WHERE kind = 'decompte' AND ref_id = ? ORDER BY id DESC", att["id"])
check(rec and rec["status"] == "declare" and rec["payee_id"] == payee, "paiement déclaré, au bon bénéficiaire (entreprise ou chef)")
check(post(promo, U, {"action": "reopen"}).status_code == 403, "plus de réouverture une fois un paiement déclaré")
payee_web = web(one("SELECT email FROM users WHERE id = ?", payee)[0])
post(payee_web, f"/paiements/recus/{rec['id']}", {"action": "confirm"}, "/paiements/recus")
check(one("SELECT status FROM work_attachments WHERE id = ?", att["id"])[0] == "paye", "réception confirmée : décompte payé")
check(one("SELECT paid FROM lots WHERE id = ?", el["id"])[0] >= a2["net"], "le réglé du lot est à jour")
rows = A.extra_accounting_rows(s, pid)
check(any(r[1] == "decompte" and str(a2["number"]) in r[2] for r in rows), "dans l'export comptable")

print("Brouillon : quantités cumulées, contrôle, renvoi")
rv = lot["revetements"]
dr = one("SELECT * FROM work_attachments WHERE lot_id = ? AND status = 'brouillon'", rv["id"])
UD = f"{P}/attachements/{dr['id']}"
code, h = page(chef, UD)
check('name="q' in h and "Soumettre au bureau de contrôle" in h, "le chef saisit les quantités cumulées")
items = s.execute("SELECT * FROM bq_items WHERE lot_id = ? ORDER BY id", (rv["id"],)).fetchall()
data = {f"q{it['id']}": "0" for it in items}
post(chef, UD, dict(data, action="submit"))
check(one("SELECT status FROM work_attachments WHERE id = ?", dr["id"])[0] == "brouillon", "rien de plus que le précédent : refusé")
data[f"q{items[0]['id']}"] = "1 250,5"
post(chef, UD, dict(data, action="submit"))
a3 = one("SELECT * FROM work_attachments WHERE id = ?", dr["id"])
check(a3["status"] == "soumis" and a3["period"] == round(1250.5 * items[0]["price"]), "virgule et espaces acceptés ; soumis")
code, h = page(promo, UD)
check("Valider le décompte" not in h, "pas de validation avant le bureau de contrôle")
post(awa, UD, {"action": "return", "review_note": ""})
check(one("SELECT status FROM work_attachments WHERE id = ?", dr["id"])[0] == "soumis", "renvoi sans motif refusé")
post(awa, UD, {"action": "return", "review_note": "Carrelage du A02 pas encore jointé"})
check(one("SELECT status FROM work_attachments WHERE id = ?", dr["id"])[0] == "brouillon", "renvoyé pour correction avec motif")
code, h = page(chef, UD)
check("À corriger" in h and "pas encore jointé" in h, "le motif est montré au chef")

print("Marché : bordereau figé après le premier attachement")
UL = f"{P}/pilotage/lots/{lot['gros_oeuvre']['id']}"
code, h = page(promo, UL)
check("Figé depuis le 1er attachement" in h and "Somme à valoir" in h, "marché figé, provisions visibles")
n0 = one("SELECT COUNT(*) FROM bq_items WHERE lot_id = ?", lot["gros_oeuvre"]["id"])[0]
post(promo, UL, {"action": "item_add", "label": "Mur de soutènement", "unit": "m³", "qty": "10", "price": "150 000", "kind": "travaux"})
check(one("SELECT COUNT(*) FROM bq_items WHERE lot_id = ?", lot["gros_oeuvre"]["id"])[0] == n0, "pas de travaux en plus hors avenant")
post(promo, UL, {"action": "item_add", "label": "Somme à valoir : pompage", "unit": "forfait", "qty": "1", "price": "2 000 000", "kind": "provision"})
check(one("SELECT COUNT(*) FROM bq_items WHERE lot_id = ? AND kind = 'provision'", lot["gros_oeuvre"]["id"])[0] >= 2, "une provision peut encore s'ajouter")
check(post(chef, UL, {"action": "item_add", "label": "x", "unit": "u", "qty": "1", "price": "1", "kind": "provision"}).status_code == 403, "le chef ne touche pas au marché figé")
check(post(promo, UL, {"action": "att_new"}).status_code in (302, 303) and
      one("SELECT COUNT(*) FROM work_attachments WHERE lot_id = ? AND status IN ('brouillon','soumis','certifie')", lot["gros_oeuvre"]["id"])[0] == 1,
      "un seul attachement en cours par corps d'état")

print("Estimation du jour")
post(chef, P + "/pilotage", {"action": "estimate_chef", "lot_id": lot["menuiserie"]["id"], "pct": "3", "note": "Premiers dormants posés"}, UL)
e = one("SELECT * FROM progress_estimates WHERE lot_id = ? AND source = 'chef'", lot["menuiserie"]["id"])
check(e and e["pct"] == 3 and e["day"] == PG.today().isoformat(), "le chef donne son estimation du jour")
post(chef, P + "/pilotage", {"action": "estimate_chef", "lot_id": lot["menuiserie"]["id"], "pct": "140"}, UL)
check(one("SELECT pct FROM progress_estimates WHERE id = ?", e["id"])[0] == 3, "entre 0 et 100")
r = post(promo, P + "/pilotage", {"action": "estimate_ia"})
check(r.status_code in (302, 303), "estimation IA sans clé : message clair, pas d'erreur")
code, h = page(promo, f"{P}/pilotage/lots/{lot['gros_oeuvre']['id']}")
check("Ce que montrent les photos" in h and "Photo IA" in h, "ce que l'IA a vu sur les photos")
check(post(sub, P + "/pilotage", {"action": "estimate_chef", "lot_id": lot["gros_oeuvre"]["id"], "pct": "50"}).status_code == 403,
      "le sous-traitant n'estime que son propre lot")

print("Avenants plafonnés")
with A.app.test_request_context():
    cc = PG.change_cap(s, one("SELECT * FROM projects WHERE id = ?", pid))
check(cc["pct"] == 15 and cc["cap"] == round(cc["base"] * 0.15), "plafond 15 % du marché initial")
n_co = one("SELECT COUNT(*) FROM change_orders WHERE project_id = ?", pid)[0]
post(chef, P + "/avenants", {"action": "create", "title": "Piscine", "amount": str(cc["left"] + 1_000_000), "extra_days": "0"})
check(one("SELECT COUNT(*) FROM change_orders WHERE project_id = ?", pid)[0] == n_co, "au-delà du plafond : refusé")
post(chef, P + "/avenants", {"action": "create", "title": "Auvent d'entrée", "amount": "2 000 000", "extra_days": "3"})
check(one("SELECT COUNT(*) FROM change_orders WHERE project_id = ?", pid)[0] == n_co + 1, "dans le plafond : accepté")
code, h = page(promo, P + "/avenants")
check("Plafond des avenants" in h and "15 %" in h, "plafond affiché")
check(h.count('name="action" value="create"') == 1 and "<title>Travaux supplémentaires" in h and "<form" not in h.split("</title>")[0],
      "le formulaire du propriétaire est dans la page, plus dans le titre de l'onglet")
post(promo, P + "/pilotage", {"action": "settings", "co_cap_pct": "120", "meeting_days": "7"})
check(one("SELECT co_cap_pct FROM projects WHERE id = ?", pid)[0] == 15, "jamais plus de 100 %")
post(promo, P + "/pilotage", {"action": "settings", "co_cap_pct": "25", "meeting_days": "14"})
check(tuple(one("SELECT co_cap_pct, meeting_days FROM projects WHERE id = ?", pid)) == (25, 14), "le propriétaire règle le plafond et le rythme des réunions")
check(post(chef, P + "/pilotage", {"action": "settings", "co_cap_pct": "100", "meeting_days": "7"}).status_code == 403, "lui seul")

print("Réunions de chantier")
code, h = page(promo, P + "/reunions")
check("Réunions de chantier" in h and "Actions à faire" in h and "Compte rendu" in h, "liste, actions ouvertes, comptes rendus")
mp = one("SELECT * FROM site_meetings WHERE project_id = ? AND status = 'prevue'", pid)
UM = f"{P}/reunions/{mp['id']}"
code, h = page(chef, UM)
check("Ordre du jour préparé" in h and "Retards à rattraper" in h and "Décomptes en cours" in h and "Avenants proposés" in h, "ordre du jour préparé tout seul")
post(chef, UM, {"action": "save", "present": ["Koffi Yao", "Awa Diallo"], "others": "M. Kouassi (mairie)", "notes": "Pose des menuiseries avancée d'une semaine.",
                "place": "Bungalow", "held_on": mp["held_on"]})
post(chef, UM, {"action": "act_add", "label": "Livrer le carrelage du bâtiment B", "who": "Déco Sol Abidjan", "due": "2027-01-10", "lot_id": lot["revetements"]["id"]})
act = one("SELECT * FROM meeting_actions WHERE meeting_id = ? ORDER BY id DESC", mp["id"])
check(act and act["lot_id"] == lot["revetements"]["id"] and act["due"] == "2027-01-10", "action avec responsable, échéance et corps d'état")
nb_before = one("SELECT COUNT(*) FROM notifications")[0]
post(chef, UM, {"action": "close"})
m2 = one("SELECT * FROM site_meetings WHERE id = ?", mp["id"])
check(m2["status"] == "tenue" and m2["snapshot"] and "M. Kouassi" in m2["attendees"], "réunion close, avancement figé, présents gardés")
check(one("SELECT COUNT(*) FROM notifications")[0] > nb_before, "compte rendu envoyé aux intervenants")
code, h = page(awa, UM)
check("Pose des menuiseries avancée" in h and "Avancement le jour de la réunion" in h, "compte rendu lisible par tous")
post(awa, UM, {"action": "act_toggle", "act_id": act["id"]})
check(one("SELECT done_at FROM meeting_actions WHERE id = ?", act["id"])[0], "action cochée faite")
check(post(acq, UM, {"action": "act_toggle", "act_id": act["id"]}).status_code == 403, "l'acquéreur n'y a pas accès")
post(promo, P + "/reunions", {"held_on": "2027-01-05", "place": "Visio"})
check(one("SELECT COUNT(*) FROM site_meetings WHERE project_id = ? AND status = 'prevue'", pid)[0] == 1, "nouvelle réunion prévue")

print("Étape validée : définitive, sauf pour le propriétaire")
AMI, KOF = uid("aminata@demo.fondarox.ci"), uid("koffi@demo.fondarox.ci")
with A.app.app_context():
    p2 = A.create_project(s, AMI, "Maison test pilotage", "Yopougon", 5.34, -4.07, 60, [("Fondations", 10_000_000, 20), ("Élévation", 20_000_000, 30)],
                          "2026-11-01", pay_mode="suivi")
s.execute("UPDATE projects SET chef_id = ? WHERE id = ?", (KOF, p2)); s.commit()
st = one("SELECT id FROM steps WHERE project_id = ? ORDER BY position", p2)[0]
s.execute("UPDATE steps SET status = 'versement' WHERE id = ?", (st,)); s.commit()
SU = f"/chantiers/{p2}/etapes/{st}"
code, h = page(ami, SU)
check("Étape validée : définitive" in h and "Rouvrir" in h, "le propriétaire voit qu'elle est définitive et peut la rouvrir")
code, h = page(chef, SU)
check("Seul le propriétaire peut encore la rouvrir" in h and ">Rouvrir<" not in h, "le chef ne peut pas")
check(post(chef, f"{SU}/rouvrir", {}, SU).status_code == 403, "même en forçant")
post(ami, f"{SU}/rouvrir", {}, SU)
check(one("SELECT status FROM steps WHERE id = ?", st)[0] == "declare", "rouverte : de nouveau à valider")
s.execute("UPDATE steps SET status = 'versement' WHERE id = ?", (st,))
s.execute("INSERT INTO payment_records (project_id, kind, ref_id, payer_id, payee_id, amount, method, reference, status, created_at) "
          "VALUES (?,?,?,?,?,?,?,?,?,?)", (p2, "etape", st, AMI, KOF, 1000, "virement", "X", "declare", A.now_iso())); s.commit()
post(ami, f"{SU}/rouvrir", {}, SU)
check(one("SELECT status FROM steps WHERE id = ?", st)[0] == "versement", "plus de réouverture une fois un paiement déclaré")
code, h = page(ami, f"/chantiers/{p2}/pilotage")
check(code == 200 and "Ranger mes étapes par corps d'état" in h, "un chantier sans corps d'état propose de les créer")
post(ami, f"/chantiers/{p2}/pilotage", {"action": "init_trades"})
nl = one("SELECT COUNT(*) FROM lots WHERE project_id = ?", p2)[0]
check(nl >= 2 and one("SELECT COUNT(*) FROM steps WHERE project_id = ? AND lot_id IS NULL", p2)[0] == 0, f"étapes rangées en {nl} corps d'état d'un clic")
check(post(chef, f"/chantiers/{p2}/pilotage", {"action": "init_trades"}).status_code == 403, "par le propriétaire seulement")

print("Liens : jamais un lien qui finit en refus")
code, h = page(promo, "/")
check("/chantiers/nouveau" in h and page(promo, "/chantiers/nouveau")[0] == 200, "le promoteur crée un chantier d'entreprise (plus de 403)")
oid = one("SELECT id FROM orders LIMIT 1")
if oid:
    code, h = page(four, f"/commandes/{oid[0]}")
    check(code == 200 and f'href="/chantiers/{one("SELECT project_id FROM orders WHERE id = ?", oid[0])[0]}"' not in h, "le fournisseur ne voit plus de lien vers un chantier fermé")
code, h = page(acq, "/mon-logement")
check(f'href="/chantiers/{pid}"' not in h, "l'acquéreur non plus")
code, h = page(ami, "/compte")
check('class="frame-switch"' in h and h.index('class="frame-switch"') > h.index("</form>"), "Standard / Expert : formulaire à part (il était imbriqué et ne marchait pas)")

print(f"\n{ok} vérifications : pilotage par corps d'état OK")
