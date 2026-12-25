"""Entretien routier : la vie complète d'un marché, comme la gère un maître d'ouvrage routier.

- Ordres de service d'arrêt et de reprise : le délai est suspendu (saison des pluies, intempéries, accès impossible),
  les pénalités ne courent pas, la PME ne peut pas déclarer de travaux pendant l'arrêt.
- Avenants : modification du montant, du délai, nouveaux prix au bordereau. Projet par le gestionnaire, signé par la
  PME titulaire, approuvé par le gestionnaire ; seuls les avenants approuvés comptent. Alerte au-delà de 20 % du montant initial.
- Réception provisoire (avec ou sans réserves), levée des réserves photographiée par la PME et confirmée par le contrôle,
  période de garantie, réception définitive.
- Décomptes : situations mensuelles, décompte général et définitif (solde de l'avance, pénalités définitives),
  libération de la retenue de garantie après la réception définitive.
- Révision des prix : coefficient K = a + (1 − a) × In / I0, appliqué au montant de chaque décompte.
- Groupement et sous-traitance : cotraitants et sous-traitants déclarés au marché ; chacun déclare ses interventions,
  le décompte montre la part de chacun. Le sous-traitant ne prépare pas de décompte.
- Travaux en régie : l'équipe de l'administration déclare ses travaux ; pas de retenue, d'avance ni de pénalité,
  le « décompte » devient un état des dépenses.
- Notifications à chaque étape (dans l'application, et par e-mail, SMS ou WhatsApp pour ce qui attend une décision).
"""
import json
from datetime import date, datetime, timedelta

from flask import g, request

M = E = None
_ = L = None
BASE = {}

AVENANT_ALERT = 0.20      # au-delà de 20 % du montant initial, les avenants cumulés sont signalés
GUARANTEE_MONTHS = 12

SCHEMA = """
CREATE TABLE IF NOT EXISTS maint_avenants (
    id INTEGER PRIMARY KEY AUTOINCREMENT, contract_id INTEGER NOT NULL REFERENCES road_contracts(id) ON DELETE CASCADE,
    num INTEGER NOT NULL, object TEXT NOT NULL, amount_delta INTEGER NOT NULL DEFAULT 0, days_delta INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'projet', created_by INTEGER, created_at TEXT NOT NULL,
    signed_by INTEGER, signed_at TEXT, approved_by INTEGER, approved_at TEXT);
CREATE TABLE IF NOT EXISTS maint_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, contract_id INTEGER NOT NULL REFERENCES road_contracts(id) ON DELETE CASCADE,
    kind TEXT NOT NULL, day TEXT NOT NULL, reason TEXT, created_by INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS maint_parties (
    id INTEGER PRIMARY KEY AUTOINCREMENT, contract_id INTEGER NOT NULL REFERENCES road_contracts(id) ON DELETE CASCADE,
    kind TEXT NOT NULL, name TEXT NOT NULL, email TEXT, share_pct REAL, scope TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS maint_reserves (
    id INTEGER PRIMARY KEY AUTOINCREMENT, contract_id INTEGER NOT NULL REFERENCES road_contracts(id) ON DELETE CASCADE,
    segment_id INTEGER REFERENCES road_segments(id) ON DELETE SET NULL, text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'ouverte',
    done_by INTEGER, done_at TEXT, done_note TEXT, photo_id INTEGER, lifted_by INTEGER, lifted_at TEXT, lift_note TEXT,
    created_by INTEGER, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS maint_orders_c ON maint_orders(contract_id, day);
CREATE INDEX IF NOT EXISTS maint_avenants_c ON maint_avenants(contract_id);
"""


def T():
    return {
        "AV_STATUS": {"projet": _("À signer par la PME"), "signe": _("Signé, à approuver"), "approuve": _("Approuvé"), "annule": _("Annulé")},
        "OS": {"arret": _("Ordre d'arrêt"), "reprise": _("Ordre de reprise")},
        "PARTY": {"mandataire": _("Mandataire du groupement"), "cotraitant": _("Cotraitant"), "soustraitant": _("Sous-traitant")},
        "RES": {"ouverte": _("À lever"), "faite": _("Levée déclarée, à confirmer"), "levee": _("Levée")},
        "DEC_KIND": {"situation": _("Situation"), "final": _("Décompte général et définitif"), "liberation": _("Libération de la retenue"),
                     "regie": _("État des dépenses")},
    }


def iso(dt):
    return dt.isoformat() if dt else None


def parse_day(v, default=None):
    try:
        return date.fromisoformat((v or "")[:10])
    except ValueError:
        return default


def add_months(d0, n):
    y, m = divmod(d0.month - 1 + n, 12)
    y += d0.year
    m += 1
    import calendar
    return date(y, m, min(d0.day, calendar.monthrange(y, m)[1]))


# --------------------------------------------------------------------------
# Chiffres du marché, avenants, arrêts, réception compris
# --------------------------------------------------------------------------
def suspension(orders, until=None):
    """(jours suspendus, date de l'arrêt en cours ou None)."""
    until = until or date.today()
    days, since = 0, None
    for o in orders:
        day = parse_day(o["day"])
        if day is None:
            continue
        if o["kind"] == "arret" and since is None:
            since = day
        elif o["kind"] == "reprise" and since is not None:
            days += max(0, (min(day, until) - since).days)
            since = None
    if since is not None:
        days += max(0, (until - since).days)
    return days, since


def figures(d, c):
    fg = BASE["figures"](d, c)
    avs = d.execute("SELECT * FROM maint_avenants WHERE contract_id = ? ORDER BY num", (c["id"],)).fetchall()
    ok = [a for a in avs if a["status"] == "approuve"]
    hidden = {a["id"] for a in avs if a["status"] != "approuve"}
    bq = [b for b in fg["bq"] if not b["avenant_id"] or b["avenant_id"] not in hidden]
    amount0 = c["amount"] or 0
    amount = amount0 + sum(a["amount_delta"] for a in ok)
    days = (c["duration_days"] or 0) + sum(a["days_delta"] for a in ok) if c["duration_days"] else None
    orders = d.execute("SELECT * FROM maint_orders WHERE contract_id = ? ORDER BY day, id", (c["id"],)).fetchall()
    rp = parse_day(c["rp_date"])
    ref_day = rp or date.today()
    susp, since = suspension(orders, ref_day)
    planned = sum(b["qty"] * b["price"] for b in bq) or amount or 1
    end, late, elapsed = None, 0, None
    os_ = parse_day(c["os_date"])
    if os_ and days:
        end = os_ + timedelta(days=days + susp)
        if ref_day > end and (rp or fg["certified"] < planned * 0.98) and not c["rd_date"]:
            late = (ref_day - end).days
        elapsed = max(0.0, min(1.0, ((ref_day - os_).days - susp) / days))
    if c["kind"] == "regie":
        late = 0
    reserves = d.execute("SELECT r.*, s.name AS seg_name, s.road_code FROM maint_reserves r LEFT JOIN road_segments s ON s.id = r.segment_id "
                         "WHERE r.contract_id = ? ORDER BY r.id", (c["id"],)).fetchall()
    parties = d.execute("SELECT * FROM maint_parties WHERE contract_id = ? ORDER BY kind = 'soustraitant', id", (c["id"],)).fetchall()
    decs = fg["decs"]
    held = sum(x["retention"] for x in decs if (x["kind"] or "situation") in ("situation", "final"))
    released = sum(x["net"] for x in decs if x["kind"] == "liberation")
    rd_due = add_months(rp, c["guarantee_months"] or GUARANTEE_MONTHS) if rp else None
    open_res = [r for r in reserves if r["status"] != "levee"]
    final = next((x for x in decs if x["kind"] == "final"), None)
    lib = next((x for x in decs if x["kind"] == "liberation"), None)
    pending = any(x["status"] == "prepare" for x in decs)
    fg.update({
        "bq": bq, "planned": planned, "phys": min(100.0, 100 * fg["certified"] / planned),
        "fin": min(100.0, 100 * fg["paid"] / (amount or planned)),
        "amount0": amount0, "amount": amount, "av_delta": amount - amount0, "av_pct": (amount - amount0) / amount0 * 100 if amount0 else 0,
        "days0": c["duration_days"], "days": days, "avenants": avs, "av_alert": amount0 and abs(amount - amount0) > amount0 * AVENANT_ALERT,
        "orders": orders, "susp_days": susp, "suspended": since is not None and not rp, "susp_since": since,
        "end": end, "late_days": late, "elapsed": None if elapsed is None else round(elapsed * 100),
        "reserves": reserves, "open_res": open_res, "parties": parties, "held": held, "released": released,
        "rp": rp, "rd": parse_day(c["rd_date"]), "rd_due": rd_due, "final": final, "lib": lib, "pending": pending,
        "regie": c["kind"] == "regie",
    })
    fg["can_work"] = not c["closed"] and not fg["rd"] and not fg["suspended"] and not final and (not rp or bool(open_res))
    fg["can_rp"] = not rp and not c["closed"]
    fg["can_rd"] = bool(rp) and not fg["rd"] and not open_res
    fg["can_final"] = bool(rp) and not final and not pending
    fg["can_lib"] = bool(fg["rd"]) and bool(final) and final["status"] == "paye" and not lib and held > 0 and not pending
    return fg


