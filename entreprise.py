"""ChantierVrai pour les entreprises et les grands comptes.

Un module à part, branché sur l'application par init(module) à la fin de app.py :
- compte entreprise à plusieurs utilisateurs (administrateur, direction, conducteur de travaux, lecture seule) ;
- invitations par e-mail (entreprise, sous-traitant, intervenant) avec création de compte guidée ;
- lots et sous-traitants par chantier ;
- sécurité du chantier (incidents, presque-accidents, causeries, EPI) et pointage des effectifs ;
- journal d'audit (qui a fait quoi, quand, depuis où) avec export CSV ;
- connexion avec un compte Microsoft ou Google (OpenID Connect) ;
- e-mails transactionnels : bienvenue, confirmation d'adresse, alertes de sécurité, invitations.

Le module ne modifie pas les tables existantes, sauf deux colonnes ajoutées (projects.org_id, users.*_at).
"""
import csv
import hashlib
import io
import json
import secrets
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode

from flask import Response, abort, flash, g, redirect, render_template, request, session, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from services import env, http_json, run_async
from services import i18n as I18N
from services import mailer as MAIL
from services.i18n import L, _

M = None      # le module app, fourni par init()

ORG_ROLES = {"admin": L("Administrateur"), "direction": L("Direction"),
             "conducteur": L("Conducteur de travaux"), "lecteur": L("Lecture seule")}
ORG_ROLE_HELP = {
    "admin": L("Gère l'entreprise, les membres et le journal d'audit. Voit et pilote tous les chantiers."),
    "direction": L("Voit et pilote tous les chantiers de l'entreprise."),
    "conducteur": L("Pilote les chantiers qui lui sont confiés."),
    "lecteur": L("Consulte tous les chantiers, sans rien modifier."),
}
LOT_STATUS = {"prevu": L("Prévu"), "en_cours": L("En cours"), "termine": L("Terminé"), "reserves": L("Réserves à lever")}
SAFETY_KINDS = {"accident": L("Accident"), "presque": L("Presque-accident"), "danger": L("Situation dangereuse"),
                "epi": L("Équipement de protection manquant"), "causerie": L("Causerie sécurité"),
                "visite": L("Visite sécurité")}
SAFETY_LEVELS = {"faible": L("Faible"), "moyen": L("Moyen"), "grave": L("Grave")}
INVITE_DAYS = 14
DEMO_DOMAINS = ("@demo.chantiervrai.ci", ".invalid", "@example.com", "@example.org", ".test")

SCHEMA = """
CREATE TABLE IF NOT EXISTS organizations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    rccm TEXT,
    city TEXT,
    phone TEXT,
    email_domain TEXT,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS org_members (
    org_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (org_id, user_id)
);
CREATE TABLE IF NOT EXISTS org_project_access (
    org_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (project_id, user_id)
);
CREATE TABLE IF NOT EXISTS invites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    org_id INTEGER,
    project_id INTEGER,
    lot_id INTEGER,
    email TEXT NOT NULL,
    role TEXT NOT NULL,
    project_ids TEXT,
    token_hash TEXT NOT NULL UNIQUE,
    invited_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    sent_at TEXT,
    accepted_at TEXT,
    accepted_by INTEGER,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS lots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    company TEXT,
    contact_name TEXT,
    contact_email TEXT,
    contact_phone TEXT,
    user_id INTEGER,
    amount INTEGER NOT NULL DEFAULT 0,
    paid INTEGER NOT NULL DEFAULT 0,
    progress INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'prevu',
    start_date TEXT,
    end_date TEXT,
    note TEXT,
    created_by INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS attendance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    lot_id INTEGER,
    company TEXT,
    workers INTEGER NOT NULL DEFAULT 0,
    names TEXT,
    hours REAL,
    created_by INTEGER,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS safety_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    kind TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT 'faible',
    title TEXT NOT NULL,
    description TEXT,
    action TEXT,
    attendees INTEGER,
    status TEXT NOT NULL DEFAULT 'ouvert',
    created_by INTEGER,
    created_at TEXT NOT NULL,
    closed_at TEXT,
    closed_by INTEGER
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    user_id INTEGER,
    org_id INTEGER,
    project_id INTEGER,
    action TEXT NOT NULL,
    target TEXT,
    ip TEXT,
    agent TEXT,
    status INTEGER
);
CREATE INDEX IF NOT EXISTS idx_audit_org ON audit_log(org_id, at);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_log(user_id, at);
CREATE INDEX IF NOT EXISTS idx_audit_project ON audit_log(project_id, at);
CREATE TABLE IF NOT EXISTS mail_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    to_email TEXT NOT NULL,
    subject TEXT NOT NULL,
    kind TEXT,
    status TEXT NOT NULL,
    detail TEXT
);
"""
MIGRATIONS = {
    "projects": [("org_id", "INTEGER")],
    "users": [("welcome_at", "TEXT"), ("email_confirmed_at", "TEXT"), ("sso_provider", "TEXT")],
}

# Actions du journal d'audit : point d'entrée -> libellé lisible
AUDIT_LABELS = {
    "login": L("Connexion"), "login_code": L("Connexion (double authentification)"), "logout": L("Déconnexion"),
    "sso_callback": L("Connexion Microsoft / Google"), "register": L("Création de compte"),
    "reset_password": L("Mot de passe réinitialisé"), "security": L("Sécurité du compte modifiée"),
    "account": L("Profil modifié"), "new_project": L("Chantier créé"), "project": L("Action sur le chantier"),
    "step_page": L("Action sur une étape"), "pay_step": L("Paiement d'étape"), "chat_page": L("Message envoyé"),
    "project_members": L("Intervenants modifiés"), "purchases_page": L("Demande d'achat"),
    "change_orders_page": L("Travaux supplémentaires"), "project_stock": L("Mouvement de stock"),
    "journal_page": L("Journal de chantier"), "org_page": L("Entreprise modifiée"), "invite_accept": L("Invitation acceptée"),
    "lots_page": L("Lots et sous-traitants"), "safety_page": L("Sécurité et pointage"),
    "account_features": L("Fonctions de l'appli"), "subscription": L("Abonnement"),
}
AUDIT_SKIP = {"static", "sw", "manifest", "offline", "set_lang", "notifications_read", "api_ping", "heartbeat",
              "run_task_route", "cinetpay_notify", "whatsapp_incoming"}


# --------------------------------------------------------------------------
# Outils
# --------------------------------------------------------------------------
def db():
    return M.get_db()


def now():
    return M.now_iso()


def me():
    return M.current_user()


def tr(value, lang):
    return I18N.render(value, lang)


def abs_url(path):
    base = M.public_url(path)
    if base:
        return base
    try:
        root = request.url_root
        if request.headers.get("X-Forwarded-Proto", "") == "https":
            root = root.replace("http://", "https://", 1)
        return root.rstrip("/") + path
    except RuntimeError:
        return path


def is_demo(email):
    e = (email or "").lower()
    return any(e.endswith(d) for d in DEMO_DOMAINS)


def hash_token(t):
    return hashlib.sha256(t.encode()).hexdigest()


def row_get(r, k, default=None):
    try:
        return r[k]
    except (KeyError, IndexError):
        return default


# --------------------------------------------------------------------------
# E-mails
# --------------------------------------------------------------------------
def mail(to, lang, kind, subject, title, body, button=None, link=None, facts=None):
    """Envoie un e-mail transactionnel (en arrière-plan) et le note dans mail_log.
    Les textes sont des L(...) rendus dans la langue du destinataire."""
    lang = lang if lang in I18N.LANGS else I18N.DEFAULT
    subject_s = tr(subject, lang)
    if is_demo(to):
        return None
    text, html_doc = MAIL.render(tr(title, lang), tr(body, lang), tr(button, lang) if button else None, link,
                                 facts=[(tr(k, lang), tr(v, lang)) for k, v in (facts or [])], lang=lang)
    cur = db().execute("INSERT INTO mail_log (at, to_email, subject, kind, status) VALUES (?,?,?,?,?)",
                       (now(), to, subject_s, kind, "en_attente"))
    mid = cur.lastrowid
    db().commit()
    run_async(_deliver, mid, to, f"ChantierVrai – {subject_s}", text, html_doc)
    return mid


def _deliver(mid, to, subject, text, html_doc):
    status, detail = MAIL.send(to, subject, text, html_doc)
    c = M.connect()
    try:
        c.execute("UPDATE mail_log SET status = ?, detail = ? WHERE id = ?", (status, detail, mid))
        c.commit()
    finally:
        c.close()


def _serializer():
    return URLSafeTimedSerializer(M.app.secret_key, salt="cv-email-confirm")


def confirm_link(user):
    return abs_url(url_for("email_confirm", token=_serializer().dumps({"u": user["id"], "e": user["email"]})))


WELCOME = {
    "proprio": (L("Créez votre premier chantier en 2 minutes : son adresse, son budget et ses étapes. Invitez ensuite votre chef de chantier : vous ne paierez que ce qui est prouvé en photo, sur place."),
                L("Confirmer mon adresse et commencer")),
    "chef": (L("Demandez au propriétaire le code d'invitation de son chantier, ou le lien qu'il vous a envoyé. Vous enverrez vos photos depuis le chantier et vous serez payé à chaque étape validée."),
             L("Confirmer mon adresse et commencer")),
    "pro": (L("Le propriétaire ou votre entreprise vous ajoute à ses chantiers avec votre rôle. Vous les retrouverez tous dans votre espace."),
            L("Confirmer mon adresse et commencer")),
    "inspecteur": (L("Nous vérifions vos qualifications. Ensuite, ChantierVrai vous attribue des inspections dans votre zone et vous paie chaque visite."),
                   L("Confirmer mon adresse")),
    "fournisseur": (L("Ajoutez vos produits et vos prix. Après vérification de votre entreprise, vos offres sont proposées aux chantiers."),
                    L("Confirmer mon adresse")),
}


