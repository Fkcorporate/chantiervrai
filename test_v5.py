"""v5 : accueil plein écran (photo du jour, anneau, décision du jour, semaine en « stories », FCFA/€) et écran « Payer ».
Lancement : python3 test_v5.py
"""
import os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_v5_")
import app as A
FC = lambda v: f"{int(v):,}".replace(",", " ")

A.app.config["TESTING"] = True
A.app.config["STAFF_2FA"] = False
assert "Propriétaire" in A.app.test_cli_runner().invoke(args=["demo"]).output
s = A.connect()
ok = 0


def check(cond, label):
    global ok
    assert cond, label
    ok += 1
    print("  ok ", label)


def login(email):
    c = A.app.test_client()
    t = re.search(r'name="csrf" value="([^"]+)"', c.get("/connexion").get_data(as_text=True)).group(1)
    assert c.post("/connexion", data=dict(email=email, password="Demo-Chantier-2026", csrf=t)).status_code == 302, email
    return c


own = login("aminata@demo.fondarox.ci")
st = s.execute("SELECT * FROM steps WHERE project_id = 1 AND status = 'declare'").fetchone()
# l'accueil
s.execute("UPDATE proofs SET created_at = ? WHERE id IN (SELECT id FROM proofs WHERE project_id = 1 AND ok = 1 ORDER BY id DESC LIMIT 2)", (A.now_iso(),)); s.commit()
h = own.get("/").get_data(as_text=True)
check('class="h5"' in h and "top-photo h5-page" in h, "accueil : le chantier en plein écran sous la barre du haut")
check('class="h5-live on"' in h and "En direct" in h, "photo vérifiée du jour : « En direct »")
check(re.search(r'class="h5-ring" style="--p:\d+"', h), "l'anneau d'avancement validé")
check(f'/chantiers/1/etapes/{st["id"]}/payer' in h and "La décision du jour" in h, "la décision du jour mène à l'écran « Payer »")
e = round(st["amount"] / 655.957)
check(f"≈ {FC(e)} €" in h and 'data-cur="eur"' in h, "montant en euros au taux fixe (1 € = 655,957 FCFA)")
check("La semaine du chantier" in h and h.count('class="h5-ring2') >= 2 and 'data-lb="j' in h, "la semaine en « stories », un rond par jour, qui s'ouvrent en grand")
check("ohx-pulse" not in h and "ohx-photo" not in h, "pas de doublon avec l'ancien accueil")
# écran Payer
p = own.get(f"/chantiers/1/etapes/{st['id']}/payer").get_data(as_text=True)
with A.app.app_context():
    pass
net = st["amount"] - round(st["amount"] * (s.execute("SELECT retention_pct FROM projects WHERE id = 1").fetchone()[0] or 0) / 100)
check(FC(net) in p and "À payer maintenant" in p and "Versé maintenant" in p, f"net après retenue en grand : {FC(net)} FCFA")
check(f"≈ {FC(round(net / 655.957))} €" in p, "et en euros")
check("Retenue de garantie" in p and "py-chk" in p and "py-verdict" in p, "le détail, les vérifications et le conseil sont à l'écran")
check(f'action="/chantiers/1/etapes/{st["id"]}/valider"' in p and "data-slide=" in p, "glisser pour payer : le même circuit sûr qu'avant")
check(own.get(f"/chantiers/1/etapes/{st['id']}/payer").status_code == 200, "page servie")
chef = login("koffi@demo.fondarox.ci")
check(chef.get(f"/chantiers/1/etapes/{st['id']}/payer").status_code in (403, 404), "le chef ne voit pas l'écran de paiement")
other = s.execute("SELECT id FROM steps WHERE project_id = 1 AND status = 'attente' LIMIT 1").fetchone()
if other:
    r = own.get(f"/chantiers/1/etapes/{other['id']}/payer")
    check(r.status_code == 302 and "/payer" not in r.headers["Location"], "une étape pas terminée renvoie vers sa page")
# paiement réel depuis l'écran
t = re.search(r'name="csrf" value="([^"]+)"', p).group(1)

r = own.post(f"/chantiers/1/etapes/{st['id']}/valider", data={"csrf": t, "pay_ref": "MP-TEST", "override": "1"}, follow_redirects=True)
after = s.execute("SELECT status FROM steps WHERE id = ?", (st["id"],)).fetchone()[0]
check(after in ("versement", "paye") or "Validation impossible" in r.get_data(as_text=True),
      f"glisser jusqu'au bout envoie la validation (statut : {after})")
# Étapes et paiements v5
h = own.get("/chantiers/1?onglet=etapes").get_data(as_text=True)
check('class="sx"' in h and 'class="sx-sum"' in h and "réalisé" in h, "étapes : un seul résumé clair (réalisé, payé)")
check("validé 0 %" not in h and "FCFA ·" not in h, "plus de « validé 0 % · prévu 0 % » ni de montant répété")
check(h.count('class="sx-st ') == s.execute("SELECT COUNT(*) FROM steps WHERE project_id = 1").fetchone()[0], "une ligne par étape")
check('class="sx-flt"' in h and 'data-f="attente"' in h, "filtres : Toutes, À valider, En cours, À venir, Payées")
check("Validée · paiement en cours" in h or "Vérifier et payer" in h, "l'étape validée se lit d'un coup d'œil")
check("Contrôles 0/" not in h, "pas de compteur de contrôles sur les étapes à venir")
# Inscription : particulier d'abord, les pros à part
pub = A.app.test_client()
r = pub.get("/inscription").get_data(as_text=True)
check('name="residence" value="diaspora"' in r and 'value="local"' in r and 'type="hidden" name="role" value="proprio"' in r,
      "inscription : « Vous faites construire » à l'étranger (diaspora) ou en Côte d'Ivoire")
check('value="chef"' not in r and 'value="fournisseur"' not in r and "/pro/inscription" in r, "les profils pro ne sont plus mêlés : lien vers l'Espace pro")
r = pub.get("/inscription?role=chef").get_data(as_text=True)
check('value="chef"' in r and 'value="fournisseur"' not in r and 'name="residence"' not in r, "invitation d'un chef : seul son profil s'affiche")
t = re.search(r'name="csrf" value="([^"]+)"', pub.get("/inscription").get_data(as_text=True)).group(1)
r = pub.post("/inscription", data=dict(csrf=t, role="proprio", residence="diaspora", name="Awa Test", email="awa.diaspora@x.fr",
                                       password="Paris-Abidjan-2026", phone="0600000000", terms="1"))
check(r.status_code in (302, 303) and s.execute("SELECT residence FROM users WHERE email = 'awa.diaspora@x.fr'").fetchone()[0] == "diaspora",
      "le choix diaspora est gardé avec le compte")
pro = A.app.test_client().get("/pro/inscription").get_data(as_text=True)
check("role=inspecteur" in pro and "role=reseau" in pro, "l'Espace pro mène aussi aux inspecteurs, ingénieurs et maîtres d'ouvrage publics")
print(f"\n{ok} vérifications OK")
