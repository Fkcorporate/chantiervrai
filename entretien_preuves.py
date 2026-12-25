"""Entretien routier : détection des preuves suspectes.

Ce que l'outil faisait déjà (entretien.photo_checks / save_photo) : refus d'un fichier déjà envoyé, d'une copie d'une
photo d'une autre intervention, d'une photo trop ancienne ou datée dans le futur ; signalement d'une photo loin du
tronçon, sans GPS, sans date, très proche d'une autre, ou d'un « après » identique à l'« avant ».

Ce module ajoute, en lisant les données de l'appareil photo (EXIF) :
- photo_sans_appareil : ni marque ni modèle d'appareil, ni date de prise de vue. C'est le cas d'une capture d'écran,
  d'une image téléchargée sur internet, ou d'une photo transférée par une messagerie qui efface ces données.
  Signal faible (WhatsApp le fait aussi pour des photos honnêtes) : à vérifier, pas à refuser.
- photo_retouchee : la photo est passée par une application de retouche (Photoshop, Snapseed, PicsArt…).
- avant_apres_minutes : la photo « après » est prise moins de AVANT_APRES_MIN minutes après la dernière « avant ».
  Sur une route, des travaux faits en si peu de temps sont rarement réels.
- photo_position_ecart : la photo a été prise à plus de ECART_KM km de l'endroit d'où le téléphone l'envoie, alors
  qu'elle vient d'être prise (moins de 30 minutes) : elle ne vient pas du téléphone qui l'envoie, ou la position est fausse.
- appareil_autre_pme : le même appareil (numéro de série écrit par l'appareil dans la photo) a servi à une autre
  entreprise. Ne joue que si l'appareil écrit son numéro de série : la marque et le modèle seuls sont trop courants.

Et une note de risque par déclaration (somme pondérée des signaux), pour que le contrôle visite d'abord les
déclarations les plus douteuses, et une page « Preuves suspectes » par PME pour le gestionnaire et le contrôle.
"""
import io
import math
from datetime import datetime

from flask import abort, render_template, request

M = E = None
BASE = {}
AVANT_APRES_MIN = 20
ECART_KM = 2.0
EDITORS = ("photoshop", "lightroom", "snapseed", "picsart", "gimp", "canva", "facetune", "remini", "meitu", "vsco",
           "photo editor", "photoeditor", "polarr", "pixlr", "afterlight", "inshot", "picsay", "airbrush", "fotor", "photoroom")
# poids des signaux dans la note de risque d'une déclaration
WEIGHTS = {"photo_refusee": 3, "appareil_autre_pme": 3, "avant_apres_identiques": 3, "photo_retouchee": 3,
           "avant_apres_minutes": 2, "photo_hors_troncon": 2, "photo_position_ecart": 2, "photo_proche": 2,
           "sans_photo_apres": 2, "depassement_bordereau": 2,
           "photo_sans_appareil": 1, "sans_position": 1, "photo_sans_date": 1, "envoi_differe": 0}
HIGH, MEDIUM = 4, 2
VIEW_ROLES = ("gestionnaire", "moad", "controle", "lecture")


def exif_meta(img):
    """(marque, modèle, logiciel, numéro de série) écrits par l'appareil dans la photo, chaînes vides si absents."""
    try:
        ex = img.getexif()
        sub = ex.get_ifd(0x8769)
    except Exception:
        return "", "", "", ""
    clean = lambda v: str(v or "").strip("\x00 ").strip()
    return (clean(ex.get(0x010F)), clean(ex.get(0x0110)), clean(ex.get(0x0131)),
            clean(sub.get(0xA431) or ex.get(0xA431) or sub.get(0xA420)))   # BodySerialNumber, sinon ImageUniqueID


def _dt(v):
    try:
        return datetime.fromisoformat(v)
    except (TypeError, ValueError):
        return None


def _km(a, b, c, d):
    r = math.pi / 180
    x = (d - b) * r * math.cos((a + c) / 2 * r)
    y = (c - a) * r
    return 6371 * math.hypot(x, y)


def _pme_of(d, work_id):
    row = d.execute("SELECT c.pme, c.id FROM maint_works w JOIN road_contracts c ON c.id = w.contract_id WHERE w.id = ?", (work_id,)).fetchone()
    return row["pme"] if row else None


def save_photo(d, s, fl, kind, uid, work_id=None, incident_id=None, form_lat=None, form_lng=None):
    raw = None
    if fl and fl.filename:
        raw = fl.read()
        fl.stream.seek(0)
    r = BASE["save"](d, s, fl, kind, uid, work_id=work_id, incident_id=incident_id, form_lat=form_lat, form_lng=form_lng)
    if r is None or r["refused"] or raw is None:
        return r
    try:
        img = M.Image.open(io.BytesIO(raw))
    except Exception:
        return r
    make, model, soft, serial = exif_meta(img)
    lat, lng, taken = M.read_exif(img)
    extra = []
    if not make and not model and taken is None:
        extra.append("photo_sans_appareil")
    if soft and any(e in soft.lower() for e in EDITORS):
        extra.append("photo_retouchee")
    flat, flng = M.to_float(form_lat), M.to_float(form_lng)
    if lat is not None and flat is not None and taken and abs((datetime.now() - taken).total_seconds()) < 1800 \
            and _km(lat, lng, flat, flng) > ECART_KM:
        extra.append("photo_position_ecart")
    device = "|".join(x for x in (make, model, serial) if x) or None
    pid = d.execute("SELECT MAX(id) FROM maint_photos WHERE created_by = ?", (uid,)).fetchone()[0]
    if work_id and kind == "apres" and taken:
        befores = [_dt(x["taken_at"]) for x in d.execute("SELECT taken_at FROM maint_photos WHERE work_id = ? AND kind = 'avant' AND taken_at IS NOT NULL",
                                                           (work_id,))]
        befores = [b for b in befores if b]
        if befores and 0 <= (taken - max(befores)).total_seconds() < AVANT_APRES_MIN * 60:
            extra.append("avant_apres_minutes")
    if work_id and serial:
        me_pme = _pme_of(d, work_id)
        other = d.execute("SELECT c.pme FROM maint_photos p JOIN maint_works w ON w.id = p.work_id JOIN road_contracts c ON c.id = w.contract_id "
                          "WHERE p.device = ? AND p.id != ? AND c.pme IS NOT NULL AND c.pme != ? LIMIT 1", (device, pid or 0, me_pme or "")).fetchone()
        if other:
            extra.append("appareil_autre_pme")
    if pid:
        old = d.execute("SELECT flags FROM maint_photos WHERE id = ?", (pid,)).fetchone()["flags"]
        allf = sorted(set((old or "").split(",") + extra) - {""})
        d.execute("UPDATE maint_photos SET device = ?, software = ?, flags = ? WHERE id = ?", (device, soft or None, ",".join(allf) or None, pid))
    r["flags"] = r["flags"] + extra
    return r


