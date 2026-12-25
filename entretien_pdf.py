"""Entretien routier : décompte et attachement en PDF, avec visas horodatés et code de vérification.

Le PDF reprend ce que demande un contrôle financier :
- page 1, le décompte : montant du marché, cumul certifié, décomptes précédents, montant de la période, retenue
  de garantie, remboursement de l'avance, pénalités de retard, net à payer en chiffres et en lettres, visas
  (établi par la PME, certifié par la mission de contrôle, validé par le gestionnaire, payé) ;
- pages suivantes, l'attachement : chaque intervention retenue (tronçon, PK, prix du bordereau, quantité
  certifiée, montant, date du contrôle, photos avant/après sur le tronçon) et le récapitulatif par prix.
Un QR code renvoie vers une page publique qui confirme que le document existe et donne son état actuel :
un PDF modifié ou inventé ne passe pas cette vérification.
"""
import hashlib
import hmac
import io
from datetime import datetime

M = E = None
_ = L = None

UNITS = ["zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix", "onze", "douze", "treize",
         "quatorze", "quinze", "seize"]
TENS = {20: "vingt", 30: "trente", 40: "quarante", 50: "cinquante", 60: "soixante"}


def _lt100(n):
    if n <= 16:
        return UNITS[n]
    if n < 20:
        return "dix-" + UNITS[n - 10]
    if n < 70:
        t, u = (n // 10) * 10, n % 10
        return TENS[t] + ("" if u == 0 else (" et un" if u == 1 else "-" + UNITS[u]))
    if n < 80:
        return "soixante" + (" et onze" if n == 71 else "-" + _lt100(n - 60))
    u = n - 80
    return "quatre-vingt" + ("s" if u == 0 else "-" + _lt100(u))


def _lt1000(n):
    c, r = divmod(n, 100)
    out = []
    if c:
        out.append(("cent" if c == 1 else UNITS[c] + " cent" + ("s" if r == 0 else "")))
    if r:
        out.append(_lt100(r))
    return " ".join(out)


def words_fr(n):
    """Montant en lettres (règles de 1990 sans traits d'union systématiques) : 1 250 000 → un million deux cent cinquante mille."""
    n = int(round(n))
    if n == 0:
        return "zéro"
    parts = []
    for value, one, many in ((10 ** 9, "un milliard", "milliards"), (10 ** 6, "un million", "millions")):
        q, n = divmod(n, value)
        if q:
            parts.append(one if q == 1 else _lt1000(q) + " " + many)     # « deux cents millions » : million est un nom
    q, n = divmod(n, 1000)
    if q:
        parts.append("mille" if q == 1 else _lt1000(q).replace("cents", "cent") + " mille")
    if n:
        parts.append(_lt1000(n))
    return " ".join(parts)


def token(dec):
    key = M.app.config["SECRET_KEY"]
    key = key.encode() if isinstance(key, str) else key
    msg = "decompte:%s:%s:%s:%s" % (dec["id"], dec["contract_id"], dec["num"], dec["net"])
    return hmac.new(key, msg.encode(), hashlib.sha256).hexdigest()[:20]


def _txt(s):
    """Texte sûr pour les polices standard du PDF (WinAnsi)."""
    s = M.I18N.render(s) if not isinstance(s, str) else s
    s = str(s).replace("\u202f", " ").replace("\u00a0", " ").replace("−", "-").replace("→", "-").replace("↳", "")
    return s.encode("cp1252", "replace").decode("cp1252")


def money(v):
    return _txt("{:,.0f}".format(v or 0).replace(",", " ")) + " FCFA"


def qty(v):
    v = float(v or 0)
    if v == int(v):
        return "{:,d}".format(int(v)).replace(",", " ")
    return ("%.2f" % v).rstrip("0").rstrip(".").replace(".", ",")


def gather(d, dec):
    c = d.execute("SELECT * FROM road_contracts WHERE id = ?", (dec["contract_id"],)).fetchone()
    p = d.execute("SELECT * FROM road_programs WHERE id = ?", (c["program_id"],)).fetchone()
    works = d.execute(
        "SELECT w.*, b.code, b.label, b.unit, b.price, s.name AS seg, s.road_code, u.name AS controller, "
        "(SELECT COUNT(*) FROM maint_photos WHERE work_id = w.id AND kind = 'avant' AND ok = 1) AS n_av, "
        "(SELECT COUNT(*) FROM maint_photos WHERE work_id = w.id AND kind = 'apres' AND ok = 1) AS n_ap "
        "FROM maint_works w JOIN maint_bq b ON b.id = w.bq_id JOIN road_segments s ON s.id = w.segment_id "
        "LEFT JOIN users u ON u.id = w.controlled_by WHERE w.decompte_id = ? ORDER BY s.road_code, w.pk_from, w.id",
        (dec["id"],)).fetchall()
    bq = d.execute("SELECT * FROM maint_bq WHERE contract_id = ? ORDER BY position, id", (c["id"],)).fetchall()
    cum = {}
    for w in d.execute("SELECT w.bq_id, w.qty FROM maint_works w JOIN maint_decomptes x ON x.id = w.decompte_id "
                       "WHERE w.contract_id = ? AND w.status = 'controle' AND x.num <= ?", (c["id"], dec["num"])):
        cum[w["bq_id"]] = cum.get(w["bq_id"], 0) + w["qty"]
    names = {}
    for col in ("created_by", "certified_by", "validated_by"):
        if dec[col]:
            r = d.execute("SELECT name FROM users WHERE id = ?", (dec[col],)).fetchone()
            names[col] = r["name"] if r else ""
    fg = E.contract_figures(d, c)
    return c, p, works, bq, cum, names, fg


def build(d, dec, verify_url):
    from reportlab.graphics.barcode import qr
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle)

    c, p, works, bq, cum, names, fg = gather(d, dec)
    ink, muted, line, soft, green = (colors.HexColor(x) for x in ("#16231C", "#6B6B63", "#D9D4C7", "#F4F1EA", "#1F5F3F"))
    st = {
        "h1": ParagraphStyle("h1", fontName="Helvetica-Bold", fontSize=15, leading=19, textColor=ink, spaceAfter=2),
        "h2": ParagraphStyle("h2", fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=ink, spaceBefore=8, spaceAfter=5),
        "b": ParagraphStyle("b", fontName="Helvetica", fontSize=9, leading=12, textColor=ink),
        "s": ParagraphStyle("s", fontName="Helvetica", fontSize=7.6, leading=10, textColor=muted),
        "r": ParagraphStyle("r", fontName="Helvetica", fontSize=9, leading=12, textColor=ink, alignment=TA_RIGHT),
        "cell": ParagraphStyle("cell", fontName="Helvetica", fontSize=7.6, leading=9.4, textColor=ink),
    }
    P = lambda t, k="b": Paragraph(_txt(t), st[k])
    buf = io.BytesIO()
    kind = dec["kind"] or "situation"
    title = {"final": _("Décompte général et définitif"), "liberation": _("Libération de la retenue de garantie"),
             "regie": _("État des dépenses n° %(n)s", n=dec["num"])}.get(kind, "%s %s" % (_("Décompte n°"), dec["num"])) + " - " + c["ref"]
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=18 * mm,
                            title=_txt(title), author="Fondarox", subject=_txt(p["name"]))
    fp = hashlib.sha256(("%s|%s|%s|%s|%s" % (dec["id"], dec["net"], dec["gross"], dec["created_at"],
                                             ",".join(str(w["id"]) for w in works))).encode()).hexdigest()[:16].upper()

    def foot(canv, _doc):
        canv.saveState()
        canv.setFont("Helvetica", 7)
        canv.setFillColor(muted)
        canv.drawString(16 * mm, 10 * mm, _txt("%s · %s · %s %s" % (c["ref"], title, _("empreinte"), fp)))
        canv.drawRightString(A4[0] - 16 * mm, 10 * mm, _txt(_("Page %(n)s", n=canv.getPageNumber())))
        canv.restoreState()

    out = []
    # en-tête : titre, marché, QR de vérification
    q = qr.QrCodeWidget(verify_url)
    b = q.getBounds()
    w_, h_ = b[2] - b[0], b[3] - b[1]
    qd = Drawing(26 * mm, 26 * mm, transform=[26 * mm / w_, 0, 0, 26 * mm / h_, 0, 0])
    qd.add(q)
    head = [[[P(p["funder"] or p["name"], "s"), P(title, "h1"),
              P("%s · %s" % (c["name"], M.I18N.render(E.KINDS.get(c["kind"], c["kind"]))), "b"),
              P(_("Situation arrêtée au %(d)s", d=M.format_d(dec["period_end"])), "s")],
             [qd, P(_("Vérifier ce document"), "s")]]]
    t = Table(head, colWidths=[150 * mm, 28 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (1, 0), (1, 0), "CENTER")]))
    out += [t, Spacer(1, 4 * mm)]

    info = [[P(_("Programme"), "s"), P(p["name"]), P(_("Titulaire (PME)"), "s"), P(c["pme"] or "-")],
            [P(_("Marché"), "s"), P(c["ref"]), P(_("Mission de contrôle"), "s"), P(c["control"] or "-")],
            [P(_("Ordre de service"), "s"), P(M.format_d(c["os_date"]) if c["os_date"] else "-"),
             P(_("Délai"), "s"), P(_("%(n)s jours", n=c["duration_days"]) if c["duration_days"] else "-")]]
    t = Table(info, colWidths=[30 * mm, 59 * mm, 32 * mm, 57 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), soft), ("BOX", (0, 0), (-1, -1), 0.5, line),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    out += [t, Spacer(1, 3 * mm), P(_("Décompte"), "h2")]

    late = fg["late_days"]
    amt_lbl = _("Montant du marché") + (" " + _("(avenants compris : %(v)s)", v=("+" if fg["av_delta"] > 0 else "") + money(fg["av_delta"])) if fg.get("av_delta") else "")
    if kind == "liberation":
        rows = [[P(amt_lbl), P(money(fg["amount"]), "r")],
                [P(_("Réception provisoire le %(a)s, réception définitive le %(b)s", a=M.format_d(c["rp_date"]) if c["rp_date"] else "-",
                     b=M.format_d(c["rd_date"]) if c["rd_date"] else "-")), P("", "r")],
                [P(_("Retenues de garantie cumulées sur les décomptes")), P(money(fg["held"]), "r")],
                [P("<b>%s</b>" % _txt(_("Retenue libérée au titulaire"))), P("<b>%s</b>" % money(dec["release"]), "r")]]
    else:
        rows = [[P(amt_lbl), P(money(fg["amount"]), "r")],
                [P(_("Cumul des travaux certifiés à ce jour")), P(money(dec["cumul"]), "r")],
                [P(_("À déduire : décomptes précédents")), P("- " + money(dec["previous"]), "r")],
                [P("<b>%s</b>" % _txt(_("Montant des travaux de la période"))), P("<b>%s</b>" % money(dec["gross"]), "r")]]
        if dec["revision_amount"]:
            rows.append([P(_("Révision des prix : K = %(k)s (indice %(i)s, base %(b)s)", k=dec["revision_k"], i=qty(dec["revision_index"]), b=qty(c["rev_index0"]))),
                         P(("+ " if dec["revision_amount"] > 0 else "- ") + money(abs(dec["revision_amount"])), "r")])
        if kind != "regie":
            rows += [[P(_("Retenue de garantie (%(p)s %%)", p=qty(c["retention_pct"]))), P("- " + money(dec["retention"]), "r")],
                     [P(_("Remboursement de l'avance de démarrage (%(p)s %% du marché)", p=qty(c["advance_pct"])) +
                        (" - " + _("solde de l'avance") if kind == "final" else "")), P("- " + money(dec["advance"]), "r")],
                     [P(_("Pénalités de retard (%(p)s ‰ du marché par jour, 10 %% au plus)", p=qty(c["penalty_permil"]))
                        + (" - " + _("%(d)s jours de retard", d=late) if dec["penalties"] else "")), P("- " + money(dec["penalties"]), "r")]]
            if "sla_amount" in dec.keys() and dec["sla_amount"]:
                rows.append([P(_("Retenue pour urgences hors délai (%(k)s urgence(s), %(v)s FCFA par jour de retard)", k=dec["sla_count"] or 0,
                                 v=money(c["sla_penalty"] or 0))), P("- " + money(dec["sla_amount"]), "r")])
        if fg.get("susp_days"):
            rows.append([P(_("Délai suspendu par ordres de service : %(d)s jours (sans pénalité)", d=fg["susp_days"]), "s"), P("", "r")])
    t = Table(rows + [[P("<b>%s</b>" % _txt(_("NET À PAYER"))), P("<b>%s</b>" % money(dec["net"]), "r")]], colWidths=[128 * mm, 50 * mm])
    t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -2), 0.4, line), ("BACKGROUND", (0, -1), (-1, -1), soft),
                           ("BOX", (0, -1), (-1, -1), 0.8, ink), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    out += [t, Spacer(1, 2 * mm),
            P(_("Arrêté le présent décompte à la somme de %(w)s francs CFA (%(n)s).", w=words_fr(dec["net"]), n=money(dec["net"]))),
            Spacer(1, 2 * mm),
            P(_("Avancement physique du marché : %(p)s %% · %(k)s intervention(s) retenue(s) dans ce décompte, toutes certifiées "
                "sur place par la mission de contrôle, avec photos géolocalisées sur le tronçon.", p=int(round(fg["phys"])), k=len(works)), "s")]

    # visas
    def visa(label, who, when, org):
        ok = bool(when)
        return [P("<b>%s</b>" % _txt(label)), P(org or "-", "s"),
                P(("%s<br/>%s" % (_txt(who or ""), _txt(_("le %(d)s", d=M.format_dt(when))))) if ok else _txt(_("En attente")),
                  "b" if ok else "s")]
    vis = [visa(_("Établi par le titulaire"), names.get("created_by"), dec["created_at"], c["pme"]),
           visa(_("Certifié par la mission de contrôle"), names.get("certified_by"), dec["certified_at"], c["control"]),
           visa(_("Validé par le gestionnaire"), names.get("validated_by"), dec["validated_at"], p["funder"]),
           visa(_("Payé"), dec["paid_ref"] and _("virement %(r)s", r=dec["paid_ref"]), dec["paid_at"], p["funder"])]
    t = Table([list(x) for x in zip(*vis)], colWidths=[44.5 * mm] * 4)
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, line), ("INNERGRID", (0, 0), (-1, -1), 0.4, line),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                           ("BACKGROUND", (0, 0), (-1, 0), soft)]))
    out += [P(_("Visas"), "h2"), t, Spacer(1, 2 * mm),
            P(_("Chaque visa est donné dans Fondarox par la personne nommée, connectée à son compte, et horodaté. "
                "Scannez le QR code pour vérifier que ce décompte existe et voir son état actuel."), "s")]

    if fg.get("parties"):
        sp = EM.split(d, dec["id"], c)
        if sp:
            t = Table([[P("<b>%s</b>" % _txt(_("Entreprise")), "cell"), P("<b>%s</b>" % _txt(_("Rôle")), "cell"), P("<b>%s</b>" % _txt(_("Travaux de la période")), "cell")]] +
                      [[P(x["who"], "cell"), P(EM.T()["PARTY"].get(x["kind"], ""), "cell"), P(money(x["amount"]), "cell")] for x in sp],
                      colWidths=[80 * mm, 50 * mm, 48 * mm])
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), soft), ("LINEBELOW", (0, 0), (-1, -1), 0.3, line)]))
            out += [P(_("Répartition entre les entreprises du marché"), "h2"), t]
    if kind == "liberation":
        doc.build(out, onFirstPage=foot, onLaterPages=foot)
        return buf.getvalue()
    # attachement
    out += [PageBreak(), P(_("Attachement des travaux - décompte n° %(n)s", n=dec["num"]), "h1"),
            P(_("Quantités certifiées sur place par la mission de contrôle, intervention par intervention."), "s"), Spacer(1, 3 * mm)]
    hdr = [P("<b>%s</b>" % _txt(x), "cell") for x in (_("Tronçon"), _("PK"), _("Prix du bordereau"), _("Qté"), _("P.U."),
                                                        _("Montant"), _("Contrôle"), _("Photos"))]
    data = [hdr]
    tot = 0
    for w in works:
        amt = w["qty"] * w["price"]
        tot += amt
        pk = ("%s - %s" % (E.pkf(w["pk_from"]), E.pkf(w["pk_to"]))) if w["pk_from"] is not None and w["pk_to"] is not None else "-"
        data.append([P("%s %s" % (w["road_code"] or "", w["seg"]), "cell"), P(pk, "cell"),
                     P("%s %s" % (w["code"] or "", w["label"]), "cell"), P("%s %s" % (qty(w["qty"]), w["unit"]), "cell"),
                     P(money(w["price"]).replace(" FCFA", ""), "cell"), P(money(amt).replace(" FCFA", ""), "cell"),
                     P("%s<br/>%s" % (_txt(M.format_d(w["controlled_at"]) if w["controlled_at"] else "-"), _txt(w["controller"] or "")), "cell"),
                     P(_("%(a)s av. / %(b)s ap.", a=w["n_av"], b=w["n_ap"]), "cell")])
    data.append([P("<b>%s</b>" % _txt(_("Total de la période")), "cell"), "", "", "", "", P("<b>%s</b>" % money(tot).replace(" FCFA", ""), "cell"), "", ""])
    t = Table(data, colWidths=[27 * mm, 17 * mm, 36 * mm, 15 * mm, 19 * mm, 23 * mm, 26 * mm, 15 * mm], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), soft), ("LINEBELOW", (0, 0), (-1, -1), 0.3, line),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("SPAN", (0, -1), (4, -1)), ("BACKGROUND", (0, -1), (-1, -1), soft),
                           ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    out += [t, Spacer(1, 5 * mm)]

    rec = [[P("<b>%s</b>" % _txt(x), "cell") for x in (_("Prix"), _("Unité"), _("Prévu au marché"), _("Cumul certifié"), _("%"), _("Montant cumulé"))]]
    for b in bq:
        q_ = cum.get(b["id"], 0)
        if not q_ and not b["qty"]:
            continue
        rec.append([P("%s %s" % (b["code"] or "", b["label"]), "cell"), P(b["unit"], "cell"), P(qty(b["qty"]), "cell"), P(qty(q_), "cell"),
                    P(("%d %%" % round(100 * q_ / b["qty"])) if b["qty"] else "-", "cell"), P(money(q_ * b["price"]).replace(" FCFA", ""), "cell")])
    t = Table(rec, colWidths=[70 * mm, 16 * mm, 24 * mm, 24 * mm, 14 * mm, 30 * mm], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), soft), ("LINEBELOW", (0, 0), (-1, -1), 0.3, line),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    out += [KeepTogether([P(_("Récapitulatif par prix du bordereau (cumul jusqu'à ce décompte)"), "h2"), t])]
    doc.build(out, onFirstPage=foot, onLaterPages=foot)
    return buf.getvalue()