def revision_k(c, index):
    if not c["revision"] or not index or not c["rev_index0"]:
        return None
    a = c["rev_fixed"] if c["rev_fixed"] is not None else 0.15
    return round(a + (1 - a) * index / c["rev_index0"], 4)


def next_dec(d, c, fg=None, kind="situation", index=None, sla_apply=True):
    fg = fg or figures(d, c)
    decs = fg["decs"]
    regie = fg.get("regie", c["kind"] == "regie")
    if kind == "liberation":
        rel = max(0, fg.get("held", 0) - fg.get("released", 0))
        return {"kind": kind, "cumul": int(round(fg["certified"])), "previous": sum(x["gross"] for x in decs), "gross": 0, "retention": 0,
                "advance": 0, "penalties": 0, "rev_k": None, "rev_index": None, "rev": 0, "release": rel, "net": rel,
                "sla": 0, "sla_items": [], "sla_due": 0}
    cumul = int(round(fg["certified"]))
    previous = sum(x["gross"] for x in decs)
    gross = max(0, cumul - previous)
    amount = fg.get("amount", c["amount"] or 0)
    ret = 0 if regie else int(round(gross * (c["retention_pct"] or 0) / 100))
    adv_total = 0 if regie else int(round(amount * (c["advance_pct"] or 0) / 100))
    adv_done = sum(x["advance"] for x in decs)
    if kind == "final":
        advance = max(0, adv_total - adv_done)          # le solde de l'avance est repris au décompte final
    else:
        advance = min(max(0, adv_total - adv_done), int(round(gross * (c["advance_pct"] or 0) / 100 * 2)))
    pen_done = sum(x["penalties"] for x in decs)
    cap = int(amount * E.PENALTY_CAP)
    pen = 0 if regie else int(round(amount * (c["penalty_permil"] or 0) / 1000 * fg["late_days"]))
    penalties = max(0, min(cap - pen_done, pen - pen_done))
    k = revision_k(c, index)
    rev = int(round(gross * (k - 1))) if k else 0
    items = sla_due(d, c)
    due = sum(x["amount"] for x in items)
    sla_done = sum((x["sla_amount"] if "sla_amount" in x.keys() else 0) or 0 for x in decs)
    room = max(0, cap - pen_done - penalties - sla_done)          # pénalités de retard et retenues d'urgence partagent le plafond de 10 %
    room = min(room, max(0, gross + rev - ret - advance - penalties))
    sla_amt = min(due, room) if sla_apply else 0
    return {"kind": kind, "cumul": cumul, "previous": previous, "gross": gross, "retention": ret, "advance": advance, "penalties": penalties,
            "rev_k": k, "rev_index": index if k else None, "rev": rev, "release": 0,
            "sla": sla_amt, "sla_items": items, "sla_due": due,
            "net": max(0, gross + rev - ret - advance - penalties - sla_amt)}


def next_dec_compat(d, c, fg=None):
    return next_dec(d, c, fg)


# --------------------------------------------------------------------------
# Notifications
# --------------------------------------------------------------------------
def people(d, c, roles):
    ids = set()
    if "gestionnaire" in roles:
        p = d.execute("SELECT owner_id FROM road_programs WHERE id = ?", (c["program_id"],)).fetchone()
        if p and p["owner_id"]:
            ids.add(p["owner_id"])
    q = ("SELECT user_id FROM road_members WHERE program_id = ? AND user_id IS NOT NULL AND role IN (%s) "
         "AND (contract_id IS NULL OR contract_id = ?)" % ",".join("?" * len(roles)))
    ids |= {r[0] for r in d.execute(q, (c["program_id"], *roles, c["id"]))}
    return ids - {(M.current_user() or {"id": None})["id"]}


def tell(d, c, roles, title, body, anchor="", important=False, extra=()):
    ids = people(d, c, roles) | set(x for x in extra if x)
    me = M.current_user()
    if me:
        ids.discard(me["id"])
    if ids:
        M.notify(None, ids, title, body, url_for("road_contract", contract_id=c["id"]) + anchor, important=important, db=d)


def url_for(*a, **k):
    return M.url_for(*a, **k)


# --------------------------------------------------------------------------
# Actions sur le marché
# --------------------------------------------------------------------------
MINE = {"os_arret", "os_reprise", "av_new", "av_sign", "av_approve", "av_cancel", "rp", "res_add", "res_done", "res_lift", "res_reopen",
        "rd", "party_add", "party_del", "settings", "decompte"}


def post(d, p, c, role):
    f = M.request.form
    a = f.get("action")
    if a in MINE:
        return life_post(d, p, c, role, a)
    me = M.current_user()
    if a == "work":
        fg = figures(d, c)
        back = M.redirect(url_for("road_contract", contract_id=c["id"]) + "#interventions")
        if fg["suspended"]:
            M.flash(_("Le marché est arrêté depuis le %(d)s (ordre d'arrêt) : aucune intervention ne peut être déclarée avant l'ordre de reprise.",
                      d=M.format_d(iso(fg["susp_since"]))), "error")
            return back
        if not fg["can_work"]:
            M.flash(_("Le marché est réceptionné : seules les levées de réserves restent possibles.") if fg["rp"] else
                    _("Le marché est clos."), "error")
            return back
        last = d.execute("SELECT COALESCE(MAX(id), 0) FROM maint_works").fetchone()[0]
        resp = BASE["post"](d, p, c, "pme" if role == "soustraitant" else role)
        new = d.execute("SELECT * FROM maint_works WHERE id > ? AND contract_id = ? AND created_by = ?", (last, c["id"], me["id"])).fetchall()
        if new:
            party = d.execute("SELECT id FROM maint_parties WHERE contract_id = ? AND lower(email) = ?", (c["id"], me["email"].lower())).fetchone()
            if party:
                d.execute("UPDATE maint_works SET party_id = ? WHERE id = ?", (party["id"], new[-1]["id"]))
            tell(d, c, ("controle",), L("Intervention à contrôler"),
                 L("%(r)s : nouvelle intervention déclarée par %(w)s, à vérifier sur place.", r=c["ref"], w=me["name"]), "#interventions")
            d.commit()
        return resp
    if a in ("certify", "reject"):
        wid = M.to_int(f.get("work_id"))
        resp = BASE["post"](d, p, c, role)
        w = d.execute("SELECT * FROM maint_works WHERE id = ?", (wid,)).fetchone()
        if w and w["status"] in ("controle", "rejete") and w["controlled_by"] == me["id"]:
            if w["status"] == "rejete":
                tell(d, c, ("pme",), L("Intervention rejetée"), L("%(r)s : une intervention a été rejetée par le contrôle : %(n)s", r=c["ref"], n=w["control_note"] or ""),
                     "#interventions", important=True, extra=(w["created_by"],))
            else:
                tell(d, c, (), L("Intervention certifiée"), L("%(r)s : votre intervention est certifiée.", r=c["ref"]), "#interventions", extra=(w["created_by"],))
            d.commit()
        return resp
    if a in ("dec_certify", "dec_validate", "dec_pay", "dec_reject"):
        did = M.to_int(f.get("dec_id"))
        before = d.execute("SELECT * FROM maint_decomptes WHERE id = ?", (did,)).fetchone()
        resp = BASE["post"](d, p, c, role)
        after = d.execute("SELECT * FROM maint_decomptes WHERE id = ?", (did,)).fetchone()
        if before and after is None:
            d.execute("UPDATE maint_incidents SET sla_dec_id = NULL WHERE sla_dec_id = ?", (before["id"],)); d.commit()
        if before and (after is None or after["status"] != before["status"]):
            n = before["num"]
            if a == "dec_certify":
                tell(d, c, ("gestionnaire", "moad"), L("Décompte à valider"), L("%(r)s : décompte n° %(n)s certifié par le contrôle, %(v)s FCFA nets à valider.",
                     r=c["ref"], n=n, v=M.fcfa_txt(before["net"])), "#decomptes", important=True)
            elif a == "dec_validate":
                tell(d, c, ("pme",), L("Décompte validé"), L("%(r)s : décompte n° %(n)s validé, en attente de paiement.", r=c["ref"], n=n), "#decomptes", important=True)
            elif a == "dec_pay":
                tell(d, c, ("pme", "controle"), L("Décompte payé"), L("%(r)s : décompte n° %(n)s payé (%(v)s FCFA).", r=c["ref"], n=n, v=M.fcfa_txt(before["net"])),
                     "#decomptes", important=True)
            else:
                tell(d, c, ("pme",), L("Décompte renvoyé"), L("%(r)s : décompte n° %(n)s renvoyé, à refaire.", r=c["ref"], n=n), "#decomptes", important=True)
            d.commit()
        return resp
    if a == "close":                       # remplacé par la réception définitive ; on garde « rouvrir » pour le gestionnaire
        if not E.is_manager(role):
            M.abort(403)
        if c["closed"]:
            d.execute("UPDATE road_contracts SET closed = 0, rd_date = NULL WHERE id = ?", (c["id"],))
            d.commit()
            M.flash(_("Marché rouvert."), "ok")
        return M.redirect(url_for("road_contract", contract_id=c["id"]) + "#vie")
    return BASE["post"](d, p, c, role)


