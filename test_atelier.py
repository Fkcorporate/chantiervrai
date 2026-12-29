"""Atelier maquette : volumes par niveau, ouvertures, calque, maquette de référence et historique.
Lancement : python3 test_atelier.py
"""
import io, json, os, re, subprocess, sys, tempfile, html as H

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_atelier_")
from PIL import Image
import app as A
import atelier as AT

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


def tok(c, url="/compte"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


def proj(pid):
    return s.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()


def save(c, pid, data, calque=None):
    r = c.post(f"/chantiers/{pid}/atelier/enregistrer", data={"csrf": tok(c), "payload": json.dumps({"data": data, "calque": calque})})
    return r.status_code, r.get_json()


owner = login("aminata@demo.fondarox.ci")
chef = login("koffi@demo.fondarox.ci")
other = login("maitre.ouvrage@demo.fondarox.ci")
pid = 2                                       # groupe scolaire : rien de commencé ? on vérifie plus bas

VILLA = {"blocks": [
    {"id": "b1", "x": 0, "z": 0, "w": 12, "d": 9, "f0": 0, "nf": 1, "roof": "dalle", "kind": "maison"},
    {"id": "b2", "x": 12, "z": 3, "w": 3.5, "d": 6, "f0": 0, "nf": 1, "roof": "dalle", "kind": "garage"},
    {"id": "b3", "x": 1, "z": 0, "w": 8, "d": 7, "f0": 1, "nf": 1, "roof": "dalle", "kind": "maison"}],
    "openings": [{"b": "b1", "side": "s", "f": 0, "u": 3, "w": 2.4, "k": "baie"},
                 {"b": "b1", "side": "s", "f": 0, "u": 8, "w": 0.9, "k": "porte"},
                 {"b": "b2", "side": "s", "f": 0, "u": 1.75, "w": 2.6, "k": "garage"},
                 {"b": "b3", "side": "s", "f": 1, "u": 4, "w": 3, "k": "baie"},
                 {"b": "b3", "side": "e", "f": 1, "u": 2, "w": 1.2, "k": "fen"},
                 {"b": "b3", "side": "s", "f": 0, "u": 4, "w": 1.2, "k": "fen"},        # niveau sans ce volume : écartée
                 {"b": "zz", "side": "s", "f": 0, "u": 1, "w": 1, "k": "fen"}]}       # volume inconnu : écartée

# 1. La page
h = H.unescape(owner.get(f"/chantiers/{pid}/atelier").get_data(as_text=True))
check("Dessinez la maquette de votre maison" in h and 'id="at-svg"' in h and "Brouillon" in h, "page de l'atelier")
check(other.get(f"/chantiers/{pid}/atelier").status_code in (403, 404), "atelier fermé hors du chantier")
h = H.unescape(owner.get(f"/chantiers/{pid}/forme").get_data(as_text=True))
check("Atelier maquette : dessinez la forme exacte" in h, "la page Forme mène à l'atelier")
check(other.get("/chantiers/5/atelier").status_code == 302, "pas d'atelier pour une route")

# 2. Contrôles des données
bad = [({"blocks": []}, "au moins un volume"), ({"blocks": [{"id": "a", "x": 0, "z": 0, "w": 0.2, "d": 5, "f0": 0, "nf": 1}]}, "trop petit"),
       ({"blocks": [{"id": "a", "x": 0, "z": 0, "w": 9, "d": 5, "f0": 1, "nf": 1}]}, "rien au sol"),
       ({"blocks": [{"id": "a", "x": 0, "z": 0, "w": 9, "d": 5, "f0": 0, "nf": 20}]}, "niveaux impossibles")]
for d0, why in bad:
    code, j = save(owner, pid, d0)
    check(code == 400 and not j["ok"], f"refusé : {why}")
code, j = save(chef, pid, VILLA)
p = proj(pid)
data = json.loads(p["m3d_custom"])
check(code == 200 and j["ok"] and len(data["openings"]) == 5, "enregistré par le chef ; ouvertures impossibles écartées")
check(p["levels"] == 1 and p["dim_w"] == 15.5 and p["dim_d"] == 9 and p["shape_source"] == "atelier", "cotes et niveaux du chantier mis à jour")

# 3. Le modèle 3D suit le dessin, avec les mêmes parties
with A.app.test_request_context():
    A.g.lang = "fr"
    hm = A.house_model(p)
check(hm["custom"] and hm["floors"] == 2 and hm["w"] == 15.5 and hm["source"] == "atelier", "maquette 3D : volumes dessinés")
check(hm["ref"] == "none", "pas encore de référence")
steps_keys = {k for st in hm["steps"] for k in st["k"]}
check({"murs0", "murs1", "toit"} <= steps_keys, "les étapes restent reliées aux parties (murs de chaque niveau, toiture)")
h = H.unescape(owner.get(f"/chantiers/{pid}").get_data(as_text=True))
check("Maquette dessinée dans l'atelier" in h and "/atelier" in h, "accueil du chantier : maquette sur mesure")

# 4. Valider la référence : propriétaire seulement
check(chef.post(f"/chantiers/{pid}/atelier/valider", data={"csrf": tok(chef)}).status_code == 403, "le chef ne valide pas la référence")
owner.post(f"/chantiers/{pid}/atelier/valider", data={"csrf": tok(owner)})
p = proj(pid)
check(AT.ref_state(p) == "ok" and p["m3d_ref_at"], "maquette de référence validée par le propriétaire")

# 5. Après le démarrage : historique et propriétaire prévenu
s.execute("UPDATE steps SET status = 'en_cours' WHERE project_id = ? AND position = (SELECT MIN(position) FROM steps WHERE project_id = ?)", (pid, pid))
s.commit()
n0 = s.execute("SELECT COUNT(*) FROM notifications WHERE project_id = ? AND title LIKE '%maquette%'", (pid,)).fetchone()[0]
v2 = json.loads(json.dumps(VILLA)); v2["blocks"][1]["w"] = 5
code, j = save(chef, pid, v2)
check(j["ok"] and j["ref"] == "changed", "modifiée depuis la validation")
v = s.execute("SELECT * FROM m3d_versions WHERE project_id = ? ORDER BY id DESC", (pid,)).fetchone()
check(v["after_start"] == 1 and v["kind"] == "save", "modification gardée dans l'historique, après le démarrage")
n1 = s.execute("SELECT COUNT(*) FROM notifications WHERE project_id = ? AND title LIKE '%maquette%'", (pid,)).fetchone()[0]
check(n1 > n0, "le propriétaire est prévenu")
h = H.unescape(owner.get(f"/chantiers/{pid}/atelier").get_data(as_text=True))
check("Modifiée depuis la validation" in h and "après le démarrage" in h and "Reprendre" in h, "statut et historique affichés")

# 6. Reprendre une version, revenir à la forme automatique
first = s.execute("SELECT id FROM m3d_versions WHERE project_id = ? AND kind = 'ref'", (pid,)).fetchone()[0]
owner.post(f"/chantiers/{pid}/atelier/versions/{first}", data={"csrf": tok(owner)})
check(AT.ref_state(proj(pid)) == "ok", "version validée reprise")
owner.post(f"/chantiers/{pid}/atelier/forme-automatique", data={"csrf": tok(owner)})
p = proj(pid)
with A.app.test_request_context():
    A.g.lang = "fr"
    hm = A.house_model(p)
check(p["m3d_custom"] is None and not hm.get("custom"), "retour à la forme automatique")
check(s.execute("SELECT COUNT(*) FROM m3d_versions WHERE project_id = ?", (pid,)).fetchone()[0] >= 3, "le dessin reste dans l'historique")

# 7. Calque
b = io.BytesIO(); Image.new("RGB", (1200, 800), (240, 240, 235)).save(b, "PNG"); b.seek(0)
r = owner.post(f"/chantiers/{pid}/atelier/calque", data={"csrf": tok(owner), "image": (b, "plan.png")}, content_type="multipart/form-data")
j = r.get_json()
check(j["ok"] and j["size"] == [1200, 800] and j["calque"]["scale"] > 0, "plan envoyé en calque, mis à une échelle de départ")
check(owner.get(f"/chantiers/{pid}/atelier/calque/fichier").status_code == 200, "calque servi")
code, j = save(owner, pid, VILLA, {"scale": 0.0125, "x": -2, "z": -1.5, "rot": 3, "alpha": 0.4})
cq = json.loads(proj(pid)["calque"])
check(cq["scale"] == 0.0125 and cq["rot"] == 3 and cq["alpha"] == 0.4, "échelle, position et transparence du calque enregistrées")
r = owner.post(f"/chantiers/{pid}/atelier/calque", data={"csrf": tok(owner), "image": (io.BytesIO(b"nope"), "x.png")}, content_type="multipart/form-data")
check(r.status_code == 400, "un fichier qui n'est pas une image est refusé")
owner.post(f"/chantiers/{pid}/atelier/calque/retirer", data={"csrf": tok(owner)})
check(proj(pid)["calque_image"] is None, "calque retiré")

# 8. Moteur 3D : volumes, étage en retrait, ouvertures posées à la main
js = r"""
global.window = { matchMedia: () => ({ matches: false }) }; global.document = { readyState: 'complete', querySelector: () => null, querySelectorAll: () => [] };
require(process.argv[1]);
const M = window.Maison3D, data = JSON.parse(process.argv[2]);
const m = M.withCustom({ type: 'maison', floors: 1, w: 10, d: 8, fh: 3, roof: 'tole', steps: [] }, data);
const st = { _frac: {} }; ['site','fond','soub','dalle0','murs0','dalle1','murs1','toit','menext','enduit','peinture'].forEach(k => st[k] = 'done');
const P = M.Scene(m, st, {});
const auto = M.autoCustom({ type: 'maison', floors: 2, w: 14, d: 10, fh: 3, roof: 'tole', shape: 'L' });
console.log(JSON.stringify({ w: m.w, d: m.d, F: m.floors, glass: P.filter(p => p.glass).length, garage: P.filter(p => p.c && p.c[0] === 96 && p.c[1] === 100).length,
  terr: P.filter(p => p.pk === 'dalle1').length, auto: auto.blocks.length, autoOps: auto.openings.length }));
"""
out = subprocess.run(["node", "-e", js, os.path.join(BASE, "static", "maison3d.js"), json.dumps(AT.clean(VILLA)[0])], capture_output=True, text=True, timeout=60)
res = json.loads(out.stdout.strip().splitlines()[-1])
check(res["w"] == 15.5 and res["d"] == 9 and res["F"] == 2, "emprise et niveaux du dessin")
check(res["glass"] >= 3 and res["garage"] >= 1, "baies vitrées et porte de garage dessinées à leur place")
check(res["terr"] >= 5, "le rez-de-chaussée sous l'étage en retrait a sa terrasse (dalle de l'étage)")
check(res["auto"] == 2 and res["autoOps"] > 6, "point de départ : volumes et fenêtres de la maquette automatique")

# 9. Plan de l'architecte en PDF dans le calque
from reportlab.pdfgen import canvas as _cv
pb = io.BytesIO(); cv = _cv.Canvas(pb, pagesize=(842, 595)); cv.rect(100, 100, 600, 380); cv.drawString(120, 460, "PLAN RDC"); cv.showPage(); cv.save()
r = owner.post(f"/chantiers/{pid}/atelier/calque", data={"csrf": tok(owner), "image": (io.BytesIO(pb.getvalue()), "plan.pdf")}, content_type="multipart/form-data")
j = r.get_json()
check(r.status_code == 200 and j["ok"] and j["size"][0] > 1500, "plan PDF mis en calque (première page en image)")
r = owner.post(f"/chantiers/{pid}/atelier/calque", data={"csrf": tok(owner), "image": (io.BytesIO(b"%PDF-1.4 broken"), "x.pdf")}, content_type="multipart/form-data")
check(r.status_code == 400, "PDF illisible refusé avec un message clair")

# 10. Exports pour l'architecte
import zipfile
from services import ifc as IFC
code, j = save(owner, pid, VILLA)
r = owner.get(f"/chantiers/{pid}/atelier/export.dxf")
dxf = r.data.decode("cp1252")
check(r.status_code == 200 and "attachment" in r.headers["Content-Disposition"] and dxf.strip().endswith("EOF") and "MURS_1" in dxf and "AC1009" in dxf,
      "plans DXF : un calque par niveau, format AutoCAD R12")
check("ETAGE 1" in dxf and "12.00 m" in dxf and "Baie vitree 2.40" in dxf, "DXF : niveaux, cotes et ouvertures écrits")
r = owner.get(f"/chantiers/{pid}/atelier/export.ifc")
ri = IFC.parse(r.data)
check(ri["schema"] == "IFC4" and [s_["name"] for s_ in ri["storeys"]] == ["Rez-de-chaussée", "Étage 1"] and ri["unplaced"] == 0, "IFC4 relu : deux niveaux, tout est rangé")
check(ri["totals"].get("Murs") == 12 and ri["totals"].get("Fenêtres") == 3 and ri["totals"].get("Portes") == 2, "IFC : murs, fenêtres et portes")
check([sp["name"] for sp in ri["storeys"][0]["spaces"]] == ["Maison", "Garage"], "IFC : pièces par niveau, que Fondarox sait relire")
png = io.BytesIO(); Image.new("RGB", (400, 300), (20, 60, 40)).save(png, "PNG")
import base64
r = owner.post(f"/chantiers/{pid}/atelier/export.pdf", data={"csrf": tok(owner), "view": "data:image/png;base64," + base64.b64encode(png.getvalue()).decode()})
import pypdf
rd = pypdf.PdfReader(io.BytesIO(r.data))
txt = " ".join(pg.extract_text() for pg in rd.pages)
check(r.status_code == 200 and len(rd.pages) == 4 and "Programme de la maison".upper() in txt.upper() and "Ouvertures" in txt, "PDF : couverture, un plan par niveau, liste des ouvertures")
check("pas un plan d'exécution" in txt, "chaque fichier dit que c'est une esquisse")
r = owner.post(f"/chantiers/{pid}/atelier/export.zip", data={"csrf": tok(owner)})
zf = zipfile.ZipFile(io.BytesIO(r.data))
names = sorted(zf.namelist())
check(len(names) == 4 and any(n.endswith(".dxf") for n in names) and any(n.endswith(".ifc") for n in names) and "LISEZ-MOI.txt" in names,
      "dossier ZIP : DXF, IFC, PDF et mode d'emploi")
check(other.get(f"/chantiers/{pid}/atelier/export.dxf").status_code in (403, 404), "export fermé hors du chantier")
owner.post(f"/chantiers/{pid}/atelier/forme-automatique", data={"csrf": tok(owner)})
r = owner.get(f"/chantiers/{pid}/atelier/export.ifc")
check(r.status_code == 200 and IFC.parse(r.data)["totals"].get("Murs", 0) >= 4, "sans dessin : export de la maquette automatique")

print(f"\n{ok} vérifications : atelier maquette et exports")
