"""Affichage Standard du propriétaire sur l'accueil du chantier, les preuves, le dossier et le financement :
l'essentiel en mots simples, et tout le détail revient en affichage Expert.
Lancement : python3 test_affichage_standard.py
"""
import os, re, sys, tempfile, html as H

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_std_")
import app as A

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


c = A.app.test_client()
t = re.search(r'name="csrf" value="([^"]+)"', c.get("/connexion").get_data(as_text=True)).group(1)
assert c.post("/connexion", data=dict(email="aminata@demo.fondarox.ci", password="Demo-Chantier-2026", csrf=t)).status_code == 302
uid = s.execute("SELECT id FROM users WHERE email = 'aminata@demo.fondarox.ci'").fetchone()["id"]


def page(url):
    return H.unescape(c.get(url).get_data(as_text=True))


def frame(f):
    s.execute("UPDATE users SET frame = ? WHERE id = ?", (f, uid)); s.commit()


frame("standard")
h = page("/chantiers/1")
check(("points de retard sur le planning" in h or "Dans le planning" in h or "points d'avance" in h) and "Avancement sur le terrain" in h and "Voir le détail" in h and "corps d'état" not in h.split('class="card pgc"')[1][:2500],
      "accueil : la carte Avancement en mots simples")
h = page("/chantiers/1?onglet=preuves")
check("Réglage des preuves" in h and h.index("Photos prises dans l'application uniquement") > h.index('id="pv-list"'),
      "preuves : le réglage est replié en bas de page")
css = open(os.path.join(BASE, "static", "style.css")).read()
check("#pv-list[hidden],#pv-grid[hidden]{display:none!important}" in css, "preuves : Grille et Détail ne s'affichent plus l'un sous l'autre")
h = page("/chantiers/1?onglet=dossier")
check("Matériaux prévus et facturés" in h and "mat-fold" in h, "dossier : le tableau des matériaux est replié avec un résumé")
check("Quel compte pour qui ?" in h, "dossier : l'aide sur les comptes est repliée")
docsel = h.split('name="category"', 1)[1].split("</select>", 1)[0]
check(">DAO<" not in docsel and 'value="Contrat" selected' in docsel, "dossier : pas de « DAO » pour un particulier, « Contrat » proposé d'abord")
h = page("/chantiers/1/financement")
check("Coût total du projet" in h and "Budget du chantier" not in h, "financement : « Coût total du projet », plus de confusion avec le budget des travaux")
check("Voir les" in h and "fin-all" in h, "financement : les mois proches d'abord, les autres repliés")

frame("expert")
h = page("/chantiers/1")
check("corps d'état" in h and "Courbe, budget, décomptes, réunions" in h, "Expert : la carte Avancement complète")
h = page("/chantiers/1?onglet=preuves")
check("Réglage des preuves" not in h and h.index("Photos prises dans l'application uniquement") < h.index('id="pv-list"'), "Expert : le réglage reste en haut")
h = page("/chantiers/1?onglet=dossier")
check("mat-fold" not in h and "Quel compte pour qui ?" not in h, "Expert : tableau et aide dépliés")
h = page("/chantiers/1/financement")
check("fin-all" not in h, "Expert : tous les mois d'un coup")
frame("standard")
print(f"{ok} contrôles réussis")
