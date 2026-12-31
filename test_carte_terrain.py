"""Carte du terrain (images datées, Google, avant / après) et petites corrections d'ergonomie :
« Situations (0) », « Étape à valider » chez qui ne valide pas, page Plus repliée, code d'invitation discret.
Données de démonstration. Lancement : python3 test_carte_terrain.py
"""
import json, os, re, sys, tempfile
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("GOOGLE_MAPS_TILES_KEY", None)
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_carte_")
import app as A
import services
import vues as V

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
    page = c.get("/connexion").get_data(as_text=True)
    c.post("/connexion", data={"email": email, "password": PW, "csrf": re.search(r'name="csrf" value="([^"]+)"', page).group(1)})
    return c


cfg_of = lambda h: json.loads(h.split('id="satview-cfg">')[1].split("</script>")[0])
vid = s.execute("SELECT id FROM projects WHERE name LIKE 'Villa%'").fetchone()[0]
res = s.execute("SELECT id FROM projects WHERE name LIKE 'Résidence%'").fetchone()[0]
own = web("aminata@demo.fondarox.ci")

print("Carte du terrain")
h = own.get(f"/chantiers/{vid}?onglet=vues").get_data(as_text=True)
cfg = cfg_of(h)
drones = [x for x in cfg["sources"] if x["group"] == "drone"]
check(len(drones) == 2 and drones[0]["date"] > drones[1]["date"], "les deux vues de drone de la démonstration, la plus récente d'abord")
check(all(len(x["bounds"]) == 2 and x["bounds"][0][0] < cfg["site"][0] < x["bounds"][1][0] for x in drones),
      "chaque vue de drone posée à sa place, autour du chantier")
check(len(cfg["parcel"]) == 4 and cfg["sources"][-1]["id"] == "esri", "parcelle dessinée envoyée à la carte, fond Esri en dernier recours")
check(h.index('id="sat-map"') < h.index("Suivi mois par mois") and 'id="ortho-map"' not in h,
      "une seule carte, en tête de page (plus de deuxième carte pour la vue de drone)")
check("Image du %(d)s" in json.dumps(cfg["t"], ensure_ascii=False) and "Comparer avant / après" in h,
      "étiquette de date et bouton avant / après")
check("cdn.jsdelivr.net" in A.app.test_client().get("/connexion").headers["Content-Security-Policy"]
      and "tile.googleapis.com" in A.app.test_client().get("/connexion").headers["Content-Security-Policy"],
      "le navigateur peut joindre Google, Esri et son historique (Wayback)")

print("Fond Google")
calls = []


def fake(url, payload=None, **k):
    calls.append((url, payload))
    return 200, {"session": "SESSION-123", "expiry": str(int(A.datetime.now(A.timezone.utc).timestamp()) + 14 * 86400)}


orig = services.http_json
services.http_json = fake
os.environ["GOOGLE_MAPS_TILES_KEY"] = "cle-test"
V._google.update(session=None, expiry=0, failed_at=0)
cfg = cfg_of(own.get(f"/chantiers/{vid}?onglet=vues").get_data(as_text=True))
gg = [x for x in cfg["sources"] if x["group"] == "google"]
check(gg and "session=SESSION-123" in gg[0]["url"] and "key=cle-test" in gg[0]["url"] and calls[0][1]["mapType"] == "satellite",
      "avec une clé : session satellite Google créée, tuiles Google proposées")
own.get(f"/chantiers/{vid}?onglet=vues")
check(len(calls) == 1, "la session Google est réutilisée (pas un appel par page)")
services.http_json = lambda *a, **k: (403, {"error": "refus"})
V._google.update(session=None, expiry=0, failed_at=0)
cfg = cfg_of(own.get(f"/chantiers/{vid}?onglet=vues").get_data(as_text=True))
check(not any(x["group"] == "google" for x in cfg["sources"]) and cfg["sources"][-1]["id"] == "esri",
      "Google refuse : la carte reste sur Esri, sans erreur")
services.http_json = orig
os.environ.pop("GOOGLE_MAPS_TILES_KEY")

print("Sans parcelle dessinée")
s.execute("UPDATE projects SET parcel = NULL WHERE id = ?", (vid,)); s.commit()
h = own.get(f"/chantiers/{vid}?onglet=vues").get_data(as_text=True)
check(cfg_of(h)["parcel"] == [] and "Dessiner la parcelle" in h and "#parcelle" in h, "lien direct pour dessiner la parcelle")
check('id="parcelle"' in own.get(f"/chantiers/{vid}/fiche").get_data(as_text=True), "le lien tombe sur la carte de la parcelle")

print("Page Plus")
h = own.get(f"/chantiers/{vid}?onglet=plus").get_data(as_text=True)
check("data-px-chips" in h and 'href="#px-g1"' in h and 'id="px-g1"' in h, "raccourcis vers chaque famille de fonctions")
check("data-px-extra" in h and "Voir les" in h and 'class="px-apps"' in h, "familles longues repliées, menu de l'application en tuiles")

print("Lots : pas de « Situations (0) »")
prom = web("promoteur@demo.fondarox.ci")
h = prom.get(f"/chantiers/{res}/lots").get_data(as_text=True)
check("(0)" not in h.split("Situations de travaux")[-1][:40] and "+ Saisir une situation de travaux" in h,
      "lot sans situation : une ligne « + Saisir une situation », pas de compteur à zéro")
check("Situations de travaux</b> <span class=\"muted\">(2)" in h, "lot avec situations : le compteur reste")

