"""Exports de la maquette dessinée dans l'atelier, pour l'architecte : DXF (plans cotés par niveau), IFC4 (maquette 3D),
PDF « Programme de la maison ». Sans dépendance hors reportlab (déjà utilisé pour les PDF de l'entretien routier).

La maquette est une esquisse : volumes, murs d'épaisseur forfaitaire, ouvertures à leur place. Chaque fichier le dit,
pour que personne ne construise d'après ce document : l'architecte en fait les vrais plans.
"""
import base64
import io
import math
import time
import uuid

T_WALL = 0.2          # épaisseur forfaitaire des murs de l'esquisse
SLAB = 0.2
SIDE_NAMES = {"s": "Avant (rue)", "n": "Arrière", "e": "Droite", "w": "Gauche"}
OPEN_NAMES = {"fen": "Fenêtre", "porte": "Porte", "baie": "Baie vitrée", "garage": "Porte de garage"}
KIND_NAMES = {"maison": "Maison", "garage": "Garage", "annexe": "Annexe"}
ROOF_NAMES = {"dalle": "toit-terrasse", "tole": "toit en tôles", "tuile": "toit en tuiles"}
DISCLAIMER = "Esquisse Fondarox : volumes et ouvertures à leur place, murs d'épaisseur forfaitaire. Ce n'est pas un plan d'exécution : à reprendre par l'architecte."


def level_name(f):
    return "Rez-de-chaussée" if f == 0 else f"Étage {f}"


def normalize(data):
    bl = data["blocks"]
    x0, z0 = min(b["x"] for b in bl), min(b["z"] for b in bl)
    blocks = [dict(b, x=round(b["x"] - x0, 3), z=round(b["z"] - z0, 3)) for b in bl]
    W = max(b["x"] + b["w"] for b in blocks)
    D = max(b["z"] + b["d"] for b in blocks)
    F = max(b["f0"] + b["nf"] for b in blocks)
    return {"blocks": blocks, "openings": data.get("openings") or [], "W": round(W, 3), "D": round(D, 3), "F": F}


def side_geom(b, s):
    """Mêmes côtés que le moteur 3D : (a, b, normale vers l'extérieur, longueur) ; u se mesure depuis a."""
    x, z, w, d = b["x"], b["z"], b["w"], b["d"]
    if s == "s":
        return (x, z + d), (x + w, z + d), (0, 1), w
    if s == "n":
        return (x + w, z), (x, z), (0, -1), w
    if s == "e":
        return (x + w, z + d), (x + w, z), (1, 0), d
    return (x, z), (x, z + d), (-1, 0), d


def opening_dims(k, fh):
    full = fh - SLAB
    if k == "porte":
        return 0.0, min(2.2, full - 0.3)
    if k == "garage":
        return 0.0, min(2.4, full - 0.25)
    if k == "baie":
        return 0.05, min(2.5, full - 0.15)
    return 0.9, min(2.15, fh - SLAB - 0.45)


def walls(N, f, fh):
    """Les murs d'un niveau : par volume et par côté, avec les ouvertures (c0, c1, allège, linteau, type)."""
    out = []
    for b in N["blocks"]:
        if not (b["f0"] <= f < b["f0"] + b["nf"]):
            continue
        for s in ("s", "e", "n", "w"):
            a, e, nrm, L = side_geom(b, s)
            ops = []
            for q in N["openings"]:
                if q["b"] != b["id"] or q["side"] != s or q.get("f", 0) != f:
                    continue
                w = max(0.4, min(q["w"], L - 0.2))
                c0 = max(0.05, min(q["u"] - w / 2, L - w - 0.05))
                sill, head = opening_dims(q["k"], fh)
                ops.append({"c0": c0, "c1": c0 + w, "sill": sill, "head": head, "k": q["k"], "w": w})
            ops.sort(key=lambda o: o["c0"])
            keep = []
            for o in ops:
                if not keep or o["c0"] >= keep[-1]["c1"] + 0.1:
                    keep.append(o)
            mx, mz = (a[0] + e[0]) / 2 + nrm[0] * 0.3, (a[1] + e[1]) / 2 + nrm[1] * 0.3
            inner = any(o is not b and o["f0"] <= f < o["f0"] + o["nf"] and o["x"] < mx < o["x"] + o["w"] and o["z"] < mz < o["z"] + o["d"]
                        for o in N["blocks"])        # côté accolé à un autre volume : pas de cote extérieure
            out.append({"block": b, "side": s, "a": a, "b": e, "n": nrm, "L": L, "ops": keep, "inner": inner})
    return out