def send_welcome(user):
    body, button = WELCOME.get(user["role"], WELCOME["proprio"])
    lang = user["lang"] or I18N.DEFAULT
    mail(user["email"], lang, "bienvenue", L("Bienvenue, votre compte est prêt"),
         L("Bienvenue sur ChantierVrai, %(n)s", n=user["name"].split(" ")[0]),
         L("Votre compte est créé avec l'adresse %(e)s.", e=user["email"]).render(lang) + "\n\n" + tr(body, lang)
         + "\n\n" + tr(L("Confirmez votre adresse pour recevoir les alertes importantes : étape à valider, paiement, problème sur le chantier."), lang),
         button, confirm_link(user))


def send_confirm(user):
    lang = user["lang"] or I18N.DEFAULT
    mail(user["email"], lang, "confirmation", L("Confirmez votre adresse e-mail"), L("Confirmez votre adresse e-mail"),
         L("Touchez le bouton pour confirmer %(e)s. Le lien est valable 7 jours.", e=user["email"]),
         L("Confirmer mon adresse"), confirm_link(user))


def security_alert(user, kind):
    """Alerte de sécurité par e-mail : mot de passe changé, double authentification activée ou coupée."""
    lang = user["lang"] or I18N.DEFAULT
    what = {"password": L("Le mot de passe de votre compte vient d'être changé."),
            "totp_on": L("La double authentification vient d'être activée sur votre compte."),
            "totp_off": L("La double authentification vient d'être désactivée sur votre compte."),
            "sso": L("Une connexion avec Microsoft ou Google vient d'être reliée à votre compte.")}[kind]
    when = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M UTC")
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip() if request else ""
    mail(user["email"], lang, "securite", L("Alerte de sécurité sur votre compte"), L("Alerte de sécurité"),
         tr(what, lang) + "\n\n" + tr(L("Si c'est vous, il n'y a rien à faire. Sinon, changez votre mot de passe tout de suite et écrivez-nous en répondant à cet e-mail."), lang),
         L("Vérifier la sécurité de mon compte"), abs_url(url_for("security")),
         facts=[(L("Date"), when), (L("Adresse IP"), ip or "—")])


# --------------------------------------------------------------------------
# Entreprise : appartenance et accès
# --------------------------------------------------------------------------
def org_of(user):
    """L'entreprise de l'utilisateur et son rôle, ou (None, None)."""
    if not user:
        return None, None
    r = db().execute("SELECT o.*, m.role AS my_role FROM org_members m JOIN organizations o ON o.id = m.org_id "
                     "WHERE m.user_id = ? ORDER BY m.created_at LIMIT 1", (user["id"],)).fetchone()
    return (r, r["my_role"]) if r else (None, None)


def org_role_on(p, user):
    """Accès donné par l'entreprise au chantier : 'owner', 'intervenant' ou None."""
    oid = row_get(p, "org_id")
    if not oid or not user:
        return None
    m = db().execute("SELECT role FROM org_members WHERE org_id = ? AND user_id = ?", (oid, user["id"])).fetchone()
    if not m:
        return None
    if m["role"] in ("admin", "direction"):
        return "owner"
    if m["role"] == "conducteur":
        ok = db().execute("SELECT 1 FROM org_project_access WHERE project_id = ? AND user_id = ?",
                          (p["id"], user["id"])).fetchone()
        return "owner" if ok else None
    return "intervenant"


def org_projects(org_id, user=None, role=None):
    if role == "conducteur" and user:
        return db().execute("SELECT p.* FROM projects p JOIN org_project_access a ON a.project_id = p.id "
                            "WHERE p.org_id = ? AND a.user_id = ? ORDER BY p.id DESC", (org_id, user["id"])).fetchall()
    return db().execute("SELECT * FROM projects WHERE org_id = ? ORDER BY id DESC", (org_id,)).fetchall()


def _wrap_project_role(orig):
    def project_role(p, user=None):
        r = orig(p, user)
        if r in ("owner", "chef"):
            return r
        o = org_role_on(p, user or me())
        if o == "owner":
            return "owner"
        if r:
            return r
        if o == "intervenant":
            g.member_role = "lecteur"
        return o
    return project_role


def _wrap_user_projects(orig):
    def user_projects(user, db=None):
        rows = list(orig(user, db))
        org, role = org_of(user)
        if org:
            seen = {r["id"] for r in rows}
            rows += [r for r in org_projects(org["id"], user, role) if r["id"] not in seen]
            rows.sort(key=lambda r: r["id"], reverse=True)
        return rows
    return user_projects


def _wants_company_tools(user):
    """Les outils entreprise (lots, sécurité, menu Entreprise) ne chargent pas l'écran d'un particulier :
    visibles pour les membres d'une entreprise, les professionnels, ou si le module est allumé dans « Fonctions de l'appli »."""
    if not user:
        return False
    if org_of(user)[0]:
        return True
    return "entreprise" in M.enabled_features(user)


def _wrap_functions(orig):
    def project_functions(p, role=None, advanced=None, features=None):
        G = orig(p, role, advanced, features)
        role = role or g.get("project_role") or M.project_role(p)
        if role not in ("owner", "chef", "intervenant", "admin"):
            return G
        pid = p["id"]
        items = [{"label": _("Lots et sous-traitants"), "desc": _("Entreprises, montants, avancement par lot"),
                  "url": url_for("lots_page", project_id=pid), "ic": "pro", "module": "entreprise"},
                 {"label": _("Sécurité et pointage"), "desc": _("Effectifs du jour, incidents, causeries, EPI"),
                  "url": url_for("safety_page", project_id=pid), "ic": "shield", "module": "entreprise"}]
        u = me()
        if row_get(p, "org_id"):
            show = True
        elif role == "owner":
            feats = features if features is not None else M.enabled_features(u)
            show = "entreprise" in feats
        else:
            show = _wants_company_tools(u) or (u is not None and u["role"] == "pro")
        if show:
            idx = next((i for i, x in enumerate(G) if x.get("hidden")), len(G))
            G.insert(idx, {"key": "entreprise", "title": _("Entreprise et sécurité"), "items": items})
        elif role == "owner":
            # module éteint : rangé avec les fonctions masquées (la recherche les retrouve, un clic les ouvre)
            hid = next((x for x in G if x.get("hidden")), None)
            if hid is None:
                hid = {"key": "masquees", "title": _("Fonctions masquées"), "items": [], "collapsed": True, "hidden": True}
                G.append(hid)
            hid["items"] += items
        return G
    return project_functions


def _wrap_nav(orig):
    def app_nav(user):
        nav = orig(user)
        if user["role"] in ("fournisseur", "inspecteur"):
            return nav
        org, _r = org_of(user)
        if not org and (user["role"] == "chef" or not _wants_company_tools(user)):
            return nav
        item = dict(key="org", label=org["name"] if org else _("Entreprise"), url=url_for("org_page"), icon="people",
                    eps=("org_page", "org_audit"))
        nav["more"].insert(0, item)
        nav["side"].insert(1, item)
        return nav
    return app_nav


def _wrap_start_session(orig):
    def start_session(user):
        keep = {k: session.get(k) for k in ("invite_token",) if session.get(k)}
        orig(user)
        session.update(keep)
    return start_session


# --------------------------------------------------------------------------
# Invitations
# --------------------------------------------------------------------------
def create_invite(kind, email, role, inviter, org_id=None, project_id=None, lot_id=None, project_ids=None):
    email = email.strip().lower()
    d = db()
    # une seule invitation ouverte par personne et par cible
    d.execute("UPDATE invites SET revoked = 1 WHERE email = ? AND kind = ? AND accepted_at IS NULL AND revoked = 0 "
              "AND COALESCE(org_id, 0) = ? AND COALESCE(project_id, 0) = ?", (email, kind, org_id or 0, project_id or 0))
    token = secrets.token_urlsafe(32)
    cur = d.execute("INSERT INTO invites (kind, org_id, project_id, lot_id, email, role, project_ids, token_hash, invited_by, "
                    "created_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (kind, org_id, project_id, lot_id, email, role, json.dumps(project_ids or []), hash_token(token),
                     inviter["id"], now(), (datetime.now(timezone.utc) + timedelta(days=INVITE_DAYS)).isoformat(timespec="seconds")))
    d.commit()
    send_invite(cur.lastrowid, token)
    return cur.lastrowid


