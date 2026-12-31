"""Création du projet : « J'ai un plan » ou « Je n'ai pas de plan ».

- J'ai un plan : les plans de l'architecte (PDF, images, DWG, IFC) sont déposés dès la création et rangés dans le dossier
  du chantier ; l'IA lit le plan pour la maquette 3D (lecture déjà existante).
- Je n'ai pas de plan : à partir de la surface, des pièces voulues, de la surface du terrain, du côté de la rue et de la
  nature du sol, Fondarox propose trois esquisses : le programme pièce par pièce, un plan 2D par niveau, la 3D,
  l'emprise sur le terrain, les fondations conseillées et le coût indicatif. Une esquisse n'est pas un plan de
  construction : elle se valide avec un architecte (le permis de construire en exige un) et le sol se confirme par une
  étude de sol.
"""
import hashlib
import json
import math
import os
import secrets

from flask import abort, g, jsonify, redirect, render_template, request, url_for
from markupsafe import Markup, escape

M = None
_ = None
MIGRATIONS = {"projects": [("esquisse", "TEXT")]}

SOILS = {"laterite": "Latérite, sol rouge ferme", "sable": "Sable", "argile": "Argile, sol qui gonfle", "remblai": "Remblai, ancien dépôt",
         "humide": "Bas-fond, terrain humide", "roche": "Roche, sol dur", "inconnu": "Je ne sais pas"}
FOUND = {"laterite": ("semelles", "Semelles filantes et longrines : la solution courante sur un sol ferme."),
         "sable": ("semelles", "Semelles filantes élargies ; un radier si la nappe est proche."),
         "argile": ("radier", "Radier général ou semelles profondes : l'argile gonfle et se rétracte. Étude de sol indispensable."),
         "remblai": ("pieux", "Le remblai ne porte pas : fondations profondes (puits ou pieux) jusqu'au bon sol. Étude de sol indispensable."),
         "humide": ("radier", "Radier et vide sanitaire, drainage autour de la maison. Étude de sol indispensable."),
         "roche": ("semelles", "Semelles isolées ancrées dans la roche : terrassement plus coûteux."),
         "inconnu": ("semelles", "Faites une étude de sol (environ 300 000 à 600 000 FCFA) : elle décide des fondations, le poste le plus risqué.")}
SIDES = {"N": "nord", "S": "sud", "E": "est", "O": "ouest"}
WALLS = 1.14          # murs et circulations autour des pièces
PX = 12               # pixels par mètre dans les plans


def _f(v, d=0.0):
    try:
        return float(str(v).replace(",", ".").replace(" ", ""))
    except (TypeError, ValueError):
        return d


def program(beds, baths, levels, kitchen_open, garage, terrace, office, target):
    """Le programme pièce par pièce, réparti par niveau. levels = nombre de niveaux (1 = plain-pied)."""
    beds, baths, levels = max(1, min(beds, 10)), max(1, min(baths, 8)), max(1, min(levels, 4))
    day = [(_("Séjour"), min(45, 22 + 4 * beds)), (_("Cuisine ouverte") if kitchen_open else _("Cuisine"), 10 if kitchen_open else 12),
           (_("WC invités"), 2.5)]
    if beds >= 3:
        day.append((_("Buanderie"), 4))
    if office:
        day.append((_("Bureau"), 10))
    if garage:
        day.append((_("Garage"), 18))
    night = [(_("Chambre parentale"), 16), (_("Salle d'eau parentale"), 6)]
    night += [(_("Chambre %(n)s", n=i + 2), 12) for i in range(beds - 1)]
    night += [(_("Salle d'eau"), 5) for _i in range(max(baths - 1, 0))]
    floors = [list(day)]
    if levels == 1:
        floors[0] += night
    else:
        guest = [r for r in night if r[0].startswith(_("Chambre")) and r[0] != _("Chambre parentale")][:1] if beds >= 3 else []
        rest = [r for r in night if r not in guest]
        floors[0] += guest + ([(_("Salle d'eau"), 4)] if guest else [])
        ups = [[] for _i in range(levels - 1)]
        for i, r in enumerate(rest):
            ups[i % len(ups)].append(r)
        for i, lv in enumerate(ups):
            if beds >= 4 and i == 0:
                lv.append((_("Salon d'étage"), 12))
            if terrace and i == len(ups) - 1:
                lv.append((_("Terrasse couverte"), 14))
        floors += [lv for lv in ups if lv]
    if levels == 1 and terrace:
        floors[0].append((_("Terrasse couverte"), 14))
    net = sum(a for lv in floors for _n, a in lv if _n not in (_("Garage"), _("Terrasse couverte")))
    if target and net:
        k = max(0.75, min(1.35, target / (net * WALLS)))
        floors = [[(n, round(a * k, 1) if n not in (_("WC invités"),) else a) for n, a in lv] for lv in floors]
    return floors


