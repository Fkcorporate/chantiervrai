"""Recette navigateur du travail sans réseau (entretien routier), dans Chrome avec le réseau coupé puis rétabli :
page gardée sur le téléphone, urgence gardée avec sa photo, envoi automatique au retour du réseau, envoi rattaché au compte.
Lancement : python3 recette/hors_ligne.py   (Chrome et Playwright installés)
"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.dirname(HERE))
from outils import Serveur
from playwright.sync_api import sync_playwright
from PIL import Image
OUT = os.path.join(HERE, "sortie"); os.makedirs(OUT, exist_ok=True)
srv = Serveur().start()
res = []
def ok(c, m): res.append(("OK " if c else "ÉCHEC ") + m); print(res[-1])
try:
    srv.flask("demo")
    n0 = srv.sql("SELECT COUNT(*) FROM maint_incidents")[0][0]
    c1 = srv.sql("SELECT id FROM road_contracts WHERE ref = 'ER-26-01'")[0][0]
    pic = "/tmp/off.jpg"; Image.new("RGB", (400, 300), (120, 140, 90)).save(pic)
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, locale="fr-FR", is_mobile=True, has_touch=True)
        pg = ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: None if "bindTooltip" in str(e) or "Transition" in str(e) else errs.append(str(e)[:200]))
        def login(who):
            pg.goto(srv.url + "/connexion"); pg.fill("input[name=email]", who + "@demo.fondarox.ci"); pg.fill("input[name=password]", "Demo-Chantier-2026")
            pg.click("button[type=submit]"); pg.wait_for_load_state("networkidle")
        login("pme.kanga")
        # première visite avec réseau : l'application garde les pages
        for u in ("/reseau", f"/reseau/marches/{c1}", "/reseau/urgences"):
            pg.goto(srv.url + u); pg.wait_for_load_state("networkidle")
        pg.wait_for_timeout(1500)
        pg.goto(srv.url + "/reseau/urgences"); pg.wait_for_timeout(800)   # le service worker contrôle maintenant la page
        ctx.set_offline(True)
        pg.reload(); pg.wait_for_timeout(1200)
        ok(pg.locator("#er-inc").count() == 1, "sans réseau, la page Urgences s'ouvre depuis le téléphone")
        pg.select_option("#er-inc select[name=severity]", "3")
        pg.fill("#er-inc input[name=description]", "Buse emportée au PK 7, passage impossible")
        pg.set_input_files("#er-inc input[name=photo]", pic)
        pg.click("#er-inc button[type=submit]"); pg.wait_for_timeout(1200)
        q = pg.locator("#er-queue")
        txt = q.inner_text()
        ok(q.is_visible() and "1 envoi gardé sur le téléphone" in txt and "Urgence" in txt and "1 photo" in txt, "l'urgence est gardée, avec sa photo, et listée : " + txt.replace("\n", " | ")[:160])
        q.screenshot(path=OUT + "/hors-ligne-urgence-gardee.png")
        pg.goto(srv.url + f"/reseau/marches/{c1}"); pg.wait_for_timeout(1200)
        ok(pg.locator("#er-work").count() == 1, "sans réseau, la page du marché s'ouvre aussi et on peut déclarer")
        ok(srv.sql("SELECT COUNT(*) FROM maint_incidents")[0][0] == n0, "rien n'est parti tant qu'il n'y a pas de réseau")
        # retour du réseau
        ctx.set_offline(False)
        pg.wait_for_timeout(5000)
        i = srv.sql("SELECT severity, sent_at, created_at, description FROM maint_incidents ORDER BY id DESC LIMIT 1")[0]
        ok(srv.sql("SELECT COUNT(*) FROM maint_incidents")[0][0] == n0 + 1 and i[0] == 3 and i[1], "au retour du réseau, l'urgence part toute seule, marquée signalée sans réseau")
        nph = srv.sql("SELECT COUNT(*) FROM maint_photos WHERE incident_id = (SELECT MAX(id) FROM maint_incidents)")[0][0]
        ok(nph == 1, "sa photo est arrivée avec elle")
        # un autre compte sur le même téléphone n'envoie pas ce qui ne lui appartient pas
        kid = srv.sql("SELECT id FROM users WHERE email = 'pme.kanga@demo.fondarox.ci'")[0][0]
        seg = srv.sql("SELECT id FROM road_segments WHERE contract_id = ? LIMIT 1", c1)[0][0]
        pg.evaluate("document.querySelector('form[action$=\"/deconnexion\"]').submit()"); pg.wait_for_timeout(1500)
        login("pme.batir")
        pg.goto(srv.url + "/reseau/urgences"); pg.wait_for_timeout(800)
        tok = pg.eval_on_selector("#er-inc input[name=csrf]", "e => e.value")
        pg.evaluate("""([uid, seg, tok]) => new Promise(ok => { const r = indexedDB.open('fondarox-reseau', 1); r.onsuccess = () => {
            const t = r.result.transaction('interventions', 'readwrite'); t.objectStore('interventions').add({action: '/reseau/urgences',
            fields: [['csrf', tok], ['action', 'new'], ['segment_id', String(seg)], ['severity', '2'], ['kind', 'ravinement'], ['description', 'Ravine au PK 2']],
            files: [], queued_at: Date.now() - 3600e3, uid: String(uid), label: 'Urgence'}); t.oncomplete = ok; }; })""", [kid, seg, tok])
        pg.reload(); pg.wait_for_timeout(4000)
        ok(srv.sql("SELECT COUNT(*) FROM maint_incidents WHERE description = 'Ravine au PK 2'")[0][0] == 0 and not pg.locator("#er-queue").is_visible(),
           "un autre compte connecté sur le téléphone ne voit pas et n'envoie pas l'envoi en attente de Kanga")
        pg.evaluate("document.querySelector('form[action$=\"/deconnexion\"]').submit()"); pg.wait_for_timeout(1500)
        login("pme.kanga")
        pg.goto(srv.url + "/reseau/urgences"); pg.wait_for_timeout(4000)
        r = srv.sql("SELECT u.email FROM maint_incidents i JOIN users u ON u.id = i.created_by WHERE i.description = 'Ravine au PK 2'")
        ok(r and r[0][0] == "pme.kanga@demo.fondarox.ci", "revenu sur son compte, Kanga envoie son urgence, à son nom")
        ok(not errs, "aucune erreur JavaScript " + "; ".join(errs))
finally:
    srv.stop()
print("\n".join(res))
sys.exit(0 if all(r.startswith("OK") for r in res) else 1)