def send_invite(invite_id, token):
    d = db()
    inv = d.execute("SELECT * FROM invites WHERE id = ?", (invite_id,)).fetchone()
    inviter = d.execute("SELECT * FROM users WHERE id = ?", (inv["invited_by"],)).fetchone()
    existing = d.execute("SELECT lang FROM users WHERE email = ? AND deleted = 0", (inv["email"],)).fetchone()
    lang = (existing["lang"] if existing else None) or inviter["lang"] or I18N.DEFAULT
    link = abs_url(url_for("invite_accept", token=token))
    until = (datetime.fromisoformat(inv["expires_at"])).strftime("%d/%m/%Y")
    if inv["kind"] == "org":
        org = d.execute("SELECT * FROM organizations WHERE id = ?", (inv["org_id"],)).fetchone()
        mail(inv["email"], lang, "invitation", L("%(who)s vous invite dans %(org)s", who=inviter["name"], org=org["name"]),
             L("Rejoignez %(org)s sur ChantierVrai", org=org["name"]),
             L("%(who)s vous invite à rejoindre l'espace de l'entreprise %(org)s pour suivre ses chantiers : photos vérifiées sur place, étapes, paiements, sécurité.", who=inviter["name"], org=org["name"]).render(lang)
             + "\n\n" + (tr(L("Vous avez déjà un compte avec cette adresse : connectez-vous et l'invitation s'applique toute seule."), lang)
                         if existing else tr(L("Vous n'avez pas encore de compte : il se crée en une minute avec cette adresse."), lang)),
             L("Rejoindre %(org)s", org=org["name"]), link,
             facts=[(L("Votre rôle"), ORG_ROLES.get(inv["role"], inv["role"])), (L("Invitation valable jusqu'au"), until)])
    else:
        p = d.execute("SELECT * FROM projects WHERE id = ?", (inv["project_id"],)).fetchone()
        lot = d.execute("SELECT * FROM lots WHERE id = ?", (inv["lot_id"],)).fetchone() if inv["lot_id"] else None
        role_label = L(M.MEMBER_ROLES.get(inv["role"], inv["role"]))
        facts = [(L("Chantier"), p["name"]), (L("Votre rôle"), role_label)]
        if lot:
            facts.append((L("Lot"), lot["name"]))
            if lot["amount"]:
                facts.append((L("Montant du lot"), f"{lot['amount']:,} FCFA".replace(",", " ")))
        facts.append((L("Invitation valable jusqu'au"), until))
        mail(inv["email"], lang, "invitation", L("%(who)s vous invite sur le chantier « %(p)s »", who=inviter["name"], p=p["name"]),
             L("Vous êtes invité sur un chantier"),
             L("%(who)s vous ajoute au chantier « %(p)s » sur ChantierVrai. Vous y suivrez l'avancement, les photos vérifiées et ce qui vous concerne.", who=inviter["name"], p=p["name"]).render(lang)
             + "\n\n" + (tr(L("Vous avez déjà un compte avec cette adresse : connectez-vous et l'invitation s'applique toute seule."), lang)
                         if existing else tr(L("Vous n'avez pas encore de compte : il se crée en une minute avec cette adresse."), lang)),
             L("Voir le chantier"), link, facts=facts)
    d.execute("UPDATE invites SET sent_at = ? WHERE id = ?", (now(), invite_id))
    d.commit()


def find_invite(token):
    inv = db().execute("SELECT * FROM invites WHERE token_hash = ?", (hash_token(token),)).fetchone()
    if not inv:
        return None, _("Cette invitation n'existe pas.")
    if inv["revoked"]:
        return None, _("Cette invitation a été annulée. Demandez-en une nouvelle.")
    if inv["accepted_at"]:
        return None, _("Cette invitation a déjà été utilisée.")
    if datetime.fromisoformat(inv["expires_at"]) < datetime.now(timezone.utc):
        return None, _("Cette invitation a expiré. Demandez-en une nouvelle.")
    return inv, None


def accept_invite(inv, user):
    """Applique l'invitation au compte. Retourne (ok, message, adresse de destination)."""
    if user["email"].lower() != inv["email"].lower():
        return False, _("Cette invitation est destinée à %(e)s. Vous êtes connecté avec %(m)s.", e=inv["email"], m=user["email"]), None
    d = db()
    if inv["kind"] == "org":
        org = d.execute("SELECT * FROM organizations WHERE id = ?", (inv["org_id"],)).fetchone()
        other, _r = org_of(user)
        if other and other["id"] != org["id"]:
            return False, _("Votre compte fait déjà partie de l'entreprise %(o)s. Quittez-la d'abord.", o=other["name"]), None
        d.execute("DELETE FROM org_members WHERE org_id = ? AND user_id = ?", (org["id"], user["id"]))
        d.execute("INSERT INTO org_members (org_id, user_id, role, created_at) VALUES (?,?,?,?)",
                  (org["id"], user["id"], inv["role"], now()))
        for pid in json.loads(inv["project_ids"] or "[]"):
            if d.execute("SELECT 1 FROM projects WHERE id = ? AND org_id = ?", (pid, org["id"])).fetchone():
                d.execute("DELETE FROM org_project_access WHERE project_id = ? AND user_id = ?", (pid, user["id"]))
                d.execute("INSERT INTO org_project_access (org_id, project_id, user_id) VALUES (?,?,?)", (org["id"], pid, user["id"]))
        msg, dest = _("Bienvenue dans %(o)s.", o=org["name"]), url_for("org_page")
        M.notify(None, [inv["invited_by"]], L("%(n)s a rejoint %(o)s", n=user["name"], o=org["name"]),
                 L("%(n)s a accepté votre invitation : %(r)s.", n=user["name"], r=ORG_ROLES.get(inv["role"], inv["role"])),
                 url_for("org_page"), important=True, db=d)
    else:
        p = d.execute("SELECT * FROM projects WHERE id = ?", (inv["project_id"],)).fetchone()
        if not p:
            return False, _("Ce chantier n'existe plus."), None
        if user["id"] not in (p["owner_id"], p["chef_id"]):
            d.execute("DELETE FROM project_members WHERE project_id = ? AND user_id = ?", (p["id"], user["id"]))
            d.execute("INSERT INTO project_members (project_id, user_id, role, created_at) VALUES (?,?,?,?)",
                      (p["id"], user["id"], inv["role"], now()))
        if inv["lot_id"]:
            d.execute("UPDATE lots SET user_id = ? WHERE id = ? AND project_id = ?", (user["id"], inv["lot_id"], p["id"]))
        M.log(p["id"], L("%(n)s a rejoint le chantier : %(r)s", n=user["name"], r=L(M.MEMBER_ROLES.get(inv["role"], inv["role"]))),
              db=d, user_id=user["id"])
        M.notify(p["id"], [inv["invited_by"]], L("%(n)s a rejoint le chantier", n=user["name"]),
                 L("%(n)s a accepté votre invitation sur « %(p)s ».", n=user["name"], p=p["name"]),
                 url_for("project", project_id=p["id"]), important=True, db=d)
        msg, dest = _("Vous suivez maintenant le chantier « %(p)s ».", p=p["name"]), url_for("project", project_id=p["id"])
    d.execute("UPDATE invites SET accepted_at = ?, accepted_by = ? WHERE id = ?", (now(), user["id"], inv["id"]))
    d.commit()
    audit("invite_accept", target=f"invitation {inv['id']}", org_id=inv["org_id"], project_id=inv["project_id"])
    return True, msg, dest


def invite_project_member(p, email, role, inviter, lot_id=None):
    """Appelé par la page Intervenants quand la personne n'a pas encore de compte."""
    create_invite("projet", email, role, inviter, project_id=p["id"], lot_id=lot_id)
    M.log(p["id"], L("Invitation envoyée à %(e)s : %(r)s", e=email, r=L(M.MEMBER_ROLES.get(role, role))))
    db().commit()


# --------------------------------------------------------------------------
# Journal d'audit
# --------------------------------------------------------------------------
def audit(action, target=None, org_id=None, project_id=None, user_id=None, status=None):
    try:
        u = g.get("user")
        uid = user_id if user_id is not None else (u["id"] if u else session.get("user_id"))
        if org_id is None and uid:
            r = db().execute("SELECT org_id FROM org_members WHERE user_id = ? LIMIT 1", (uid,)).fetchone()
            org_id = r["org_id"] if r else None
        ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()[:64]
        db().execute("INSERT INTO audit_log (at, user_id, org_id, project_id, action, target, ip, agent, status) "
                     "VALUES (?,?,?,?,?,?,?,?,?)",
                     (now(), uid, org_id, project_id, action, (target or "")[:300], ip,
                      (request.headers.get("User-Agent") or "")[:200], status))
        db().commit()
    except Exception:          # le journal ne doit jamais casser une action
        M.app.logger.exception("journal d'audit")


def _after_request(resp):
    """Chaque action qui modifie quelque chose (POST/PUT/DELETE réussi) entre dans le journal d'audit,
    ainsi que les connexions refusées. Les pages consultées n'y sont pas."""
    try:
        if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
            return resp
        ep = request.endpoint or ""
        if ep in AUDIT_SKIP or ep.startswith("api_") and resp.status_code >= 400:
            return resp
        failed_login = ep in ("login", "login_code") and resp.status_code != 302
        if resp.status_code >= 400 and not failed_login:
            return resp
        org_id = None
        if ep == "login" and failed_login:
            action = "login_failed"
            target = (request.form.get("email") or "").strip().lower()[:120]
            uid = None
            # rattachée à l'entreprise du compte visé : l'administrateur voit les tentatives sur son équipe
            r = db().execute("SELECT m.org_id FROM users u JOIN org_members m ON m.user_id = u.id WHERE u.email = ?",
                             (target,)).fetchone()
            org_id = r["org_id"] if r else None
        else:
            action, target, uid = ep, None, None
            if ep == "login" and resp.status_code == 302:
                if session.get("pending_2fa"):
                    return resp            # la connexion n'est faite qu'après le code
                uid = session.get("user_id")
            if ep == "logout":
                return resp                # noté avant, dans _before_logout
            what = request.form.get("action")
            if what:
                target = f"{what}"
        pid = (request.view_args or {}).get("project_id")
        if ep == "new_project" and resp.status_code == 302 and request.form.get("for_org"):
            pid = _attach_new_project() or pid
        audit(action, target=target, project_id=pid, user_id=uid, status=resp.status_code, org_id=org_id)
    except Exception:
        M.app.logger.exception("journal d'audit")
    return resp