def life_post(d, p, c, role, a):
    f = M.request.form
    me = M.current_user()
    fg = figures(d, c)
    mgr = E.is_manager(role)
    back = M.redirect(url_for("road_contract", contract_id=c["id"]) + (f.get("anchor") or "#vie"))
    err = lambda m: (M.flash(m, "error"), back)[1]

    # ordres de service ---------------------------------------------------
    if a in ("os_arret", "os_reprise"):
        if not mgr:
            M.abort(403)
        day = parse_day(f.get("day"), date.today())
        reason = (f.get("reason") or "").strip()[:300]
        last = fg["orders"][-1] if fg["orders"] else None
        if a == "os_arret" and fg["suspended"]:
            return err(_("Le marché est déjà arrêté."))
        if a == "os_reprise" and not fg["suspended"]:
            return err(_("Le marché n'est pas arrêté."))
        if a == "os_arret" and not reason:
            return err(_("Donnez le motif de l'arrêt : il justifie la prolongation du délai."))
        if last and day < parse_day(last["day"], day):
            return err(_("La date doit suivre celle du dernier ordre de service (%(d)s).", d=M.format_d(last["day"])))
        if c["os_date"] and day < parse_day(c["os_date"], day):
            return err(_("La date doit suivre l'ordre de service de démarrage."))
        d.execute("INSERT INTO maint_orders (contract_id, kind, day, reason, created_by, created_at) VALUES (?,?,?,?,?,?)",
                  (c["id"], a[3:], day.isoformat(), reason or None, me["id"], M.now_iso()))
        tell(d, c, ("pme", "soustraitant", "controle"), L("Ordre d'arrêt") if a == "os_arret" else L("Ordre de reprise"),
             L("%(r)s : arrêt des travaux à compter du %(d)s (%(m)s). Le délai est suspendu.", r=c["ref"], d=day.strftime("%d/%m/%Y"), m=reason)
             if a == "os_arret" else L("%(r)s : reprise des travaux le %(d)s.", r=c["ref"], d=day.strftime("%d/%m/%Y")), "#vie", important=True)
        d.commit()
        M.flash(_("Ordre d'arrêt enregistré : le délai et les pénalités sont suspendus.") if a == "os_arret" else
                _("Ordre de reprise enregistré : le délai repart."), "ok")
        return back

    # avenants ------------------------------------------------------------
    if a == "av_new":
        if not mgr:
            M.abort(403)
        obj = (f.get("object") or "").strip()[:300]
        def signed(v):
            v = (v or "").strip()
            n = M.to_int(v, 0) or 0
            return -n if v.startswith(("-", "−")) else n
        amt = signed(f.get("amount_delta"))
        days = signed(f.get("days_delta"))
        lines = []
        for i in range(3):
            lab, unit, price = (f.get(f"nl_label_{i}") or "").strip(), (f.get(f"nl_unit_{i}") or "").strip(), M.to_int(f.get(f"nl_price_{i}"), 0)
            if lab and unit and price:
                lines.append(((f.get(f"nl_code_{i}") or "").strip()[:12] or None, lab[:160], unit[:12], price, M.to_float(f.get(f"nl_qty_{i}")) or 0))
        if not obj:
            return err(_("Donnez l'objet de l'avenant."))
        if not amt and not days and not lines:
            return err(_("Un avenant change le montant, le délai ou ajoute des prix : indiquez au moins l'un des trois."))
        if fg["final"]:
            return err(_("Le décompte final est établi : plus d'avenant possible."))
        if amt < 0 and fg["amount"] + amt < fg["certified"]:
            return err(_("Le montant ne peut pas descendre sous les travaux déjà certifiés (%(v)s FCFA).", v=M.fcfa_txt(fg["certified"])))
        num = (d.execute("SELECT MAX(num) FROM maint_avenants WHERE contract_id = ?", (c["id"],)).fetchone()[0] or 0) + 1
        status = "signe" if fg["regie"] else "projet"           # en régie, pas de titulaire à faire signer
        cur = d.execute("INSERT INTO maint_avenants (contract_id, num, object, amount_delta, days_delta, status, created_by, created_at) VALUES (?,?,?,?,?,?,?,?)",
                        (c["id"], num, obj, amt, days, status, me["id"], M.now_iso()))
        pos = (d.execute("SELECT MAX(position) FROM maint_bq WHERE contract_id = ?", (c["id"],)).fetchone()[0] or 0) + 1
        for j, (code, lab, unit, price, q) in enumerate(lines):
            d.execute("INSERT INTO maint_bq (contract_id, code, label, unit, price, qty, position, avenant_id) VALUES (?,?,?,?,?,?,?,?)",
                      (c["id"], code, lab, unit, price, q, pos + j, cur.lastrowid))
        if status == "projet":
            tell(d, c, ("pme",), L("Avenant à signer"), L("%(r)s : avenant n° %(n)s à signer (%(o)s).", r=c["ref"], n=num, o=obj), "#vie", important=True)
        d.commit()
        M.flash(_("Avenant n° %(n)s préparé. Il compte quand la PME l'a signé et que vous l'avez approuvé.", n=num) if status == "projet" else
                _("Avenant n° %(n)s préparé : approuvez-le pour qu'il compte.", n=num), "ok")
        return back
    if a in ("av_sign", "av_approve", "av_cancel"):
        av = d.execute("SELECT * FROM maint_avenants WHERE id = ? AND contract_id = ?", (M.to_int(f.get("av_id")), c["id"])).fetchone()
        if not av:
            M.abort(404)
        if a == "av_sign":
            if role != "pme" or av["status"] != "projet":
                M.abort(403)
            d.execute("UPDATE maint_avenants SET status = 'signe', signed_by = ?, signed_at = ? WHERE id = ?", (me["id"], M.now_iso(), av["id"]))
            tell(d, c, ("gestionnaire", "moad"), L("Avenant signé"), L("%(r)s : la PME a signé l'avenant n° %(n)s, à approuver.", r=c["ref"], n=av["num"]), "#vie", important=True)
            M.flash(_("Avenant signé : il part au gestionnaire pour approbation."), "ok")
        elif a == "av_approve":
            if not mgr or av["status"] != "signe":
                M.abort(403)
            d.execute("UPDATE maint_avenants SET status = 'approuve', approved_by = ?, approved_at = ? WHERE id = ?", (me["id"], M.now_iso(), av["id"]))
            tell(d, c, ("pme", "controle"), L("Avenant approuvé"), L("%(r)s : avenant n° %(n)s approuvé, il s'applique au marché.", r=c["ref"], n=av["num"]), "#vie", important=True)
            M.flash(_("Avenant approuvé : le montant, le délai et le bordereau du marché sont mis à jour."), "ok")
        else:
            if not mgr or av["status"] == "approuve":
                M.abort(403)
            d.execute("UPDATE maint_avenants SET status = 'annule' WHERE id = ?", (av["id"],))
            d.execute("DELETE FROM maint_bq WHERE avenant_id = ? AND id NOT IN (SELECT bq_id FROM maint_works)", (av["id"],))
            M.flash(_("Avenant annulé."), "ok")
        d.commit()
        return back

    # réception -------------------------------------------------------------
    if a == "rp":
        if not mgr:
            M.abort(403)
        if not fg["can_rp"]:
            return err(_("La réception provisoire est déjà prononcée."))
        if any(w["status"] == "declare" for w in fg["works"]):
            return err(_("Des interventions attendent encore le contrôle : faites-les certifier ou rejeter avant la réception."))
        day = parse_day(f.get("day"), date.today())
        lines = [x.strip() for x in (f.get("reserves") or "").splitlines() if x.strip()][:40]
        d.execute("UPDATE road_contracts SET rp_date = ?, rp_with_reserves = ? WHERE id = ?", (day.isoformat(), 1 if lines else 0, c["id"]))
        sid = M.to_int(f.get("segment_id"), None) or None
        for t in lines:
            d.execute("INSERT INTO maint_reserves (contract_id, segment_id, text, created_by, created_at) VALUES (?,?,?,?,?)", (c["id"], sid, t[:300], me["id"], M.now_iso()))
        tell(d, c, ("pme", "soustraitant", "controle"), L("Réception provisoire"),
             L("%(r)s : réception provisoire prononcée le %(d)s, avec %(k)s réserve(s) à lever.", r=c["ref"], d=day.strftime("%d/%m/%Y"), k=len(lines)) if lines else
             L("%(r)s : réception provisoire prononcée le %(d)s, sans réserve.", r=c["ref"], d=day.strftime("%d/%m/%Y")), "#vie", important=True)
        d.commit()
        M.flash(_("Réception provisoire prononcée. La période de garantie court jusqu'au %(d)s.",
                  d=add_months(day, c["guarantee_months"] or GUARANTEE_MONTHS).strftime("%d/%m/%Y")), "ok")
        return back
    if a == "res_add":
        if not mgr and role != "controle":
            M.abort(403)
        t = (f.get("text") or "").strip()[:300]
        if not t or not fg["rp"] or fg["rd"]:
            return err(_("Une réserve s'ajoute entre la réception provisoire et la réception définitive."))
        d.execute("INSERT INTO maint_reserves (contract_id, segment_id, text, created_by, created_at) VALUES (?,?,?,?,?)",
                  (c["id"], M.to_int(f.get("segment_id"), None) or None, t, me["id"], M.now_iso()))
        tell(d, c, ("pme",), L("Nouvelle réserve"), L("%(r)s : nouvelle réserve à lever : %(t)s", r=c["ref"], t=t), "#vie", important=True)
        d.commit()
        return back
    if a in ("res_done", "res_lift", "res_reopen"):
        r = d.execute("SELECT * FROM maint_reserves WHERE id = ? AND contract_id = ?", (M.to_int(f.get("res_id")), c["id"])).fetchone()
        if not r:
            M.abort(404)
        if a == "res_done":
            if role not in ("pme", "soustraitant") or r["status"] != "ouverte":
                M.abort(403)
            seg = d.execute("SELECT * FROM road_segments WHERE id = ?", (r["segment_id"] or M.to_int(f.get("segment_id")),)).fetchone() or \
                d.execute("SELECT * FROM road_segments WHERE contract_id = ? ORDER BY id LIMIT 1", (c["id"],)).fetchone()
            ph = None
            fl = M.request.files.get("photo")
            if fl and fl.filename and seg:
                res = E.save_photo(d, seg, fl, "reserve", me["id"], form_lat=f.get("lat"), form_lng=f.get("lng"))
                if res and res["refused"]:
                    return err(_("Photo refusée : %(w)s.", w="; ".join(res["refused"])))
                if res:
                    ph = d.execute("SELECT MAX(id) FROM maint_photos WHERE created_by = ?", (me["id"],)).fetchone()[0]
            if not ph:
                return err(_("Joignez une photo de la réserve levée, prise sur place."))
            d.execute("UPDATE maint_reserves SET status = 'faite', done_by = ?, done_at = ?, done_note = ?, photo_id = ? WHERE id = ?",
                      (me["id"], M.now_iso(), (f.get("note") or "").strip()[:300] or None, ph, r["id"]))
            tell(d, c, ("controle", "gestionnaire", "moad"), L("Réserve levée à confirmer"), L("%(r)s : la PME a levé la réserve « %(t)s », à confirmer sur place.", r=c["ref"], t=r["text"]), "#vie")
            M.flash(_("Levée de la réserve envoyée au contrôle."), "ok")
        elif a == "res_lift":
            if role not in ("controle", "gestionnaire", "moad") or r["status"] != "faite":
                M.abort(403)
            d.execute("UPDATE maint_reserves SET status = 'levee', lifted_by = ?, lifted_at = ?, lift_note = ? WHERE id = ?",
                      (me["id"], M.now_iso(), (f.get("note") or "").strip()[:300] or None, r["id"]))
            M.flash(_("Réserve levée."), "ok")
        else:
            if role not in ("controle", "gestionnaire", "moad") or r["status"] != "faite":
                M.abort(403)
            note = (f.get("note") or "").strip()[:300]
            if not note:
                return err(_("Dites pourquoi la levée n'est pas acceptée."))
            d.execute("UPDATE maint_reserves SET status = 'ouverte', lift_note = ? WHERE id = ?", (note, r["id"]))
            tell(d, c, ("pme",), L("Réserve non levée"), L("%(r)s : levée refusée pour « %(t)s » : %(n)s", r=c["ref"], t=r["text"], n=note), "#vie", important=True)
            M.flash(_("Levée refusée : la PME doit reprendre."), "ok")
        d.commit()
        return back
    if a == "rd":
        if not mgr:
            M.abort(403)
        if not fg["rp"]:
            return err(_("Prononcez d'abord la réception provisoire."))
        if fg["open_res"]:
            return err(_("%(n)s réserve(s) restent à lever avant la réception définitive.", n=len(fg["open_res"])))
        day = parse_day(f.get("day"), date.today())
        if day < fg["rp"]:
            return err(_("La réception définitive suit la réception provisoire."))
        d.execute("UPDATE road_contracts SET rd_date = ?, closed = 1 WHERE id = ?", (day.isoformat(), c["id"]))
        tell(d, c, ("pme", "controle"), L("Réception définitive"), L("%(r)s : réception définitive prononcée le %(d)s ; la retenue de garantie peut être libérée.",
             r=c["ref"], d=day.strftime("%d/%m/%Y")), "#vie", important=True)
        d.commit()
        M.flash(_("Réception définitive prononcée : le marché est clos. La retenue de garantie peut être libérée après le décompte final."), "ok")
        return back

    # groupement et sous-traitance -------------------------------------------
    if a == "party_add":
        if not mgr:
            M.abort(403)
        kind = f.get("kind") if f.get("kind") in ("cotraitant", "soustraitant") else "soustraitant"
        name = (f.get("name") or "").strip()[:120]
        email = (f.get("email") or "").strip().lower()[:160]
        if not name:
            return err(_("Donnez le nom de l'entreprise."))
        d.execute("INSERT INTO maint_parties (contract_id, kind, name, email, share_pct, scope, created_at) VALUES (?,?,?,?,?,?,?)",
                  (c["id"], kind, name, email or None, M.to_float(f.get("share")), (f.get("scope") or "").strip()[:200] or None, M.now_iso()))
        if "@" in email:
            E.add_member(d, c["program_id"], email, "pme" if kind == "cotraitant" else "soustraitant", c["id"], name)
        d.commit()
        M.flash(_("%(n)s ajouté au marché. Avec son e-mail, il déclare ses propres interventions.", n=name), "ok")
        return back
    if a == "party_del":
        if not mgr:
            M.abort(403)
        pt = d.execute("SELECT * FROM maint_parties WHERE id = ? AND contract_id = ?", (M.to_int(f.get("party_id")), c["id"])).fetchone()
        if pt:
            if pt["email"]:
                d.execute("DELETE FROM road_members WHERE program_id = ? AND contract_id = ? AND lower(email) = ? AND role IN ('pme', 'soustraitant')",
                          (c["program_id"], c["id"], pt["email"]))
            d.execute("UPDATE maint_works SET party_id = NULL WHERE party_id = ?", (pt["id"],))
            d.execute("DELETE FROM maint_parties WHERE id = ?", (pt["id"],))
            d.commit()
        return back

    # paramètres ------------------------------------------------------------
    if a == "settings":
        if not mgr:
            M.abort(403)
        gm = M.to_int(f.get("guarantee_months"), None)
        rev = 1 if f.get("revision") else 0
        fixed = M.to_float(f.get("rev_fixed"))
        i0 = M.to_float(f.get("rev_index0"))
        if rev and (not i0 or i0 <= 0):
            return err(_("Indiquez l'indice de base (I0) pour réviser les prix."))
        if fixed is not None and not 0 <= fixed < 1:
            return err(_("La part fixe est un nombre entre 0 et 1, par exemple 0,15."))
        hours = {}
        for sev in (3, 2, 1):
            tk, fx = M.to_float(f.get(f"sla_take{sev}")), M.to_float(f.get(f"sla_fix{sev}"))
            if tk is None and fx is None:
                continue
            dt, df = SLA_HOURS[sev]
            tk, fx = (tk if tk is not None else dt), (fx if fx is not None else df / 24)
            if not (0 < tk <= 24 * 60 and 0 < fx <= 365 and fx * 24 >= tk):
                return err(_("Délais d'urgence : la prise en charge (en heures) doit venir avant la résolution (en jours)."))
            hours[str(sev)] = [int(round(tk)), int(round(fx * 24))]
        sp = M.to_int(f.get("sla_penalty"), None)
        d.execute("UPDATE road_contracts SET sla_hours = ?, sla_penalty = ? WHERE id = ?",
                  (json.dumps(hours) if hours else None, sp if sp and sp > 0 else None, c["id"]))
        d.execute("UPDATE road_contracts SET guarantee_months = ?, revision = ?, rev_fixed = ?, rev_index0 = ?, rev_label = ? WHERE id = ?",
                  (gm if gm and 0 < gm <= 60 else None, rev, fixed if fixed is not None else 0.15, i0, (f.get("rev_label") or "").strip()[:80] or None, c["id"]))
        if not fg["decs"]:     # les taux ne changent plus après le premier décompte
            for col, key in (("retention_pct", "retention"), ("advance_pct", "advance"), ("penalty_permil", "penalty")):
                v = M.to_float(f.get(key))
                if v is not None and 0 <= v <= 100:
                    d.execute(f"UPDATE road_contracts SET {col} = ? WHERE id = ?", (v, c["id"]))
        d.commit()
        M.flash(_("Paramètres du marché enregistrés."), "ok")
        return back

    # décomptes : situation, final, libération ------------------------------
    if a == "decompte":
        kind = f.get("dec_kind") if f.get("dec_kind") in ("situation", "final", "liberation") else "situation"
        if role not in ("pme", "gestionnaire", "moad"):
            M.abort(403)
        if fg["pending"]:
            return err(_("Un décompte attend déjà la certification du contrôle."))
        if kind == "situation":
            if fg["final"]:
                return err(_("Le décompte final est établi : plus de situation possible."))
        elif kind == "final" and not fg["can_final"]:
            return err(_("Le décompte final s'établit après la réception provisoire, une seule fois."))
        elif kind == "liberation" and not fg["can_lib"]:
            return err(_("La retenue se libère après la réception définitive et le paiement du décompte final."))
        index = M.to_float(f.get("rev_index"))
        if c["revision"] and kind != "liberation" and not index:
            return err(_("Ce marché révise ses prix : indiquez l'indice du mois (In)."))
        nx = next_dec(d, c, fg, kind, index, sla_apply=not (f.get("sla_skip") and role in ("gestionnaire", "moad")))
        if kind == "situation" and nx["gross"] <= 0:
            return err(_("Rien de nouveau certifié depuis le dernier décompte."))
        num = (d.execute("SELECT MAX(num) FROM maint_decomptes WHERE contract_id = ?", (c["id"],)).fetchone()[0] or 0) + 1
        k = "regie" if fg["regie"] and kind == "situation" else kind
        cur = d.execute("INSERT INTO maint_decomptes (contract_id, num, period_end, cumul, previous, gross, retention, advance, penalties, net, created_by, created_at, "
                        "kind, revision_index, revision_k, revision_amount, release, sla_amount, sla_count) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (c["id"], num, date.today().isoformat(), nx["cumul"], nx["previous"], nx["gross"], nx["retention"], nx["advance"], nx["penalties"],
                         nx["net"], me["id"], M.now_iso(), k, nx["rev_index"], nx["rev_k"], nx["rev"], nx["release"],
                         nx["sla"], len(nx["sla_items"]) if nx["sla"] else 0))
        if nx["sla_items"] and (nx["sla"] or (f.get("sla_skip") and role in ("gestionnaire", "moad"))):
            # une urgence n'est retenue (ou écartée par le gestionnaire) qu'une fois
            d.execute(f"UPDATE maint_incidents SET sla_dec_id = ? WHERE id IN ({','.join('?' * len(nx['sla_items']))})",
                      [cur.lastrowid] + [x["id"] for x in nx["sla_items"]])
        if kind != "liberation":
            d.execute("UPDATE maint_works SET decompte_id = ? WHERE contract_id = ? AND status = 'controle' AND decompte_id IS NULL", (cur.lastrowid, c["id"]))
        tell(d, c, ("controle",), L("Décompte à certifier"), L("%(r)s : %(k)s n° %(n)s préparé, %(v)s FCFA nets à certifier.", r=c["ref"], k=T()["DEC_KIND"][k],
             n=num, v=M.fcfa_txt(nx["net"])), "#decomptes", important=True)
        d.commit()
        M.flash(_("%(k)s n° %(n)s préparé : %(v)s FCFA nets. Il part à la mission de contrôle.", k=T()["DEC_KIND"][k], n=num, v=E.PGQ(nx["net"])), "ok")
        return M.redirect(url_for("road_contract", contract_id=c["id"]) + "#decomptes")
    M.abort(400)


