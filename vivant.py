"""Le chantier « en direct » : ce qui rend les écrans vivants sans rien inventer.

- Accueil du propriétaire : la dernière photo en grand avec sa fraîcheur et sa distance au point GPS,
  et une frise des dernières photos vérifiées que l'on parcourt du doigt pour remonter le temps.
- Page d'une étape : la photo de l'étape en plein écran, et les preuves posées dessus
  (sur la parcelle, date de prise, prise dans l'appli, lecture de la photo si l'IA est activée).
- Accueil du chef, « Ma journée » : la prochaine photo à prendre sur fond de la même prise la dernière fois,
  le journal du jour (dicté à la voix si le téléphone le permet) et ses chiffres.
"""
import json
from datetime import datetime, timezone

from flask import url_for

M = None
_ = None


def _age_min(iso):
    try:
        t = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - t).total_seconds() / 60


def live(p, n=6):
    """Les dernières photos vérifiées du chantier, de la plus ancienne à la plus récente, pour la frise de l'accueil."""
    rows = M.get_db().execute(
        "SELECT pr.id, pr.created_at, pr.photo_taken, pr.distance, s.name AS step_name FROM proofs pr JOIN steps s ON s.id = pr.step_id "
        "WHERE pr.project_id = ? AND pr.ok = 1 AND (pr.kind IS NULL OR pr.kind = 'photo') ORDER BY pr.id DESC LIMIT ?", (p["id"], n)).fetchall()
    if not rows:
        return None
    strip = [{"id": r["id"], "thumb": url_for("proof_thumb", proof_id=r["id"]), "full": url_for("proof_photo", proof_id=r["id"]),
              "at": M.format_d(r["photo_taken"] or r["created_at"])[:5], "ago": M.ago(r["created_at"]),
              "step": M.I18N.render(r["step_name"], M.I18N.current_lang())} for r in reversed(rows)]
    last = rows[0]
    age = _age_min(last["created_at"])
    return {"strip": strip, "fresh": age is not None and age < 24 * 60, "ago": M.ago(last["created_at"]),
            "dist": last["distance"], "last": strip[-1]}


def pins(pr_id):
    """Les preuves d'une photo, en pastilles courtes à poser sur la photo plein écran."""
    try:
        t = json.loads(M.PARCOURS.trust(pr_id))
    except (AttributeError, ValueError, TypeError):
        return []
    out = []
    if t.get("in"):
        out.append({"ok": True, "t": _("Sur la parcelle") + (" · " + t["dt"] if t.get("dt") else "")})
    elif t.get("edge"):
        out.append({"ok": True, "t": _("En bordure de parcelle")})
    if t.get("at"):
        out.append({"ok": True, "t": _("Prise le %(d)s", d=t["at"])})
    if t.get("app"):
        out.append({"ok": True, "t": _("Prise dans l'appli, jamais envoyée avant")})
    if t.get("acc") is not None:
        out.append({"ok": t["acc"] <= 15, "t": _("GPS précis à %(a)s m", a=t["acc"])})
    if t.get("ai"):
        out.append({"ok": None, "ai": True, "t": t["ai"]})
    return out


def chef_day(p, step, shc):
    """Ce qu'il faut à l'écran « Ma journée » du chef pour un chantier."""
    db = M.get_db()
    bg = None
    if shc and shc.get("next"):
        nx = next((i for i in shc["items"] if i["k"] == shc["next"]), None)
        if nx and nx.get("ghost"):
            bg = nx["ghost"]
        else:
            r = db.execute("SELECT id FROM proofs WHERE project_id = ? AND shot = ? AND ok = 1 ORDER BY id DESC LIMIT 1",
                           (p["id"], shc["next"])).fetchone()
            if r:
                bg = url_for("proof_photo", proof_id=r["id"])
    if not bg:
        r = db.execute("SELECT id FROM proofs WHERE project_id = ? AND ok = 1 AND (kind IS NULL OR kind = 'photo') ORDER BY id DESC LIMIT 1",
                       (p["id"],)).fetchone()
        if r:
            bg = url_for("proof_photo", proof_id=r["id"])
    today = datetime.now(timezone.utc).date().isoformat()
    j = db.execute("SELECT workers, done FROM site_journal WHERE project_id = ? AND day = ?", (p["id"], today)).fetchone()
    last = None if j else db.execute("SELECT workers FROM site_journal WHERE project_id = ? AND day < ? ORDER BY day DESC LIMIT 1",
                                     (p["id"], today)).fetchone()
    n_today = db.execute("SELECT COUNT(*) FROM proofs WHERE project_id = ? AND ok = 1 AND substr(created_at, 1, 10) = ?",
                         (p["id"], today)).fetchone()[0]
    return {"bg": bg, "journal": j, "workers": (j["workers"] if j else (last["workers"] if last else None)), "photos_today": n_today,
            "jurl": url_for("journal_page", project_id=p["id"]) + "#dicter"}


def init(module):
    global M, _
    M = module
    _ = M._
    M.app.jinja_env.globals.update(live_of=live, photo_pins=pins, chef_day=chef_day)
