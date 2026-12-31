"""Béton, réception et garanties (qualite.py) : point d'arrêt avant coulage, essais du béton, réception avec réserves, retenue de garantie
et pénalités de retard.
Lancement : CV_SYNC=1 python3 test_beton_reception.py
"""
import io, os, re, sys, tempfile
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = os.environ.get("CV_TEST_DIR") or tempfile.mkdtemp(prefix="cv_test_")

import numpy as np
from PIL import Image

import app as A

A.app.config["TESTING"] = True
SITE = (5.3521, -3.8892)
PW = "Bingerville-2026"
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


def html(r):
    import html as H
    return H.unescape(r.get_data(as_text=True)).replace("\u00a0", " ")   # espaces insécables d'affichage


db = A.connect()


def one(sql, *a):
    return db.execute(sql, a).fetchone()


def jpg(seed):
    b = io.BytesIO()
    Image.fromarray(np.random.default_rng(seed).integers(0, 255, (240, 320, 3), dtype=np.uint8)).save(b, "JPEG")
    return b.getvalue()


now_ms = lambda: datetime.now(timezone.utc).timestamp() * 1000
own, chef, ctrl = A.app.test_client(), A.app.test_client(), A.app.test_client()
for c, role, email, extra in [(own, "proprio", "q-o@x.ci", {}), (chef, "chef", "q-c@x.ci", {"phone": "0700000000"}),
                              (ctrl, "inspecteur", "q-b@x.ci", {"zone": "Abidjan", "tarif": "50000"})]:
    post(c, "/inscription", dict(terms="1", role=role, name=email[:3].upper(), email=email, password=PW, **extra), "/inscription")
ctrl_id = one("SELECT id FROM users WHERE email = 'q-b@x.ci'")[0]
data = dict(name="Villa qualité", address="Bingerville", lat=str(SITE[0]), lng=str(SITE[1]), radius="100", pay_mode="manuel",
            start_date=(datetime.now() - timedelta(days=200)).date().isoformat(), kind="prive", csrf=tok(own, "/chantiers/nouveau"))
for i, (n, a, dd) in enumerate(A.DEFAULT_STEPS):
    data[f"step_name_{i}"], data[f"step_amount_{i}"], data[f"step_days_{i}"] = n, str(a), str(dd)
pid = int(own.post("/chantiers/nouveau", data=data).headers["Location"].rstrip("/").split("/")[-1])
code = one("SELECT invite_code FROM projects WHERE id = ?", pid)[0]
post(chef, "/rejoindre", dict(code=code))
steps = db.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY position", (pid,)).fetchall()
hub = f"/chantiers/{pid}/beton-reception"
BET, RES, GAR = f"{hub}/beton", f"{hub}/reserves", f"{hub}/garanties"


def proof(seed):
    tk = re.search(r'name="capture_token" value="([^"]+)"', html(chef.get(f"/chantiers/{pid}"))).group(1)
    d = dict(tz_offset="0", lat=str(SITE[0]), lng=str(SITE[1]), photo=(io.BytesIO(jpg(seed)), f"p{seed}.jpg"), capture="app",
             capture_token=tk, captured_at=str(now_ms()), client_now=str(now_ms()))
    return html(post(chef, f"/chantiers/{pid}/preuves", d, f"/chantiers/{pid}", files=True))


def last_pour():
    return one("SELECT * FROM pours WHERE project_id = ? ORDER BY id DESC", pid)


print("Garanties du contrat")
end = (datetime.now(timezone.utc) - timedelta(days=10)).date().isoformat()   # même horloge que qualite.penalty_state (UTC)
h = html(post(own, GAR, dict(action="regler", retention_pct="5", penalty_permille="1", penalty_cap_pct="10", contract_end=end), hub))
check("Garanties enregistrées" in h, "le propriétaire règle retenue 5 %, pénalité 1 ‰ par jour, plafond 10 %")
check("Retenue de 0 à 10" in html(post(own, GAR, dict(action="regler", retention_pct="30", penalty_permille="1",
                                                       penalty_cap_pct="10"), hub)), "retenue de 30 % refusée")
