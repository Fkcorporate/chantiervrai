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
    lastp = db.execute("SELECT MAX(created_at) FROM proofs WHERE project_id = ? AND ok = 1", (p["id"],)).fetchone()[0]
    age = _age_min(lastp) if lastp else None
    stale = int(age // (24 * 60)) if age is not None and age >= 3 * 24 * 60 else None
    return {"bg": bg, "journal": j, "stale": stale, "workers": (j["workers"] if j else (last["workers"] if last else None)), "photos_today": n_today,
            "jurl": url_for("journal_page", project_id=p["id"]) + "#dicter"}


def init(module):
    global M, _
    M = module
    _ = M._
    M.app.jinja_env.globals.update(live_of=live, photo_pins=pins, chef_day=chef_day, pay_verdict=pay_verdict, pour_guard=pour_guard, declare_confirm=declare_confirm, goal_compare_ok=goal_compare_ok)


def pay_verdict(p, st, shs=None):
    """Un seul avis avant de payer une étape, en phrases simples : peut-on payer, ou vaut-il mieux attendre, et pourquoi.

    level : 'ok' (vous pouvez payer) ou 'wait' (nous conseillons d'attendre). Les blocages durs (contrôle obligatoire
    manquant, garde-fou de paiement) restent gérés par le bouton désactivé de la page.
    """
    db = M.get_db()
    why = []
    issues = M.q_open_issues(db, step_id=st["id"])
    if issues:
        labels = sorted({M.q_label(x["ouvrage"], x["point"], x["label"]) for x in issues})
        why.append(_("Le contrôle qualité a trouvé %(n)s problème(s) probable(s) : %(l)s.", n=len(issues), l=" ; ".join(labels[:2])))
    doubt = db.execute("SELECT COUNT(*) FROM proofs WHERE step_id = ? AND ok = 1 AND (ai_same_site = 0 OR ai_construction = 0)",
                       (st["id"],)).fetchone()[0]
    if doubt:
        why.append(_("%(n)s photo(s) ne montre(nt) pas clairement le chantier.", n=doubt))
    nc = db.execute("SELECT COUNT(*) FROM proofs WHERE step_id = ? AND ok = 1 AND contested_at IS NOT NULL", (st["id"],)).fetchone()[0]
    if nc:
        why.append(_("Vous avez contesté %(n)s photo(s) : le chef doit la ou les refaire.", n=nc))
    # La lecture de la photo voit-elle encore cette étape en cours ?
    rd = db.execute("SELECT r.step, r.cur, pr.created_at FROM photo_reads r JOIN proofs pr ON pr.id = r.proof_id WHERE pr.step_id = ? "
                    "ORDER BY r.id DESC LIMIT 1", (st["id"],)).fetchone()
    if rd and rd["step"] and M.I18N.render(rd["step"], "fr").strip().lower() == M.I18N.render(st["name"], "fr").strip().lower():
        try:
            cur = json.loads(rd["cur"] or "[]")
        except ValueError:
            cur = []
        if cur:
            why.append(_("Sur la photo du %(d)s, l'étape paraît encore en cours, pas finie.", d=M.format_d(rd["created_at"])[:5]))
    if shs and shs.get("n") and shs["done"] < shs["n"]:
        why.append(_("%(a)s photo(s) attendue(s) sur %(n)s seulement.", a=shs["done"], n=shs["n"]))
    last = db.execute("SELECT MAX(created_at) FROM proofs WHERE step_id = ? AND ok = 1", (st["id"],)).fetchone()[0]
    age = _age_min(last) if last else None
    if age is not None and st["declared_at"] and age > 7 * 24 * 60:
        why.append(_("La photo la plus récente date du %(d)s, plus d'une semaine avant aujourd'hui.", d=M.format_d(last)[:5]))
    if why:
        return {"level": "wait", "title": _("Nous conseillons d'attendre avant de payer"), "why": why,
                "ask": _("Demandez au chef de corriger ou d'envoyer une photo récente. Vous pouvez aussi payer quand même.")}
    n = db.execute("SELECT COUNT(*) FROM proofs WHERE step_id = ? AND ok = 1", (st["id"],)).fetchone()[0]
    return {"level": "ok", "title": _("Vous pouvez payer"), "why": [_("%(n)s photo(s) vérifiée(s) sur place, aucun problème trouvé.", n=n)],
            "ask": None}


POUR_SHOTS = ("beton",)
STEEL_SHOTS = ("ferraillage",)


def pour_guard(st, shc=None):
    """Avant de couler le béton : les aciers sont-ils contrôlés ? Un béton coulé sur un ferraillage faux, c'est une dalle à casser.

    Renvoie None si rien à craindre, sinon {'msg', 'why', 'url'}.
    """
    if not st or st["status"] not in ("en_cours", "attente"):
        return None
    shc = shc if shc is not None else M.SHOTS.shots_for(st)
    if not shc:
        return None
    keys = {i["k"]: i for i in shc["items"]}
    pour = next((keys[k] for k in POUR_SHOTS if k in keys), None)
    if not pour or pour["done"] or not any(k in keys for k in STEEL_SHOTS):
        return None
    db = M.get_db()
    rv = db.execute("SELECT id FROM quality_reviews WHERE step_id = ? AND ouvrage LIKE 'ferraillage%' AND status IN ('pret', 'clos') "
                    "ORDER BY id DESC LIMIT 1", (st["id"],)).fetchone()
    issues = [x for x in M.q_open_issues(db, step_id=st["id"]) if (x["ouvrage"] or "").startswith("ferraillage")]
    if rv and not issues:
        return None
    if issues:
        why = M._("Le contrôle des aciers a trouvé %(n)s problème(s) à reprendre.", n=len(issues))
    else:
        why = M._("Les aciers n'ont pas encore été contrôlés.")
    return {"msg": M._("Ne coulez pas le béton avant le contrôle des aciers"), "why": why,
            "url": url_for("quality_list", project_id=st["project_id"]) + "#nouveau",
            "confirm": M._("Les aciers ne sont pas contrôlés. Un béton coulé sur un ferraillage faux, c'est une dalle à casser. Prendre quand même la photo du béton coulé ?")}


def declare_confirm(st, shc, mreq):
    """Le message de confirmation quand le chef déclare une étape incomplète, ou None."""
    parts = []
    if shc and shc["done"] < shc["n"]:
        parts.append(M._("%(a)s photo(s) sur %(n)s", a=shc["done"], n=shc["n"]))
    if mreq:
        parts.append(M._("%(k)s contrôle(s) obligatoire(s) pas fait(s)", k=len(mreq)))
    if not parts:
        return None
    return M._("Étape incomplète : %(l)s. Le propriétaire le verra et risque de refuser. Déclarer quand même ?", l=", ".join(parts))


_WALL_WORDS = ("mur", "elevation", "élévation", "maconnerie", "maçonnerie", "poteau", "structure", "gros oeuvre", "gros œuvre")


def _norm(t):
    import unicodedata
    t = M.I18N.render(t or "", "fr").lower()
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def goal_compare_ok(p, st=None):
    """Comparer une photo à la maison finie n'a de sens qu'une fois les murs commencés : une photo d'installation ou de
    fondations se compare à la photo précédente prise du même endroit, pas au rendu de la maison."""
    db = M.get_db()
    if st is None:
        r = db.execute("SELECT s.* FROM proofs pr JOIN steps s ON s.id = pr.step_id WHERE pr.project_id = ? AND pr.ok = 1 "
                       "AND (pr.kind IS NULL OR pr.kind != 'video' OR pr.thumb IS NOT NULL) ORDER BY pr.id DESC LIMIT 1", (p["id"],)).fetchone()
        if r is None:
            return False
        st = r
    steps = db.execute("SELECT id, name, position FROM steps WHERE project_id = ? ORDER BY position", (p["id"],)).fetchall()
    first_wall = next((s for s in steps if any(_norm(w) in _norm(s["name"]) for w in _WALL_WORDS)), None)
    if first_wall is None:
        return st["position"] >= (steps[2]["position"] if len(steps) > 2 else 0)
    return st["position"] >= first_wall["position"]
