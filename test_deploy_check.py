"""Le serveur repère un déploiement incomplet (fichier manquant ou d'une ancienne version). Lancement : python3 test_deploy_check.py"""
import json, os, shutil, sys, tempfile
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import deploy_check as D
ok = 0
def check(c, label):
    global ok
    assert c, label
    ok += 1
    print("  ok ", label)
tmp = tempfile.mkdtemp()
for f in ("argent.py", "templates/project_owner.html", "decider.py"):
    os.makedirs(os.path.dirname(os.path.join(tmp, f)) or tmp, exist_ok=True)
    shutil.copy(os.path.join(BASE, f), os.path.join(tmp, f))
D.ROOT = tmp
files = D.build(["argent.py", "templates/project_owner.html", "decider.py"])
json.dump({"version": "test", "files": files}, open(os.path.join(tmp, D.NAME), "w"))
check(D.check()["ok"], "livraison complète : rien à signaler")
open(os.path.join(tmp, "argent.py"), "a").write("\n# ancienne version\n")
os.remove(os.path.join(tmp, "decider.py"))
r = D.check()
check(not r["ok"] and r["changed"] == ["argent.py"] and r["missing"] == ["decider.py"], "fichier d'une ancienne version et fichier manquant repérés")
D.ROOT = BASE
os.environ["CV_INSTANCE"] = tempfile.mkdtemp()
import app as A
check("deploy_health" in A.app.view_functions, "page /sante/deploiement")
c = A.app.test_client()
check(set(c.get("/sante/deploiement").get_json().keys()) <= {"ok", "version"}, "hors administrateur : seulement oui/non, pas la liste des fichiers")
print(f"\n{ok} vérifications OK")
