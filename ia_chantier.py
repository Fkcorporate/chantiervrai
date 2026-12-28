"""L'IA au service du chantier : plan proposé à la création, devis comparé, cohérence des photos dans le temps.

Un module à part, branché sur l'application par init(module) à la fin de app.py (comme qualite.py).

1. Plan de chantier proposé. Le propriétaire décrit sa maison (type, niveaux, surface, budget, date de début,
   options) : on propose les étapes, leur part du budget et leur durée, ce qui sera vérifié avant chaque paiement,
   et des alertes (budget bas pour la surface, coulages en pleine saison des pluies, avance trop forte). Le socle
   est fait de règles connues ; l'IA, quand elle est branchée, ajoute ou ajuste à partir de ce que le propriétaire
   a écrit, et ses ajouts sont marqués. Rien n'est imposé : tout se modifie avant de créer le chantier.
2. Devis comparé. Le devis de l'entreprise (photo ou PDF) est lu par l'IA, ou ses chiffres sont saisis à la main ;
   on le compare au plan : avance demandée, écart au budget, postes absents.
3. Photos qui ne bougent pas. Les photos récentes ressemblent presque trait pour trait à celles d'il y a plusieurs
   semaines alors que des étapes ont été déclarées : alerte au propriétaire (à vérifier, pas une preuve de fraude).
"""
import base64
import io
import json
import re
from datetime import date, datetime, timedelta, timezone

from flask import g, jsonify, request
from PIL import Image

from services import env, http_json
from services.i18n import L, _

M = None

API = "https://api.anthropic.com/v1/messages"
OPTIONS = {   # clé : (libellé, part du budget, jours, mots du devis qui le désignent)
    "cloture": (L("Clôture et portail"), 0.06, 25, ("clôture", "cloture", "portail")),
    "fosse": (L("Fosse septique et puisard"), 0.03, 12, ("fosse", "septique", "puisard", "assainissement")),
    "forage": (L("Forage ou raccordement à l'eau"), 0.04, 7, ("forage", "puits", "sodeci", "raccordement")),
}
STANDING = {"economique": (L("Économique"), 150_000), "standard": (L("Standard"), 220_000),
            "haut": (L("Haut de gamme"), 350_000)}   # repère bas, FCFA par m² habitable, tout compris (indicatif)
RAINY = {5, 6, 10}
MONTHS = [L("janvier"), L("février"), L("mars"), L("avril"), L("mai"), L("juin"), L("juillet"), L("août"), L("septembre"),
          L("octobre"), L("novembre"), L("décembre")]      # sud de la Côte d'Ivoire : grande saison des pluies (pic mai-juin), petite saison (octobre)
RAIN_FACTOR = 1.25
CONCRETE = ("fondation", "soubassement", "dalle", "elevation", "poteau", "beton")
ADVANCE_OK, ADVANCE_MAX = 15, 20   # % d'avance : jusqu'à 15 usuel, au-delà de 20 trop risqué
QUOTE_WORDS = {   # postes qu'un devis complet de maison devrait citer
    "fondations": ("fondation", "fouille", "semelle"), "maçonnerie": ("maçonnerie", "maconnerie", "élévation", "elevation", "agglo", "parpaing"),
    "dalle": ("dalle", "plancher", "hourdis"), "toiture": ("toiture", "charpente", "couverture", "tôle", "tole", "tuile"),
    "étanchéité": ("étanchéité", "etancheite"), "électricité": ("électricité", "electricite", "câblage", "cablage"),
    "plomberie": ("plomberie", "sanitaire"), "menuiseries": ("menuiserie", "porte", "fenêtre", "fenetre"),
    "revêtements": ("carrelage", "revêtement", "revetement"), "peinture": ("peinture",),
}
QUOTE_LABEL = {"fondations": L("fondations"), "maçonnerie": L("maçonnerie"), "dalle": L("dalle"), "toiture": L("toiture"),
               "étanchéité": L("étanchéité"), "électricité": L("électricité"), "plomberie": L("plomberie"),
               "menuiseries": L("menuiseries"), "revêtements": L("carrelage et revêtements"), "peinture": L("peinture")}


def ai_enabled():
    return bool(env("ANTHROPIC_API_KEY"))


