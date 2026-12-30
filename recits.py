"""Raconter le chantier : la semaine en story, et le film du chantier à partager.

- La story : un écran par jour, la meilleure photo vérifiée du jour, ce que le chef a écrit dans le journal,
  les preuves en pastilles (sur la parcelle, même angle, météo), puis la décision qui attend s'il y en a une.
- Le film : les photos prises au même angle, du premier jour à aujourd'hui. On le parcourt avec le doigt,
  et le téléphone l'assemble en vidéo de quelques secondes à envoyer sur WhatsApp (sans montant ni document).
"""
import json
import math
from datetime import date, timedelta

from flask import g, render_template, url_for

M = None
_ = None
PREF = ("ensemble", "facade", "beton", "angle")      # prises qui montrent le mieux la maison


def L(text, **kw):
    return M.L(text, **kw)


def _r(v):
    """Un texte enregistré (parfois en plusieurs langues) rendu dans la langue de la page."""
    return M.I18N.render(v, M.I18N.current_lang()) if v else ""


def _day_name(dstr):
    try:
        y, m, d = (int(x) for x in dstr[:10].split("-"))
        wd = date(y, m, d).weekday()
    except Exception:
        return ""
    return [_("Lundi"), _("Mardi"), _("Mercredi"), _("Jeudi"), _("Vendredi"), _("Samedi"), _("Dimanche")][wd]


def _photos(db, pid):
    return db.execute(
        "SELECT pr.id, pr.step_id, pr.shot, pr.created_at, pr.photo_taken, pr.note, pr.distance, pr.device_acc, pr.capture, "
        "s.name AS step_name, s.status AS step_status, u.name AS author FROM proofs pr JOIN steps s ON s.id = pr.step_id "
        "LEFT JOIN users u ON u.id = pr.user_id WHERE pr.project_id = ? AND pr.ok = 1 AND (pr.kind IS NULL OR pr.kind = 'photo') "
        "ORDER BY COALESCE(pr.photo_taken, pr.created_at), pr.id", (pid,)).fetchall()


def story(p):
    """Les écrans de la story : un par jour, les 7 derniers jours (ou les dernières nouvelles s'il y en a peu)."""
    db = M.get_db()
    rows = _photos(db, p["id"])
    if not rows:
        return []
    days = {}
    for r in rows:
        k = (r["photo_taken"] or r["created_at"])[:10]
        days.setdefault(k, []).append(r)
    jr = {r["day"]: r for r in db.execute("SELECT * FROM site_journal WHERE project_id = ?", (p["id"],)).fetchall()}
    today = date.today()
    since = (today - timedelta(days=6)).isoformat()
    week = sorted({k for k in days if k >= since} | {k for k, j in jr.items() if k >= since and (j["done"] or j["stopped"])})
    recent = week if len(week) >= 3 else sorted(days)[-5:]
    sky = getattr(M, "SKY", {})
    seen_shots = {}
    for r in rows:                                   # la prise précédente de chaque angle, pour « même angle que… »
        seen_shots.setdefault(r["shot"], []).append(r)
    slides = []
    for k in recent:
        j = jr.get(k)
        ph = sorted(days.get(k, []), key=lambda r: (r["shot"] not in PREF, PREF.index(r["shot"]) if r["shot"] in PREF else 9, -r["id"]))
        best = ph[0] if ph else None
        title = (j["done"] or "").strip().split("\n")[0] if j and j["done"] else ""
        if j and j["stopped"] and not title:
            title = _("Chantier arrêté") + (" : " + _r(j["stop_reason"]) if j["stop_reason"] else "")
        if not title and best:
            title = M.L("%(s)s : nouvelles photos", s=best["step_name"])
        chips = []
        if best and best["distance"] is not None:
            chips.append("✓ " + _("Sur la parcelle · %(d)s m", d=round(best["distance"])))
        prev = [x for x in seen_shots.get(best["shot"], []) if x["id"] < best["id"] and x["step_id"] != best["step_id"]] if best and best["shot"] else []
        if prev:
            chips.append("◎ " + _("Même angle qu'à l'étape « %(e)s »", e=_r(prev[-1]["step_name"])))
        if j and j["weather"]:
            chips.append(_r(sky.get(j["weather"], j["weather"])))
        if j and j["workers"]:
            chips.append(_("%(n)s ouvriers", n=j["workers"]))
        if not best and not chips and not title:
            continue
        older = None
        if not best:                                 # pas de photo ce jour-là : la dernière photo d'avant, floutée et datée
            before = [r for r in rows if (r["photo_taken"] or r["created_at"])[:10] < k]
            if before:
                older = before[-1]
        slides.append({"day": k, "dayname": _day_name(k), "date": M.format_d(k), "step": _r(best["step_name"]) if best else "",
                       "title": _r(title), "text": _r(j["problems"]) if j and j["problems"] else "",
                       "photo": url_for("proof_photo", proof_id=best["id"]) if best else None, "more": max(len(ph) - 1, 0),
                       "chips": chips, "weather": j["weather"] if j else None,
                       "old_photo": url_for("proof_photo", proof_id=older["id"]) if older else None,
                       "old_date": M.format_d(older["photo_taken"] or older["created_at"]) if older else None,
                       "author": (best["author"] if best else "") or "",
                       "at": M.format_dt_short(best["photo_taken"] or best["created_at"]) if best else M.format_d(k)})
    return slides