def split(d, dec_id, c):
    """Part de chaque entreprise du groupement dans un décompte (d'après qui a déclaré les interventions)."""
    rows = d.execute("SELECT COALESCE(p.name, ?) AS who, COALESCE(p.kind, 'mandataire') AS kind, SUM(w.qty * b.price) AS amount "
                     "FROM maint_works w JOIN maint_bq b ON b.id = w.bq_id LEFT JOIN maint_parties p ON p.id = w.party_id "
                     "WHERE w.decompte_id = ? GROUP BY 1, 2 ORDER BY amount DESC", (c["pme"] or "Titulaire", dec_id)).fetchall()
    return rows


# --------------------------------------------------------------------------
# Tableau de bord : ce qui attend une décision
# --------------------------------------------------------------------------
def dashboard(d, user, program_filter=None):
    D = BASE["dashboard"](d, user, program_filter)
    eng = 0
    for x in D["contracts"]:
        c, fg, role = x["c"], x["fg"], x["role"]
        eng += fg["amount"]
        u = url_for("road_contract", contract_id=c["id"]) + "#vie"
        for av in fg["avenants"]:
            if av["status"] == "projet" and role == "pme":
                D["todo"].append({"t": _("Avenant n° %(n)s du marché %(r)s à signer", n=av["num"], r=c["ref"]), "url": u, "k": "av"})
            if av["status"] == "signe" and E.is_manager(role):
                D["todo"].append({"t": _("Avenant n° %(n)s du marché %(r)s à approuver", n=av["num"], r=c["ref"]), "url": u, "k": "av"})
        for r in fg["reserves"]:
            if r["status"] == "ouverte" and role in ("pme", "soustraitant"):
                D["todo"].append({"t": _("Réserve à lever sur %(r)s : %(t)s", r=c["ref"], t=r["text"]), "url": u, "k": "res"})
            if r["status"] == "faite" and role in ("controle", "gestionnaire", "moad"):
                D["todo"].append({"t": _("Levée de réserve à confirmer sur %(r)s : %(t)s", r=c["ref"], t=r["text"]), "url": u, "k": "res"})
        if E.is_manager(role):
            if fg["rd_due"] and not fg["rd"] and date.today() >= fg["rd_due"]:
                D["todo"].append({"t": _("%(r)s : fin de la garantie le %(d)s, réception définitive à prononcer", r=c["ref"], d=fg["rd_due"].strftime("%d/%m/%Y")),
                                  "url": u, "k": "rd"})
            if fg["can_lib"]:
                D["todo"].append({"t": _("%(r)s : retenue de garantie de %(v)s FCFA à libérer", r=c["ref"], v=M.fcfa_txt(fg["held"] - fg["released"])), "url": u, "k": "lib"})
            if fg["av_alert"]:
                D["alerts"].append({"t": _("%(r)s : avenants cumulés de %(p)s %% du montant initial (seuil d'alerte %(s)s %%)", r=c["ref"],
                                           p=round(fg["av_pct"]), s=int(AVENANT_ALERT * 100)), "url": u, "k": "av"})
        if fg["suspended"]:
            D["alerts"].append({"t": _("%(r)s : travaux arrêtés depuis le %(d)s (délai suspendu)", r=c["ref"], d=fg["susp_since"].strftime("%d/%m/%Y")),
                                "url": u, "k": "susp", "info": True})
    D["alerts"][0:0] = sla_alerts(d, [p_["id"] for p_ in D["progs"]])
    D["engaged"] = eng
    D["fin"] = 100 * D["paid"] / eng if eng else 0
    for r in D["regions"]:
        r["engaged"] = sum(x["fg"]["amount"] for x in D["contracts"] if (x["c"]["region"] or "—") == r["region"])
    return D


