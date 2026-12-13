"""Avance de démarrage par étape : demande du chef, versement ou refus, justificatifs, déduction du paiement,
blocage tant que l'avance précédente n'est pas justifiée, alerte sans photo, export comptable.
Lancement : python3 test_avance_demarrage.py
"""
import io, os, re, sys, tempfile
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_avance_")
import app as A
import avance as AV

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


def page(c, url):
    import html as H
    return H.unescape(c.get(url).get_data(as_text=True)).replace("\u00a0", " ")


def post(c, url, data, from_url):
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get(from_url).get_data(as_text=True)).group(1)
    return c.post(url, data=dict(data, csrf=tok), content_type="multipart/form-data")


uid = lambda e: s.execute("SELECT id FROM users WHERE email = ?", (e,)).fetchone()[0]
AMI, KOF = uid("aminata@demo.chantiervrai.ci"), uid("koffi@demo.chantiervrai.ci")
with A.app.app_context():
    pid = A.create_project(s, AMI, "Maison test avance", "Yopougon", 5.34, -4.07, 60,
                           [("Fondations", 10_000_000, 20), ("Élévation", 20_000_000, 30), ("Toiture", 8_000_000, 20)],
                           "2026-11-01", pay_mode="manuel")
s.execute("UPDATE projects SET chef_id = ? WHERE id = ?", (KOF, pid)); s.commit()
st1, st2, st3 = [r[0] for r in s.execute("SELECT id FROM steps WHERE project_id = ? ORDER BY position", (pid,))]
own, chef = web("aminata@demo.chantiervrai.ci"), web("koffi@demo.chantiervrai.ci")
u1 = f"/chantiers/{pid}/etapes/{st1}"
act = lambda sid: f"/chantiers/{pid}/etapes/{sid}/avance"

print("Réglage")
check(s.execute("SELECT advance_pct FROM projects WHERE id = ?", (pid,)).fetchone()[0] == 30, "30 % par défaut")
h = page(own, f"/chantiers/{pid}?onglet=etapes")
check('id="avance-reglage"' in h and 'name="advance_pct"' in h and 'value="30"' in h, "réglable dans « Paiement et planning »")
post(own, f"/chantiers/{pid}/avance/reglage", {"advance_pct": "70"}, f"/chantiers/{pid}?onglet=etapes")
check(s.execute("SELECT advance_pct FROM projects WHERE id = ?", (pid,)).fetchone()[0] == 30, "au-delà de 50 % : refusé")

print("Demande du chef")
h = page(chef, u1)
check("Demander l'avance" in h and "3 000 000" in h, "le chef voit qu'il peut demander jusqu'à 30 % (3 000 000)")
check("Demander l'avance de démarrage" in page(chef, f"/chantiers/{pid}"), "et un raccourci sur sa page du chantier")
post(chef, act(st1), {"action": "demander", "amount": "3 500 000", "note": "ciment"}, u1)
check(not s.execute("SELECT 1 FROM step_advances WHERE step_id = ?", (st1,)).fetchone(), "plus de 30 % : refusé")
post(chef, act(st1), {"action": "demander", "amount": "3 000 000", "note": ""}, u1)
check(not s.execute("SELECT 1 FROM step_advances WHERE step_id = ?", (st1,)).fetchone(), "sans dire à quoi elle sert : refusé")
post(chef, act(st1), {"action": "demander", "amount": "3 000 000", "note": "40 sacs de ciment, fer de 10, ouvriers"}, u1)
a = s.execute("SELECT * FROM step_advances WHERE step_id = ?", (st1,)).fetchone()
check(a and a["status"] == "demandee" and a["amount"] == 3_000_000 and a["pct"] == 30, "avance demandée : 3 000 000, 30 %")
h = page(own, f"/chantiers/{pid}?onglet=valider")
check("Avance demandée : Fondations" in h, "la demande arrive dans « À valider » du propriétaire")
r = post(chef, act(st1), {"action": "verser"}, u1)
check(r.status_code == 403, "le chef ne peut pas se verser l'avance lui-même")

print("Versement et justificatifs")
post(own, act(st1), {"action": "verser", "pay_ref": "OM-123"}, u1)
a = s.execute("SELECT * FROM step_advances WHERE step_id = ?", (st1,)).fetchone()
check(a["status"] == "versee" and a["pay_ref"] == "OM-123" and s.execute("SELECT advance FROM steps WHERE id = ?", (st1,)).fetchone()[0] == 3_000_000,
      "versée, référence notée, portée sur l'étape")
with A.app.test_request_context("/"):
    stats = A.project_stats(pid)
check(stats["paid"] == 3_000_000 and stats.get("advances") == 3_000_000, "l'argent versé du chantier compte l'avance")
post(chef, act(st1), {"action": "justifier", "kind": "materiaux", "label": "40 sacs de ciment", "amount": "200000"}, u1)
check(not s.execute("SELECT 1 FROM advance_lines WHERE advance_id = ?", (a["id"],)).fetchone(), "matériaux sans photo : refusé")
img = io.BytesIO(open(os.path.join(BASE, "static", "icon-192.png"), "rb").read()) if os.path.exists(os.path.join(BASE, "static", "icon-192.png")) else io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
post(chef, act(st1), {"action": "justifier", "kind": "materiaux", "label": "40 sacs de ciment", "amount": "1 800 000",
                      "file": (img, "facture.png")}, u1)
post(chef, act(st1), {"action": "justifier", "kind": "ouvriers", "label": "6 ouvriers, semaine 1", "amount": "600000"}, u1)
check(AV.justified(s, a["id"]) == 2_400_000 and s.execute("SELECT status FROM step_advances WHERE id = ?", (a["id"],)).fetchone()[0] == "versee",
      "2 400 000 justifiés sur 3 000 000 : encore à justifier")
