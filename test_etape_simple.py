"""Pages étape et paiements en affichage Standard, registre des paiements juste, et lien étape ↔ maquette 3D :
plan simple reconnu, choix des parties enregistré, avancement et photos transmis à la maquette.
Lancement : python3 test_etape_simple.py
"""
import os, re, sys, tempfile, html as H

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_simple_")
import app as A
import maison3d as M3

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
    r = c.post("/connexion", data=dict(email=email, password="Demo-Chantier-2026", csrf=t))
    assert r.status_code == 302, email
    return c, t


def token(c, url):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


# 1. Plan simple : les grandes étapes construisent leurs parties, dans l'ordre
go = M3.parts_of("Gros œuvre", 2, "tole", [0])
check(go == ["fond", "soub", "dalle0", "murs0", "dalle1", "murs1", "toit"], "Gros œuvre : des fondations à la toiture, dans l'ordre")
check(M3.parts_of("Second œuvre", 2, "tole", [0]) == ["menext", "enduit", "int"], "Second œuvre : menuiseries, enduits, intérieur")
check(M3.parts_of("Finitions et équipements", 2, "tole", [0]) == ["peinture", "ext"], "Finitions : peinture et abords")

# 2. Registre des paiements : une étape payée à la validation compte comme payée
pid = 2
c, _t = login("aminata@demo.fondarox.ci")
h = H.unescape(c.get(f"/chantiers/{pid}/paiements").get_data(as_text=True))
paid = s.execute("SELECT SUM(amount) FROM steps WHERE project_id = ? AND status = 'paye'", (pid,)).fetchone()[0]
check(paid and f"{int(paid):,}".replace(",", " ") in h.split("Payé", 1)[1][:400], "le montant payé apparaît dans le résumé")
check("Confirmé à la validation de l'étape" in h and "100 %" in h, "la ligne dit « confirmé à la validation », 100 % payé")
csv = c.get(f"/chantiers/{pid}/paiements?format=csv").get_data(as_text=True)
check("Payé, confirmé à la validation" in csv, "le CSV ne dit plus « À payer » pour une étape payée")

# 3. Étape à venir en affichage Standard : l'essentiel, pas les réglages d'expert
go_id = s.execute("SELECT id FROM steps WHERE project_id = ? AND name = 'Gros œuvre'", (pid,)).fetchone()["id"]
h = H.unescape(c.get(f"/chantiers/{pid}/etapes/{go_id}").get_data(as_text=True))
check("Ce qui sera vérifié avant de payer" in h and "verif-fold" in h, "la vérification est repliée tant que l'étape n'est pas déclarée")
check("Rendre facultatif" not in h and "Rendre obligatoire" not in h and "Ajouter un contrôle" not in h, "pas de réglage des contrôles en Standard")
check("Le % de l'étape se calcule à partir des sous-étapes cochées" not in h, "l'explication du % n'est plus en double")
check("À venir · commence le" in h, "étape à venir : la date de début plutôt que « prévu à ce jour 0 % »")
check("Sur la maquette 3D" in h and "Fondations · Soubassement" in h, "la page dit ce que l'étape construit sur la maquette")
owner_id = s.execute("SELECT id FROM users WHERE email = 'aminata@demo.fondarox.ci'").fetchone()["id"]
s.execute("UPDATE users SET frame = 'expert' WHERE id = ?", (owner_id,)); s.commit()
h = H.unescape(c.get(f"/chantiers/{pid}/etapes/{go_id}").get_data(as_text=True))
check("Ajouter un contrôle" in h and "Vérification avant paiement" in h, "en Expert, tout le détail revient")
s.execute("UPDATE users SET frame = 'standard' WHERE id = ?", (owner_id,)); s.commit()

# 4. Choisir les parties d'une étape, puis revenir au choix automatique
t = token(c, f"/chantiers/{pid}/etapes/{go_id}")
r = c.post(f"/chantiers/{pid}/etapes/{go_id}/maquette", data={"csrf": t, "part": ["fond", "soub"]})
check(r.status_code == 302 and s.execute("SELECT m3d_part FROM steps WHERE id = ?", (go_id,)).fetchone()[0] == "fond,soub", "choix enregistré")
p = s.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
with A.app.test_request_context():
    m = M3.house_model(p)
check([x for x in m["steps"] if x["id"] == go_id][0]["k"] == ["fond", "soub"], "la maquette suit le choix")
t = token(c, f"/chantiers/{pid}/etapes/{go_id}")
c.post(f"/chantiers/{pid}/etapes/{go_id}/maquette", data={"csrf": t})
check(s.execute("SELECT m3d_part FROM steps WHERE id = ?", (go_id,)).fetchone()[0] == "none", "rien de coché : l'étape ne dessine rien")
t = token(c, f"/chantiers/{pid}/etapes/{go_id}")
c.post(f"/chantiers/{pid}/etapes/{go_id}/maquette", data={"csrf": t, "mode": "auto"})
check(s.execute("SELECT m3d_part FROM steps WHERE id = ?", (go_id,)).fetchone()[0] is None, "retour au choix automatique")
chef = login("koffi@demo.fondarox.ci")[0]
fourn = s.execute("SELECT email FROM users WHERE role = 'fournisseur' LIMIT 1").fetchone()
if fourn:
    cf = login(fourn["email"])[0]
    r = cf.post(f"/chantiers/{pid}/etapes/{go_id}/maquette", data={"csrf": "x", "part": ["fond"]})
    check(r.status_code in (400, 403, 404), "un fournisseur ne change pas la maquette")

# 5. Étape en cours : son avancement et ses photos vont à la maquette
s.execute("UPDATE steps SET status = 'en_cours', progress = 45 WHERE id = ?", (go_id,)); s.commit()
p = s.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
with A.app.test_request_context():
    m = M3.house_model(p)
it = [x for x in m["steps"] if x["id"] == go_id][0]
check(it["s"] == "cur" and "p" in it and 0 <= it["p"] <= 100, "étape en cours : son % est transmis")
check(it["u"].endswith(f"/etapes/{go_id}") and isinstance(it.get("ph"), list), "lien de l'étape et miniatures pour la bulle")
print(f"{ok} contrôles réussis")
