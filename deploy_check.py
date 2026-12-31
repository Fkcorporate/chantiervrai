"""Contrôle du déploiement : le serveur vérifie au démarrage qu'il a bien TOUS les fichiers de la livraison, dans leur version.

La livraison contient DEPLOY_MANIFEST.json (empreinte de chaque fichier). Si un fichier manque ou est d'une autre version
(cas typique : seuls les fichiers modifiés ont été envoyés, ou un envoi de plus de 100 fichiers sur GitHub a été coupé),
les journaux Render l'écrivent en clair au démarrage, et la page /sante/deploiement le dit à l'administrateur.
"""
import hashlib
import json
import os

from flask import jsonify

ROOT = os.path.dirname(os.path.abspath(__file__))
NAME = "DEPLOY_MANIFEST.json"
SKIP = (NAME, "translations/", "recette/sortie/")      # les traductions sont aussi recalculées à part


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def build(files):
    """Appelé à la fabrication du zip : {chemin: empreinte} pour chaque fichier livré."""
    return {f: digest(os.path.join(ROOT, f)) for f in sorted(files)
            if os.path.isfile(os.path.join(ROOT, f)) and not f.startswith(SKIP)}


def check():
    path = os.path.join(ROOT, NAME)
    if not os.path.isfile(path):
        return None
    try:
        data = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "version": None, "missing": [], "changed": [], "error": "manifeste illisible"}
    files = data.get("files", {})
    missing, changed = [], []
    for f, h in files.items():
        full = os.path.join(ROOT, f)
        if not os.path.isfile(full):
            missing.append(f)
        elif digest(full) != h:
            changed.append(f)
    return {"ok": not missing and not changed, "version": data.get("version"), "n": len(files),
            "missing": missing, "changed": changed}


def init(module):
    M = module
    res = check()
    M.DEPLOY_STATE = res
    if res and not res["ok"]:
        bad = res["missing"][:15] + res["changed"][:15]
        M.app.logger.error("ALERTE déploiement incomplet (livraison %s) : %s fichier(s) manquant(s), %s d'une autre version. "
                           "Déployez fondarox-complet.zip EN ENTIER. Fichiers en cause : %s",
                           res["version"], len(res["missing"]), len(res["changed"]), ", ".join(bad))
    elif res:
        M.app.logger.info("Déploiement complet : livraison %s, %s fichiers conformes", res["version"], res["n"])

    def page():
        me = M.current_user()
        r = res or {"ok": None, "version": None}
        if not me or not M.staff_role(me):
            return jsonify(ok=r.get("ok"), version=r.get("version"))
        return jsonify(r)
    M.app.add_url_rule("/sante/deploiement", "deploy_health", page)