def _call(content, max_tokens=1500):
    code, body = http_json(API, {"model": env("AI_MODEL", "claude-sonnet-5-5"), "max_tokens": max_tokens,
                                 "messages": [{"role": "user", "content": content}]},
                           headers={"x-api-key": env("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01"}, timeout=60)
    if code != 200 or not isinstance(body, dict):
        raise RuntimeError(f"IA : {code}")
    text = "".join(b.get("text", "") for b in body.get("content", []) if b.get("type") == "text")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError("Réponse de l'IA illisible")
    return json.loads(m.group(0))


def plain(s):
    return M.MAT.plain(s or "")


# --------------------------------------------------------------------------
# 1. Plan de chantier proposé
# --------------------------------------------------------------------------
def checks_for(name):
    """Ce qui sera vérifié avant de payer cette étape (mots simples)."""
    out = []
    n = plain(name)
    if any(w in n for w in CONCRETE):
        out.append(_("ferraillage vérifié avant de couler, puis essai du béton"))
    for c_name, req, _k, _v, _u in M.checks_for_step(name):
        if req and "ferraill" not in plain(c_name) and "betonnage" not in plain(c_name):
            out.append(_(c_name).lower())
    names = {o["slug"]: o["name"] for o in M.QUAL.catalog(g.get("lang", "fr"))}
    q = [names[s] for s in M.QUAL.suggest(M.I18N.render(name, "fr")) if s in names and s not in ("ferraillage", "beton", "fondations")]
    if q:
        out.append(_("photos guidées : %(v)s", v=", ".join(q[:3]).lower()))
    return out[:4]


def propose(form):
    """Plan proposé : étapes (nom, montant, jours), contrôles par étape, alertes. Règles d'abord, IA en plus."""
    levels = max(0, min(M.to_int(form.get("levels"), 1) or 0, 5))
    budget = M.to_int(str(form.get("budget") or "").replace(" ", ""), 0) or 0
    surface = M.to_float(str(form.get("surface") or "").replace(",", ".")) or None
    standing = form.get("standing") if form.get("standing") in STANDING else "standard"
    try:
        start = date.fromisoformat(form.get("start_date") or "")
    except ValueError:
        start = date.today()
    opts = [k for k in OPTIONS if str(form.get(f"opt_{k}") or "") in ("1", "true", "on")]
    base = [(n, share, d) for n, share, d in M.step_plan(levels)]
    extra = [(M.I18N.render(OPTIONS[k][0]), OPTIONS[k][1], OPTIONS[k][2]) for k in opts]
    scale = 1 - sum(s for _n, s, _d in extra)
    steps = [[n, s * scale, d, "regles"] for n, s, d in base[:-1]] + [[n, s, d, "regles"] for n, s, d in extra] + \
            [[base[-1][0], base[-1][1] * scale, base[-1][2], "regles"]]
    alerts = []
    wish = (form.get("wish") or "").strip()[:1500]
    ai_used = False
    if wish and ai_enabled():
        try:
            r = _call([{"type": "text", "text": (
                "Tu aides un propriétaire (souvent de la diaspora) à découper la construction de sa maison en Côte d'Ivoire "
                "en étapes payées une à une, après vérification.\n"
                f"Plan de base (nom, part du budget, jours) : {json.dumps([[s[0], round(s[1], 3), s[2]] for s in steps], ensure_ascii=False)}\n"
                f"Ce que le propriétaire veut : {wish}\n"
                "Réponds uniquement par un objet JSON : {\"ajouts\": [{\"etape\": str, \"part\": nombre entre 0.01 et 0.15, "
                "\"jours\": entier, \"avant\": nom d'une étape du plan ou null}], \"alertes\": [str]} . "
                "Ajoute seulement des étapes que sa demande rend nécessaires (piscine, sous-sol, terrasse accessible…). "
                "Les alertes sont courtes, en français simple, prudentes ; jamais de calcul de structure.")}], 900)
            for a in (r.get("ajouts") or [])[:4]:
                try:
                    part = min(max(float(a.get("part") or 0), 0.01), 0.15)
                    name = str(a.get("etape") or "").strip()[:60]
                    days = min(max(int(a.get("jours") or 15), 3), 120)
                except (TypeError, ValueError):
                    continue
                if not name:
                    continue
                for s in steps:
                    s[1] *= (1 - part)
                at = next((i for i, s in enumerate(steps) if a.get("avant") and plain(s[0]) == plain(a["avant"])), len(steps) - 1)
                steps.insert(at, [name, part, days, "ia"])
                ai_used = True
            for t in (r.get("alertes") or [])[:4]:
                if isinstance(t, str) and t.strip():
                    alerts.append({"level": "info", "text": t.strip()[:240], "ia": True})
                    ai_used = True
        except Exception:
            pass       # l'IA ne bloque jamais la proposition
    # montants arrondis, le dernier prend le reste
    out, left, day, rain = [], budget, start, []
    for i, (n, share, d, src) in enumerate(steps):
        amount = left if i == len(steps) - 1 else int(round(budget * share / 10000)) * 10000
        left -= amount
        wet = next(((day + timedelta(days=k)).month for k in range(0, d, 7) if (day + timedelta(days=k)).month in RAINY), None)
        if wet and any(w in plain(n) for w in CONCRETE):
            d = int(round(d * RAIN_FACTOR))
            rain.append(f"{n} ({M.I18N.render(MONTHS[wet - 1])})")
        out.append({"name": n, "amount": amount, "days": d, "checks": checks_for(n), "source": src})
        day += timedelta(days=d)
    if rain:
        alerts.insert(0, {"level": "warn", "text": _("Coulages en saison des pluies : %(v)s. Bâches, pompe et environ 25 %% de délai en plus sont prévus.",
                                                     v=", ".join(rain))})
    if surface and budget:
        per = budget / surface
        low = STANDING[standing][1]
        if per < low:
            alerts.insert(0, {"level": "warn", "text": _("Budget bas pour %(s)s m² en finition « %(f)s » : %(v)s FCFA le m², alors qu'on compte souvent au moins %(r)s FCFA (repère indicatif, à vérifier avec des devis).",
                                                         s=M.fmt_qty(surface), f=M.I18N.render(STANDING[standing][0]).lower(),
                                                         v=M.fcfa_txt(int(per)), r=M.fcfa_txt(low))})
    alerts.append({"level": "info", "text": _("Si l'entreprise demande une avance, %(n)s %% au plus, contre une liste des matériaux achetés.", n=ADVANCE_OK)})
    return {"steps": out, "alerts": alerts, "end": M.format_d(day.isoformat()), "ai": ai_used, "budget": budget}


def plan_propose():
    return jsonify(propose(request.get_json(silent=True) or request.form))


# --------------------------------------------------------------------------
# 2. Devis de l'entreprise comparé au plan
# --------------------------------------------------------------------------
def read_quote(raw, media_type):
    if media_type == "application/pdf":
        block = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                "data": base64.b64encode(raw).decode()}}
    else:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        im.thumbnail((1600, 1600))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=82)
        block = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()}}
    r = _call([block, {"type": "text", "text": (
        "Lis ce devis de construction. Réponds uniquement par un objet JSON : "
        '{"entreprise": str, "total": nombre en FCFA, "acompte_pct": nombre (avance demandée avant travaux, en %) ou null, '
        '"echeancier": [{"etape": str, "pourcentage": nombre}], "postes": [str] (intitulés des grands postes)} . '
        "null pour ce qui est illisible.")}], 2000)
    return r