def _band_split(rooms):
    """Deux bandes : pièces de jour (ou grandes) devant, pièces d'eau et de nuit derrière."""
    wet = [r for r in rooms if any(w in r[0].lower() for w in ("eau", "wc", "buander", "cuisine"))]
    a = [r for r in rooms if r not in wet]
    big = sorted(a, key=lambda r: -r[1])
    front, back = [], list(wet)
    for r in big:
        (front if sum(x[1] for x in front) <= sum(x[1] for x in back) else back).append(r)
    return front or back[:1], [r for r in back if r not in front]


SHORT = {"Chambre parentale": "Ch. parentale", "Salle d'eau parentale": "SdE parent.", "Salle d'eau": "SdE", "WC invités": "WC",
         "Buanderie": "Buand.", "Terrasse couverte": "Terrasse", "Salon d'étage": "Salon", "Cuisine ouverte": "Cuisine"}


def layout(rooms, w, d, shape, street="S"):
    """Rectangles des pièces (x, y, largeur, profondeur en mètres) dans l'emprise. Deux bandes ; les petites pièces
    (salles d'eau, WC, buanderie) sont empilées dans une même colonne pour rester lisibles. La bande de jour est du côté rue."""
    front, back = _band_split(rooms)
    out = []
    day_bottom = street == "S"
    if shape == "L":
        wing_w = w * 0.48
        cap = wing_w * d * 0.5 * 0.9
        while sum(r[1] for r in back) > cap and any(r[1] >= 7 for r in back):
            big = max((r for r in back if r[1] >= 7), key=lambda r: r[1])
            back.remove(big)
            front.append(big)
        if day_bottom:
            bands = [(front, 0, d * 0.5, w, d * 0.5), (back, 0, 0, wing_w, d * 0.5)]
        else:
            bands = [(front, 0, 0, w, d * 0.5), (back, 0, d * 0.5, wing_w, d * 0.5)]
    else:
        af, ab = sum(r[1] for r in front) or 1, sum(r[1] for r in back) or 1
        hf = d * af / (af + ab)
        bands = [(front, 0, d - hf, w, hf), (back, 0, 0, w, d - hf)] if day_bottom else [(front, 0, 0, w, hf), (back, 0, hf, w, d - hf)]
    for rs, x0, y0, bw, bh in bands:
        small = [r for r in rs if r[1] < 7]
        cols = [[r] for r in rs if r[1] >= 7] + ([small] if small else [])
        tot = sum(r[1] for r in rs) or 1
        x = x0
        for col in cols:
            cw = bw * sum(r[1] for r in col) / tot
            ca = sum(r[1] for r in col) or 1
            y = y0
            for n, a in col:
                rh = bh * a / ca
                out.append({"n": n, "a": a, "x": round(x, 2), "y": round(y, 2), "w": round(cw, 2), "h": round(rh, 2)})
                y += rh
            x += cw
    return out