def _attach_new_project():
    u = me()
    org, role = org_of(u)
    if not org or role not in ("admin", "direction", "conducteur"):
        return None
    d = db()
    p = d.execute("SELECT * FROM projects WHERE owner_id = ? AND org_id IS NULL ORDER BY id DESC LIMIT 1", (u["id"],)).fetchone()
    if not p or p["created_at"] < (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(timespec="seconds"):
        return None
    d.execute("UPDATE projects SET org_id = ? WHERE id = ?", (org["id"], p["id"]))
    if role == "conducteur":
        d.execute("INSERT INTO org_project_access (org_id, project_id, user_id) VALUES (?,?,?)", (org["id"], p["id"], u["id"]))
    d.commit()
    return p["id"]


def _before_request():
    # Adresse publique vue par le serveur : utile pour les liens des e-mails si PUBLIC_URL n'est pas réglée
    if not M.app.config.get("SEEN_BASE_URL") and request.host:
        root = request.url_root
        if request.headers.get("X-Forwarded-Proto", "") == "https":
            root = root.replace("http://", "https://", 1)
        if "localhost" not in root and "127.0.0.1" not in root:
            M.app.config["SEEN_BASE_URL"] = root.rstrip("/")
    if request.endpoint == "logout" and request.method == "POST" and session.get("user_id"):
        audit("logout", user_id=session.get("user_id"))
    u = None
    if session.get("user_id") and request.endpoint not in ("static",):
        u = me()
    if not u:
        return None
    # Invitation en attente (après création du compte ou connexion)
    tok = session.get("invite_token")
    if tok and request.method == "GET" and request.endpoint not in ("invite_accept", "static"):
        session.pop("invite_token", None)
        inv, err = find_invite(tok)
        if inv:
            ok, msg, dest = accept_invite(inv, u)
            flash(msg, "ok" if ok else "error")
            if ok and dest and request.endpoint == "home":
                return redirect(dest)
        elif err:
            flash(err, "error")
    # E-mail de bienvenue, une seule fois, pour les comptes créés depuis moins de 2 jours
    if not u["welcome_at"] and not is_demo(u["email"]):
        created = u["created_at"] or ""
        recent = created >= (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds")
        db().execute("UPDATE users SET welcome_at = ? WHERE id = ?", (now(), u["id"]))
        db().commit()
        if recent:
            send_welcome(u)
    return None


# --------------------------------------------------------------------------
# Connexion Microsoft / Google (OpenID Connect)
# --------------------------------------------------------------------------
def sso_providers():
    out = {}
    if env("GOOGLE_CLIENT_ID") and env("GOOGLE_CLIENT_SECRET"):
        out["google"] = {"label": "Google", "auth": env("GOOGLE_AUTH_URL", "https://accounts.google.com/o/oauth2/v2/auth"),
                         "token": env("GOOGLE_TOKEN_URL", "https://oauth2.googleapis.com/token"),
                         "userinfo": env("GOOGLE_USERINFO_URL", "https://openidconnect.googleapis.com/v1/userinfo"),
                         "id": env("GOOGLE_CLIENT_ID"), "secret": env("GOOGLE_CLIENT_SECRET"),
                         "scope": "openid email profile"}
    if env("MICROSOFT_CLIENT_ID") and env("MICROSOFT_CLIENT_SECRET"):
        tenant = env("MICROSOFT_TENANT", "organizations")
        base = env("MICROSOFT_AUTHORITY", f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0")
        out["microsoft"] = {"label": "Microsoft", "auth": base + "/authorize", "token": base + "/token",
                            "userinfo": env("MICROSOFT_USERINFO_URL", "https://graph.microsoft.com/oidc/userinfo"),
                            "me": env("MICROSOFT_ME_URL", "https://graph.microsoft.com/v1.0/me"),
                            "id": env("MICROSOFT_CLIENT_ID"), "secret": env("MICROSOFT_CLIENT_SECRET"),
                            "scope": "openid email profile User.Read"}
    return out


def sso_start(provider):
    conf = sso_providers().get(provider)
    if not conf:
        abort(404)
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    session["sso"] = {"p": provider, "s": state, "n": nonce, "next": M.local_url(request.args.get("next"))}
    q = {"client_id": conf["id"], "response_type": "code", "scope": conf["scope"], "state": state, "nonce": nonce,
         "redirect_uri": abs_url(url_for("sso_callback", provider=provider)), "prompt": "select_account"}
    return redirect(conf["auth"] + "?" + urlencode(q))


def sso_callback(provider):
    conf = sso_providers().get(provider)
    st = session.pop("sso", None) or {}
    if not conf or st.get("p") != provider or not st.get("s") or request.args.get("state") != st.get("s"):
        flash(_("La connexion a expiré ou a été interrompue. Réessayez."), "error")
        return redirect(url_for("login"))
    if request.args.get("error") or not request.args.get("code"):
        flash(_("Connexion annulée."), "error")
        return redirect(url_for("login"))
    try:
        code, tok = http_json(conf["token"], {"grant_type": "authorization_code", "code": request.args["code"],
                                              "redirect_uri": abs_url(url_for("sso_callback", provider=provider)),
                                              "client_id": conf["id"], "client_secret": conf["secret"]}, form=True, timeout=20)
        if code != 200 or not isinstance(tok, dict) or not tok.get("access_token"):
            raise ValueError(f"jeton {code}")
        hdr = {"Authorization": "Bearer " + tok["access_token"]}
        code, info = http_json(conf["userinfo"], headers=hdr, timeout=20)
        info = info if code == 200 and isinstance(info, dict) else {}
        email = (info.get("email") or "").strip().lower()
        verified = info.get("email_verified", provider == "microsoft")
        if not email and conf.get("me"):
            code, mi = http_json(conf["me"], headers=hdr, timeout=20)
            if code == 200 and isinstance(mi, dict):
                email = (mi.get("mail") or mi.get("userPrincipalName") or "").strip().lower()
                info.setdefault("name", mi.get("displayName"))
    except Exception as e:
        M.app.logger.warning("SSO %s : %s", provider, e)
        flash(_("La connexion avec %(p)s n'a pas abouti. Réessayez ou utilisez votre mot de passe.", p=conf["label"]), "error")
        return redirect(url_for("login"))
    if not email or "@" not in email or verified in (False, "false"):
        flash(_("Votre compte %(p)s ne donne pas d'adresse e-mail vérifiée.", p=conf["label"]), "error")
        return redirect(url_for("login"))
    d = db()
    user = d.execute("SELECT * FROM users WHERE email = ? AND deleted = 0", (email,)).fetchone()
    if user is None:
        # Pas de compte : on le crée seulement si une invitation attend cette adresse ; sinon, inscription guidée
        inv = d.execute("SELECT * FROM invites WHERE email = ? AND accepted_at IS NULL AND revoked = 0 ORDER BY id DESC",
                        (email,)).fetchone()
        if not inv:
            flash(_("Aucun compte avec %(e)s. Créez-le en une minute : choisissez votre profil.", e=email), "ok")
            return redirect(url_for("register", email=email))
        name = (info.get("name") or email.split("@")[0]).strip()[:120]
        cur = d.execute("INSERT INTO users (name, email, password_hash, role, created_at, terms_at, lang, email_confirmed_at, "
                        "sso_provider) VALUES (?,?,?,?,?,?,?,?,?)",
                        (name, email, M.generate_password_hash(secrets.token_urlsafe(32)), "pro", now(), now(), g.lang,
                         now(), provider))
        d.execute("UPDATE users SET profession = 'conducteur' WHERE id = ?", (cur.lastrowid,))
        d.commit()
        user = d.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
    if user["blocked"]:
        flash(_('Ce compte est suspendu. Contactez le support.'), "error")
        return redirect(url_for("login"))
    first_link = user["sso_provider"] != provider
    d.execute("UPDATE users SET sso_provider = ?, email_confirmed_at = COALESCE(email_confirmed_at, ?) WHERE id = ?",
              (provider, now(), user["id"]))
    d.commit()
    nxt = st.get("next") or url_for("home")
    if user["totp_on"]:          # la double authentification du compte reste exigée
        chosen = session.get("lang")
        keep = session.get("invite_token")
        session.clear()
        if chosen:
            session["lang"] = chosen
        if keep:
            session["invite_token"] = keep
        session["pending_2fa"], session["pending_next"] = user["id"], nxt
        return redirect(url_for("login_code"))
    M.start_session(user)
    audit("sso_callback", target=provider, user_id=user["id"])
    if first_link and row_get(user, "welcome_at"):
        security_alert(user, "sso")
    return redirect(nxt)


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------
def _org_or_403(manage=False):
    u = me()
    org, role = org_of(u)
    if not org:
        abort(404)
    if manage and role != "admin":
        abort(403)
    return u, org, role


def org_page():
    u = me()
    org, role = org_of(u)
    d = db()
    if request.method == "POST":
        action = request.form.get("action")
        f = request.form
        if action == "create":
            if org:
                abort(400)
            name = f.get("name", "").strip()[:150]
            if len(name) < 2:
                flash(_("Indiquez le nom de l'entreprise."), "error")
                return redirect(url_for("org_page"))
            cur = d.execute("INSERT INTO organizations (name, rccm, city, phone, created_by, created_at) VALUES (?,?,?,?,?,?)",
                            (name, f.get("rccm", "").strip()[:60] or None, f.get("city", "").strip()[:80] or None,
                             f.get("phone", "").strip()[:40] or None, u["id"], now()))
            oid = cur.lastrowid
            d.execute("INSERT INTO org_members (org_id, user_id, role, created_at) VALUES (?,?,?,?)", (oid, u["id"], "admin", now()))
            mine = [r["id"] for r in d.execute("SELECT id FROM projects WHERE owner_id = ? AND org_id IS NULL", (u["id"],))]
            if f.get("attach_all") and mine:
                d.execute(f"UPDATE projects SET org_id = ? WHERE id IN ({','.join('?' * len(mine))})", (oid, *mine))
            d.commit()
            flash(_("L'espace de %(o)s est créé. Invitez maintenant votre équipe.", o=name), "ok")
            return redirect(url_for("org_page") + "#inviter")
        if not org:
            abort(404)
        if action == "leave":
            admins = d.execute("SELECT COUNT(*) FROM org_members WHERE org_id = ? AND role = 'admin'", (org["id"],)).fetchone()[0]
            if role == "admin" and admins <= 1:
                flash(_("Nommez d'abord un autre administrateur avant de quitter l'entreprise."), "error")
            else:
                d.execute("DELETE FROM org_members WHERE org_id = ? AND user_id = ?", (org["id"], u["id"]))
                d.execute("DELETE FROM org_project_access WHERE org_id = ? AND user_id = ?", (org["id"], u["id"]))
                d.commit()
                flash(_("Vous avez quitté %(o)s.", o=org["name"]), "ok")
            return redirect(url_for("org_page"))
        if role != "admin":
            abort(403)
        if action == "update":
            d.execute("UPDATE organizations SET name = ?, rccm = ?, city = ?, phone = ? WHERE id = ?",
                      (f.get("name", org["name"]).strip()[:150] or org["name"], f.get("rccm", "").strip()[:60] or None,
                       f.get("city", "").strip()[:80] or None, f.get("phone", "").strip()[:40] or None, org["id"]))
            d.commit()
            flash(_("Entreprise mise à jour."), "ok")
        elif action == "invite":
            email = f.get("email", "").strip().lower()
            r = f.get("role")
            if "@" not in email or "." not in email.split("@")[-1] or r not in ORG_ROLES:
                flash(_("Indiquez une adresse e-mail valide et un rôle."), "error")
                return redirect(url_for("org_page") + "#inviter")
            ex = d.execute("SELECT u.id FROM users u JOIN org_members m ON m.user_id = u.id WHERE u.email = ? AND m.org_id = ?",
                           (email, org["id"])).fetchone()
            if ex:
                flash(_("%(e)s fait déjà partie de l'entreprise.", e=email), "error")
                return redirect(url_for("org_page") + "#membres")
            pids = [M.to_int(x) for x in f.getlist("projects")]
            pids = [x for x in pids if d.execute("SELECT 1 FROM projects WHERE id = ? AND org_id = ?", (x, org["id"])).fetchone()]
            create_invite("org", email, r, u, org_id=org["id"], project_ids=pids if r == "conducteur" else [])
            flash(_("Invitation envoyée à %(e)s.", e=email) + ("" if MAIL.configured() else " " + _("(Aucun service d'e-mail n'est encore configuré : l'envoi est seulement simulé. Copiez le lien d'invitation ci-dessous.)")), "ok")
            return redirect(url_for("org_page") + "#invitations")
        elif action in ("resend", "revoke"):
            inv = d.execute("SELECT * FROM invites WHERE id = ? AND org_id = ? AND kind = 'org'", (M.to_int(f.get("invite_id")), org["id"])).fetchone()
            if not inv:
                abort(404)
            if action == "revoke":
                d.execute("UPDATE invites SET revoked = 1 WHERE id = ?", (inv["id"],))
                d.commit()
                flash(_("Invitation annulée."), "ok")
            else:
                create_invite("org", inv["email"], inv["role"], u, org_id=org["id"], project_ids=json.loads(inv["project_ids"] or "[]"))
                flash(_("Invitation renvoyée à %(e)s.", e=inv["email"]), "ok")
            return redirect(url_for("org_page") + "#invitations")
        elif action in ("role", "remove", "assign"):
            uid = M.to_int(f.get("user_id"))
            m = d.execute("SELECT * FROM org_members WHERE org_id = ? AND user_id = ?", (org["id"], uid)).fetchone()
            if not m:
                abort(404)
            admins = d.execute("SELECT COUNT(*) FROM org_members WHERE org_id = ? AND role = 'admin'", (org["id"],)).fetchone()[0]
            if action == "role":
                nr = f.get("role")
                if nr not in ORG_ROLES:
                    abort(400)
                if m["role"] == "admin" and nr != "admin" and admins <= 1:
                    flash(_("L'entreprise doit garder au moins un administrateur."), "error")
                else:
                    d.execute("UPDATE org_members SET role = ? WHERE org_id = ? AND user_id = ?", (nr, org["id"], uid))
                    flash(_("Rôle mis à jour."), "ok")
            elif action == "remove":
                if m["role"] == "admin" and admins <= 1:
                    flash(_("L'entreprise doit garder au moins un administrateur."), "error")
                else:
                    d.execute("DELETE FROM org_members WHERE org_id = ? AND user_id = ?", (org["id"], uid))
                    d.execute("DELETE FROM org_project_access WHERE org_id = ? AND user_id = ?", (org["id"], uid))
                    flash(_("Membre retiré de l'entreprise."), "ok")
            else:
                pids = [M.to_int(x) for x in f.getlist("projects")]
                d.execute("DELETE FROM org_project_access WHERE org_id = ? AND user_id = ?", (org["id"], uid))
                for pid in pids:
                    if d.execute("SELECT 1 FROM projects WHERE id = ? AND org_id = ?", (pid, org["id"])).fetchone():
                        d.execute("INSERT INTO org_project_access (org_id, project_id, user_id) VALUES (?,?,?)", (org["id"], pid, uid))
                flash(_("Chantiers confiés mis à jour."), "ok")
            d.commit()
            return redirect(url_for("org_page") + "#membres")
        elif action in ("attach", "detach"):
            pid = M.to_int(f.get("project_id"))
            p = d.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
            if not p:
                abort(404)
            if action == "attach":
                if p["owner_id"] != u["id"] or p["org_id"]:
                    abort(403)
                d.execute("UPDATE projects SET org_id = ? WHERE id = ?", (org["id"], pid))
                flash(_("« %(p)s » est maintenant un chantier de l'entreprise.", p=p["name"]), "ok")
            else:
                if p["org_id"] != org["id"]:
                    abort(403)
                d.execute("UPDATE projects SET org_id = NULL WHERE id = ?", (pid,))
                d.execute("DELETE FROM org_project_access WHERE project_id = ?", (pid,))
                flash(_("« %(p)s » ne fait plus partie de l'entreprise.", p=p["name"]), "ok")
            d.commit()
            return redirect(url_for("org_page") + "#chantiers")
        return redirect(url_for("org_page"))

    if not org:
        mine = d.execute("SELECT id, name FROM projects WHERE owner_id = ? AND org_id IS NULL", (u["id"],)).fetchall()
        return render_template("entreprise.html", org=None, mine=mine, ORG_ROLES=_tr(ORG_ROLES), ORG_ROLE_HELP=_tr(ORG_ROLE_HELP))
    projects = org_projects(org["id"], u, role)
    cards = [_project_card(p) for p in projects]
    members = d.execute("SELECT u.id, u.name, u.email, u.phone, m.role, m.created_at, u.sso_provider, u.totp_on "
                        "FROM org_members m JOIN users u ON u.id = m.user_id WHERE m.org_id = ? "
                        "ORDER BY CASE m.role WHEN 'admin' THEN 0 WHEN 'direction' THEN 1 WHEN 'conducteur' THEN 2 ELSE 3 END, u.name",
                        (org["id"],)).fetchall()
    access = {}
    for r in d.execute("SELECT user_id, project_id FROM org_project_access WHERE org_id = ?", (org["id"],)):
        access.setdefault(r["user_id"], set()).add(r["project_id"])
    invites = d.execute("SELECT i.*, u.name AS by_name FROM invites i JOIN users u ON u.id = i.invited_by "
                        "WHERE i.org_id = ? AND i.kind = 'org' AND i.accepted_at IS NULL AND i.revoked = 0 "
                        "ORDER BY i.id DESC", (org["id"],)).fetchall()
    mine = d.execute("SELECT id, name FROM projects WHERE owner_id = ? AND org_id IS NULL", (u["id"],)).fetchall()
    today = date.today().isoformat()
    kpi = {
        "projects": len(cards),
        "budget": sum(c["budget"] for c in cards), "paid": sum(c["paid"] for c in cards),
        "workers": sum(c["workers_today"] for c in cards),
        "open_safety": sum(c["open_safety"] for c in cards),
        "to_validate": sum(c["to_validate"] for c in cards),
        "days_safe": min([c["days_safe"] for c in cards if c["days_safe"] is not None], default=None),
    }
    return render_template("entreprise.html", org=org, role=role, cards=cards, members=members, access=access,
                           invites=invites, mine=mine, kpi=kpi, today=today, mail_on=MAIL.configured(),
                           all_projects=projects, ORG_ROLES=_tr(ORG_ROLES), ORG_ROLE_HELP=_tr(ORG_ROLE_HELP),
                           sso=sso_providers())


def _tr(d):
    lang = I18N.current_lang()
    return {k: tr(v, lang) for k, v in d.items()}


def _project_card(p):
    d = db()
    pid = p["id"]
    budget = d.execute("SELECT COALESCE(SUM(amount), 0) FROM steps WHERE project_id = ?", (pid,)).fetchone()[0]
    paid = d.execute("SELECT COALESCE(SUM(amount), 0) FROM steps WHERE project_id = ? AND status = 'paye'", (pid,)).fetchone()[0]
    n = d.execute("SELECT COUNT(*) FROM steps WHERE project_id = ?", (pid,)).fetchone()[0]
    done = d.execute("SELECT COUNT(*) FROM steps WHERE project_id = ? AND status = 'paye'", (pid,)).fetchone()[0]
    to_validate = d.execute("SELECT COUNT(*) FROM steps WHERE project_id = ? AND status = 'declare'", (pid,)).fetchone()[0]
    last = d.execute("SELECT MAX(created_at) FROM proofs WHERE project_id = ?", (pid,)).fetchone()[0]
    today = date.today().isoformat()
    workers = d.execute("SELECT COALESCE(SUM(workers), 0) FROM attendance WHERE project_id = ? AND day = ?", (pid, today)).fetchone()[0]
    if not workers:
        j = d.execute("SELECT workers FROM site_journal WHERE project_id = ? AND day = ?", (pid, today)).fetchone()
        workers = (j["workers"] or 0) if j else 0
    open_safety = d.execute("SELECT COUNT(*) FROM safety_events WHERE project_id = ? AND status = 'ouvert' "
                            "AND kind IN ('accident','presque','danger','epi')", (pid,)).fetchone()[0]
    return {"p": p, "budget": budget, "paid": paid, "pct": round(100 * done / n) if n else 0, "steps": n,
            "to_validate": to_validate, "last_proof": last, "workers_today": workers, "open_safety": open_safety,
            "days_safe": days_without_accident(pid),
            "had_accident": bool(d.execute("SELECT 1 FROM safety_events WHERE project_id = ? AND kind = 'accident'", (pid,)).fetchone())}


def days_without_accident(pid):
    d = db()
    last = d.execute("SELECT MAX(day) FROM safety_events WHERE project_id = ? AND kind = 'accident'", (pid,)).fetchone()[0]
    start = last or d.execute("SELECT created_at FROM projects WHERE id = ?", (pid,)).fetchone()[0][:10]
    try:
        return max(0, (date.today() - date.fromisoformat(start[:10])).days)
    except ValueError:
        return None


def invite_accept(token):
    inv, err = find_invite(token)
    if not inv:
        flash(err, "error")
        return redirect(url_for("home") if me() else url_for("login"))
    u = me()
    if u:
        ok, msg, dest = accept_invite(inv, u)
        if ok:
            flash(msg, "ok")
            return redirect(dest)
        return render_template("invitation.html", inv=inv, problem=msg, target=_invite_target(inv))
    session["invite_token"] = token
    exists = db().execute("SELECT 1 FROM users WHERE email = ? AND deleted = 0", (inv["email"],)).fetchone()
    if exists:
        flash(_("Connectez-vous avec %(e)s pour accepter l'invitation.", e=inv["email"]), "ok")
        return redirect(url_for("login", email=inv["email"]))
    role = "pro"
    prof = {"conducteur": "conducteur", "entrepreneur": "entrepreneur", "architecte": "architecte",
            "comptable": "comptable"}.get(inv["role"])
    if inv["kind"] == "org":
        prof = "conducteur" if inv["role"] in ("conducteur",) else None
    if inv["kind"] == "projet" and inv["role"] in ("coproprio", "finance"):
        role, prof = "proprio", None
    flash(_("Créez votre compte avec %(e)s : l'invitation s'applique dès la création.", e=inv["email"]), "ok")
    args = {"email": inv["email"], "role": role}
    if prof:
        args["profession"] = prof
    return redirect(url_for("register", **args))


def _invite_target(inv):
    d = db()
    if inv["kind"] == "org":
        o = d.execute("SELECT name FROM organizations WHERE id = ?", (inv["org_id"],)).fetchone()
        return o["name"] if o else ""
    p = d.execute("SELECT name FROM projects WHERE id = ?", (inv["project_id"],)).fetchone()
    return p["name"] if p else ""


def email_confirm(token):
    try:
        data = _serializer().loads(token, max_age=7 * 86400)
    except SignatureExpired:
        flash(_("Ce lien de confirmation a expiré. Renvoyez-en un depuis Mon compte."), "error")
        return redirect(url_for("account") if me() else url_for("login"))
    except BadSignature:
        abort(404)
    d = db()
    u = d.execute("SELECT * FROM users WHERE id = ? AND email = ?", (data.get("u"), data.get("e"))).fetchone()
    if not u:
        abort(404)
    if not u["email_confirmed_at"]:
        d.execute("UPDATE users SET email_confirmed_at = ? WHERE id = ?", (now(), u["id"]))
        d.commit()
    flash(_("Adresse e-mail confirmée. Vous recevrez les alertes importantes."), "ok")
    if me():
        return redirect(url_for("new_project") if u["role"] == "proprio" and not M.user_projects(u) else url_for("home"))
    return redirect(url_for("login", email=u["email"]))


def email_confirm_resend():
    u = me()
    if u["email_confirmed_at"]:
        flash(_("Votre adresse est déjà confirmée."), "ok")
    else:
        send_confirm(u)
        flash(_("E-mail de confirmation envoyé à %(e)s.", e=u["email"]), "ok")
    return redirect(url_for("account"))


def org_audit():
    u, org, role = _org_or_403()
    if role not in ("admin", "direction"):
        abort(403)
    return _audit_view("org", org)


def admin_audit():
    return _audit_view("admin", None)


def _audit_view(scope, org):
    d = db()
    q = request.args.get("q", "").strip()[:80]
    days = min(M.to_int(request.args.get("jours"), 30) or 30, 366)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    where, args = ["a.at >= ?"], [since]
    if scope == "org":
        pids = [r["id"] for r in d.execute("SELECT id FROM projects WHERE org_id = ?", (org["id"],))]
        uids = [r["user_id"] for r in d.execute("SELECT user_id FROM org_members WHERE org_id = ?", (org["id"],))]
        cond = ["a.org_id = ?"]
        args.append(org["id"])
        if pids:
            cond.append(f"a.project_id IN ({','.join('?' * len(pids))})")
            args += pids
        if uids:
            cond.append(f"a.user_id IN ({','.join('?' * len(uids))})")
            args += uids
        where.append("(" + " OR ".join(cond) + ")")
    if q:
        where.append("(LOWER(u.name) LIKE ? OR LOWER(u.email) LIKE ? OR LOWER(a.action) LIKE ? OR LOWER(COALESCE(a.target,'')) LIKE ? OR LOWER(COALESCE(p.name,'')) LIKE ?)")
        args += [f"%{q.lower()}%"] * 5
    rows = d.execute("SELECT a.*, u.name AS user_name, u.email AS user_email, p.name AS project_name FROM audit_log a "
                     "LEFT JOIN users u ON u.id = a.user_id LEFT JOIN projects p ON p.id = a.project_id "
                     f"WHERE {' AND '.join(where)} ORDER BY a.id DESC LIMIT 2000", args).fetchall()
    lang = I18N.current_lang()
    label = lambda a: tr(AUDIT_LABELS[a], lang) if a in AUDIT_LABELS else (
        _("Connexion refusée") if a == "login_failed" else a.replace("_", " "))
    if request.args.get("csv"):
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow([_("Date (UTC)"), _("Personne"), _("E-mail"), _("Action"), _("Détail"), _("Chantier"), _("Adresse IP"), _("Navigateur")])
        for r in rows:
            w.writerow([r["at"], r["user_name"] or "", r["user_email"] or "", label(r["action"]), r["target"] or "",
                        r["project_name"] or "", r["ip"] or "", r["agent"] or ""])
        name = "journal-audit-" + date.today().isoformat() + ".csv"
        return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={name}"})
    return render_template("audit.html", rows=rows[:500], total=len(rows), label=label, q=q, days=days, scope=scope, org=org)


def admin_emails():
    d = db()
    me_ = me()
    if request.method == "POST":
        to = (request.form.get("to") or me_["email"]).strip()
        lang = me_["lang"] or I18N.DEFAULT
        text, html_doc = MAIL.render(tr(L("Test d'envoi ChantierVrai"), lang),
                                     tr(L("Si vous lisez ce message, les e-mails de ChantierVrai partent bien : bienvenue, invitations, alertes et notifications."), lang),
                                     tr(L("Ouvrir ChantierVrai"), lang), abs_url(url_for("home")), lang=lang)
        status, detail = MAIL.send(to, "ChantierVrai – " + tr(L("Test d'envoi"), lang), text, html_doc)
        d.execute("INSERT INTO mail_log (at, to_email, subject, kind, status, detail) VALUES (?,?,?,?,?,?)",
                  (now(), to, "Test", "test", status, detail))
        d.commit()
        flash({"envoye": _("E-mail de test envoyé à %(e)s.", e=to), "simule": _("Aucun service d'e-mail configuré : l'envoi est seulement simulé.")}
              .get(status, _("Échec de l'envoi : %(d)s", d=detail)), "ok" if status == "envoye" else "error")
        return redirect(url_for("admin_emails"))
    rows = d.execute("SELECT * FROM mail_log ORDER BY id DESC LIMIT 200").fetchall()
    stats = {s: d.execute("SELECT COUNT(*) FROM mail_log WHERE status = ? AND at >= ?",
                          (s, (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds"))).fetchone()[0]
             for s in ("envoye", "simule", "echec", "en_attente")}
    return render_template("admin_emails.html", rows=rows, stats=stats, conf=MAIL.describe(), sso=list(sso_providers()))


# --------------------------------------------------------------------------
# Lots et sous-traitants
# --------------------------------------------------------------------------
def lots_page(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "intervenant", "inspecteur", "admin"))
    role = g.project_role
    can_edit = role in ("owner", "chef", "admin") and g.get("member_role") != "lecteur"
    d = db()
    u = me()
    if request.method == "POST":
        if not can_edit:
            abort(403)
        f = request.form
        action = f.get("action")
        lid = M.to_int(f.get("lot_id"))
        lot = d.execute("SELECT * FROM lots WHERE id = ? AND project_id = ?", (lid, project_id)).fetchone() if lid else None
        if action in ("save", "create"):
            name = f.get("name", "").strip()[:120]
            if not name:
                flash(_("Donnez un nom au lot (ex. Gros œuvre, Électricité, Plomberie)."), "error")
                return redirect(url_for("lots_page", project_id=project_id))
            email = f.get("contact_email", "").strip().lower()[:160] or None
            if email and ("@" not in email or "." not in email.split("@")[-1]):
                flash(_("Adresse e-mail du sous-traitant invalide."), "error")
                return redirect(url_for("lots_page", project_id=project_id))
            progress = max(0, min(100, M.to_int(f.get("progress"), 0)))
            status = f.get("status") if f.get("status") in LOT_STATUS else "prevu"
            # l'état suit l'avancement quand il n'a pas été choisi autrement
            if status == "prevu" and progress > 0:
                status = "en_cours"
            if status in ("prevu", "en_cours") and progress >= 100:
                status = "termine"
            vals = (name, f.get("company", "").strip()[:150] or None, f.get("contact_name", "").strip()[:120] or None, email,
                    f.get("contact_phone", "").strip()[:40] or None, M.to_int(f.get("amount"), 0), M.to_int(f.get("paid"), 0),
                    progress, status, f.get("start_date") or None, f.get("end_date") or None, f.get("note", "").strip()[:800] or None)
            if lot:
                d.execute("UPDATE lots SET name=?, company=?, contact_name=?, contact_email=?, contact_phone=?, amount=?, paid=?, "
                          "progress=?, status=?, start_date=?, end_date=?, note=?, updated_at=? WHERE id = ?", vals + (now(), lot["id"]))
                M.log(project_id, L("Lot mis à jour : %(n)s (%(p)s %%)", n=name, p=progress))
                if progress != lot["progress"] and progress >= 100:
                    M.notify(project_id, [p["owner_id"]], L("Lot terminé : %(n)s", n=name),
                             L("%(c)s a terminé le lot « %(n)s » sur « %(p)s ».", c=vals[1] or name, n=name, p=p["name"]),
                             url_for("lots_page", project_id=project_id), important=True, db=d)
                flash(_("Lot enregistré."), "ok")
            else:
                cur = d.execute("INSERT INTO lots (name, company, contact_name, contact_email, contact_phone, amount, paid, progress, "
                                "status, start_date, end_date, note, project_id, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                vals + (project_id, u["id"], now()))
                lid = cur.lastrowid
                M.log(project_id, L("Lot ajouté : %(n)s", n=name))
                flash(_("Lot ajouté."), "ok")
            d.commit()
            if f.get("invite") and email:
                lot = d.execute("SELECT * FROM lots WHERE id = ?", (lid,)).fetchone()
                _invite_lot(p, lot, u)
            return redirect(url_for("lots_page", project_id=project_id) + f"#lot-{lid}")
        if action == "invite" and lot:
            if not lot["contact_email"]:
                flash(_("Ajoutez d'abord l'e-mail du sous-traitant."), "error")
            else:
                _invite_lot(p, lot, u)
            return redirect(url_for("lots_page", project_id=project_id) + f"#lot-{lot['id']}")
        if action == "delete" and lot:
            d.execute("DELETE FROM lots WHERE id = ?", (lot["id"],))
            d.execute("UPDATE attendance SET lot_id = NULL WHERE lot_id = ?", (lot["id"],))
            M.log(project_id, L("Lot supprimé : %(n)s", n=lot["name"]))
            d.commit()
            flash(_("Lot supprimé."), "ok")
            return redirect(url_for("lots_page", project_id=project_id))
        abort(400)
    lots = d.execute("SELECT l.*, u.name AS user_name FROM lots l LEFT JOIN users u ON u.id = l.user_id "
                     "WHERE l.project_id = ? ORDER BY l.id", (project_id,)).fetchall()
    own_lots_only = role == "intervenant" and any(l["user_id"] == u["id"] for l in lots)
    if own_lots_only:     # un sous-traitant ne voit pas les marchés des autres entreprises
        lots = [l for l in lots if l["user_id"] == u["id"]]
    pending = {r["lot_id"]: r for r in d.execute("SELECT lot_id, email, sent_at FROM invites WHERE project_id = ? AND lot_id IS NOT NULL "
                                                   "AND accepted_at IS NULL AND revoked = 0", (project_id,))}
    total = sum(l["amount"] for l in lots)
    paid = sum(l["paid"] for l in lots)
    weighted = round(sum(l["amount"] * l["progress"] for l in lots) / total) if total else (
        round(sum(l["progress"] for l in lots) / len(lots)) if lots else 0)
    edit = M.to_int(request.args.get("modifier"), 0)
    return render_template("lots.html", p=p, lots=lots, pending=pending, total=total, paid=paid, weighted=weighted,
                           can_edit=can_edit, edit=edit, LOT_STATUS=_tr(LOT_STATUS), today=date.today().isoformat())


def _invite_lot(p, lot, inviter):
    d = db()
    u = d.execute("SELECT * FROM users WHERE email = ? AND deleted = 0", (lot["contact_email"],)).fetchone()
    if u and u["id"] in (p["owner_id"], p["chef_id"]):
        flash(_("Cette personne participe déjà au chantier."), "error")
        return
    if u and d.execute("SELECT 1 FROM project_members WHERE project_id = ? AND user_id = ?", (p["id"], u["id"])).fetchone():
        d.execute("UPDATE lots SET user_id = ? WHERE id = ?", (u["id"], lot["id"]))
        d.commit()
        flash(_("%(n)s suit déjà le chantier : le lot lui est rattaché.", n=u["name"]), "ok")
        return
    create_invite("projet", lot["contact_email"], "entrepreneur", inviter, project_id=p["id"], lot_id=lot["id"])
    M.log(p["id"], L("Sous-traitant invité : %(e)s (lot %(n)s)", e=lot["contact_email"], n=lot["name"]))
    d.commit()
    flash(_("Invitation envoyée à %(e)s.", e=lot["contact_email"]) + ("" if MAIL.configured() else " " + _("(Aucun service d'e-mail n'est encore configuré : l'envoi est seulement simulé.)")), "ok")


# --------------------------------------------------------------------------
# Sécurité et pointage
# --------------------------------------------------------------------------
def safety_page(project_id):
    p = M.load_project(project_id, roles=("owner", "chef", "intervenant", "inspecteur", "admin"))
    role = g.project_role
    can_edit = role in ("owner", "chef", "admin", "inspecteur") and g.get("member_role") != "lecteur"
    # un sous-traitant ou un conducteur invité sur le chantier pointe son équipe et signale, sans clore
    can_report = can_edit or (role == "intervenant" and g.get("member_role") in ("entrepreneur", "conducteur"))
    d = db()
    u = me()
    today = date.today()
    if request.method == "POST":
        if not can_report or (request.form.get("action") == "close" and not can_edit):
            abort(403)
        f = request.form
        action = f.get("action")
        day = f.get("day") or today.isoformat()
        try:
            dday = date.fromisoformat(day)
        except ValueError:
            dday = today
        if dday > today or dday < today - timedelta(days=30):
            flash(_("Choisissez une date des 30 derniers jours."), "error")
            return redirect(url_for("safety_page", project_id=project_id))
        day = dday.isoformat()
        if action == "pointage":
            lot_id = M.to_int(f.get("lot_id")) or None
            lot = d.execute("SELECT * FROM lots WHERE id = ? AND project_id = ?", (lot_id, project_id)).fetchone() if lot_id else None
            company = (lot["company"] or lot["name"]) if lot else (f.get("company", "").strip()[:120] or _("Équipe principale"))
            workers = max(0, min(2000, M.to_int(f.get("workers"), 0)))
            names = "\n".join(x.strip() for x in (f.get("names") or "").splitlines() if x.strip())[:3000] or None
            if names and not workers:
                workers = len(names.splitlines())
            hours = min(24.0, max(0.0, float((f.get("hours") or "0").replace(",", ".") or 0))) if (f.get("hours") or "").replace(",", ".").replace(".", "", 1).isdigit() else None
            d.execute("DELETE FROM attendance WHERE project_id = ? AND day = ? AND COALESCE(lot_id, 0) = ? AND company = ?",
                      (project_id, day, lot_id or 0, company))
            d.execute("INSERT INTO attendance (project_id, day, lot_id, company, workers, names, hours, created_by, created_at) "
                      "VALUES (?,?,?,?,?,?,?,?,?)", (project_id, day, lot_id, company, workers, names, hours, u["id"], now()))
            M.log(project_id, L("Pointage du %(d)s : %(n)s personne(s), %(c)s", d=dday.strftime("%d/%m"), n=workers, c=company))
            d.commit()
            flash(_("Pointage enregistré : %(n)s personne(s).", n=workers), "ok")
            return redirect(url_for("safety_page", project_id=project_id) + "#pointage")
        if action == "event":
            kind = f.get("kind")
            level = f.get("level") if f.get("level") in SAFETY_LEVELS else "faible"
            title = f.get("title", "").strip()[:160]
            if kind not in SAFETY_KINDS or not title:
                flash(_("Choisissez le type et décrivez en une ligne ce qui s'est passé."), "error")
                return redirect(url_for("safety_page", project_id=project_id) + "#signaler")
            if kind in ("causerie", "visite"):
                level = "faible"
            status = "clos" if kind in ("causerie", "visite") else "ouvert"
            d.execute("INSERT INTO safety_events (project_id, day, kind, level, title, description, action, attendees, status, "
                      "created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (project_id, day, kind, level, title, f.get("description", "").strip()[:2000] or None,
                       f.get("action_taken", "").strip()[:1000] or None, M.to_int(f.get("attendees"), None) if kind == "causerie" else None,
                       status, u["id"], now()))
            M.log(project_id, L("Sécurité : %(k)s – %(t)s", k=SAFETY_KINDS[kind], t=title))
            if kind == "accident" or level == "grave":
                _alert_safety(p, kind, level, title, u)
            d.commit()
            flash(_("Enregistré.") + (" " + _("La direction et le maître d'ouvrage sont prévenus.") if kind == "accident" or level == "grave" else ""), "ok")
            return redirect(url_for("safety_page", project_id=project_id) + "#evenements")
        if action == "close":
            ev = d.execute("SELECT * FROM safety_events WHERE id = ? AND project_id = ?", (M.to_int(f.get("event_id")), project_id)).fetchone()
            if not ev:
                abort(404)
            d.execute("UPDATE safety_events SET status = 'clos', closed_at = ?, closed_by = ?, action = COALESCE(?, action) WHERE id = ?",
                      (now(), u["id"], f.get("action_taken", "").strip()[:1000] or None, ev["id"]))
            M.log(project_id, L("Sécurité : point clos – %(t)s", t=ev["title"]))
            d.commit()
            flash(_("Point de sécurité clos."), "ok")
            return redirect(url_for("safety_page", project_id=project_id) + "#evenements")
        abort(400)
    lots = d.execute("SELECT id, name, company FROM lots WHERE project_id = ? ORDER BY id", (project_id,)).fetchall()
    since = (today - timedelta(days=13)).isoformat()
    att = d.execute("SELECT a.*, u.name AS author FROM attendance a LEFT JOIN users u ON u.id = a.created_by "
                    "WHERE a.project_id = ? AND a.day >= ? ORDER BY a.day DESC, a.company", (project_id, since)).fetchall()
    per_day = {}
    for r in att:
        per_day[r["day"]] = per_day.get(r["day"], 0) + (r["workers"] or 0)
    journal = {r["day"]: r["workers"] or 0 for r in d.execute(
        "SELECT day, workers FROM site_journal WHERE project_id = ? AND day >= ?", (project_id, since))}
    series = []
    for i in range(13, -1, -1):
        dd = (today - timedelta(days=i)).isoformat()
        series.append({"day": dd, "n": per_day.get(dd, journal.get(dd, 0)), "from_journal": dd not in per_day and dd in journal})
    peak = max([s["n"] for s in series] + [1])
    events = d.execute("SELECT e.*, u.name AS author FROM safety_events e LEFT JOIN users u ON u.id = e.created_by "
                       "WHERE e.project_id = ? ORDER BY CASE e.status WHEN 'ouvert' THEN 0 ELSE 1 END, e.day DESC, e.id DESC LIMIT 100",
                       (project_id,)).fetchall()
    month = (today - timedelta(days=30)).isoformat()
    stats = {
        "today": series[-1]["n"],
        "days_safe": days_without_accident(project_id),
        "open": sum(1 for e in events if e["status"] == "ouvert" and e["kind"] not in ("causerie", "visite")),
        "talks": d.execute("SELECT COUNT(*) FROM safety_events WHERE project_id = ? AND kind = 'causerie' AND day >= ?",
                           (project_id, month)).fetchone()[0],
        "near": d.execute("SELECT COUNT(*) FROM safety_events WHERE project_id = ? AND kind = 'presque' AND day >= ?",
                          (project_id, month)).fetchone()[0],
        "hours": round(sum((r["hours"] or 8) * (r["workers"] or 0) for r in att)),
    }
    return render_template("securite.html", p=p, can_edit=can_edit, can_report=can_report, lots=lots, att=att, series=series, peak=peak,
                           events=events, stats=stats, today=today.isoformat(),
                           min_day=(today - timedelta(days=30)).isoformat(),
                           SAFETY_KINDS=_tr(SAFETY_KINDS), SAFETY_LEVELS=_tr(SAFETY_LEVELS))


def _alert_safety(p, kind, level, title, author):
    d = db()
    who = {p["owner_id"], p["chef_id"]}
    if row_get(p, "org_id"):
        who |= {r["user_id"] for r in d.execute("SELECT user_id FROM org_members WHERE org_id = ? AND role IN ('admin','direction')",
                                                  (p["org_id"],))}
        who |= {r["user_id"] for r in d.execute("SELECT user_id FROM org_project_access WHERE project_id = ?", (p["id"],))}
    who.discard(author["id"])
    M.notify(p["id"], list(who), L("Sécurité : %(k)s sur « %(p)s »", k=SAFETY_KINDS[kind], p=p["name"]),
             L("%(t)s — signalé par %(n)s, niveau %(l)s.", t=title, n=author["name"], l=SAFETY_LEVELS[level]),
             url_for("safety_page", project_id=p["id"]) + "#evenements", important=True, db=d)


# --------------------------------------------------------------------------
# Branchement
# --------------------------------------------------------------------------
def init(module):
    global M
    M = module
    app = M.app
    M.SCHEMA += SCHEMA
    # « Fonctions de l'appli » : éteint par défaut pour un particulier, allumé pour un professionnel
    if "entreprise" not in M.FEATURE_KEYS:
        M.FEATURE_MODULES.append(("entreprise", L("Entreprise, lots et sécurité"),
                                  L("Équipe et rôles, sous-traitants par lot, pointage, sécurité, journal d'audit"), False))
        M.FEATURE_KEYS.append("entreprise")
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    M.project_role = _wrap_project_role(M.project_role)
    M.user_projects = _wrap_user_projects(M.user_projects)
    M.project_functions = _wrap_functions(M.project_functions)
    M.app_nav = _wrap_nav(M.app_nav)
    M.start_session = _wrap_start_session(M.start_session)
    # adresse publique pour les liens des e-mails quand PUBLIC_URL n'est pas réglée
    orig_public = M.public_url

    def public_url(path):
        return orig_public(path) or ((app.config.get("SEEN_BASE_URL") + path) if app.config.get("SEEN_BASE_URL") else None)
    M.public_url = public_url

    app.before_request(_before_request)
    app.after_request(_after_request)
    lr, ar = M.login_required, M.admin_required
    app.add_url_rule("/entreprise", "org_page", lr(org_page), methods=["GET", "POST"])
    app.add_url_rule("/entreprise/journal", "org_audit", lr(org_audit))
    app.add_url_rule("/invitation/<token>", "invite_accept", invite_accept)
    app.add_url_rule("/confirmer-email/<token>", "email_confirm", email_confirm)
    app.add_url_rule("/compte/confirmer-email", "email_confirm_resend", lr(email_confirm_resend), methods=["POST"])
    app.add_url_rule("/chantiers/<int:project_id>/lots", "lots_page", lr(lots_page), methods=["GET", "POST"])
    app.add_url_rule("/chantiers/<int:project_id>/securite", "safety_page", lr(safety_page), methods=["GET", "POST"])
    app.add_url_rule("/admin/journal-audit", "admin_audit", ar(admin_audit, perm="journal"))
    app.add_url_rule("/admin/emails", "admin_emails", ar(admin_emails, perm="platform"), methods=["GET", "POST"])
    app.add_url_rule("/connexion/sso/<provider>", "sso_start", sso_start)
    app.add_url_rule("/connexion/sso/<provider>/retour", "sso_callback", sso_callback)

    @app.context_processor
    def _ctx():
        u = g.get("user")
        org = org_of(u) if u else (None, None)
        return {"sso_providers": sso_providers, "my_org": org[0], "my_org_role": org[1]}