def film(p):
    """Les photos du film : la prise faite le plus souvent au même angle, sinon toutes les photos vérifiées."""
    db = M.get_db()
    rows = _photos(db, p["id"])
    count = {}
    for r in rows:
        if r["shot"]:
            count[r["shot"]] = count.get(r["shot"], 0) + 1
    best = max(count, key=lambda k: (count[k], k in PREF)) if count else None
    series = [r for r in rows if r["shot"] == best] if best and count[best] >= 3 else rows
    steps = M.get_db().execute("SELECT id, name FROM steps WHERE project_id = ? ORDER BY position, id", (p["id"],)).fetchall()
    out = [{"src": url_for("proof_photo", proof_id=r["id"]), "date": M.format_d(r["photo_taken"] or r["created_at"]),
            "step": _r(r["step_name"])} for r in series]
    marks = []
    for i, x in enumerate(out):
        if not marks or marks[-1]["step"] != x["step"]:
            marks.append({"i": i, "step": x["step"]})
    return {"frames": out, "marks": marks, "same": bool(best and series is not rows), "n_steps": len(steps)}


def step_thumbs(step_id, n=3):
    """Les dernières photos vérifiées d'une étape, pour la frise des étapes."""
    rows = M.get_db().execute("SELECT id FROM proofs WHERE step_id = ? AND ok = 1 AND (kind IS NULL OR kind = 'photo') ORDER BY id DESC LIMIT ?",
                              (step_id, n)).fetchall()
    return [url_for("proof_thumb", proof_id=r["id"]) for r in reversed(rows)]


def story_page(project_id):
    p = M.load_project(project_id)
    slides = story(p)
    dec = M.PARCOURS.decision(p) if hasattr(M, "PARCOURS") and g.project_role == "owner" else None
    return render_template("story.html", p=p, slides=slides, dec=dec, role=g.project_role)


def film_page(project_id):
    p = M.load_project(project_id)
    return render_template("film.html", p=p, fm=film(p), role=g.project_role)


def init(module):
    global M, _
    M = module
    _ = M._
    app = M.app
    app.add_url_rule("/chantiers/<int:project_id>/semaine", "story_page", M.login_required(story_page))
    app.add_url_rule("/chantiers/<int:project_id>/film", "film_page", M.login_required(film_page))
    app.jinja_env.globals.update(story_of=story, step_thumbs=step_thumbs)