def flag_txt():
    t = BASE["flag_txt"]()
    _ = M._
    t.update({"photo_sans_appareil": _("photo sans données d'appareil (capture, image téléchargée ou transférée)"),
              "photo_retouchee": _("photo retouchée dans une application"),
              "avant_apres_minutes": _("avant et après pris à quelques minutes d'intervalle"),
              "photo_position_ecart": _("photo prise loin de l'endroit d'où elle est envoyée"),
              "appareil_autre_pme": _("appareil photo déjà utilisé par une autre entreprise")})
    return t


def risk(w):
    """Note de risque d'une déclaration : (points, niveau 'haut' | 'moyen' | '')."""
    fl = set((w["flags"] or "").split(",")) - {""}
    pts = sum(WEIGHTS.get(f, 1) for f in fl)
    return pts, ("haut" if pts >= HIGH else ("moyen" if pts >= MEDIUM else ""))


def data(d, user, pf=None):
    ms = E.memberships(d, user)
    progs = [p for p in d.execute("SELECT * FROM road_programs ORDER BY year DESC, id DESC")
             if p["id"] in ms and ms[p["id"]][0] in VIEW_ROLES and (not pf or p["id"] == pf)]
    contracts = [c for p in progs for c in E.visible_contracts(d, p["id"], ms[p["id"]][1])]
    cids = [c["id"] for c in contracts] or [0]
    works = d.execute(f"SELECT w.*, b.label, b.unit, b.price, c.ref, c.pme, c.id AS cid, s.name AS seg_name, s.road_code "
                      f"FROM maint_works w JOIN maint_bq b ON b.id = w.bq_id JOIN road_contracts c ON c.id = w.contract_id "
                      f"JOIN road_segments s ON s.id = w.segment_id WHERE w.contract_id IN ({','.join('?' * len(cids))}) ORDER BY w.id DESC",
                      cids).fetchall()
    rows, pmes, signals = [], {}, {}
    for w in works:
        pts, lvl = risk(w)
        p = pmes.setdefault(w["pme"] or "—", {"pme": w["pme"] or "—", "n": 0, "sus": 0, "high": 0, "value": 0, "rej": 0, "sig": {}})
        p["n"] += 1
        p["rej"] += 1 if w["status"] == "rejete" else 0
        if lvl:
            p["sus"] += 1
            p["high"] += 1 if lvl == "haut" else 0
            p["value"] += (w["qty"] or 0) * (w["price"] or 0)
            for f in (w["flags"] or "").split(","):
                if f and WEIGHTS.get(f, 1):
                    p["sig"][f] = p["sig"].get(f, 0) + 1
                    signals[f] = signals.get(f, 0) + 1
            rows.append({"w": w, "pts": pts, "lvl": lvl})
    for p in pmes.values():
        p["rate"] = p["sus"] / p["n"] if p["n"] else 0
        p["top"] = sorted(p["sig"].items(), key=lambda kv: -kv[1])[:3]
    rows.sort(key=lambda r: (r["w"]["status"] != "declare", -r["pts"], -r["w"]["id"]))
    return {"progs": progs, "rows": rows, "pmes": sorted(pmes.values(), key=lambda p: (-p["rate"], -p["sus"])),
            "pending_high": sum(1 for r in rows if r["lvl"] == "haut" and r["w"]["status"] == "declare"),
            "signals": sorted(signals.items(), key=lambda kv: -kv[1]), "ms": ms, "n": len(works)}


def page():
    user = M.current_user()
    d = M.get_db()
    pf = M.to_int(request.args.get("programme"), None)
    D = data(d, user, pf)
    if not any(r in VIEW_ROLES for r, _cs in D["ms"].values()):
        abort(403)
    return render_template("reseau_preuves.html", D=D, pf=pf, WEIGHTS=WEIGHTS, WORK_STATUS=M.tr(E.WORK_STATUS))


def init(module, entretien):
    global M, E
    M, E = module, entretien
    BASE["save"], E.save_photo = E.save_photo, save_photo
    BASE["flag_txt"], E.FLAG_TXT = E.FLAG_TXT, flag_txt
    M.app.add_url_rule("/reseau/preuves", "road_proofs", M.login_required(page))
    M.app.jinja_env.globals.update(er_risk=risk, er_sees_proofs=lambda ms: any(r in VIEW_ROLES for r, _cs in (ms or {}).values()),
                                   ER_SOFT_FLAGS=("envoi_differe", "photo_sans_date", "photo_proche", "photo_sans_appareil"))
