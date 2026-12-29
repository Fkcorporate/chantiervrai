"""Photos guidées : ce que le chef doit photographier pour chaque étape, et le repère pour cadrer pareil.

- « Photos attendues » : pour chaque étape, deux à quatre prises (vue d'ensemble, ferraillage, angle…), déduites du nom de
  l'étape. Le chef choisit la prise dans la caméra ; elle se coche dès que la photo est vérifiée. Le propriétaire voit, au
  moment de valider, ce qui a été photographié et ce qui manque.
- Repère : dans le viseur, la dernière photo de la même prise (ou l'image du projet) en transparence, pour reprendre le même
  cadrage. La comparaison Aujourd'hui / Demain et la lecture de l'avancement par l'IA deviennent justes.
"""
import re
import unicodedata

from flask import request, url_for

M = None
MIGRATIONS = {"proofs": [("shot", "TEXT")]}

def _(s, **kw):
    return M._(s, **kw) if M else s        # au chargement : le texte français, traduit à l'affichage


# (mots du nom de l'étape, [(clé, libellé, conseil)]) : la première règle qui correspond l'emporte
RULES = [
    (("installation", "implantation", "terrassement", "preparation", "debroussaill", "nettoyage"), [
        ("ensemble", _("Vue d'ensemble du terrain"), _("Depuis l'entrée du terrain, tout le chantier dans le cadre.")),
        ("implantation", _("Implantation"), _("Piquets, cordeaux ou chaises d'implantation.")),
        ("cloture", _("Clôture ou palissade"), _("Entrée et protection du chantier."))]),
    (("fouille", "fondation", "semelle", "radier"), [
        ("ensemble", _("Vue d'ensemble des fondations"), _("Depuis le même endroit que le repère, toutes les fouilles.")),
        ("ferraillage", _("Ferraillage avant coulage"), _("Les aciers en place, avec un mètre si possible.")),
        ("beton", _("Béton coulé"), _("Les semelles ou le radier une fois coulés."))]),
    (("soubassement",), [
        ("ensemble", _("Vue d'ensemble du soubassement"), _("Toute la longueur du soubassement.")),
        ("angle", _("Un angle"), _("Un angle avec le chaînage, de près.")),
        ("remblai", _("Remblai ou hérisson"), _("Le remblai compacté avant la dalle."))]),
    (("dalle", "plancher"), [
        ("ensemble", _("Vue d'ensemble de la dalle"), _("Toute la dalle dans le cadre.")),
        ("ferraillage", _("Ferraillage avant coulage"), _("Les aciers et les cales, avant le béton.")),
        ("beton", _("Dalle coulée"), _("La dalle finie, une fois coulée."))]),
    (("mur", "elevation", "maconnerie", "gros oeuvre", "poteau", "structure"), [
        ("ensemble", _("Façade avant"), _("Depuis le même endroit que le repère : toute la façade.")),
        ("angle", _("Un angle et ses chaînages"), _("Un angle du bâtiment, poteau et chaînage visibles.")),
        ("ouvertures", _("Ouvertures et linteaux"), _("Une fenêtre ou une porte avec son linteau."))]),
    (("toit", "toiture", "charpente", "couverture", "etancheite"), [
        ("ensemble", _("Toiture vue d'ensemble"), _("Depuis le sol, toute la toiture.")),
        ("structure", _("Charpente ou dalle de toit"), _("La structure avant la couverture.")),
        ("couverture", _("Couverture ou étanchéité"), _("Tôles, tuiles ou étanchéité posées."))]),
    (("menuiserie", "fenetre", "porte", "vitrage"), [
        ("ensemble", _("Façade avec les menuiseries"), _("Toute la façade, fenêtres posées.")),
        ("entree", _("Porte d'entrée"), _("La porte d'entrée posée.")),
        ("detail", _("Une fixation"), _("Le détail d'une fixation ou d'un joint."))]),
    (("electric", "plomberie", "sanitaire", "reseau", "second oeuvre", "climatisation"), [
        ("gaines", _("Gaines et boîtiers"), _("Les gaines dans les murs, avant l'enduit.")),
        ("tuyaux", _("Tuyaux et évacuations"), _("Les tuyaux posés, raccords visibles.")),
        ("tableau", _("Tableau ou compteur"), _("Le tableau électrique ou le compteur d'eau."))]),
    (("enduit", "crepi", "peinture", "finition", "carrelage", "revetement"), [
        ("ensemble", _("Façade finie"), _("Depuis le même endroit que le repère.")),
        ("interieur", _("Une pièce intérieure"), _("Une pièce finie, sols et murs.")),
        ("detail", _("Détail des finitions"), _("Un angle, une plinthe, un joint de carrelage."))]),
    (("reception", "livraison", "abords", "vrd", "amenagement"), [
        ("ensemble", _("Façade finie"), _("Depuis le même endroit que le repère.")),
        ("interieur", _("Intérieur"), _("La pièce principale.")),
        ("abords", _("Abords"), _("Allée, clôture, évacuation des eaux."))]),
]
DEFAULT = [("ensemble", _("Vue d'ensemble"), _("Depuis le même endroit que le repère, tout l'ouvrage.")),
           ("detail", _("Un détail du travail fait"), _("De près, ce qui prouve l'avancement."))]


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s or "").lower().replace("œ", "oe")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z ]+", " ", s)