def compare_quote(q, plan_steps, budget):
    """Constats sur le devis : (niveau ok|warn|bad, texte)."""
    out = []
    adv = q.get("acompte_pct")
    try:
        adv = float(adv) if adv not in (None, "") else None
    except (TypeError, ValueError):
        adv = None
    if adv is not None:
        if adv > ADVANCE_MAX:
            out.append(("bad", _("Avance demandée : %(a)s %%. C'est beaucoup : au-delà de %(m)s %%, vous payez avant de voir le travail. Proposez %(o)s %% au plus, le reste étape par étape.",
                                 a=M.fmt_qty(adv), m=ADVANCE_MAX, o=ADVANCE_OK)))
        elif adv > ADVANCE_OK:
            out.append(("warn", _("Avance demandée : %(a)s %%, un peu élevée (%(o)s %% est l'usage).", a=M.fmt_qty(adv), o=ADVANCE_OK)))
        else:
            out.append(("ok", _("Avance demandée : %(a)s %%, raisonnable.", a=M.fmt_qty(adv))))
    try:
        total = float(q.get("total") or 0)
    except (TypeError, ValueError):
        total = 0
    if total and budget:
        gap = (total - budget) * 100 / budget
        if abs(gap) > 15:
            out.append(("warn", _("Devis de %(t)s FCFA : %(g)s %% %(s)s votre budget.", t=M.fcfa_txt(int(total)), g=M.fmt_qty(round(abs(gap))),
                                  s=_("au-dessus de") if gap > 0 else _("en dessous de"))))
        else:
            out.append(("ok", _("Devis de %(t)s FCFA, proche de votre budget.", t=M.fcfa_txt(int(total)))))
    text = plain(" ".join(str(x) for x in (q.get("postes") or [])) + " " +
                 " ".join(str(e.get("etape") or "") for e in (q.get("echeancier") or []) if isinstance(e, dict)))
    if text.strip():
        missing = [M.I18N.render(QUOTE_LABEL[k]) for k, words in QUOTE_WORDS.items() if not any(plain(w) in text for w in words)]
        if missing:
            out.append(("warn", _("Le devis ne cite pas : %(v)s. Demandez si c'est inclus, sinon prévoyez-le.", v=", ".join(missing))))
        else:
            out.append(("ok", _("Les grands postes d'une maison sont tous cités.")))
    sched = [e for e in (q.get("echeancier") or []) if isinstance(e, dict)]
    if sched and len(sched) < max(3, len(plan_steps) // 2):
        out.append(("warn", _("Le devis prévoit %(n)s paiement(s) seulement : plus il y a d'étapes, mieux vous contrôlez.", n=len(sched))))
    if not out:
        out.append(("warn", _("Rien de lisible dans ce devis : indiquez l'avance et le total à la main.")))
    return out


def plan_quote():
    f = request.form
    try:
        plan_steps = json.loads(f.get("steps") or "[]")
    except ValueError:
        plan_steps = []
    budget = M.to_int(str(f.get("budget") or "").replace(" ", ""), 0) or 0
    q, source = {}, "main"
    file = request.files.get("file")
    if file and file.filename:
        if not ai_enabled():
            return jsonify(ok=False, message=_("Lecture automatique des devis non disponible ici : indiquez l'avance et le total à la main."))
        raw = file.read()
        mt = "application/pdf" if M.ext_of(file.filename) == "pdf" else "image/jpeg"
        try:
            q, source = read_quote(raw, mt), "ia"
        except Exception:
            return jsonify(ok=False, message=_("Le devis n'a pas pu être lu. Réessayez avec une photo plus nette, ou indiquez l'avance et le total."))
    if f.get("acompte_pct"):
        q["acompte_pct"] = M.to_float(f.get("acompte_pct").replace(",", "."))
    if f.get("total"):
        q["total"] = M.to_int(f.get("total").replace(" ", ""), 0)
    if f.get("postes"):
        q["postes"] = [f.get("postes")]
    findings = compare_quote(q, plan_steps, budget)
    return jsonify(ok=True, source=source, company=q.get("entreprise"), findings=[{"level": lv, "text": t} for lv, t in findings])


# --------------------------------------------------------------------------
# 3. Photos qui ne bougent pas
# --------------------------------------------------------------------------
STALL_RECENT_DAYS = 7
STALL_OLD = (14, 60)
STALL_DIST = 0.16       # empreinte presque identique (les doublons stricts, sous 0,10, sont déjà refusés)
STALL_MIN = 3


def stall_alert(db, p):
    """Les photos récentes ressemblent trait pour trait à celles d'il y a des semaines, alors que des étapes ont été
    déclarées entre-temps. Retourne (titre, détail) ou None."""
    now = datetime.now(timezone.utc)
    rows = db.execute("SELECT feat, created_at FROM proofs WHERE project_id = ? AND ok = 1 AND feat IS NOT NULL AND kind = 'photo' "
                      "AND created_at >= ? ORDER BY id DESC LIMIT 80",
                      (p["id"], (now - timedelta(days=STALL_OLD[1])).isoformat())).fetchall()
    recent = [r for r in rows if r["created_at"] >= (now - timedelta(days=STALL_RECENT_DAYS)).isoformat()][:8]
    old = [r for r in rows if r["created_at"] <= (now - timedelta(days=STALL_OLD[0])).isoformat()]
    if len(recent) < STALL_MIN or not old:
        return None
    refs = [json.loads(r["feat"]) for r in old]
    close = 0
    for r in recent:
        d, _i = M.VISION.nearest(json.loads(r["feat"]), refs)
        close += d is not None and d <= STALL_DIST
    if close < STALL_MIN or close < 0.75 * len(recent):
        return None
    since = old[0]["created_at"]
    moved = db.execute("SELECT name FROM steps WHERE project_id = ? AND declared_at >= ? ORDER BY declared_at",
                       (p["id"], since)).fetchall()
    if not moved:
        return None
    days = (now - datetime.fromisoformat(since)).days
    return (_("Les photos récentes ressemblent beaucoup à celles d'il y a %(n)s jours", n=days),
            _("Alors que « %(s)s » a été déclarée depuis. À vérifier : demandez une vue d'ensemble prise d'un autre endroit.",
              s=M.I18N.render(moved[-1]["name"])))


def extra_alerts(db, p, s):
    a = stall_alert(db, p)
    return [(a[0], "preuves", a[1])] if a else []


def init(module):
    global M
    M = module
    app = M.app
    M.extra_alerts = extra_alerts
    lr = M.login_required
    app.add_url_rule("/chantiers/plan-propose", "plan_propose", M.role_required("proprio")(plan_propose), methods=["POST"])
    app.add_url_rule("/chantiers/plan-devis", "plan_quote", M.role_required("proprio")(plan_quote), methods=["POST"])
    app.jinja_env.globals.update(PLAN_OPTIONS={k: v[0] for k, v in OPTIONS.items()}, PLAN_STANDING={k: v[0] for k, v in STANDING.items()}, PLAN_STANDING_M2={k: v[1] for k, v in STANDING.items()},
                                 plan_ai_on=ai_enabled)