print("Accueils")
sub = web("soustraitant@demo.fondarox.ci")
h = sub.get("/").get_data(as_text=True)
check("Étape à valider" not in h, "le sous-traitant ne voit pas « Étape à valider » (ce n'est pas à lui de valider)")
check("Vous achetez un terrain" not in h, "ni l'encart « Vous achetez un terrain ? », qui ne le concerne pas")
h = prom.get("/").get_data(as_text=True)
check('class="join-mini"' in h and "Nouveau chantier de l" in h, "promoteur : code d'invitation rangé, bouton « Nouveau chantier de l'entreprise »")
h = own.get("/").get_data(as_text=True)
check("Étape à valider" in h and "Vérifier un terrain" in h, "la propriétaire voit toujours « Étape à valider » et le raccourci terrain")

print("Finitions vues en parcours réel")
h = own.get("/").get_data(as_text=True)
n_dec = 0
for (pid_,) in s.execute("SELECT id FROM projects WHERE owner_id = (SELECT id FROM users WHERE email = 'aminata@demo.fondarox.ci')"):
    m = re.search(r"<b>(\d+) décision", own.get(f"/chantiers/{pid_}?onglet=valider").get_data(as_text=True))
    n_dec += int(m.group(1)) if m else 0
bd = re.search(r'data-ob="decide">.*?<em class="tab-badge"[^>]*>(\d+)', h, re.S)
check(bd and int(bd.group(1)) >= n_dec and "À décider" in h, "accueil : le badge « Décider » compte au moins toutes les décisions « À valider »")
check(own.get(f"/chantiers/{vid}?onglet=nimporte").status_code == 200 and "Dernières nouvelles" in own.get(f"/chantiers/{vid}?onglet=nimporte").get_data(as_text=True),
      "un onglet inconnu ouvre l'accueil du chantier, pas une page vide")
chef = web("koffi@demo.fondarox.ci")
h = chef.get("/").get_data(as_text=True)
check("À photographier" in h and "Photographier : " not in h, "chef : « À photographier » puis le nom de l'étape (plus de « : » coupé en début de ligne)")
h = prom.get(f"/chantiers/{res}/lots").get_data(as_text=True)
tot = s.execute("SELECT SUM(amount) FROM lots WHERE project_id = ?", (res,)).fetchone()[0]
check(A.compact(tot) in h.replace("\u00a0", " ") and f'title="{tot:,} FCFA"'.replace(",", " ") in h.replace("\u00a0", " "), "tuiles en millions, montant exact au survol")
h = prom.get("/").get_data(as_text=True)
check("70\u00a0%" in h and "q-todo-cta" in h, "« 70 % » insécable, action en flèche sur téléphone")
st = s.execute("SELECT id FROM steps WHERE project_id = ? AND status = 'declare'", (vid,)).fetchone()[0]
h = own.get(f"/chantiers/{vid}/etapes/{st}").get_data(as_text=True)
check("dec-verif" in h and 'href="#verif"' in h and h.index("dec-verif") < h.index("data-slide"),
      "étape : les points à regarder rappelés au-dessus du curseur de paiement")
h = own.get(f"/chantiers/{vid}?onglet=preuves").get_data(as_text=True)
check('role="switch"' in h and "Photos prises dans l&#39;application uniquement" in h, "réglage caméra en interrupteur discret")
with A.app.test_request_context("/"):
    check(str(A.french_spaces("Étape : 11 970 000 FCFA")) == "Étape\u00a0: 11\u00a0970\u00a0000\u00a0FCFA", "espaces insécables du français")

print("Simplicité : premier lancement, accueil, mots simples, création")
s.execute("UPDATE users SET tour_done = 0 WHERE email = 'aminata@demo.fondarox.ci'"); s.commit()
h = own.get("/").get_data(as_text=True)
check('data-tour' in h and "Votre chantier en photos" in h and "Passer" in h, "premier lancement : 3 écrans pour la propriétaire")
check('data-tour' not in own.get(f"/chantiers/{vid}").get_data(as_text=True), "la visite ne s'affiche que sur l'accueil")
tok = re.search(r'name="csrf" value="([^"]+)"', h).group(1)
own.post("/compte/visite-vue", data={"csrf": tok}, headers={"X-Requested-With": "fetch"})
check('data-tour' not in own.get("/").get_data(as_text=True), "« Passer » : elle ne revient plus")
s.execute("UPDATE users SET tour_done = 0 WHERE email = 'koffi@demo.fondarox.ci'"); s.commit()
check("Une photo, c&#39;est une preuve" in chef.get("/").get_data(as_text=True), "le chef a sa propre visite")
h = own.get("/").get_data(as_text=True)
check(h.index("h5-hero") < h.index("h5-dec") < h.index('id="chantiers"') < h.index('class="oh-wealth"'),
      "accueil propriétaire : décisions d'abord, chantiers ensuite, l'argent après")
check("Note des chantiers" in h and "Confiance moyenne" not in h, "mots simples en affichage Standard")
st = s.execute("SELECT id FROM steps WHERE project_id = ? AND status = 'declare'", (vid,)).fetchone()
h = own.get(f"/chantiers/{vid}?onglet=etapes").get_data(as_text=True)
check("Date de fin estimée" in h, "« Prédiction » devient « Date de fin estimée »")
from services import glossary as G
check(any("avance de démarrage" in e[0] for e in G.ENTRIES) and any("retenue de garantie" in e[0] for e in G.ENTRIES),
      "les mots techniques restants s'expliquent d'un toucher (glossaire)")
h = own.get("/chantiers/nouveau").get_data(as_text=True)
check("Nos réglages conseillés" in h and "Changer ces réglages" in h and 'name="advance_pct"' in h,
      "création : réglages conseillés en une carte, le détail replié")
print(f"\n{ok} contrôles réussis.")