def svg_plan(rects, w, d, shape, street):
    """Le plan 2D d'un niveau, en SVG, avec la rue et le nord."""
    pad = 26
    W, H = w * PX + pad * 2, d * PX + pad * 2 + 18
    parts = [f'<svg viewBox="0 0 {W:.0f} {H:.0f}" xmlns="http://www.w3.org/2000/svg" role="img" class="esq-svg" font-family="Inter, system-ui, sans-serif">']
    if shape == "L":
        pts = ([(0, 0), (w * 0.48, 0), (w * 0.48, d * 0.5), (w, d * 0.5), (w, d), (0, d)] if street == "S" else
               [(0, 0), (w, 0), (w, d * 0.5), (w * 0.48, d * 0.5), (w * 0.48, d), (0, d)])
        parts.append('<polygon points="%s" fill="#FBF8F2" stroke="#1C2A23" stroke-width="3"/>' % " ".join(
            f"{pad + x * PX:.1f},{pad + y * PX:.1f}" for x, y in pts))
    else:
        parts.append(f'<rect x="{pad}" y="{pad}" width="{w * PX:.1f}" height="{d * PX:.1f}" fill="#FBF8F2" stroke="#1C2A23" stroke-width="3"/>')
    for r in rects:
        x, y, rw, rh = pad + r["x"] * PX, pad + r["y"] * PX, r["w"] * PX, r["h"] * PX
        wet = any(k in r["n"].lower() for k in ("eau", "wc", "buander", "cuisine"))
        fill = "#E8F0F4" if wet else ("#EFE8DA" if "garage" in r["n"].lower() or "terrasse" in r["n"].lower() else "#FFFFFF")
        parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{rw:.1f}" height="{rh:.1f}" fill="{fill}" stroke="#1C2A23" stroke-width="1.2"/>')
        label = r["n"] if len(r["n"]) * 5.6 < rw - 6 else next((v for k, v in SHORT.items() if _(k) == r["n"]), r["n"])
        if len(label) * 5.6 > rw - 4 and r["n"].split(" ")[-1].isdigit():
            label = r["n"][:2] + ". " + r["n"].split(" ")[-1]
        if len(label) * 5.6 > rw - 4:
            label = label[:max(2, int((rw - 4) / 5.6) - 1)] + "…"
        one = rh < 26
        txt = label
        if one:
            withm = "%s · %g m²" % (label, r["a"])
            txt = withm if len(withm) * 5.6 < rw - 4 else label
        parts.append(f'<text x="{x + rw / 2:.1f}" y="{y + rh / 2 + (3 if one else -2):.1f}" text-anchor="middle" font-size="9.5" font-weight="700" fill="#1C2A23">{escape(txt)}</text>')
        if not one:
            parts.append(f'<text x="{x + rw / 2:.1f}" y="{y + rh / 2 + 10:.1f}" text-anchor="middle" font-size="8.5" fill="#59625D">{r["a"]:g} m²</text>')
    # la rue, du côté indiqué (le plan est dessiné nord en haut)
    sx = {"N": (pad, 8, w * PX, 0), "S": (pad, pad + d * PX + 14, w * PX, 0)}.get(street)
    if sx:
        parts.append(f'<rect x="{sx[0]}" y="{sx[1] - 6}" width="{sx[2]:.1f}" height="8" fill="#C9C2B3" rx="2"/>'
                     f'<text x="{pad + w * PX / 2:.1f}" y="{sx[1] - 9 if street == "N" else sx[1] + 14}" text-anchor="middle" font-size="9" fill="#59625D">{escape(_("Rue"))}</text>')
    elif street in ("E", "O"):
        x = pad + w * PX + 12 if street == "E" else 6
        parts.append(f'<rect x="{x}" y="{pad}" width="8" height="{d * PX:.1f}" fill="#C9C2B3" rx="2"/>')
    parts.append(f'<g transform="translate({W - 18:.0f},{H - 20:.0f})"><path d="M0,-10 L5,4 L0,1 L-5,4 Z" fill="#1E5A3F"/>'
                 f'<text y="14" text-anchor="middle" font-size="9" font-weight="700" fill="#1E5A3F">N</text></g>')
    parts.append(f'<text x="{pad}" y="{H - 6:.0f}" font-size="9" fill="#59625D">{w:g} m × {d:g} m</text></svg>')
    return Markup("".join(parts))


