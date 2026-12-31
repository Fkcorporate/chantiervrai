"""Accueil propriétaire modernisé : barre du bas stable, phrase « ça va ? », photo du jour, pile « À décider ».
Lancement : python3 test_decider.py
"""
import json, os, re, sys, tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_decider_")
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


def tok(c, url):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


def bar(h):
    m = re.search(r'<nav class="tabs tabs-5 obar".*?</nav>', h, re.S)
    return re.findall(r'data-ob="(\w+)"', m.group(0)) if m else None


owner = login("aminata@demo.fondarox.ci")
# 1. La même barre partout, dans le même ordre
order = ["home", "site", "decide", "proofs", "chat"]
pages = {"/": "home", "/chantiers/1": "site", "/decider": "decide", "/chantiers/1?onglet=preuves": "proofs",
         "/chantiers/1/conversation": "chat", "/pro/annuaire": None, "/chantiers/1/paiements": "site", "/chantiers/1/forme": "site"}
for url, on in pages.items():
    r = owner.get(url, follow_redirects=True)
    h = r.get_data(as_text=True)
    check(bar(h) == order, f"barre du propriétaire identique sur {url}")
    if on:
        cur = re.search(r'class="on[^"]*"[^>]*data-ob="(\w+)"', h)
        check(cur and cur.group(1) == on, f"onglet actif juste sur {url} : {on}")
h = owner.get("/").get_data(as_text=True)
check("Mon chantier" not in re.search(r'<nav class="tabs tabs-5 obar".*?</nav>', h, re.S).group(0), "l'ancienne barre (Mon chantier · Paiements) a disparu")
check(h.count('class="bottombar"') == 0 and h.count("obar") >= 1, "une seule barre du bas")

# 2. L'accueil répond à « est-ce que ça va ? »
check('class="h5-dec"' in h and "à vous de décider" in h and "3,5" in h and "/payer" in h, "la dalle basse attend une décision, avec son montant")
check('class="h5-hero"' in h and "/photos/" in h, "la photo du jour, en grand")
check('class="h5-more"' in h and "/decider" in h, "le reste de la pile « À décider » est annoncé")
check(h.count("decide-card") == 0, "les anciennes cartes de décision ne font plus doublon")
n_badge = int(re.search(r'data-ob="decide">.*?<em class="tab-badge"[^>]*>(\d+)', h, re.S).group(1))

# 3. La pile
d = owner.get("/decider").get_data(as_text=True)
check('class="dz-pay"' in d and "/chantiers/1/etapes/" in d and "Voir les preuves et décider" in d,
      "l'étape à payer mène à la page de décision (on ne paie jamais d'un glissement)")
check("dz-verdict" in d, "l'avis avant paiement est rappelé sur la carte")
goals = s.execute("SELECT id FROM daily_goals WHERE project_id = 1 AND closed_at IS NOT NULL AND result IN ('fait', 'partiel') "
                  "AND contested_at IS NULL ORDER BY closed_at DESC").fetchall()
check(goals and 'data-kind="goal"' in d, "les objectifs du jour faits sont dans la pile, à glisser")
check(d.count('class="dz-card"') == len(re.findall(r'data-kind="(?:goal|photo)"', d)), "une carte par photo ou objectif")
gid = int(re.search(r'data-ok="/chantiers/1/objectifs/(\d+)/ok"', d).group(1))
t = tok(owner, "/decider")
r = owner.post(f"/chantiers/1/objectifs/{gid}/ok", data={"csrf": t})
check(r.status_code == 200 and r.get_json()["ok"], "glisser à droite : l'objectif est approuvé")
check(s.execute("SELECT owner_ok_at FROM daily_goals WHERE id = ?", (gid,)).fetchone()[0], "l'approbation est enregistrée")
check(f'objectifs/{gid}/ok' not in owner.get("/decider").get_data(as_text=True), "la carte quitte la pile")
r = owner.post(f"/chantiers/1/objectifs/{gid}/annuler", data={"csrf": t})
check(r.status_code == 200 and not s.execute("SELECT owner_ok_at FROM daily_goals WHERE id = ?", (gid,)).fetchone()[0], "« Annuler » remet la carte")
r = owner.post(f"/chantiers/1/objectifs/{gid}/contester", data={"csrf": t, "reason": "Le travail n'est pas fait : agglos manquants"})
check(r.status_code in (302, 303) and s.execute("SELECT contested_at FROM daily_goals WHERE id = ?", (gid,)).fetchone()[0], "glisser à gauche : contestation avec motif")
check(s.execute("SELECT COUNT(*) FROM notifications n JOIN projects p ON p.chef_id = n.user_id WHERE p.id = 1 AND n.title LIKE '%contesté%'").fetchone()[0],
      "le chef est prévenu")
r = owner.post(f"/chantiers/1/objectifs/{gid}/ok", data={"csrf": t})
check(r.status_code == 409, "un objectif contesté ne peut plus être approuvé par erreur")
h2 = owner.get("/").get_data(as_text=True)
n2 = int(re.search(r'data-ob="decide">.*?<em class="tab-badge"[^>]*>(\d+)', h2, re.S).group(1))
check(n2 == n_badge - 1, "le compteur de « Décider » baisse d'une carte")

# 4. Une photo récente : approuvable, et protégée
pid = s.execute("SELECT id FROM proofs WHERE project_id = 1 AND ok = 1 ORDER BY id DESC LIMIT 1").fetchone()[0]
s.execute("UPDATE proofs SET created_at = ? WHERE id = ?", (A.now_iso(), pid)); s.commit()
d = owner.get("/decider").get_data(as_text=True)
check(f"/decider/photo/{pid}/ok" in d, "une photo des dernières 48 h arrive dans la pile")
check(owner.post(f"/decider/photo/{pid}/ok", data={"csrf": t}).status_code == 200 and
      s.execute("SELECT owner_ok_at FROM proofs WHERE id = ?", (pid,)).fetchone()[0], "photo approuvée d'un geste")
chef = login("koffi@demo.fondarox.ci")
check(chef.post(f"/decider/photo/{pid}/annuler", data={"csrf": tok(chef, "/")}).status_code == 404, "le chef ne peut pas approuver à la place du propriétaire")
check(owner.post(f"/decider/photo/{pid}/ok", data={}).status_code == 400, "sans jeton de sécurité, rien ne passe")

# 5. Les autres rôles gardent leur barre
hc = chef.get("/").get_data(as_text=True)
check(bar(hc) is None and "bottombar" in hc, "le chef garde sa propre barre")
check(bar(chef.get("/chantiers/1").get_data(as_text=True)) is None, "sur le chantier aussi")

# 6. Rien à décider : une page calme
s.execute("UPDATE steps SET status = 'en_cours' WHERE status = 'declare'")
s.execute("UPDATE daily_goals SET owner_ok_at = ?", (A.now_iso(),)); s.execute("UPDATE proofs SET owner_ok_at = ?", (A.now_iso(),))
s.execute("UPDATE purchase_requests SET status = 'payee'"); s.execute("UPDATE change_orders SET status = 'refusee'"); s.commit()
d = owner.get("/decider").get_data(as_text=True)
if "dz-empty" in d:
    check("Rien à décider" in d, "pile vide : « Rien à décider »")
h3 = owner.get("/").get_data(as_text=True)
check("h5-hero" in h3 and "à vous de décider" not in h3 and "/payer" not in h3, "l'accueil ne réclame plus de paiement")
print(f"\n{ok} vérifications OK")
