"""v6 : une seule navigation sur ordinateur, frise partagée, liste + détail des étapes, carte « étape en cours » du chef,
onglet Étapes du chef, écran « Étape envoyée ».
Lancement : python3 test_v6.py
"""
import html, os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_v6_")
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
steps = s.execute("SELECT * FROM steps WHERE project_id = 1 ORDER BY position").fetchall()

print("Navigation unique (ordinateur)")
h = H(own.get("/chantiers/1?onglet=etapes"))
check('<div class="side-pt"><nav class="tabs tabs-5 obar"' in h, "la barre du propriétaire est aussi dans la colonne de gauche")
check(h.count('data-ob="decide"') == 2, "même barre : colonne (ordinateur) et bas d'écran (téléphone)")
check('class="side-pj"' in h and "Mes chantiers" in h, "la liste de ses chantiers dans la colonne")
check('nav class="top top-more"' in h and 'href="/mon-chantier"' not in h.split('class="top top-more"')[1].split("</nav>")[0], "outils sans doublon de « Mon chantier »")

print("Frise et liste + détail (propriétaire)")
check('class="fz fz-owner"' in h and h.count('class="fz-s fz-') == len(steps), "frise : une case par étape")
check('fz-s fz-dec' in h and 'fz-s fz-cur' in h and "À valider · 3,5 M" in h, "frise : étape à valider et étape en cours")
check('class="sx-kp dk-only"' in h and "Reste à payer" in h and "€" in h, "chiffres en tête sur ordinateur (FCFA et €)")
check('class="sx-det"' in h and all(f'id="sxd-{st["id"]}"' in h for st in steps), "un détail par étape pour le panneau de droite")
dec = [st for st in steps if st["status"] == "declare"][0]
blk = h.split(f'id="sxd-{dec["id"]}"')[1].split("</template>")[0]
check(f'/etapes/{dec["id"]}/payer' in blk and "Vérifier et payer" in blk and "sxd-big" in blk, "détail de l'étape à valider : photo, payer, refuser")
check("etapes.js" in h and 'data-id="' in h, "script de la liste + détail")
check(own.get("/static/etapes.js").status_code == 200, "etapes.js servi")
check(A.app.jinja_env.globals["steps_pct"] is not None and 'style="--k:' in h, "lignes qui apparaissent l'une après l'autre")

print("Chef : carte de l'étape en cours")
h = H(chef.get("/chantiers/1"))
check(h.count('class="cn cn-') == 2, "carte sur téléphone (dans l'en-tête) et sur ordinateur")
check('class="fz fz-chef"' in h and "Chez la propriétaire" in h and "À vous ·" in h, "frise du chef : ce qui attend chez la propriétaire, ce qui est à lui")
check('class="cn-sh' in h and 'data-shoot="' in h, "photos à prendre en cases, chacune ouvre l'appareil")
check('class="shoot-big" data-shoot="' in h, "le gros bouton Photo reste")
check('href="/chantiers/1?onglet=etapes"' in h, "onglet Étapes du chef")

print("Chef : onglet Étapes")
h = H(chef.get("/chantiers/1?onglet=etapes"))
check("À vous maintenant" in h and "Chez la propriétaire" in h and "Payées" in h and "Reste à gagner" in h, "étapes rangées, reçu et reste à gagner")
check('class="cst-li st-' in h and 'class="sx-det"' in h, "liste + détail sur ordinateur")
blk = h.split(f'id="sxd-{dec["id"]}"')[1].split("</template>")[0]
check("Vérifier et payer" not in blk and "Ouvrir l'étape" in blk, "le chef ne voit pas le bouton de paiement")
check(own.get("/chantiers/1?onglet=etapes").status_code == 200, "l'onglet du propriétaire reste le sien")

print("Chef : écran « Étape envoyée »")
cur = [st for st in steps if st["status"] == "en_cours"][0]
pr = s.execute("SELECT id FROM proofs WHERE project_id = 1 AND ok = 1 ORDER BY id DESC LIMIT 1").fetchone()
s.execute("UPDATE proofs SET step_id = ? WHERE id = ?", (cur["id"], pr["id"])); s.commit()
r = chef.post(f"/chantiers/1/etapes/{cur['id']}/declarer", data=dict(csrf=tok(chef, "/chantiers/1"), then="envoyee"))
check(r.status_code == 302 and r.headers["Location"].endswith(f"/chantiers/1/etapes/{cur['id']}/envoyee"), "déclarer depuis la carte mène à l'écran « envoyée »")
h = H(chef.get(r.headers["Location"]))
check("envoyée à Aminata" in h and "Vérification par Aminata" in h and "Paiement de 2 500 000 FCFA" in h, "ce qui se passe ensuite, pas à pas")
check("Retour à ma journée" in h and "sent-ok" in h, "coche animée et retour à la journée")
check(s.execute("SELECT status FROM steps WHERE id = ?", (cur["id"],)).fetchone()[0] == "declare", "l'étape est bien déclarée")
check(own.get(f"/chantiers/1/etapes/{cur['id']}/envoyee").status_code in (403, 404, 302), "écran réservé au chef")
nxt = [st for st in steps if st["status"] == "attente"][0]
r = chef.post(f"/chantiers/1/etapes/{nxt['id']}/declarer", data=dict(csrf=tok(chef, "/chantiers/1")))
check(r.status_code == 302 and "/envoyee" not in r.headers["Location"], "ailleurs (et via l'API), le comportement ne change pas")
check(chef.get(f"/chantiers/1/etapes/{nxt['id']}/envoyee").status_code == 302, "étape pas déclarée : retour au chantier")