def generate(f):
    beds = int(_f(f.get("esq_beds"), 3))
    baths = int(_f(f.get("esq_baths"), 2))
    levels = int(_f(f.get("levels"), 0)) + 1
    target = _f(f.get("surface_floor"), 0)
    land = _f(f.get("x_land") or f.get("esq_land"), 0)
    street = f.get("esq_street") if f.get("esq_street") in SIDES else "S"
    soil = f.get("esq_soil") if f.get("esq_soil") in SOILS else "inconnu"
    standing = f.get("standing") or "standard"
    m2 = M.IACH.STANDING.get(standing, (None, 220_000))[1] if hasattr(M, "IACH") else 220_000
    floors = program(beds, baths, levels, bool(f.get("esq_open")), bool(f.get("esq_garage")), bool(f.get("esq_terrace")),
                     bool(f.get("esq_office")), target)
    gross = [sum(a for _n, a in lv) * WALLS for lv in floors]
    fp = max(gross)
    habitable = round(sum(a for lv in floors for n, a in lv if n not in (_("Garage"), _("Terrasse couverte"))), 1)
    variants = []
    for key, title, shape, ratio, fill, why in (
            ("compacte", _("Compacte"), "rect", 1.3, 1.0, _("La moins chère à construire : peu de façades, toiture simple.")),
            ("ventilee", _("Allongée et ventilée"), "rect", 2.0, 1.0, _("Une seule épaisseur de pièces : l'air traverse, la maison reste plus fraîche.")),
            ("cour", _("En L autour d'une cour"), "L", 1.25, 0.74, _("Une cour ombragée protégée de la rue, le séjour s'ouvre dessus."))):
        area = fp / fill
        w = round(math.sqrt(area * ratio) * 2) / 2
        d = round(area / w * 2) / 2
        lv_out = []
        for i, lv in enumerate(floors):
            rects = layout(lv, w, d, shape, street)
            lv_out.append({"name": _("Rez-de-chaussée") if i == 0 else _("Étage %(n)s", n=i), "rooms": [{"name": n, "area": a} for n, a in lv],
                           "svg": str(svg_plan(rects, w, d, shape, street))})
        notes = [why]
        emprise = round(w * d * (fill if shape == "L" else 1))
        if land:
            pct = round(emprise * 100 / land)
            notes.append(_("Emprise au sol : %(e)s m², soit %(p)s %% du terrain.", e=emprise, p=pct) +
                         (" " + _("C'est beaucoup : passez à un étage de plus ou réduisez les pièces.") if pct > 60 else ""))
        variants.append({"key": key, "title": title, "shape": shape, "w": w, "d": d, "levels": len(floors), "floors": lv_out,
                         "beds": beds, "baths": baths, "habitable": habitable, "emprise": emprise, "cost": round(habitable * m2 / 100000) * 100000,
                         "notes": notes})
    side = SIDES[street]
    orient = [_("Entrée et séjour côté rue (%(s)s) ; chambres côté est, plus fraîches le soir.", s=_(side)),
              _("Peu d'ouvertures à l'ouest : le soleil de l'après-midi chauffe. Placez-y garage, buanderie ou salles d'eau."),
              _("Fenêtres face à face sud-ouest et nord-est : le vent dominant traverse la maison."),
              _("Débords de toit ou casquettes de 80 cm au-dessus des fenêtres au sud et à l'ouest.")]
    fk, fwhy = FOUND[soil]
    return {"ok": True, "variants": variants, "orient": orient, "soil": {"key": soil, "label": _(SOILS[soil]), "foundation": fk, "why": _(fwhy),
                                                                        "study": soil in ("argile", "remblai", "humide", "inconnu")},
            "setback": _("Reculs à vérifier au permis : en général 3 à 5 m sur la rue et 2 à 3 m sur les voisins."),
            "warning": _("Une esquisse n'est pas un plan de construction. Faites-la reprendre par un architecte : il dessine les vrais plans, "
                         "calcule la structure avec un ingénieur et dépose le permis de construire.")}


def api():
    if M.current_user()["role"] not in ("proprio", "pro"):
        abort(403)
    return jsonify(generate(request.form))