def incidents_view():
    """Après un signalement d'urgence : prévenir le gestionnaire et la PME du tronçon, tout de suite."""
    d = M.get_db()
    before = d.execute("SELECT COALESCE(MAX(id), 0) FROM maint_incidents").fetchone()[0] if M.request.method == "POST" else None
    resp = BASE["incidents"]()
    if before is not None:
        for i in d.execute("SELECT i.*, s.name AS seg FROM maint_incidents i LEFT JOIN road_segments s ON s.id = i.segment_id WHERE i.id > ?", (before,)).fetchall():
            c = d.execute("SELECT * FROM road_contracts WHERE id = ?", (i["contract_id"],)).fetchone() if i["contract_id"] else None
            body = L("Urgence signalée sur %(s)s : %(k)s.", s=i["seg"] or "—", k=M.tr(E.INC_KINDS).get(i["kind"]))
            if c:
                tell(d, c, ("gestionnaire", "moad", "pme"), L("Urgence sur le réseau"), body, important=i["severity"] >= 3)
            else:
                p = d.execute("SELECT owner_id FROM road_programs WHERE id = ?", (i["program_id"],)).fetchone()
                if p:
                    M.notify(None, [p["owner_id"]], L("Urgence sur le réseau"), body, url_for("road_incidents"), important=i["severity"] >= 3, db=d)
        d.commit()
    return resp


