"""Budget qui vit : budget de départ figé, budget actuel, réserve pour imprévus, alerte avant dépassement.
Lancement : python3 test_budget.py
"""
import os, re, sys, tempfile, html as H

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_budget_")
import app as A
import budget as B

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


def proj(pid):
    return s.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()


owner = login("aminata@demo.fondarox.ci")
chef = login("koffi@demo.fondarox.ci")
pid = 1
total = s.execute("SELECT SUM(amount) FROM steps WHERE project_id = ?", (pid,)).fetchone()[0]

# 1. Page et budget de départ (fixé à la première lecture pour un chantier existant)
h = H.unescape(owner.get(f"/chantiers/{pid}/budget").get_data(as_text=True))
check("Budget des travaux" in h and "Réserve pour imprévus" in h, "page Budget des travaux")
check(proj(pid)["budget_initial"] == total, "budget de départ = somme des étapes du contrat")
h = H.unescape(owner.get(f"/chantiers/{pid}").get_data(as_text=True))
check("fp-bud" in h and f"/chantiers/{pid}/budget" in h, "bandeau Budget sur la page du chantier")
h = H.unescape(owner.get(f"/chantiers/{pid}/fonctions").get_data(as_text=True)) if owner.get(f"/chantiers/{pid}/fonctions").status_code == 200 else ""
fns = A.app.view_functions
with A.app.test_request_context():
    A.g.lang = "fr"
    from flask import g
    groups = A.project_functions(proj(pid), role="owner")
names = [it["label"] if isinstance(it, dict) and "label" in it else str(it) for gr in groups for it in (gr.get("items") if isinstance(gr, dict) else gr[2] if isinstance(gr, (list, tuple)) and len(gr) > 2 else [])]
check(any("Budget des travaux" in n for n in names), "« Budget des travaux » dans toutes les fonctions")

# 2. Un avenant proposé : l'impact sur la réserve est montré avant de décider
s.execute("UPDATE projects SET co_cap_pct = 100 WHERE id = ?", (pid,)); s.commit()      # plafond des avenants hors sujet ici
with A.app.test_request_context():
    b0 = B.compute(s, proj(pid))
reserve = b0["reserve"]
amount = int(reserve * 0.85) - max(b0["delta"], 0)
assert amount > 0, b0
t = tok(chef, f"/chantiers/{pid}/avenants")
chef.post(f"/chantiers/{pid}/avenants", data={"csrf": t, "action": "create", "title": "Pièce en plus", "amount": str(amount), "extra_days": "10"})
co = s.execute("SELECT * FROM change_orders WHERE project_id = ? AND title = 'Pièce en plus'", (pid,)).fetchone()
check(co and co["status"] == "proposee", "avenant proposé par le chef")
h = H.unescape(owner.get(f"/chantiers/{pid}/avenants").get_data(as_text=True))
check("Si vous acceptez : budget de" in h and ("utilisée à 85 %" in h or "utilisée à 84 %" in h), "impact sur la réserve affiché avant de décider")
h = H.unescape(owner.get(f"/chantiers/{pid}/budget").get_data(as_text=True))
check("En attente de votre décision" in h and "Pièce en plus" in h, "l'avenant attend dans le budget")

# 3. Accepter : la réserve est presque utilisée, le propriétaire est prévenu
n0 = s.execute("SELECT COUNT(*) FROM notifications WHERE channel = 'app' AND title LIKE '%Réserve pour imprévus presque utilisée%'").fetchone()[0]
t = tok(owner, f"/chantiers/{pid}/avenants")
owner.post(f"/chantiers/{pid}/avenants", data={"csrf": t, "action": "accept", "id": str(co["id"])})
p = proj(pid)
with A.app.test_request_context():
    b = B.compute(s, p)
check(b["current"] == b0["current"] + amount and b["delta"] == b0["delta"] + amount and b["level"] == "warn", f"budget actuel = départ + avenant, niveau « presque utilisée » ({b['level']}, {b['used_pct']} %)")
check(p["budget_level"] == "warn", "le seuil est enregistré")
n1 = s.execute("SELECT COUNT(*) FROM notifications WHERE channel = 'app' AND title LIKE '%Réserve pour imprévus presque utilisée%'").fetchone()[0]
check(n1 == n0 + 1, "le propriétaire reçoit l'alerte une fois")
h = H.unescape(owner.get(f"/chantiers/{pid}/budget").get_data(as_text=True))
check("Réserve presque utilisée" in h and "Pièce en plus" in h and "Travaux supplémentaires acceptés" in h, "la page montre l'alerte et ce qui a changé")

# 4. Dépassement : un second avenant au-delà de la réserve
t = tok(owner, f"/chantiers/{pid}/avenants")
owner.post(f"/chantiers/{pid}/avenants", data={"csrf": t, "action": "create", "title": "Clôture plus haute", "amount": str(int(reserve * 0.3)), "extra_days": "5"})
p = proj(pid)
check(p["budget_level"] == "over", "budget dépassé au-delà de la réserve")
check(s.execute("SELECT COUNT(*) FROM notifications WHERE channel = 'app' AND title LIKE '%Budget dépassé%'").fetchone()[0] >= 1, "alerte « Budget dépassé »")
h = H.unescape(owner.get(f"/chantiers/{pid}").get_data(as_text=True))
check("Budget dépassé" in h, "la carte du chantier le dit aussi")

# 5. Réglages : une réserve plus grande ramène au vert ; puis nouveau budget de départ
t = tok(owner, f"/chantiers/{pid}/budget")
owner.post(f"/chantiers/{pid}/budget", data={"csrf": t, "action": "settings", "reserve_pct": "20", "alert_pct": "80"})
p = proj(pid)
check(p["budget_reserve_pct"] == 20 and p["budget_level"] == "ok", "réserve à 20 % : de nouveau dans le budget")
t = tok(owner, f"/chantiers/{pid}/budget")
owner.post(f"/chantiers/{pid}/budget", data={"csrf": t, "action": "rebase"})
p = proj(pid)
cur = s.execute("SELECT SUM(amount) FROM steps WHERE project_id = ?", (pid,)).fetchone()[0]
check(p["budget_initial"] == cur, "le budget actuel devient le budget de départ")
r = chef.post(f"/chantiers/{pid}/budget", data={"csrf": tok(chef, f"/chantiers/{pid}/budget"), "action": "rebase"})
check(r.status_code == 403, "le chef voit le budget mais ne le change pas")

# 6. Un nouveau chantier fixe son budget de départ à la création
t = tok(owner, "/chantiers/nouveau")
owner.post("/chantiers/nouveau", data={"csrf": t, "name": "Budget neuf", "address": "Bingerville", "lat": "5.35", "lng": "-3.88", "radius": "80",
                                       "pay_mode": "suivi", "start_date": A.date.today().isoformat(), "levels": "1", "building_type": "maison",
                                       "step_name_0": "Fondations", "step_amount_0": "6000000", "step_days_0": "20",
                                       "step_name_1": "Élévation des murs", "step_amount_1": "9000000", "step_days_1": "30"})
np_ = s.execute("SELECT * FROM projects WHERE name = 'Budget neuf'").fetchone()
check(np_ and np_["budget_initial"] == 15_000_000 and np_["budget_set_at"], "budget de départ fixé à la création : 15 000 000 FCFA")
print(f"{ok} contrôles réussis")