print("Fluidité : compression, cache, préchargement, question en panneau")
import gzip, json as J
r = own.get("/static/style.css?v=1", headers={"Accept-Encoding": "gzip"})
check(r.headers.get("Content-Encoding") == "gzip" and len(r.get_data()) < 200_000 and b"sx-kp" in gzip.decompress(r.get_data()), "style.css compressé (gzip)")
check("immutable" in r.headers.get("Cache-Control", ""), "fichier versionné gardé un an par le téléphone")
r = own.get("/static/fonts/Inter-Bold.woff")
check("max-age=2592000" in r.headers.get("Cache-Control", ""), "polices gardées un mois")
r = own.get("/chantiers/1?onglet=etapes", headers={"Accept-Encoding": "gzip"})
hz = gzip.decompress(r.get_data()).decode()
check(r.headers.get("Content-Encoding") == "gzip" and "Accept-Encoding" in r.headers.get("Vary", ""), "pages compressées")
rules = J.loads(re.search(r'<script type="speculationrules">(.*?)</script>', hz, re.S).group(1))
ex = rules["prefetch"][0]["where"]["and"][1]["not"]["href_matches"]
check(rules["prefetch"][0]["eagerness"] == "moderate" and "/deconnexion*" in ex and "/*/conversation*" in ex, "préchargement des pages, sauf déconnexion, messages, fichiers")
check(own.get("/chantiers/1?onglet=etapes").headers.get("Content-Encoding") is None, "sans gzip demandé : page normale")
ui = own.get("/static/ui.js").get_data(as_text=True)
check("window.cvAsk" in ui and "cv-hold-reset" in ui and "window.confirm(f.dataset.confirm)" not in ui, "question avant d'envoyer dans un panneau Fondarox, bouton maintenu remis à zéro si on annule")

print("Page d'une étape, nouvelle présentation")
pro, chef2 = login("promoteur@demo.fondarox.ci"), chef
st35 = s.execute("SELECT id, project_id FROM steps WHERE status = 'en_cours' AND project_id = 4 ORDER BY position LIMIT 1").fetchone()
for who, c in (("propriétaire", pro), ("chef", chef2)):
    h = H(c.get(f"/chantiers/{st35['project_id']}/etapes/{st35['id']}"))
    check('class="sp6 sp6-en_cours"' in h and 'class="sp6-ring"' in h and 'class="sp6-time"' in h and "step6" in h, f"{who} : en-tête avec anneau d'avancement et dates")
    check('class="sst-stack"' in h and 'class="sst-w"' in h, f"{who} : sous-étapes avec la barre des poids")
    check('class="stp-dates"' in h and 'class="vf-seg"' in h or 'class="stp-dates"' in h, f"{who} : dates sous la barre d'avancement")
h = H(pro.get(f"/chantiers/{st35['project_id']}/etapes/{st35['id']}"))
check('card alert ctl-block' in h and 'class="card ctl ctl-a_faire ctl-req"' in h, "contrôles : paiement bloqué mis en avant, chaque contrôle avec son état")

print("Page d'accueil v7")
anon = A.app.test_client()
h = H(anon.get("/"))
check('class="nv-pro" href="/pro"' in h and 'class="nv-sheet-pro" href="/pro"' in h, "Espace pro visible dans la barre (téléphone et ordinateur) et dans le menu")
check('id="nv-burger"' in h and 'aria-controls="nv-sheet"' in h, "menu du téléphone")
check('id="tarifs"' in h and "15 000" in h and "45 000" in h and "Sur devis" in h and "Le plus choisi" in h, "tarifs affichés (FCFA et €)")
check('class="sticky7"' in h and 'href="/pro"' in h.split('class="sticky7"')[1], "barre d'action en bas du téléphone : créer un compte, Pro")
check("produit7.css" in h and "produit7.js" in h and "data-rv" in h, "nouvelle page, apparitions au défilement")
check("Je suis un professionnel" in h and "Je fais construire" in h, "choix particulier / professionnel dès l'ouverture")
en = H(anon.get("/produit?lang=en"))
check("Pay only for what is built." in en and "Pricing" in en and "Most popular" in en, "page en anglais")

print(f"\n{ok} vérifications : v6 OK")