def _ifc_to_bim(db, pid, raw, original):
    """Une maquette IFC déposée à la création devient la version 1 de la maquette numérique : la 3D en lit les niveaux et les pièces."""
    if len(raw) > getattr(M, "BIM_MAX", 80 * 1024 * 1024):
        return False
    try:
        summary = M.IFC.parse(raw)
    except Exception:
        M.log(pid, M.L("Maquette IFC illisible : gardée dans le dossier, non lue pour la 3D"), db)
        return False
    os.makedirs(M.BIM_DIR, exist_ok=True)
    version = (db.execute("SELECT MAX(version) FROM bim_models WHERE project_id = ?", (pid,)).fetchone()[0] or 0) + 1
    name = f"{secrets.token_hex(12)}.ifc"
    with open(os.path.join(M.BIM_DIR, name), "wb") as fh:
        fh.write(raw)
    db.execute("INSERT INTO bim_models (project_id, user_id, version, filename, original_name, summary, note, created_at) "
               "VALUES (?,?,?,?,?,?,?,?)", (pid, M.current_user()["id"], version, name, original[:150],
                                            json.dumps(summary, ensure_ascii=False), M._("Déposée à la création du chantier"), M.now_iso()))
    steps = db.execute("SELECT id, name FROM steps WHERE project_id = ? ORDER BY position", (pid,)).fetchall()
    for stry in summary.get("storeys", []):
        words = set(M.MAT.plain(stry["name"]).replace("-", " ").split()) - {"de", "du", "la", "le", "niveau"}
        match = next((st for st in steps if words & set(M.MAT.plain(st["name"]).replace("-", " ").split())), None)
        if match:
            db.execute("INSERT INTO bim_storeys (project_id, storey, step_id) VALUES (?,?,?) ON CONFLICT (project_id, storey) DO NOTHING",
                       (pid, stry["name"], match["id"]))
    M.log(pid, M.L("Maquette numérique version %(v)s lue : %(n)s niveau(x)", v=version, n=len(summary.get("storeys", []))), db)
    return True


def _wrap_create(view):
    def wrapped(*a, **kw):
        resp = view(*a, **kw)
        if request.method != "POST" or getattr(resp, "status_code", 200) not in (302, 303):
            return resp
        import re
        m = re.search(r"/chantiers/(\d+)", resp.headers.get("Location", ""))
        if not m:
            return resp
        pid = int(m.group(1))
        db = M.get_db()
        if not db.execute("SELECT 1 FROM projects WHERE id = ? AND owner_id = ?", (pid, M.current_user()["id"])).fetchone():
            return resp
        # Les plans de l'architecte, rangés dans le dossier du chantier
        n = 0
        os.makedirs(M.DOC_DIR, exist_ok=True)
        for fl in request.files.getlist("plan_docs")[:10]:
            if not fl or not fl.filename:
                continue
            ext = M.ext_of(fl.filename)
            if ext not in M.DOC_EXT | {"ifc"}:
                continue
            raw = fl.read()
            name = f"{secrets.token_hex(12)}.{ext}"
            with open(os.path.join(M.DOC_DIR, name), "wb") as fh:
                fh.write(raw)
            db.execute("INSERT INTO documents (project_id, user_id, category, title, filename, original_name, sha256, size, is_public, created_at) "
                       "VALUES (?,?,?,?,?,?,?,?,0,?)", (pid, M.current_user()["id"], "Plan", fl.filename[:150], name, fl.filename[:150],
                                                       hashlib.sha256(raw).hexdigest(), len(raw), M.now_iso()))
            n += 1
            if ext == "ifc":
                _ifc_to_bim(db, pid, raw, fl.filename)
        if n:
            M.log(pid, M.L("%(n)s plan(s) de l'architecte déposé(s) à la création", n=n), db)
        # L'esquisse choisie, gardée avec le projet
        raw = request.form.get("esq_choice") or ""
        if raw:
            try:
                ch = json.loads(raw)
                if isinstance(ch, dict) and ch.get("variant"):
                    db.execute("UPDATE projects SET esquisse = ? WHERE id = ?", (json.dumps(ch, ensure_ascii=False)[:200000], pid))
            except ValueError:
                pass
        db.commit()
        return resp
    wrapped.__name__ = view.__name__
    return wrapped


def esquisse_of(p):
    try:
        e = json.loads(p["esquisse"] or "null")
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    return e if isinstance(e, dict) and e.get("variant") else None


def page(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "inspecteur", "admin", "intervenant"))
    e = esquisse_of(p)
    if not e:
        return redirect(url_for("project", project_id=project_id))
    return render_template("esquisse.html", p=p, e=e, v=e["variant"], role=g.project_role)


def init(module):
    global M, _
    M = module
    _ = M._
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    app = M.app
    app.add_url_rule("/chantiers/nouveau/esquisses", "esquisses_api", M.login_required(api), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/esquisse", "esquisse_page", M.login_required(page))
    app.view_functions["new_project"] = _wrap_create(app.view_functions["new_project"])
    app.jinja_env.globals.update(ESQ_SOILS=SOILS, ESQ_SIDES=SIDES, esquisse_of=esquisse_of)