def pdf_view(dec_id):
    d = M.get_db()
    dec = d.execute("SELECT * FROM maint_decomptes WHERE id = ?", (dec_id,)).fetchone()
    if not dec:
        M.abort(404)
    c = d.execute("SELECT * FROM road_contracts WHERE id = ?", (dec["contract_id"],)).fetchone()
    role, cs = E.access(c["program_id"], c["id"])
    if cs is not None and c["id"] not in cs:
        M.abort(404)
    url = M.url_for("road_verify", dec_id=dec["id"], tok=token(dec), _external=True)
    data = build(d, dec, url)
    resp = M.Response(data, mimetype="application/pdf")
    resp.headers["Content-Disposition"] = 'inline; filename="decompte-%s-n%s.pdf"' % (
        "".join(ch for ch in c["ref"] if ch.isalnum() or ch in "-_"), dec["num"])
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


def verify_view(dec_id, tok):
    """Page publique : le document existe-t-il, et dans quel état est-il ? Rien d'autre (pas de détail des travaux)."""
    d = M.get_db()
    dec = d.execute("SELECT * FROM maint_decomptes WHERE id = ?", (dec_id,)).fetchone()
    good = bool(dec) and hmac.compare_digest(token(dec), tok)
    c = d.execute("SELECT ref, pme FROM road_contracts WHERE id = ?", (dec["contract_id"],)).fetchone() if good else None
    return M.render_template("reseau_verify.html", good=good, dec=dec if good else None, c=c,
                             DEC_STATUS=M.tr(E.DEC_STATUS)), (200 if good else 404)


EM = None


def init(module, entretien):
    global M, E, _, L, EM
    import entretien_marche as EM_
    EM = EM_
    M, E = module, entretien
    _, L = M._, M.L
    M.app.add_url_rule("/reseau/decomptes/<int:dec_id>.pdf", "road_decompte_pdf", M.login_required(pdf_view))
    M.app.add_url_rule("/verifier/decompte/<int:dec_id>/<tok>", "road_verify", verify_view)