def shots_of_name(name):
    n = _norm(M.I18N.render(name, "fr") if hasattr(M.I18N, "render") else name)
    for words, shots in RULES:
        if any(w in n for w in words):
            return shots
    return DEFAULT


def shots_for(step, project=None):
    """Les prises attendues d'une étape, avec ce qui est déjà photographié (preuves vérifiées)."""
    if not step:
        return None
    db = M.get_db()
    rows = db.execute("SELECT id, shot FROM proofs WHERE step_id = ? AND ok = 1 AND (kind IS NULL OR kind = 'photo') ORDER BY id DESC",
                      (step["id"],)).fetchall()
    last = {}
    for r in rows:
        if r["shot"] and r["shot"] not in last:
            last[r["shot"]] = r["id"]
    items = []
    for k, label, hint in shots_of_name(step["name"]):
        pid = last.get(k)
        items.append({"k": k, "label": _(label), "hint": _(hint), "done": bool(pid), "proof": pid,
                      "thumb": url_for("proof_thumb", proof_id=pid) if pid else None,
                      "ghost": url_for("proof_photo", proof_id=pid) if pid else None})
    done = sum(1 for i in items if i["done"])
    nxt = next((i for i in items if not i["done"]), items[0] if items else None)
    return {"items": items, "done": done, "n": len(items), "next": nxt["k"] if nxt else None, "untagged": len(rows) - sum(1 for r in rows if r["shot"])}


def ghosts_for(p, step=None):
    """Repères pour le viseur : la dernière photo vérifiée du chantier, et l'image du projet."""
    db = M.get_db()
    out = []
    last = db.execute("SELECT id FROM proofs WHERE project_id = ? AND ok = 1 AND (kind IS NULL OR kind = 'photo') ORDER BY id DESC LIMIT 1",
                      (p["id"],)).fetchone()
    if last:
        out.append({"k": "last", "label": _("Dernière photo"), "url": url_for("proof_photo", proof_id=last["id"])})
    gl = M.IMAGEP.goal_of(p) if hasattr(M, "IMAGEP") else None
    if gl:
        out.append({"k": "goal", "label": _("Image du projet"), "url": gl["url"]})
    return out


def _wrap_upload(view):
    """Après l'envoi d'une preuve par le chef : on note la prise choisie dans la caméra (vue d'ensemble, angle…)."""
    def upload(project_id):
        shot = (request.form.get("shot") or "").strip()[:24]
        db = M.get_db()
        before = db.execute("SELECT COALESCE(MAX(id), 0) FROM proofs WHERE project_id = ?", (project_id,)).fetchone()[0]
        resp = view(project_id)
        if shot and re.fullmatch(r"[a-z]+", shot):
            db = M.get_db()
            db.execute("UPDATE proofs SET shot = ? WHERE project_id = ? AND id > ? AND user_id = ?",
                       (shot, project_id, before, M.current_user()["id"]))
            db.commit()
        return resp
    return upload


def init(module):
    global M
    M = module
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    app = M.app
    app.view_functions["upload_proof"] = _wrap_upload(app.view_functions["upload_proof"])
    app.jinja_env.globals.update(shots_for=shots_for, ghosts_for=ghosts_for)


def demo(db):
    """Démo : les preuves déjà vérifiées de la villa reçoivent leur prise, pour que la liste « Photos attendues » soit parlante."""
    for st in db.execute("SELECT s.id, s.name FROM steps s JOIN projects p ON p.id = s.project_id WHERE p.name = 'Villa R+1 à Bingerville'").fetchall():
        keys = [k for k, _l, _h in shots_of_name(st["name"])]
        prs = db.execute("SELECT id FROM proofs WHERE step_id = ? AND ok = 1 ORDER BY id", (st["id"],)).fetchall()
        for i, pr in enumerate(prs[:len(keys)]):
            db.execute("UPDATE proofs SET shot = ? WHERE id = ?", (keys[i], pr["id"]))