# ============================================================ DXF (AutoCAD R12, texte)
def to_dxf(data, meta):
    N = normalize(data)
    fh = meta.get("fh") or 3.0
    gap = N["W"] + 14
    ents = []

    def line(layer, x1, y1, x2, y2):
        ents.append(("LINE", layer, [(10, x1), (20, y1), (30, 0.0), (11, x2), (21, y2), (31, 0.0)]))

    def text(layer, x, y, h, s, rot=0.0, center=False):
        tags = [(10, x), (20, y), (30, 0.0), (40, h), (1, _fold(s))]
        if rot:
            tags.append((50, rot))
        if center:
            tags += [(72, 1), (11, x), (21, y), (31, 0.0)]
        ents.append(("TEXT", layer, tags))

    def arc(layer, x, y, r, a0, a1):
        ents.append(("ARC", layer, [(10, x), (20, y), (30, 0.0), (40, r), (50, a0), (51, a1)]))

    layers = {"CARTOUCHE": 7, "COTES": 3}
    for f in range(N["F"]):
        ox = f * gap
        lm, lo = f"MURS_{f}", f"OUVERTURES_{f}"
        layers[lm] = 7
        layers[lo] = 5
        P = lambda x, z, ox=ox: (ox + x, -z)          # DXF : y vers le haut, la rue en bas
        text("CARTOUCHE", ox + N["W"] / 2, 3.2, 0.6, level_name(f).upper(), center=True)
        for wl in walls(N, f, fh):
            (ax, az), (bx, bz), (nx, nz), L = wl["a"], wl["b"], wl["n"], wl["L"]
            dx, dz = (bx - ax) / L, (bz - az) / L
            ix, iz = -nx * T_WALL, -nz * T_WALL

            def at(u, inner=False):
                return P(ax + dx * u + (ix if inner else 0), az + dz * u + (iz if inner else 0))
            u = 0.0
            for o in wl["ops"] + [None]:
                u1 = o["c0"] if o else L
                if u1 > u:
                    line(lm, *at(u), *at(u1))
                    line(lm, *at(u, True), *at(u1, True))
                if o:
                    for uu in (o["c0"], o["c1"]):
                        line(lm, *at(uu), *at(uu, True))
                    if o["k"] in ("fen", "baie"):
                        for k in (0.35, 0.65):
                            p0, p1 = P(ax + dx * o["c0"] + ix * k, az + dz * o["c0"] + iz * k), P(ax + dx * o["c1"] + ix * k, az + dz * o["c1"] + iz * k)
                            line(lo, *p0, *p1)
                    elif o["k"] == "porte":
                        hx, hz = ax + dx * o["c0"] + ix, az + dz * o["c0"] + iz           # gond côté intérieur
                        w = o["c1"] - o["c0"]
                        tip = P(hx - nx * w, hz - nz * w)
                        line(lo, *P(hx, hz), *tip)
                        a_side = math.degrees(math.atan2(-dz, dx)) % 360       # le battant balaie un quart de tour vers l'intérieur
                        a_in = math.degrees(math.atan2(nz, -nx)) % 360
                        a0, a1 = (a_side, a_in) if abs((a_in - a_side) % 360 - 90) < 1 else (a_in, a_side)
                        arc(lo, *P(hx, hz), w, a0, a1)
                    else:
                        line(lo, *at(o["c0"], True), *at(o["c1"]))
                        line(lo, *at(o["c0"]), *at(o["c1"], True))
                    mid = (o["c0"] + o["c1"]) / 2
                    tx, tz = ax + dx * mid - ix * 2.2, az + dz * mid - iz * 2.2
                    text("COTES", *P(tx, tz), 0.22, f"{OPEN_NAMES[o['k']]} {o['w']:.2f}", rot=_rot(dx, dz), center=True)
                    u = o["c1"]
            # cote de la longueur du côté, à l'extérieur
            if wl["inner"]:
                continue
            off = 1.2
            p0 = P(ax + nx * off, az + nz * off)
            p1 = P(bx + nx * off, bz + nz * off)
            line("COTES", *p0, *p1)
            for p, q in ((p0, (ax, az)), (p1, (bx, bz))):
                line("COTES", *p, *P(q[0] + nx * 0.3, q[1] + nz * 0.3))
            cx, cz = (ax + bx) / 2 + nx * (off + 0.45), (az + bz) / 2 + nz * (off + 0.45)
            text("COTES", *P(cx, cz), 0.32, f"{L:.2f} m", rot=_rot(dx, dz), center=True)
        for b in N["blocks"]:
            if b["f0"] <= f < b["f0"] + b["nf"]:
                text("CARTOUCHE", *P(b["x"] + b["w"] / 2, b["z"] + b["d"] / 2), 0.35,
                     f"{KIND_NAMES.get(b['kind'], 'Maison')} {b['w']:.2f} x {b['d']:.2f} m", center=True)
    # cartouche
    y0 = -N["D"] - 6
    text("CARTOUCHE", 0, y0, 0.55, f"{meta.get('project', 'Projet')} : programme de la maison (esquisse)")
    text("CARTOUCHE", 0, y0 - 1.0, 0.32, f"Fondarox, {time.strftime('%d/%m/%Y')} · unités : mètres · hauteur d'étage {fh:.2f} m · murs {T_WALL:.2f} m (forfait)")
    text("CARTOUCHE", 0, y0 - 1.8, 0.32, _ascii_safe(DISCLAIMER))

    out = io.StringIO()

    def w(code, val):
        out.write(f"{code:>3}\n{_fmt(val)}\n")
    w(0, "SECTION"); w(2, "HEADER")
    w(9, "$ACADVER"); w(1, "AC1009")
    w(9, "$DWGCODEPAGE"); w(3, "ANSI_1252")
    w(9, "$INSUNITS"); w(70, 6)
    w(9, "$EXTMIN"); w(10, -2.0); w(20, y0 - 3); w(30, 0.0)
    w(9, "$EXTMAX"); w(10, N["F"] * gap); w(20, 5.0); w(30, 0.0)
    w(0, "ENDSEC")
    w(0, "SECTION"); w(2, "TABLES")
    w(0, "TABLE"); w(2, "LTYPE"); w(70, 1)
    w(0, "LTYPE"); w(2, "CONTINUOUS"); w(70, 0); w(3, "Solid line"); w(72, 65); w(73, 0); w(40, 0.0)
    w(0, "ENDTAB")
    w(0, "TABLE"); w(2, "LAYER"); w(70, len(layers))
    for name, col in layers.items():
        w(0, "LAYER"); w(2, name); w(70, 0); w(62, col); w(6, "CONTINUOUS")
    w(0, "ENDTAB")
    w(0, "ENDSEC")
    w(0, "SECTION"); w(2, "ENTITIES")
    for kind, layer, tags in ents:
        w(0, kind); w(8, layer)
        for c, v in tags:
            w(c, v)
    w(0, "ENDSEC"); w(0, "EOF")
    return out.getvalue().encode("cp1252", "replace")


