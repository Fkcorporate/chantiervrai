"""Mode simple : écran d'accueil réduit pour le propriétaire et le chef, réglage simple / complet, lecture à voix haute.
Lancement : python3 test_simple.py
"""
import html, os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_simple_")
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


def login(email):
    c = A.app.test_client()
    t = re.search(r'name="csrf" value="([^"]+)"', c.get("/connexion").get_data(as_text=True)).group(1)
    assert c.post("/connexion", data=dict(email=email, password="Demo-Chantier-2026", csrf=t)).status_code == 302, email
    return c


def tok(c, url="/"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


def H(r):
    return html.unescape(r.get_data(as_text=True))


own, chef = login("aminata@demo.fondarox.ci"), login("koffi@demo.fondarox.ci")
dec = s.execute("SELECT * FROM steps WHERE project_id = 1 AND status = 'declare'").fetchone()
cur = s.execute("SELECT * FROM steps WHERE project_id = 1 AND status = 'en_cours' ORDER BY position").fetchone()

print("Par défaut : mode simple pour le propriétaire et le chef")
h = H(own.get("/chantiers/1"))
check('ux-simple' in re.search(r'<body class="([^"]*)"', h).group(1), "propriétaire : page en mode simple")
check('class="smp smp-own"' in h, "propriétaire : écran simple affiché")
check(f"/chantiers/1/etapes/{dec['id']}/payer" in h and "Vérifier et payer 3,5 M FCFA" in h, "une seule décision : vérifier et payer l'étape déclarée")
check("Voir tout le chantier" in h and "vue=complet" in h, "lien vers la vue complète")
check('data-say="' in h and "Avancement vérifié" in h, "texte lu à voix haute préparé")
check('id="smp-sheet"' in h and 'name="mode" value="complet"' in h, "réglage Affichage (simple / complet)")
check('class="fp' in h, "le reste de la page reste chargé (caché), rien n'est perdu")
h = H(chef.get("/chantiers/1"))
check('class="smp smp-chef"' in h, "chef : écran simple affiché")
check(f'data-shoot="' in h and "Prendre la photo" in h, "chef : bouton photo relié à l'appareil")
check(f"/chantiers/1/etapes/{cur['id']}/declarer" in h and 'data-hold="1000"' in h, "chef : « J'ai fini l'étape » à maintenir")
check('id="proof-form"' in h and 'id="camera"' in h, "chef : le formulaire de prise de photo est présent")
check("Dire quelque chose" in h and "/chantiers/1/conversation" in h, "chef : message vocal au propriétaire")
check("Plus : matériaux, ouvriers, journal" in h, "chef : le reste dans « Plus »")

print("Vue complète pour une visite, réglage retenu")
h = H(own.get("/chantiers/1?vue=complet"))
check("smp-own" not in h and "ux-simple" not in re.search(r'<body class="([^"]*)"', h).group(1), "vue complète : pas d'écran simple")
check("Revenir à l'écran simple" in h, "vue complète : retour à l'écran simple")
h = H(own.get("/chantiers/1?onglet=etapes"))
check("smp-own" not in h, "les autres onglets restent complets")
r = own.post("/affichage", data=dict(csrf=tok(own), mode="complet", voix="0", next="/chantiers/1"))
check(r.status_code == 302 and r.headers["Location"].endswith("/chantiers/1"), "passer en mode complet")
uid = s.execute("SELECT id FROM users WHERE email = 'aminata@demo.fondarox.ci'").fetchone()[0]
row = s.execute("SELECT ux_mode, ux_voice FROM users WHERE id = ?", (uid,)).fetchone()
check(row["ux_mode"] == "complet" and row["ux_voice"] == 0, "choix enregistré sur le compte")
h = H(own.get("/chantiers/1"))
check("smp-own" not in h and "Passer en mode simple" in h, "mode complet : proposition de revenir au simple")
r = own.post("/affichage", data=dict(csrf=tok(own), mode="simple", voix="0", next="//mechant.example"))
check(r.status_code == 302 and "mechant" not in r.headers["Location"], "pas de redirection vers un autre site")
h = H(own.get("/chantiers/1"))
check("smp-own" in h and "data-smp-say" not in h, "retour au simple, bouton 🔊 retiré quand la voix est coupée")
own.post("/affichage", data=dict(csrf=tok(own), voix="1"))
check("data-smp-say" in H(own.get("/chantiers/1")), "voix remise")
check(own.post("/affichage", data=dict(mode="complet")).status_code in (400, 403), "réglage refusé sans jeton")

print("Ce qui protège l'argent reste visible")
A.seed_checks(s, 1)
s.execute("UPDATE step_checks SET required = 1, status = 'a_faire' WHERE id IN (SELECT id FROM step_checks WHERE step_id = ? ORDER BY id LIMIT 2)", (dec["id"],))
s.commit()
h = H(own.get("/chantiers/1"))
check("Attendez avant de payer" in h and "bloqué" in h, "paiement bloqué affiché en clair")
check(f"/chantiers/1/etapes/{dec['id']}/payer" not in h.split('class="smp smp-own"')[1].split("</section>")[0], "pas de bouton de paiement actif")
check("Demander au chef de compléter" in h, "demander au chef de compléter")
n0 = s.execute("SELECT COUNT(*) FROM project_messages WHERE project_id = 1").fetchone()[0]
body = re.search(r'name="body" value="([^"]+)"', h).group(1)
r = own.post("/chantiers/1/conversation", data=dict(csrf=tok(own, "/chantiers/1"), body=body))
check(r.status_code == 302 and s.execute("SELECT COUNT(*) FROM project_messages WHERE project_id = 1").fetchone()[0] == n0 + 1, "message envoyé au chef")
check("il manque encore" in s.execute("SELECT body FROM project_messages ORDER BY id DESC LIMIT 1").fetchone()[0], "le message dit ce qui manque")
s.execute("UPDATE step_checks SET status = 'conforme' WHERE step_id = ?", (dec["id"],))
s.commit()

print("Autres profils et anglais")
pro = login("promoteur@demo.fondarox.ci")
h = H(pro.get("/chantiers/4"))
check("smp-own" not in h, "promoteur : mode complet par défaut")
h = H(own.get("/chantiers/1?lang=en"))
check("Check and pay" in h and "See the whole site" in h, "écran simple traduit en anglais")
own.get("/chantiers/1?lang=fr")
r = chef.get("/static/simple.js")
check(r.status_code == 200 and b"speechSynthesis" in r.data, "lecture à voix haute par le téléphone")

print(f"\n{ok} contrôles réussis")