check(post(chef, GAR, dict(action="regler", retention_pct="0", penalty_permille="0", penalty_cap_pct="0"), "/").status_code == 403,
      "le chef ne règle pas les garanties")
with A.app.test_request_context():
    import qualite as Q
    pen = Q.penalty_state(db, one("SELECT * FROM projects WHERE id = ?", pid))
check(pen["days"] == 10 and pen["due"] == 10 * 15_500_000 // 1000, "10 jours de retard : 155 000 FCFA de pénalités dues")

print("Point d'arrêt avant coulage (sans contrôleur : le propriétaire valide à distance)")
h = html(post(chef, BET, dict(action="demander", step_id=steps[0]["id"], element="Semelles", concrete_class="C25/30"), hub))
check("Envoyez d'abord des photos du ferraillage" in h, "pas de demande sans photo du ferraillage")
check("vérifiée" in proof(1), "photo du ferraillage envoyée comme preuve")
post(chef, BET, dict(action="demander", step_id=steps[0]["id"], element="Semelles", concrete_class="C25/30"), hub)
po = last_pour()
check(po["status"] == "arret" and po["hold_proofs"], "point d'arrêt demandé avec les photos du jour")
check(one("SELECT COUNT(*) FROM notifications WHERE title LIKE '%Point d''arrêt%'")[0] >= 1, "le propriétaire est prévenu")
check(post(chef, BET, dict(action="valider_arret", pour_id=po["id"]), hub).status_code == 200 and last_pour()["status"] == "arret",
      "le chef ne valide pas son propre ferraillage")
check("Dites ce qu'il faut reprendre" in html(post(own, BET, dict(action="refuser_arret", pour_id=po["id"]), hub)),
      "refus sans motif impossible")
vals = html(own.get(f"/chantiers/{pid}?onglet=valider"))
check("Ferraillage à vérifier : Semelles" in vals, "la demande apparaît dans « À valider »")
check("À décider" in html(own.get("/")) and "Ferraillage à vérifier : Semelles" in html(own.get("/decider")), "et dans la pile « À décider » de l'accueil, avec le nom du chantier")
h = html(post(own, BET, dict(action="valider_arret", pour_id=po["id"]), hub))
check("Cochez chaque point" in h and last_pour()["status"] == "arret",
      "à distance, le propriétaire doit cocher les 4 points vus sur les photos")
post(own, BET, dict(action="valider_arret", pour_id=po["id"], vu_cales="1", vu_espacement="1", vu_ligatures="1",
                    vu_coffrage="1"), hub)
po = last_pour()
check(po["status"] == "pret" and po["hold_remote"] == 1 and "Vu sur les photos" in (po["hold_note"] or ""),
      "validé à distance sur photos, et marqué comme tel")
check("Vous pouvez couler : Semelles" in html(chef.get(hub)), "le chef voit qu'il peut couler")

print("Coulage et essai d'affaissement")
check("Indiquez l'affaissement" in html(post(chef, BET, dict(action="coulage", pour_id=po["id"]), hub)), "affaissement obligatoire")
post(chef, BET, dict(action="coulage", pour_id=po["id"], slump_mm="200", samples="2", lab="LBTP"), hub)
po = last_pour()
with A.app.test_request_context():
    flags = [A.I18N.render(t) for _s, t in Q.pour_flags(dict(po))]
check(po["status"] == "coule" and any("trop liquide" in f for f in flags) and any("Moins de 3" in f for f in flags),
      "200 mm : béton trop liquide signalé ; 2 éprouvettes : signalé")
check("vérifiée" in proof(2), "nouvelles photos du ferraillage (deuxième série de semelles)")
post(chef, BET, dict(action="demander", step_id=steps[0]["id"], element="Semelles série 2"), hub)
po2 = last_pour()
post(chef, BET, dict(action="coulage", pour_id=po2["id"], slump_mm="120", samples="3", lab="LBTP"), hub)
po2 = last_pour()
check(po2["without_hold"] == 1, "coulé avant la validation : marqué « sans validation du ferraillage »")
check(one("SELECT COUNT(*) FROM notifications WHERE title LIKE '%Coulé sans validation%'")[0] >= 1, "le propriétaire est alerté")

print("Paiement d'une étape en béton : retenue et pénalités")
post(chef, f"/chantiers/{pid}/etapes/{steps[0]['id']}/declarer", {}, f"/chantiers/{pid}")
etapes = f"/chantiers/{pid}?onglet=etapes"
h = html(post(own, f"/chantiers/{pid}/etapes/{steps[0]['id']}/valider", dict(override="1"), etapes))
st = one("SELECT * FROM steps WHERE id = ?", steps[0]["id"])
check(st["status"] == "paye" and st["retention"] == 150_000 and st["penalty"] == 155_000,
      "fondations 3 000 000 : 150 000 retenus, 155 000 de pénalités déduites")
with A.app.test_request_context():
    due = A.payment_due(db, "etape", steps[0]["id"])
check(due["amount"] == 3_000_000 - 150_000 - 155_000, "le bon à payer porte le montant net")
check("Retenue de garantie (5 %)" in html(own.get(f"/chantiers/{pid}/decompte")), "le décompte montre la retenue")

print("Étape en béton sans coulage déclaré : bloquée")
proof(3)
post(chef, f"/chantiers/{pid}/etapes/{steps[1]['id']}/declarer", {}, f"/chantiers/{pid}")
db.execute("UPDATE step_checks SET status = 'conforme' WHERE step_id = ?", (steps[1]["id"],)); db.commit()
h = html(post(own, f"/chantiers/{pid}/etapes/{steps[1]['id']}/valider", {}, etapes))
check("Aucun coulage déclaré" in h and one("SELECT status FROM steps WHERE id = ?", steps[1]["id"])[0] == "declare",
      "soubassement sans essai d'affaissement ni éprouvettes : paiement bloqué")
sp = html(own.get(f"/chantiers/{pid}/etapes/{steps[1]['id']}"))
check('id="beton"' in sp and "Payer quand même, sans essai du béton" in sp and "Versé maintenant" in sp,
      "page de l'étape : le motif, la retenue, et le choix de payer quand même")
post(own, f"/chantiers/{pid}/etapes/{steps[1]['id']}/valider", dict(override="1"), etapes)
check(one("SELECT status FROM steps WHERE id = ?", steps[1]["id"])[0] == "paye"
      and one("SELECT COUNT(*) FROM activity WHERE project_id = ? AND text LIKE '%sans essai du béton%'", pid)[0] == 1,
      "le propriétaire paie quand même : c'est noté dans l'historique")
check(one("SELECT penalty FROM steps WHERE id = ?", steps[1]["id"])[0] == 0, "les pénalités ne sont pas déduites deux fois")

print("Résultats du laboratoire")
h = html(post(chef, BET, dict(action="resultat", pour_id=po2["id"], r28="22"), hub))
check("Joignez le procès-verbal" in h, "résultat à 28 jours sans procès-verbal refusé")
post(chef, BET, dict(action="resultat", pour_id=po2["id"], r7="15", r28="22", file=(io.BytesIO(b"%PDF-1.4 pv"), "pv.pdf")), hub, files=True)
po2 = last_pour()
check(po2["result_from_chef"] == 1 and po2["status"] == "coule", "saisi par l'entreprise : à confirmer, pas encore pris en compte")
post(own, BET, dict(action="confirmer_resultat", pour_id=po2["id"]), hub)
po2 = last_pour()
check(po2["status"] == "ko", "22 MPa pour un C25/30 : béton non conforme")
essai = one("SELECT status, value FROM step_checks WHERE step_id = ? AND kind = 'essai'", steps[0]["id"])
check(essai and tuple(essai) == ("non_conforme", 22.0), "le contrôle « essai béton » de l'étape est rempli")
check(one("SELECT COUNT(*) FROM notifications WHERE title LIKE '%Béton non conforme%'")[0] >= 1, "alerte envoyée")
proof(4)
post(chef, f"/chantiers/{pid}/etapes/{steps[2]['id']}/declarer", {}, f"/chantiers/{pid}")
h = html(post(own, f"/chantiers/{pid}/etapes/{steps[2]['id']}/valider", dict(override="1"), etapes))
check("résistance du béton de « Semelles série 2 » est insuffisante" in h
      and one("SELECT status FROM steps WHERE id = ?", steps[2]["id"])[0] == "declare",
      "tant que l'expertise n'est pas faite, plus aucun paiement, même en forçant")
check("Décrivez la décision" in html(post(own, BET, dict(action="traiter", pour_id=po2["id"]), hub)), "décision d'expertise obligatoire")
post(own, BET, dict(action="traiter", pour_id=po2["id"], note="Carottage : 26 MPa en place, conforme"), hub)
check(last_pour()["status"] == "ko_traite", "expertise enregistrée : les paiements peuvent reprendre")

print("Avec un contrôleur sur le chantier")
db.execute("UPDATE users SET verified = 1 WHERE id = ?", (ctrl_id,)); db.commit()
post(own, f"/chantiers/{pid}/membres", dict(email="q-b@x.ci", role="controleur"), f"/chantiers/{pid}?onglet=dossier")
post(chef, BET, dict(action="demander", step_id=steps[2]["id"], element="Dalle basse"), hub)
po3 = last_pour()
check("Le contrôleur du chantier valide" in html(post(own, BET, dict(action="valider_arret", pour_id=po3["id"]), hub)),
      "le propriétaire ne valide plus à la place du contrôleur")
post(ctrl, BET, dict(action="valider_arret", pour_id=po3["id"], note="Enrobage correct"), hub)
po3 = last_pour()
names = [A.I18N.render(c["name"]) for c in db.execute("SELECT * FROM step_checks WHERE step_id = ? AND status = 'conforme'",
                                                        (steps[2]["id"],)).fetchall()]
check(po3["status"] == "pret" and po3["hold_remote"] == 0 and any("ferraillage" in n for n in names),
      "validé par le contrôleur : les contrôles ferraillage et coffrage de l'étape passent conformes")
post(chef, BET, dict(action="coulage", pour_id=po3["id"], slump_mm="110", samples="6", lab="LBTP"), hub)
post(ctrl, BET, dict(action="resultat", pour_id=po3["id"], r28="31,5", file=(io.BytesIO(b"%PDF-1.4"), "pv.pdf")), hub, files=True)
check(last_pour()["status"] == "ok", "résultat saisi par le contrôleur : 31,5 MPa, conforme")
check("Le béton" in html(own.get(hub)) and "Béton solide" in html(own.get(hub)), "propriétaire : cadre Standard, en mots simples")
check("Béton : point d'arrêt et essais" in html(ctrl.get(hub)) and "31,5 MPa" in html(ctrl.get(hub)), "contrôleur : cadre Expert, avec les chiffres")
post(own, "/compte/cadre", dict(frame="expert", next=hub), hub)
check("Béton : point d'arrêt et essais" in html(own.get(hub)), "le propriétaire passe en Expert")
post(own, "/compte/cadre", dict(frame="standard", next=hub), hub)
check("Le béton" in html(own.get(hub)) and chef.get(hub).status_code == 200, "et revient en Standard")

print("Réception avec réserves")
check(post(chef, RES, dict(action="ajouter", description="X"), hub).status_code == 403, "le chef n'ajoute pas de réserve")
post(own, RES, dict(action="ajouter", description="Fissure sur l'enduit de la chambre 2", place="Chambre 2"), hub)
post(ctrl, RES, dict(action="ajouter", description="Garde-corps de l'escalier à fixer", severity="majeure"), hub)
check("Prononcer la réception" not in html(own.get(hub)), "pas de bouton de réception avant la dernière étape")
check("dernière étape" in html(post(own, RES, dict(action="reception"), hub)), "réception refusée avant la dernière étape")
db.execute("UPDATE steps SET status = 'en_cours' WHERE id = ?", (steps[-1]["id"],)); db.commit()
check("Prononcer la réception avec 2 réserve" in html(own.get(hub)), "à la dernière étape, le bouton apparaît")
post(own, RES, dict(action="reception"), hub)
p = one("SELECT * FROM projects WHERE id = ?", pid)
check(p["reception_at"] and not p["reserves_lifted_at"], "réception prononcée avec 2 réserves")
r1, r2 = db.execute("SELECT id FROM reserves WHERE project_id = ? ORDER BY id", (pid,)).fetchall()
check("Ajoutez une photo" in html(post(chef, RES, dict(action="lever", reserve_id=r1[0]), hub)), "pas de levée sans photo")
post(chef, RES, dict(action="lever", reserve_id=r1[0], photo=(io.BytesIO(jpg(9)), "r.jpg"), note="Enduit repris"), hub, files=True)
check(one("SELECT status FROM reserves WHERE id = ?", r1[0])[0] == "a_verifier", "levée envoyée, à vérifier")
check("Réparation à vérifier" in html(own.get(f"/chantiers/{pid}?onglet=valider")), "le propriétaire la retrouve dans « À valider »")
check("Dites ce qui ne va pas" in html(post(own, RES, dict(action="rouvrir", reserve_id=r1[0]), hub)), "rouvrir demande un motif")
post(own, RES, dict(action="rouvrir", reserve_id=r1[0], note="La fissure est encore visible"), hub)
check(one("SELECT status FROM reserves WHERE id = ?", r1[0])[0] == "ouverte", "réserve rouverte, le chef est prévenu")
check("la retenue ne peut pas" in html(post(own, GAR, dict(action="liberer"), hub)).lower(), "retenue gardée tant qu'il reste des réserves")
for rid in (r1[0], r2[0]):
    post(chef, RES, dict(action="lever", reserve_id=rid, photo=(io.BytesIO(jpg(rid + 20)), "r.jpg")), hub, files=True)
post(own, RES, dict(action="confirmer", reserve_id=r1[0]), hub)
post(ctrl, RES, dict(action="confirmer", reserve_id=r2[0]), hub)
check(one("SELECT reserves_lifted_at FROM projects WHERE id = ?", pid)[0], "toutes les réserves levées")

print("Retenue de garantie rendue")
db.execute("UPDATE projects SET pay_mode = 'suivi' WHERE id = ?", (pid,)); db.commit()
retained = one("SELECT SUM(retention) FROM steps WHERE project_id = ? AND status IN ('paye', 'versement')", pid)[0]
r = post(own, GAR, dict(action="liberer"), hub)
p = one("SELECT * FROM projects WHERE id = ?", pid)
check(p["retention_released_at"] and p["retention_amount"] == retained == 275_000, "275 000 FCFA rendus (150 000 + 125 000)")
r = own.get(f"/paiements/garantie/{pid}")
check(r.status_code == 200 and "275 000" in html(r), "bon à payer de la retenue émis")
check("Retenue rendue le" in html(own.get(hub)), "la page Qualité le montre")
check("Béton, réception et garanties" in html(own.get(f"/chantiers/{pid}")) and "Béton et réserves" in html(chef.get(f"/chantiers/{pid}")),
      "accès depuis « Toutes les fonctions » (propriétaire et chef)")

print("Réglage des essais")
check(one("SELECT concrete_tests FROM projects WHERE id = ?", pid)[0] == 1, "nouveau chantier : essais du béton exigés")
post(own, GAR, dict(action="essais", on="0"), hub)
check(one("SELECT concrete_tests FROM projects WHERE id = ?", pid)[0] == 0
      and one("SELECT COUNT(*) FROM activity WHERE project_id = ? AND text LIKE '%plus exigés%'", pid)[0] == 1,
      "le propriétaire peut les désactiver : c'est noté dans l'historique")
check(post(chef, GAR, dict(action="essais", on="1"), "/").status_code == 403, "le chef ne touche pas à ce réglage")

print(f"\n{ok} vérifications réussies")