def _rot(dx, dz):
    a = math.degrees(math.atan2(-dz, dx))
    if a > 90 or a <= -90:
        a += 180
    return round(a % 360, 3)


def _fmt(v):
    if isinstance(v, float):
        return f"{v:.4f}"
    return str(v)


def _fold(s):
    """Textes du DXF sans accents : tous les logiciels de DAO les lisent alors sans souci d'encodage."""
    import unicodedata
    return unicodedata.normalize("NFKD", str(s).replace("œ", "oe").replace("²", "2").replace("·", "-")).encode("ascii", "ignore").decode()


def _ascii_safe(s):
    return s.replace("œ", "oe").replace("’", "'")


# ============================================================ IFC4 (STEP)
_B64 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"


def ifc_guid():
    n = uuid.uuid4().int
    out = [_B64[(n >> (6 * i)) & 63] for i in range(21)]
    out.append(_B64[(n >> 126) & 3])
    return "".join(reversed(out))


def _s(v):
    """Chaîne STEP : apostrophes doublées, accents en \\X2\\...\\X0\\."""
    r = []
    for ch in str(v):
        if ch == "'":
            r.append("''")
        elif ord(ch) < 32 or ord(ch) > 126 or ch == "\\":
            r.append("\\X2\\%04X\\X0\\" % ord(ch))
        else:
            r.append(ch)
    return "'" + "".join(r) + "'"


def _n(v):
    return f"{float(v):.4f}".rstrip("0")           # « 12. » est un réel STEP valide