def life(c):
    """Pour la page du marché : tout ce qu'il faut afficher sur la vie du marché."""
    d = M.get_db()
    fg = figures(d, c)
    return {"fg": fg, "T": T(), "today": date.today().isoformat(),
            "split": {x["id"]: split(d, x["id"], c) for x in fg["decs"]} if fg["parties"] else {},
            "rev_k_preview": None}


def init(module, entretien):
    global M, E, _, L
    M, E = module, entretien
    _, L = M._, M.L
    M.SCHEMA += SCHEMA
    mig = M.MIGRATIONS
    mig.setdefault("road_contracts", []).extend([("rp_date", "TEXT"), ("rp_with_reserves", "INTEGER"), ("rd_date", "TEXT"), ("guarantee_months", "INTEGER"),
                                                 ("revision", "INTEGER"), ("rev_fixed", "REAL"), ("rev_index0", "REAL"), ("rev_label", "TEXT"),
                                                 ("sla_hours", "TEXT"), ("sla_penalty", "INTEGER")])
    mig.setdefault("maint_decomptes", []).extend([("kind", "TEXT"), ("revision_index", "REAL"), ("revision_k", "REAL"), ("revision_amount", "INTEGER"),
                                                  ("release", "INTEGER"), ("sla_amount", "INTEGER"), ("sla_count", "INTEGER")])
    mig.setdefault("maint_incidents", []).extend([("sla_dec_id", "INTEGER"), ("sent_at", "TEXT")])
    mig.setdefault("maint_works", []).append(("done_at", "TEXT"))
    mig.setdefault("maint_photos", []).extend([("device", "TEXT"), ("software", "TEXT")])
    mig.setdefault("maint_bq", []).append(("avenant_id", "INTEGER"))
    mig.setdefault("maint_works", []).append(("party_id", "INTEGER"))
    E.KINDS["regie"] = L("Travaux en régie")
    E.BPU["regie"] = list(E.BPU["courant"])
    E.ROLES["soustraitant"] = L("Sous-traitant")
    BASE.update(figures=E.contract_figures, next=E.next_decompte, post=E.contract_post, dashboard=E.dashboard_data, incidents=E.incidents)
    BASE["scores"] = E.pme_scores
    E.pme_scores = pme_scores
    E.contract_figures = figures
    E.next_decompte = next_dec_compat
    E.contract_post = post
    E.dashboard_data = dashboard
    M.app.view_functions["road_incidents"] = M.login_required(incidents_view)
    M.app.jinja_env.globals.update(er_life=life, er_split=split)
    init_ux()


