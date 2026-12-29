"""Images fixes de la page d'accueil, dessinées avec le moteur 3D de Fondarox (rien de photographié, aucun droit à demander).
Usage : python3 tools/video_accueil/images.py   → static/produit/adn-avant.jpg, adn-apres.jpg, villa-soir.jpg, route.jpg"""
import os
from playwright.sync_api import sync_playwright
HERE = os.path.dirname(os.path.abspath(__file__)); STATIC = os.path.join(HERE, "..", "..", "static", "produit")
ALL = ['site', 'fouilles', 'fond', 'soub', 'dalle0', 'murs0', 'dalle1', 'murs1', 'toit', 'menext', 'enduit', 'peinture', 'ext', 'piscine']
def state(n, cur=None):
    st = {k: ('done' if i < n else 'todo') for i, k in enumerate(ALL)}
    if cur: st[cur] = 'cur'
    return st
CAM = {"yaw": -0.42, "pitch": 0.2, "zoom": 0.92, "pulse": 0.6, "cx": 0.5, "cy": 0.6}
SHOTS = [("adn-avant", 1600, 1000, dict(CAM, state=state(7, 'murs1'))),
         ("adn-apres", 1600, 1000, dict(CAM, state=state(14))),
         ("villa-soir", 1400, 1000, dict(CAM, state=state(14), glow=1, amb=0.78, zoom=0.98))]
ROAD = {"type": "route", "kind": "construction", "L": 6000, "pk0": 0, "secs": [[a, a + 1000] for a in range(0, 6000, 1000)],
        "layers": {k: {"v": [100] * 6, "s": "done", "ids": []} for k in ("prep", "terr", "forme", "fond", "base", "impr", "rev")},
        "steps": [], "axis": None, "esquisse": True}
with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox", "--allow-file-access-from-files"])
    for name, w, h, o in SHOTS:
        p = b.new_page(viewport={"width": w, "height": h})
        p.goto("file://" + os.path.join(HERE, "film.html")); p.wait_for_timeout(500)
        p.evaluate("o => { document.getElementById('glow').style.opacity = 0.8; document.getElementById('warm').style.opacity = o.glow || 0; document.getElementById('h')._m3d.film(o); }", o)
        p.screenshot(path=os.path.join(STATIC, name + ".jpg"), type="jpeg", quality=84); p.close()
    p = b.new_page(viewport={"width": 1400, "height": 1000})
    p.goto("file://" + os.path.join(HERE, "film.html")); p.wait_for_timeout(500)
    p.evaluate("m => { var v = document.getElementById('h')._m3d; v.setModel(m); v.film({yaw: -0.5, pitch: 0.62, zoom: 0.95, pulse: 0.6, cx: 0.5, cy: 0.52, sim: 0.62}); }", ROAD)
    p.screenshot(path=os.path.join(STATIC, "route.jpg"), type="jpeg", quality=84)
    b.close()