def to_ifc(data, meta):
    N = normalize(data)
    fh = meta.get("fh") or 3.0
    E = []

    def add(txt):
        E.append(txt)
        return f"#{len(E)}"

    def pt3(x, y, z):
        return add(f"IFCCARTESIANPOINT(({_n(x)},{_n(y)},{_n(z)}))")

    def dir3(x, y, z):
        return add(f"IFCDIRECTION(({_n(x)},{_n(y)},{_n(z)}))")

    def ax3(p, zdir=None, xdir=None):
        return add(f"IFCAXIS2PLACEMENT3D({p},{zdir or '$'},{xdir or '$'})")

    def lp(rel, axis):
        return add(f"IFCLOCALPLACEMENT({rel or '$'},{axis})")

    person = add("IFCPERSON($,$,'Fondarox',$,$,$,$,$)")
    org = add("IFCORGANIZATION($,'Fondarox',$,$,$)")
    po = add(f"IFCPERSONANDORGANIZATION({person},{org},$)")
    appl = add(f"IFCAPPLICATION({org},'1.0','Fondarox','Fondarox')")
    oh = add(f"IFCOWNERHISTORY({po},{appl},$,.ADDED.,$,$,$,{int(time.time())})")
    units = [add("IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.)"), add("IFCSIUNIT(*,.AREAUNIT.,$,.SQUARE_METRE.)"),
             add("IFCSIUNIT(*,.VOLUMEUNIT.,$,.CUBIC_METRE.)"), add("IFCSIUNIT(*,.PLANEANGLEUNIT.,$,.RADIAN.)")]
    ua = add(f"IFCUNITASSIGNMENT(({','.join(units)}))")
    O = pt3(0, 0, 0)
    Z = dir3(0, 0, 1)
    X = dir3(1, 0, 0)
    world = ax3(O, Z, X)
    ctx = add(f"IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-05,{world},$)")
    body = add(f"IFCGEOMETRICREPRESENTATIONSUBCONTEXT('Body','Model',*,*,*,*,{ctx},$,.MODEL_VIEW.,$)")
    project = add(f"IFCPROJECT('{ifc_guid()}',{oh},{_s(meta.get('project', 'Projet'))},{_s('Esquisse Fondarox')},$,$,$,({ctx}),{ua})")
    site_p = lp(None, ax3(O))
    site = add(f"IFCSITE('{ifc_guid()}',{oh},'Terrain',$,$,{site_p},$,$,.ELEMENT.,$,$,$,$,$)")
    bld_p = lp(site_p, ax3(O))
    bld = add(f"IFCBUILDING('{ifc_guid()}',{oh},{_s(meta.get('project', 'Maison'))},{_s(DISCLAIMER)},$,{bld_p},$,$,.ELEMENT.,$,$,$)")
    add(f"IFCRELAGGREGATES('{ifc_guid()}',{oh},$,$,{project},({site}))")
    add(f"IFCRELAGGREGATES('{ifc_guid()}',{oh},$,$,{site},({bld}))")

    def extrude(profile_xy, w, d, height, z0=0.0):
        """Pavé : rectangle w × d centré en profile_xy dans le repère local, extrudé vers le haut depuis z0."""
        c2 = add(f"IFCCARTESIANPOINT(({_n(profile_xy[0])},{_n(profile_xy[1])}))")
        a2 = add(f"IFCAXIS2PLACEMENT2D({c2},$)")
        prof = add(f"IFCRECTANGLEPROFILEDEF(.AREA.,$,{a2},{_n(w)},{_n(d)})")
        solid = add(f"IFCEXTRUDEDAREASOLID({prof},{ax3(pt3(0, 0, z0))},{Z},{_n(height)})")
        shape = add(f"IFCSHAPEREPRESENTATION({body},'Body','SweptSolid',({solid}))")
        return add(f"IFCPRODUCTDEFINITIONSHAPE($,$,({shape}))")

    storeys = []
    for f in range(N["F"]):
        sp = lp(bld_p, ax3(pt3(0, 0, f * fh)))
        st = add(f"IFCBUILDINGSTOREY('{ifc_guid()}',{oh},{_s(level_name(f))},$,$,{sp},$,$,.ELEMENT.,{_n(f * fh)})")
        storeys.append(st)
        contained, spaces = [], []
        for wl in walls(N, f, fh):
            (ax, az), (bx, bz), (nx, nz), L = wl["a"], wl["b"], wl["n"], wl["L"]
            dx, dz = (bx - ax) / L, (bz - az) / L
            # repère IFC : X = x, Y = -z ; le mur part de a, son axe X local suit le côté
            ux, uy = dx, -dz
            inx, iny = -nx, nz                       # vers l'intérieur, en coordonnées IFC
            sgn = 1 if (-uy * inx + ux * iny) > 0 else -1     # axe Y local = Z × X local
            wp = lp(sp, ax3(pt3(ax, -az, 0), Z, dir3(ux, uy, 0)))
            wall = add(f"IFCWALL('{ifc_guid()}',{oh},{_s('Mur ' + SIDE_NAMES[wl['side']].lower())},$,$,{wp},"
                       f"{extrude((L / 2, sgn * T_WALL / 2), L, T_WALL, fh - SLAB)},$,.STANDARD.)")
            contained.append(wall)
            for o in wl["ops"]:
                w = o["c1"] - o["c0"]
                hgt = o["head"] - o["sill"]
                op_p = lp(wp, ax3(pt3(o["c0"], 0, o["sill"]), Z, X))
                opening = add(f"IFCOPENINGELEMENT('{ifc_guid()}',{oh},'Ouverture',$,$,{op_p},"
                              f"{extrude((w / 2, sgn * T_WALL / 2), w, T_WALL + 0.1, hgt)},$,.OPENING.)")
                add(f"IFCRELVOIDSELEMENT('{ifc_guid()}',{oh},$,$,{wall},{opening})")
                fp = lp(op_p, ax3(O))
                if o["k"] in ("porte", "garage"):
                    fill = add(f"IFCDOOR('{ifc_guid()}',{oh},{_s(OPEN_NAMES[o['k']])},$,{_s(OPEN_NAMES[o['k']])},{fp},$,$,"
                               f"{_n(hgt)},{_n(w)},.DOOR.,$,$)")
                else:
                    fill = add(f"IFCWINDOW('{ifc_guid()}',{oh},{_s(OPEN_NAMES[o['k']])},$,{_s(OPEN_NAMES[o['k']])},{fp},$,$,"
                               f"{_n(hgt)},{_n(w)},.WINDOW.,$,$)")
                add(f"IFCRELFILLSELEMENT('{ifc_guid()}',{oh},$,$,{opening},{fill})")
                contained.append(fill)
        for b in N["blocks"]:
            if not (b["f0"] <= f < b["f0"] + b["nf"]):
                continue
            bp = lp(sp, ax3(pt3(b["x"], -b["z"] - b["d"], 0)))
            on_lower = f == b["f0"] and f > 0 and any(o is not b and o["f0"] + o["nf"] == f and o["x"] <= b["x"] + 0.01 and o["x"] + o["w"] >= b["x"] + b["w"] - 0.01
                                                      and o["z"] <= b["z"] + 0.01 and o["z"] + o["d"] >= b["z"] + b["d"] - 0.01 for o in N["blocks"])
            slab = None if on_lower else add(f"IFCSLAB('{ifc_guid()}',{oh},'Dalle',$,$,{bp},{extrude((b['w'] / 2, b['d'] / 2), b['w'], b['d'], SLAB, -SLAB)},$,.FLOOR.)")
            if slab:
                contained.append(slab)        # sinon : le volume pose sur la toiture-terrasse du volume du dessous
            if f == b["f0"] + b["nf"] - 1:
                rp = lp(sp, ax3(pt3(b["x"], -b["z"] - b["d"], fh - SLAB)))
                roof_name = ROOF_NAMES.get(b["roof"], "toit") if f == N["F"] - 1 or not _covered(N, b) else "terrasse de l'étage"
                rslab = add(f"IFCSLAB('{ifc_guid()}',{oh},{_s('Toiture : ' + roof_name)},$,$,{rp},"
                            f"{extrude((b['w'] / 2, b['d'] / 2), b['w'], b['d'], SLAB)},$,.ROOF.)")
                contained.append(rslab)
            spc = add(f"IFCSPACE('{ifc_guid()}',{oh},{_s(KIND_NAMES.get(b['kind'], 'Maison'))},$,$,{bp},$,"
                      f"{_s(KIND_NAMES.get(b['kind'], 'Maison'))},.ELEMENT.,.INTERNAL.,$)")
            q = add(f"IFCQUANTITYAREA('NetFloorArea',$,$,{_n(round((b['w'] - 2 * T_WALL) * (b['d'] - 2 * T_WALL), 2))},$)")
            eq = add(f"IFCELEMENTQUANTITY('{ifc_guid()}',{oh},'Qto_SpaceBaseQuantities',$,$,({q}))")
            add(f"IFCRELDEFINESBYPROPERTIES('{ifc_guid()}',{oh},$,$,({spc}),{eq})")
            spaces.append(spc)
        if contained:
            add(f"IFCRELCONTAINEDINSPATIALSTRUCTURE('{ifc_guid()}',{oh},$,$,({','.join(contained)}),{st})")
        if spaces:
            add(f"IFCRELAGGREGATES('{ifc_guid()}',{oh},$,$,{st},({','.join(spaces)}))")
    add(f"IFCRELAGGREGATES('{ifc_guid()}',{oh},$,$,{bld},({','.join(storeys)}))")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    head = ("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('ViewDefinition [ReferenceView]'),'2;1');\n"
            f"FILE_NAME({_s(meta.get('filename', 'maquette.ifc'))},'{stamp}',('Fondarox'),('Fondarox'),'Fondarox','Fondarox','');\n"
            "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n")
    body_txt = "".join(f"#{i + 1}={e};\n" for i, e in enumerate(E))
    return (head + body_txt + "ENDSEC;\nEND-ISO-10303-21;\n").encode("ascii")


