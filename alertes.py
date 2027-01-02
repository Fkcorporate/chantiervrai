"""Alertes qui permettent d'agir tout de suite.

Une alerte « Dalle basse terminée » mène au bon écran selon la personne et l'état réel de l'étape :
- le propriétaire : « Vérifier et payer » (l'écran de paiement, avec la dernière photo vérifiée) ;
- le chef : « Prendre la photo » (le chantier, appareil ouvert) tant que l'étape est en cours.
Même bouton dans l'e-mail, le SMS, WhatsApp et la notification du téléphone. Une étape déjà payée ne propose plus rien.
"""
import re

from flask import g

from services import i18n as I18N

M = None
_ = None
STEP = re.compile(r"^/chantiers/(\d+)/etapes/(\d+)")


LABELS = {"pay": "Vérifier et payer", "shoot": "Prendre la photo", "done": "Voir l'étape"}


def label(kind, lang=None):
    return I18N.translate(LABELS[kind], lang)


def action_for(db, link, user, lang=None):
    """{'label', 'url', 'kind', 'thumb'} ou None. Marche aussi hors d'une page (envoi des messages, avec la langue de la personne)."""
    if not link or not user:
        return None
    m = STEP.match(link)
    if not m:
        return None
    pid, sid = int(m.group(1)), int(m.group(2))
    st = db.execute("SELECT s.id, s.status, s.name, p.owner_id, p.chef_id FROM steps s JOIN projects p ON p.id = s.project_id "
                    "WHERE s.id = ? AND s.project_id = ?", (sid, pid)).fetchone()
    if not st:
        return None
    uid = user["id"]
    owner = st["owner_id"] == uid or db.execute("SELECT 1 FROM project_members WHERE project_id = ? AND user_id = ? AND role = 'coproprio'",
                                                (pid, uid)).fetchone() is not None
    thumb = None
    pr = db.execute("SELECT id FROM proofs WHERE step_id = ? AND ok = 1 ORDER BY id DESC LIMIT 1", (sid,)).fetchone()
    if pr:
        thumb = f"/photos/{pr['id']}/vignette"
    if owner and st["status"] == "declare":
        return {"label": label("pay", lang), "url": f"/chantiers/{pid}/etapes/{sid}/payer", "kind": "pay", "thumb": thumb}
    if st["chef_id"] == uid and st["status"] == "en_cours":
        return {"label": label("shoot", lang), "url": f"/chantiers/{pid}?photo=1#shots", "kind": "shoot", "thumb": thumb}
    if st["status"] in ("paye", "versement"):
        return {"label": label("done", lang), "url": link, "kind": "done", "thumb": thumb}
    return None


def alert_action(n):
    """Pour la page des alertes : mis en mémoire le temps d'une page."""
    me = M.current_user()
    if not me or not n["link"]:
        return None
    cache = g.setdefault("_alert_act", {})
    key = (n["link"], me["id"])
    if key not in cache:
        cache[key] = action_for(M.get_db(), n["link"], me)
    return cache[key]


def _labels_for_translation():             # pour l'outil de vérification des traductions
    return (_("Vérifier et payer"), _("Prendre la photo"), _("Voir l'étape"))


def init(module):
    global M, _
    M = module
    _ = M._
    M.app.jinja_env.globals.update(alert_action=alert_action)