def demo(d, ago, users):
    """La vie des marchés de démonstration : un avenant approuvé et un à signer, un arrêt pour la saison des pluies,
    un sous-traitant, une réception provisoire avec réserves, des prix révisables, un marché en régie."""
    fund, pme_a, pme_b, ctrl, sub = users
    one = lambda ref: d.execute("SELECT * FROM road_contracts WHERE ref = ?", (ref,)).fetchone()
    c1, c2, c3 = one("ER-26-01"), one("ER-26-02"), one("ER-26-03")
    if not (c1 and c2 and c3):
        return
    # cahier des charges : retenue de 150 000 FCFA par urgence et par jour de retard ; ER-26-01 resserre le délai des urgences graves
    d.execute("UPDATE road_contracts SET sla_penalty = 150000 WHERE program_id = ? AND kind != 'regie'", (c1["program_id"],))
    d.execute("UPDATE road_contracts SET sla_hours = ? WHERE id = ?", (json.dumps({"3": [12, 48]}), c1["id"]))
    # deux déclarations refusées par le contrôle sur place : la synthèse direction mesure ce que le contrôle a protégé
    for c, by, note, amount, days in ((c1, pme_a, "Reprofilage non constaté sur place : la chaussée est restée en l'état.", 14_000_000, 41),
                                      (c2, pme_b, "Quantité déclarée trois fois supérieure à ce qui a été mesuré sur place.", 9_500_000, 18)):
        b = d.execute("SELECT * FROM maint_bq WHERE contract_id = ? AND price > 0 ORDER BY price DESC LIMIT 1", (c["id"],)).fetchone()
        sg = d.execute("SELECT * FROM road_segments WHERE contract_id = ? ORDER BY id LIMIT 1", (c["id"],)).fetchone()
        if b and sg:
            d.execute("INSERT INTO maint_works (contract_id, segment_id, bq_id, qty, note, status, created_by, created_at, controlled_by, controlled_at, control_note) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (c["id"], sg["id"], b["id"], round(amount / b["price"], 1), None, "rejete", by,
                                                        ago(days + 2), ctrl, ago(days), note))
    # preuves suspectes : une déclaration en attente sur chaque marché porte des signaux à vérifier sur place
    for c, fl in ((c2, "avant_apres_minutes,photo_sans_appareil"), (c1, "photo_position_ecart,photo_retouchee")):
        w = d.execute("SELECT id, flags FROM maint_works WHERE contract_id = ? AND status = 'declare' ORDER BY id DESC LIMIT 1", (c["id"],)).fetchone()
        if w:
            d.execute("UPDATE maint_works SET flags = ? WHERE id = ?", (",".join(sorted(set((w["flags"] or "").split(",") + fl.split(",")) - {""})), w["id"]))
    # ER-26-02 : arrêt pendant les pluies, avenant approuvé (nouveau prix, +30 jours), un second à signer, prix révisables
    d.execute("INSERT INTO maint_orders (contract_id, kind, day, reason, created_by, created_at) VALUES (?,?,?,?,?,?)",
              (c2["id"], "arret", ago(75)[:10], "Saison des pluies : pistes impraticables entre Bouaké et Béoumi", fund, ago(75)))
    d.execute("INSERT INTO maint_orders (contract_id, kind, day, reason, created_by, created_at) VALUES (?,?,?,?,?,?)",
              (c2["id"], "reprise", ago(52)[:10], "Pistes de nouveau praticables", fund, ago(52)))
    av = d.execute("INSERT INTO maint_avenants (contract_id, num, object, amount_delta, days_delta, status, created_by, created_at, signed_by, signed_at, "
                   "approved_by, approved_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (c2["id"], 1, "Purge des zones bourbeuses apparues après les pluies et prolongation du délai", 92_000_000, 30, "approuve",
                    fund, ago(48), pme_b, ago(46), fund, ago(44))).lastrowid
    pos = (d.execute("SELECT MAX(position) FROM maint_bq WHERE contract_id = ?", (c2["id"],)).fetchone()[0] or 0) + 1
    d.execute("INSERT INTO maint_bq (contract_id, code, label, unit, price, qty, position, avenant_id) VALUES (?,?,?,?,?,?,?,?)",
              (c2["id"], "2.9", "Purge et remblai des zones bourbeuses", "m³", 18_500, 4_000, pos, av))
    d.execute("INSERT INTO maint_avenants (contract_id, num, object, amount_delta, days_delta, status, created_by, created_at) VALUES (?,?,?,?,?,?,?,?)",
              (c2["id"], 2, "Pose de signalisation verticale aux carrefours des villages", 38_000_000, 0, "projet", fund, ago(2)))
    d.execute("UPDATE road_contracts SET revision = 1, rev_fixed = 0.15, rev_index0 = 112.4, rev_label = 'Indice TP routes (démo)' WHERE id = ?", (c2["id"],))
    # ER-26-01 : un sous-traitant pour le cantonnage
    d.execute("INSERT INTO maint_parties (contract_id, kind, name, email, share_pct, scope, created_at) VALUES (?,?,?,?,?,?,?)",
              (c1["id"], "soustraitant", "Cantonniers Réunis (démo)", "soustraitant.routier@demo.fondarox.ci", 15, "Cantonnage et débroussaillage manuel", ago(90)))
    E.add_member(d, c1["program_id"], "soustraitant.routier@demo.fondarox.ci", "soustraitant", c1["id"], "Cantonniers Réunis (démo)")
    # ER-26-03 : réception provisoire avec deux réserves, l'une levée par la PME et à confirmer
    d.execute("UPDATE road_contracts SET rp_date = ?, rp_with_reserves = 1, guarantee_months = 12 WHERE id = ?", (date.today().isoformat(), c3["id"]))
    seg = d.execute("SELECT * FROM road_segments WHERE contract_id = ? ORDER BY id LIMIT 1", (c3["id"],)).fetchone()
    ph = d.execute("SELECT id FROM maint_photos WHERE segment_id = ? AND kind = 'apres' ORDER BY id DESC LIMIT 1", (seg["id"],)).fetchone() if seg else None
    d.execute("INSERT INTO maint_reserves (contract_id, segment_id, text, status, done_by, done_at, done_note, photo_id, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
              (c3["id"], seg["id"] if seg else None, "Enrochement de protection de la buse au PK 7 à compléter", "faite", pme_a, ago(0),
               "Enrochement complété des deux côtés", ph["id"] if ph else None, fund, ago(0)))
    d.execute("INSERT INTO maint_reserves (contract_id, segment_id, text, created_by, created_at) VALUES (?,?,?,?,?)",
              (c3["id"], seg["id"] if seg else None, "Nettoyage des déblais laissés sur l'accotement droit", fund, ago(0)))
    d.execute("UPDATE maint_works SET status = 'controle', controlled_by = ?, controlled_at = ? WHERE contract_id = ? AND status = 'declare'",
              (ctrl, ago(1), c3["id"]))
    # ER-26-04 : entretien en régie par la brigade routière, sans PME
    cid = d.execute("INSERT INTO road_contracts (program_id, ref, name, kind, region, pme, control, amount, os_date, duration_days, retention_pct, advance_pct, "
                    "penalty_permil, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (c1["program_id"], "ER-26-04", "Brigade d'entretien de Bouaké — cantonnage et points-à-temps", "regie", "Gbêkê",
                     "Brigade routière de Bouaké (régie)", "Bureau de contrôle routier (démo)", 45_000_000, ago(120)[:10], 365, 0, 0, 0, ago(125))).lastrowid
    for i, (code, label, unit, price) in enumerate(E.BPU["courant"][:5]):
        d.execute("INSERT INTO maint_bq (contract_id, code, label, unit, price, qty, position) VALUES (?,?,?,?,?,?,?)",
                  (cid, code, label, unit, price, [40, 6000, 30, 900, 600][i], i))
    sg = d.execute("INSERT INTO road_segments (program_id, contract_id, road_code, name, region, surface, pk_from, pk_to, lat_a, lng_a, lat_b, lng_b, state, state_at, created_at) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (c1["program_id"], cid, "P-205", "Bouaké – Brobo", "Gbêkê", "terre", 0, 21_000,
                                                             7.6900, -5.0300, 7.6420, -4.8700, 3, ago(20), ago(125))).lastrowid
    E.add_member(d, c1["program_id"], "controle.routier@demo.fondarox.ci", "controle", cid, "Bureau de contrôle routier (démo)")
    s = d.execute("SELECT * FROM road_segments WHERE id = ?", (sg,)).fetchone()
    b = d.execute("SELECT * FROM maint_bq WHERE contract_id = ? ORDER BY position LIMIT 1", (cid,)).fetchone()
    for k, (qty, age) in enumerate(((8, 40), (6, 12))):
        wid = d.execute("INSERT INTO maint_works (contract_id, segment_id, bq_id, qty, pk_from, pk_to, status, created_by, created_at, controlled_by, controlled_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (cid, sg, b["id"], qty, k * 8000, k * 8000 + qty * 1000, "controle", fund, ago(age), ctrl, ago(age - 2))).lastrowid
        for kind in ("avant", "apres"):
            name = M.save_image(E.road_photo(kind, 900 + k * 2 + (kind == "apres"), "terre"), M.UPLOAD_DIR, prefix="er_")
            lat = s["lat_a"] + (s["lat_b"] - s["lat_a"]) * (0.2 + 0.4 * k)
            lng = s["lng_a"] + (s["lng_b"] - s["lng_a"]) * (0.2 + 0.4 * k)
            pk, off, ok = E.place(s, lat, lng)
            d.execute("INSERT INTO maint_photos (segment_id, work_id, kind, filename, lat, lng, offset_m, pk, ok, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (sg, wid, kind, name, lat, lng, off, pk, 1 if ok else 0, fund, ago(age)))


# --------------------------------------------------------------------------
# Ce que chacun a à faire sur un marché (bandeau « À faire », onglet ouvert par défaut)
# --------------------------------------------------------------------------
def todo(c, role, fg, nxt):
    """[(texte, ancre, onglet, urgent)] dans l'ordre où il faut les traiter."""
    me = M.current_user()
    d = M.get_db()
    out = []
    add = lambda t, a, tab, u=False: out.append({"t": t, "a": a, "tab": tab, "u": u})
    mgr = E.is_manager(role)
    if role in ("pme", "soustraitant"):
        if role == "pme":
            for av in fg["avenants"]:
                if av["status"] == "projet":
                    add(_("Signer l'avenant n° %(n)s : %(o)s", n=av["num"], o=av["object"]), "#avenants", "vie", True)
        for r in fg["reserves"]:
            if r["status"] == "ouverte":
                add(_("Lever la réserve : %(t)s", t=r["text"]), "#reception", "vie", True)
        rej = d.execute("SELECT COUNT(*) FROM maint_works WHERE contract_id = ? AND status = 'rejete' AND created_by = ? AND controlled_at >= ?",
                        (c["id"], me["id"], (datetime.now() - timedelta(days=30)).isoformat())).fetchone()[0]
        if rej:
            add(pl(rej, "%(k)s intervention(s) rejetée(s) ce mois-ci : lisez le constat et reprenez", k=rej), "#interventions", "interventions", True)
        if role == "pme" and not fg["pending"]:
            if nxt["gross"] > 0 and not fg["final"]:
                add(_("Préparer le décompte : %(v)s FCFA de travaux certifiés", v=M.fcfa_txt(nxt["gross"])), "#decomptes", "decomptes")
            if fg["can_final"]:
                add(_("Établir le décompte final"), "#decomptes", "decomptes")
            if fg["can_lib"]:
                add(_("Demander la libération de la retenue de garantie"), "#decomptes", "decomptes")
        if fg["can_work"]:
            add(_("Déclarer une intervention avec ses photos"), "#interventions", "interventions")
    elif role == "controle":
        if fg["to_control"]:
            add(pl(fg["to_control"], "%(k)s intervention(s) à contrôler sur place", k=fg["to_control"]), "#interventions", "interventions", True)
        for x in fg["decs"]:
            if x["status"] == "prepare":
                add(_("Certifier le décompte n° %(n)s", n=x["num"]), "#decomptes", "decomptes", True)
        for r in fg["reserves"]:
            if r["status"] == "faite":
                add(_("Confirmer la levée de la réserve : %(t)s", t=r["text"]), "#reception", "vie", True)
    elif mgr:
        for x in fg["decs"]:
            if x["status"] == "certifie":
                add(_("Valider le décompte n° %(n)s : %(v)s FCFA", n=x["num"], v=M.fcfa_txt(x["net"])), "#decomptes", "decomptes", True)
            if x["status"] == "valide":
                add(_("Payer le décompte n° %(n)s : %(v)s FCFA", n=x["num"], v=M.fcfa_txt(x["net"])), "#decomptes", "decomptes", True)
        for av in fg["avenants"]:
            if av["status"] == "signe":
                add(_("Approuver l'avenant n° %(n)s", n=av["num"]), "#avenants", "vie", True)
        for r in fg["reserves"]:
            if r["status"] == "faite":
                add(_("Confirmer la levée de la réserve : %(t)s", t=r["text"]), "#reception", "vie")
        if fg["suspended"]:
            add(_("Travaux arrêtés depuis le %(d)s : donner l'ordre de reprise quand c'est possible", d=fg["susp_since"].strftime("%d/%m/%Y")), "#delai", "vie")
        if fg["can_rp"] and fg["phys"] >= 95:
            add(_("Travaux presque terminés (%(p)s %%) : prononcer la réception provisoire", p=int(fg["phys"])), "#reception", "vie")
        if fg["can_rd"] and fg["rd_due"] and date.today() >= fg["rd_due"]:
            add(_("Garantie terminée : prononcer la réception définitive"), "#reception", "vie", True)
        if fg["can_lib"]:
            add(_("Libérer la retenue de garantie : %(v)s FCFA", v=M.fcfa_txt(fg["held"] - fg["released"])), "#decomptes", "decomptes")
        if fg["to_control"]:
            add(pl(fg["to_control"], "%(k)s intervention(s) en attente du contrôle", k=fg["to_control"]), "#interventions", "interventions")
    return out


def pl(n, msg, **kw):
    return M.I18N.pl(n, msg, **kw)


def acted(c=None):
    """L'utilisateur a-t-il déjà agi sur l'entretien routier (déclaré ou contrôlé une intervention) ?"""
    me = M.current_user()
    if not me:
        return True
    q = "SELECT 1 FROM maint_works WHERE (created_by = ? OR controlled_by = ?)" + (" AND contract_id = ?" if c else "") + " LIMIT 1"
    return bool(M.get_db().execute(q, (me["id"], me["id"], c["id"]) if c else (me["id"], me["id"])).fetchone())


def default_tab(role, items):
    for it in items:
        if it["u"]:
            return it["tab"]
    return items[0]["tab"] if items else "interventions"


OFFLINE_PAGES = ("road_home", "road_program", "road_contract", "road_incidents")


def offline_pages(resp):
    """Pages du réseau gardées par l'application pour les membres d'un programme : la PME, le sous-traitant, le contrôle et
    le gestionnaire retrouvent leurs marchés et peuvent déclarer ou signaler même sans réseau."""
    if request.endpoint in OFFLINE_PAGES and resp.status_code == 200 and resp.mimetype == "text/html" and M.current_user():
        resp.headers["X-CV-Offline"] = "1"
    return resp


def init_ux():
    app = M.app
    app.after_request(offline_pages)
    app.jinja_env.globals.update(er_todo=todo, er_acted=acted, er_default_tab=default_tab, ER_ROLES_ALL=E.ROLES, er_sla=sla, ER_SLA=SLA_HOURS, er_sla_table=sla_table)
    # Bouton ＋ du téléphone : les gestes du quotidien de l'entretien routier
    base_qa = M.quick_actions

    def quick(me):
        if not me or not M.road_only(me):
            return base_qa(me)
        d = M.get_db()
        out = []
        a = lambda label, desc, url, ic, primary=False: out.append({"label": label, "desc": desc, "url": url, "ic": ic, "primary": primary})
        ms = E.memberships(d, me)
        rows = d.execute(f"SELECT * FROM road_contracts WHERE program_id IN ({','.join('?' * len(ms)) or 'NULL'}) AND closed = 0 ORDER BY id DESC",
                         list(ms)).fetchall() if ms else []
        for c in rows:
            role, cs = ms[c["program_id"]]
            if cs is not None and c["id"] not in cs:
                continue
            fg = figures(d, c)
            u = url_for("road_contract", contract_id=c["id"])
            if role in ("pme", "soustraitant") and fg["can_work"]:
                a(_("Déclarer : %(r)s", r=c["ref"]), _("Photos avant et après sur la route"), u + "#interventions", "cam", True)
            elif role == "controle" and fg["to_control"]:
                a(_("Contrôler : %(r)s", r=c["ref"]), pl(fg["to_control"], "%(k)s intervention(s) à vérifier", k=fg["to_control"]), u + "#interventions", "check", True)
            elif E.is_manager(role) and any(x["status"] in ("certifie", "valide") for x in fg["decs"]):
                a(_("Décompte : %(r)s", r=c["ref"]), _("À valider ou à payer"), u + "#decomptes", "money", True)
            if len(out) >= 4:
                break
        a(_("Signaler une urgence"), _("Route coupée, ouvrage emporté, avec photo"), url_for("road_incidents") + "#er-inc", "insp")
        a(_("Demander à l'assistant"), _("Une question sur un marché"), url_for("assistant"), "ai")
        return out

    @app.context_processor
    def _road_quick():
        return {"quick_actions": quick}

    # PME, contrôle, sous-traitant : s'ils n'ont aucun chantier, l'accueil les mène directement à leurs marchés
    base_home = app.view_functions["home"]

    def home_view():
        u = M.current_user()
        if u and not E.is_network(u):
            d = M.get_db()
            has_site = d.execute("SELECT 1 FROM projects WHERE owner_id = ? OR chef_id = ? UNION SELECT 1 FROM project_members WHERE user_id = ? LIMIT 1",
                                 (u["id"], u["id"], u["id"])).fetchone()
            if not has_site and E.memberships(d, u):
                d.commit()
                return M.redirect(url_for("road_home"))
        return base_home()
    app.view_functions["home"] = home_view


# --------------------------------------------------------------------------
# Urgences : délais d'intervention (comme dans les contrats à niveau de service)
# --------------------------------------------------------------------------
SLA_HOURS = {3: (24, 72), 2: (72, 7 * 24), 1: (7 * 24, 30 * 24)}   # gravité : (prise en charge, résolution), réglage par défaut


def _dt(v):
    try:
        return datetime.fromisoformat((v or "").replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def sla_table(c):
    """Délais du marché (heures) par gravité : ceux du cahier des charges s'ils sont saisis, sinon le réglage par défaut."""
    out = {k: list(v) for k, v in SLA_HOURS.items()}
    try:
        for k, v in json.loads((c["sla_hours"] if c is not None and "sla_hours" in c.keys() else None) or "{}").items():
            out[int(k)] = [int(v[0]), int(v[1])]
    except (ValueError, TypeError, IndexError):
        pass
    return out


def _contract_of(i):
    cid = i["contract_id"] if "contract_id" in i.keys() else None
    if not cid:
        return None
    cache = g.setdefault("_er_sla_c", {})
    if cid not in cache:
        cache[cid] = M.get_db().execute("SELECT * FROM road_contracts WHERE id = ?", (cid,)).fetchone()
    return cache[cid]


def sla(i, c=None):
    c = c if c is not None else _contract_of(i)
    take_h, fix_h = sla_table(c).get(i["severity"], sla_table(c)[2])
    t0 = _dt(i["created_at"])
    if not t0:
        return None
    now = datetime.utcnow()
    take_due, fix_due = t0 + timedelta(hours=take_h), t0 + timedelta(hours=fix_h)
    taken, fixed = _dt(i["taken_at"]), _dt(i["resolved_at"])
    took = taken or (fixed if fixed else None)
    return {"take_h": take_h, "fix_h": fix_h, "take_due": take_due, "fix_due": fix_due,
            "take_late": (took or now) > take_due, "fix_late": (fixed or now) > fix_due,
            "took_h": round(((took - t0).total_seconds()) / 3600) if took else None,
            "fixed_h": round(((fixed - t0).total_seconds()) / 3600) if fixed else None, "open": not fixed,
            "late_days": max(0, -(-int(((fixed or now) - fix_due).total_seconds()) // 86400)) if (fixed or now) > fix_due else 0}


def sla_due(d, c):
    """Urgences du marché hors délai, pas encore retenues sur un décompte : retenue = montant par jour de retard du cahier des charges."""
    if c["kind"] == "regie" or not ("sla_penalty" in c.keys() and c["sla_penalty"]):
        return []
    out = []
    for i in d.execute("SELECT i.*, s.name AS seg_name FROM maint_incidents i LEFT JOIN road_segments s ON s.id = i.segment_id "
                       "WHERE i.contract_id = ? AND i.sla_dec_id IS NULL ORDER BY i.id", (c["id"],)).fetchall():
        s = sla(i, c)
        if s and s["fix_late"]:
            out.append({"id": i["id"], "kind": i["kind"], "seg": i["seg_name"], "severity": i["severity"], "days": s["late_days"],
                        "open": s["open"], "amount": s["late_days"] * c["sla_penalty"]})
    return out


def sla_stats(d, contract_id):
    """Pour la note des PME : urgences du marché dont le délai est échu, et combien ont été réglées à temps."""
    c = d.execute("SELECT * FROM road_contracts WHERE id = ?", (contract_id,)).fetchone()
    total = ok = 0
    for i in d.execute("SELECT * FROM maint_incidents WHERE contract_id = ?", (contract_id,)).fetchall():
        s = sla(i, c)
        if not s or (s["open"] and not s["fix_late"]):
            continue                      # encore dans les délais : on ne juge pas
        total += 1
        ok += 0 if s["fix_late"] else 1
    return total, ok


def pme_scores(d, contracts):
    rows = BASE["scores"](d, contracts)
    by = {}
    for c in contracts:
        t, o = sla_stats(d, c["id"])
        a = by.setdefault(c["pme"] or "—", [0, 0]); a[0] += t; a[1] += o
    for s in rows:
        t, o = by.get(s["pme"], [0, 0])
        s["urg"], s["urg_ok"] = t, o
        if t:      # 40 qualité, 25 photos, 15 délai, 20 urgences dans les délais
            q = (s["ok"] / max(1, s["ok"] + s["rej"])) * 40
            p = (s["ph_ok"] / max(1, s["photos"])) * 25
            tt = 15 - min(15, s["late"] / 4)
            s["score"] = round(q + p + tt + 20 * o / t)
    return sorted(rows, key=lambda x: -x["score"])


def sla_alerts(d, program_ids):
    out = []
    if not program_ids:
        return out
    rows = d.execute(f"SELECT i.*, s.name AS seg_name FROM maint_incidents i LEFT JOIN road_segments s ON s.id = i.segment_id "
                     f"WHERE i.program_id IN ({','.join('?' * len(program_ids))}) AND i.status != 'resolu'", list(program_ids)).fetchall()
    for i in rows:
        s = sla(i)
        if not s:
            continue
        if i["status"] == "signale" and s["take_late"]:
            out.append({"t": _("Urgence non prise en charge dans les %(h)s h : %(k)s sur %(s)s", h=s["take_h"], k=M.tr(E.INC_KINDS).get(i["kind"]), s=i["seg_name"] or "—"),
                        "url": url_for("road_incidents") + f"#inc-{i['id']}", "k": "sla"})
        elif s["fix_late"]:
            out.append({"t": _("Urgence non résolue dans les %(h)s h : %(k)s sur %(s)s", h=s["fix_h"], k=M.tr(E.INC_KINDS).get(i["kind"]), s=i["seg_name"] or "—"),
                        "url": url_for("road_incidents") + f"#inc-{i['id']}", "k": "sla"})
    return out