h = page(own, u1)
check("40 sacs de ciment" in h and "reste 600 000" in h and "pièce" in h, "le propriétaire voit chaque justificatif et ce qui reste")

print("Pas de nouvelle avance sans justification")
s.execute("UPDATE steps SET status = 'paye', paid_at = ? WHERE id = ?", (A.now_iso(), st1))
s.execute("UPDATE steps SET status = 'en_cours', started_at = ? WHERE id = ?", (A.now_iso(), st2)); s.commit()
u2 = f"/chantiers/{pid}/etapes/{st2}"
post(chef, act(st2), {"action": "demander", "amount": "6 000 000", "note": "parpaings"}, u2)
check(not s.execute("SELECT 1 FROM step_advances WHERE step_id = ?", (st2,)).fetchone()
      and "n'est pas encore justifiée" in page(chef, u2), "avance précédente pas justifiée : pas de nouvelle avance")
post(chef, act(st1), {"action": "justifier", "kind": "transport", "label": "Camion de sable", "amount": "600000", "file": (io.BytesIO(b"%PDF-1.4 x"), "recu.pdf")}, u1)
check(s.execute("SELECT status FROM step_advances WHERE id = ?", (a["id"],)).fetchone()[0] == "justifiee", "tout justifié : avance close")
post(chef, act(st2), {"action": "demander", "amount": "6 000 000", "note": "parpaings et ouvriers"}, u2)
check(s.execute("SELECT status FROM step_advances WHERE step_id = ?", (st2,)).fetchone()[0] == "demandee", "la suivante peut être demandée")
post(own, act(st2), {"action": "refuser"}, u2)
check(s.execute("SELECT status FROM step_advances WHERE step_id = ?", (st2,)).fetchone()[0] == "demandee", "refus sans motif : refusé")
post(own, act(st2), {"action": "refuser", "note": "Montrez d'abord les parpaings livrés"}, u2)
check(s.execute("SELECT status FROM step_advances WHERE step_id = ?", (st2,)).fetchone()[0] == "refusee"
      and "Montrez d'abord les parpaings livrés" in page(chef, u2), "refus motivé, le chef le lit")
post(chef, act(st2), {"action": "demander", "amount": "4 000 000", "note": "parpaings livrés, photo jointe"}, u2)
post(own, act(st2), {"action": "verser"}, u2)
check(s.execute("SELECT advance FROM steps WHERE id = ?", (st2,)).fetchone()[0] == 4_000_000, "après un refus, une nouvelle demande est possible")

print("Déduction au paiement")
with A.app.test_request_context("/"):
    st = A.get_step(pid, st2)
    check(A.step_net(st) == 16_000_000, "étape de 20 M avec 4 M d'avance : 16 M à verser")
s.execute("UPDATE steps SET status = 'declare', declared_at = ? WHERE id = ?", (A.now_iso(), st2)); s.commit()
h = page(own, u2)
check("Avance déjà versée" in h and "− 4 000 000" in h and "16 000 000 FCFA" in h, "la décision montre l'avance déduite et le reste à verser")
s.execute("UPDATE projects SET pay_mode = 'suivi' WHERE id = ?", (pid,)); s.commit()
with A.app.test_request_context("/"):
    due = A.payment_due(s, "etape", st2)
check(due["amount"] == 16_000_000, "paiement suivi : le bon à payer porte 16 M")
s.execute("UPDATE projects SET pay_mode = 'manuel' WHERE id = ?", (pid,)); s.commit()

print("Avance sans photo depuis 7 jours")
s.execute("UPDATE steps SET status = 'en_cours' WHERE id = ?", (st2,))
s.execute("UPDATE step_advances SET paid_at = ? WHERE step_id = ? AND status = 'versee'",
          ((A.datetime.now(A.timezone.utc) - A.timedelta(days=9)).isoformat(), st2)); s.commit()
h = page(own, f"/chantiers/{pid}?onglet=valider")
check("Avance versée il y a 9 jours" in h, "alerte chez le propriétaire : avance versée, aucune photo")
post(own, act(st2), {"action": "accepter"}, u2)
check(s.execute("SELECT status, justified_by_owner FROM step_advances WHERE step_id = ? AND status != 'refusee'", (st2,)).fetchone()[:] == ("justifiee", 1),
      "le propriétaire peut accepter l'avance sans tous les justificatifs")

print("Export comptable")
csv = own.get(f"/chantiers/{pid}/export-comptable.csv").get_data(as_text=True)
check("Avance de démarrage : Fondations" in csv and "OM-123" in csv and "Avance déduite du paiement : Fondations" in csv,
      "l'avance et sa déduction dans l'export comptable")

print("Réglage à 0 et démonstration")
post(own, f"/chantiers/{pid}/avance/reglage", {"advance_pct": "0"}, f"/chantiers/{pid}?onglet=etapes")
s.execute("UPDATE steps SET status = 'en_cours' WHERE id = ?", (st3,)); s.commit()
check("Demander l'avance" not in page(chef, f"/chantiers/{pid}/etapes/{st3}"), "0 % : plus d'avance proposée")
gs = s.execute("SELECT id FROM projects WHERE name LIKE 'Groupe scolaire%'").fetchone()[0]
h = page(own, f"/chantiers/{gs}?onglet=valider")
check("Avance versée il y a 11 jours" in h, "démonstration : l'alerte du groupe scolaire")
check("Justifier l'avance" in page(chef, f"/chantiers/{gs}"), "démonstration : le chef doit justifier le reste")
print(f"\n{ok} contrôles réussis.")