def _covered(N, b):
    top = b["f0"] + b["nf"]
    return any(o is not b and o["f0"] == top and o["x"] < b["x"] + b["w"] and o["x"] + o["w"] > b["x"]
               and o["z"] < b["z"] + b["d"] and o["z"] + o["d"] > b["z"] for o in N["blocks"])


# ============================================================ PDF « Programme de la maison »
def to_pdf(data, meta, goal_path=None, view_png=None):
    from reportlab.lib.colors import HexColor, white
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    N = normalize(data)
    fh = meta.get("fh") or 3.0
    PW, PH = landscape(A4)
    INK, MUTED, GOLD, LINE, DARK = HexColor("#121A16"), HexColor("#59625D"), HexColor("#9C7A3C"), HexColor("#DDD6C7"), HexColor("#0B2219")
    KCOL = {"fen": HexColor("#4D8FB8"), "porte": HexColor("#8A5A2E"), "baie": HexColor("#2E9CB8"), "garage": HexColor("#5D636D")}
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4))
    c.setTitle(f"{meta.get('project', 'Projet')} : programme de la maison")
    c.setAuthor("Fondarox")
    pages = 2 + N["F"]
    page = [0]

    def footer():
        page[0] += 1
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 7.5)
        c.drawString(36, 22, DISCLAIMER)
        c.drawRightString(PW - 36, 22, f"Fondarox · {meta.get('project', '')} · {time.strftime('%d/%m/%Y')} · page {page[0]}/{pages}")

    # ---- Page 1 : couverture et résumé
    c.setFillColor(DARK)
    c.rect(0, PH - 150, PW, 150, stroke=0, fill=1)
    c.setFillColor(HexColor("#E5CFA2"))
    c.setFont("Helvetica-Bold", 10)
    c.drawString(40, PH - 52, "PROGRAMME DE LA MAISON · ESQUISSE POUR L'ARCHITECTE")
    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 26)
    c.drawString(40, PH - 92, str(meta.get("project", "Projet"))[:60])
    c.setFont("Helvetica", 11)
    c.drawString(40, PH - 116, f"{meta.get('address') or ''}".strip()[:90])
    c.drawString(40, PH - 134, f"Dessiné dans l'atelier maquette de Fondarox, le {time.strftime('%d/%m/%Y')}")
    imgs = [i for i in (view_png, goal_path) if i]
    col_w = 320
    x_img = PW - 40 - col_w if imgs else PW - 40
    yi = PH - 172
    for im in imgs[:2]:
        try:
            ir = ImageReader(im)
            iw, ih = ir.getSize()
            w, h = col_w, col_w * ih / iw
            if h > 165:
                w, h = 165 * iw / ih, 165
            yi -= h
            c.drawImage(ir, x_img + (col_w - w) / 2, yi, w, h, mask="auto")
            c.setFillColor(MUTED)
            c.setFont("Helvetica", 8)
            c.drawString(x_img, yi - 11, "Maquette 3D de l'esquisse" if im is view_png else "Image du projet (rendu fourni par le client)")
            yi -= 26
        except Exception:
            continue
    x_img -= 24
    y = PH - 190
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(40, y, "En résumé")
    y -= 22
    area0 = sum(b["w"] * b["d"] for b in N["blocks"] if b["f0"] == 0)
    total = sum(b["w"] * b["d"] for f in range(N["F"]) for b in N["blocks"] if b["f0"] <= f < b["f0"] + b["nf"])
    rows = [("Emprise au sol", f"{area0:.0f} m²  ({N['W']:.2f} × {N['D']:.2f} m hors tout)"),
            ("Niveaux", f"{N['F']}  ({', '.join(level_name(f) for f in range(N['F']))})"),
            ("Surface de plancher brute", f"{total:.0f} m² (murs compris)"),
            ("Hauteur d'étage", f"{fh:.2f} m"),
            ("Volumes", ", ".join(f"{KIND_NAMES.get(b['kind'], 'Maison')} {b['w']:.1f} × {b['d']:.1f} m ({level_name(b['f0'])}"
                                  + (f" → {level_name(b['f0'] + b['nf'] - 1)}" if b['nf'] > 1 else "") + ")" for b in N["blocks"])),
            ("Ouvertures", ", ".join(f"{sum(1 for q in N['openings'] if q['k'] == k)} {OPEN_NAMES[k].lower()}(s)" for k in OPEN_NAMES
                                     if any(q["k"] == k for q in N["openings"])) or "aucune")]
    for lab, val in rows:
        c.setFont("Helvetica", 9.5)
        c.setFillColor(MUTED)
        c.drawString(40, y, lab)
        c.setFillColor(INK)
        y = _wrap(c, val, 190, y, x_img - 190, 12, "Helvetica-Bold", 10) - 8
    c.setFillColor(HexColor("#F6EEDD"))
    c.roundRect(40, 50, x_img - 40, 56, 8, stroke=0, fill=1)
    c.setFillColor(HexColor("#6E521F"))
    _wrap(c, DISCLAIMER + " Les cotes sont celles des volumes dessinés par le client ; elles restent à vérifier sur le terrain et sur le plan de l'architecte.",
          52, 90, x_img - 64, 12, "Helvetica", 9)
    footer()
    c.showPage()

    # ---- Une page par niveau
    for f in range(N["F"]):
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold", 18)
        c.drawString(40, PH - 50, level_name(f))
        c.setFont("Helvetica", 9.5)
        c.setFillColor(MUTED)
        c.drawString(40, PH - 66, "Plan coté vu de dessus · la rue (façade avant) est en bas · cotes en mètres")
        avail_w, avail_h = PW - 120, PH - 170
        sc = min(avail_w / (N["W"] + 5), avail_h / (N["D"] + 5))
        ox, oy = 60 + (avail_w - N["W"] * sc) / 2, 70 + (avail_h - N["D"] * sc) / 2 + N["D"] * sc

        def P(x, z):
            return ox + x * sc, oy - z * sc
        # volumes du niveau inférieur, en fantôme
        c.setDash(3, 2)
        c.setStrokeColor(HexColor("#AAB2AD"))
        c.setLineWidth(0.6)
        for b in N["blocks"]:
            if b["f0"] + b["nf"] == f:
                x0, y0 = P(b["x"], b["z"] + b["d"])
                c.rect(x0, y0, b["w"] * sc, b["d"] * sc, stroke=1, fill=0)
        c.setDash()
        for b in N["blocks"]:
            if b["f0"] <= f < b["f0"] + b["nf"]:
                x0, y0 = P(b["x"], b["z"] + b["d"])
                c.setFillColor(HexColor("#F3F0E8") if b["kind"] != "garage" else HexColor("#ECEDEF"))
                c.rect(x0, y0, b["w"] * sc, b["d"] * sc, stroke=0, fill=1)
                c.setFillColor(INK)
                c.setFont("Helvetica-Bold", 10)
                cx, cy = P(b["x"] + b["w"] / 2, b["z"] + b["d"] / 2)
                c.drawCentredString(cx, cy + 2, KIND_NAMES.get(b["kind"], "Maison"))
                c.setFont("Helvetica", 8.5)
                c.setFillColor(MUTED)
                c.drawCentredString(cx, cy - 10, f"{b['w']:.2f} × {b['d']:.2f} m · {b['w'] * b['d']:.0f} m²")
        for wl in walls(N, f, fh):
            (ax, az), (bx, bz), (nx, nz), L = wl["a"], wl["b"], wl["n"], wl["L"]
            dx, dz = (bx - ax) / L, (bz - az) / L
            ix, iz = -nx * T_WALL, -nz * T_WALL
            u = 0.0
            for o in wl["ops"] + [None]:
                u1 = o["c0"] if o else L
                if u1 > u:
                    _quad(c, [P(ax + dx * u, az + dz * u), P(ax + dx * u1, az + dz * u1), P(ax + dx * u1 + ix, az + dz * u1 + iz),
                              P(ax + dx * u + ix, az + dz * u + iz)], INK)
                if o:
                    _quad(c, [P(ax + dx * o["c0"], az + dz * o["c0"]), P(ax + dx * o["c1"], az + dz * o["c1"]),
                              P(ax + dx * o["c1"] + ix, az + dz * o["c1"] + iz), P(ax + dx * o["c0"] + ix, az + dz * o["c0"] + iz)], KCOL[o["k"]])
                    u = o["c1"]
            # cote extérieure
            if wl["inner"]:
                continue
            off = 0.9
            p0, p1 = P(ax + nx * off, az + nz * off), P(bx + nx * off, bz + nz * off)
            c.setStrokeColor(GOLD)
            c.setLineWidth(0.6)
            c.line(*p0, *p1)
            for p in (p0, p1):
                c.line(p[0] - 2.5, p[1] - 2.5, p[0] + 2.5, p[1] + 2.5)
            c.saveState()
            mx, my = P((ax + bx) / 2 + nx * (off + 0.35), (az + bz) / 2 + nz * (off + 0.35))
            c.translate(mx, my)
            c.rotate(_rot(dx, dz))
            c.setFillColor(GOLD)
            c.setFont("Helvetica-Bold", 8)
            c.drawCentredString(0, -3, f"{L:.2f}")
            c.restoreState()
        # légende et échelle
        lx = 40
        for k, lab in OPEN_NAMES.items():
            c.setFillColor(KCOL[k])
            c.rect(lx, 42, 14, 5, stroke=0, fill=1)
            c.setFillColor(INK)
            c.setFont("Helvetica", 8.5)
            c.drawString(lx + 19, 41, lab)
            lx += 30 + c.stringWidth(lab, "Helvetica", 8.5)
        bar = 5 * sc
        c.setFillColor(INK)
        c.rect(PW - 60 - bar, 42, bar, 4, stroke=0, fill=1)
        c.setFont("Helvetica", 8)
        c.drawRightString(PW - 60, 50, "5 m")
        footer()
        c.showPage()

    # ---- Tableau des ouvertures
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(40, PH - 50, "Ouvertures")
    heads = ["Niveau", "Volume", "Façade", "Type", "Largeur", "Hauteur", "Allège", "Depuis le coin"]
    xs = [40, 150, 250, 350, 470, 540, 610, 680]
    y = PH - 84
    c.setFont("Helvetica-Bold", 9)
    c.setFillColor(MUTED)
    for x, hd in zip(xs, heads):
        c.drawString(x, y, hd)
    c.setStrokeColor(LINE)
    c.line(40, y - 5, PW - 40, y - 5)
    y -= 20
    c.setFont("Helvetica", 9.5)
    n = 0
    for f in range(N["F"]):
        for wl in walls(N, f, fh):
            for o in wl["ops"]:
                if y < 50:
                    footer()
                    c.showPage()
                    y = PH - 60
                    c.setFont("Helvetica", 9.5)
                c.setFillColor(INK)
                vals = [level_name(f), KIND_NAMES.get(wl["block"]["kind"], "Maison"), SIDE_NAMES[wl["side"]], OPEN_NAMES[o["k"]],
                        f"{o['c1'] - o['c0']:.2f} m", f"{o['head'] - o['sill']:.2f} m", f"{o['sill']:.2f} m", f"{o['c0']:.2f} m"]
                for x, v in zip(xs, vals):
                    c.drawString(x, y, v)
                y -= 15
                n += 1
    if not n:
        c.setFillColor(MUTED)
        c.drawString(40, y, "Aucune ouverture dessinée.")
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 8.5)
    c.drawString(40, max(y - 14, 40), "« Depuis le coin » : distance au coin gauche de la façade, vue de l'extérieur. Hauteurs et allèges : valeurs types de l'esquisse.")
    footer()
    c.showPage()
    c.save()
    return buf.getvalue()


def _quad(c, pts, col):
    p = c.beginPath()
    p.moveTo(*pts[0])
    for q in pts[1:]:
        p.lineTo(*q)
    p.close()
    c.setFillColor(col)
    c.drawPath(p, stroke=0, fill=1)


def _wrap(c, text, x, y, width, lead, font, size):
    c.setFont(font, size)
    words, line = str(text).split(), ""
    for w in words:
        t = (line + " " + w).strip()
        if c.stringWidth(t, font, size) > width and line:
            c.drawString(x, y, line)
            y -= lead
            line = w
        else:
            line = t
    if line:
        c.drawString(x, y, line)
        y -= lead
    return y


def pdf_page_to_image(raw, page=0, max_side=2400):
    """Première page (ou la page demandée) d'un plan en PDF, en image pour le calque. None si impossible."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None
    from PIL import Image  # noqa: F401
    doc = pdfium.PdfDocument(raw)
    try:
        pg = doc[min(max(page, 0), len(doc) - 1)]
        w, h = pg.get_size()
        scale = min(max_side / max(w, h), 4.0)
        img = pg.render(scale=scale).to_pil().convert("RGB")
        return img
    finally:
        doc.close()
