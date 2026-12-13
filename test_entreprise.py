"""Test des fonctions entreprise et des e-mails, de bout en bout.
- e-mail de bienvenue (une seule fois) avec lien de confirmation d'adresse, et renvoi du lien ;
- espace entreprise : création, rattachement des chantiers, invitation par e-mail d'une personne sans compte,
  création du compte depuis l'invitation, rôles (direction, conducteur, lecture seule), accès aux chantiers ;
- intervenant sans compte invité depuis la page Intervenants ;
- lots et sous-traitants : ajout, invitation, avancement, notification de lot terminé ;
- sécurité et pointage : pointage, accident grave (alerte e-mail), causerie, clôture, droits ;
- journal d'audit : connexions, connexion refusée, actions, export CSV, cloisonnement entre entreprises ;
- alertes de sécurité par e-mail (mot de passe changé) ;
- connexion Microsoft / Google (OpenID Connect) avec un fournisseur simulé, état anti-rejeu ;
- moteur d'e-mails : modèle HTML, choix du fournisseur, expéditeur par défaut contact@egalyx.com.
Lancement : python3 test_entreprise.py
"""
import io, os, re, sys, tempfile
from datetime import date, datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_ent_")
for k in ("BREVO_API_KEY", "RESEND_API_KEY", "SMTP_HOST", "MAIL_FROM", "SMTP_FROM", "ANTHROPIC_API_KEY", "PUBLIC_URL",
          "GOOGLE_CLIENT_ID", "MICROSOFT_CLIENT_ID"):
    os.environ.pop(k, None)
os.environ["BREVO_API_KEY"] = "test-brevo"           # un fournisseur « configuré » ; l'envoi réel est intercepté

import app as A
import entreprise as ENT
from services import mailer as MAIL
from services import notify as NOTIFY

A.app.config["TESTING"] = True
# les pages échappent les apostrophes (&#39;) : on compare le texte tel que la personne le lit
import html as _html
from werkzeug.wrappers import Response as _R
_orig_get_data = _R.get_data
_R.get_data = lambda self, as_text=False, **kw: _html.unescape(_orig_get_data(self, as_text=True, **kw)) if as_text else _orig_get_data(self, **kw)
PW = "Bingerville-2026"
SITE = (5.3521, -3.8892)
ok = 0
SENT = []           # e-mails « envoyés » : (destinataire, objet, texte, html)


def fake_http(url, payload=None, headers=None, **kw):
    """Brevo simulé : on garde l'e-mail et on répond comme l'API."""
    assert url == "https://api.brevo.com/v3/smtp/email", url
    assert headers["api-key"] == "test-brevo"
    SENT.append((payload["to"][0]["email"], payload["subject"], payload["textContent"], payload.get("htmlContent", ""),
                 payload["sender"]))
    return 201, {"messageId": f"<m{len(SENT)}@brevo>"}


MAIL.http_json = fake_http


def check(cond, msg):
    global ok
    assert cond, msg
    ok += 1
    print("  ✓", msg)


def tok(c, url="/"):
    m = re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True))
    assert m, url
    return m.group(1)


def post(c, url, data, page=None, follow=True):
    data = dict(data); data["csrf"] = tok(c, page or url)
    return c.post(url, data=data, follow_redirects=follow)


def register(c, email, role, name, **extra):
    r = post(c, "/inscription", dict(terms="1", role=role, name=name, email=email, password=PW, **extra), "/inscription", follow=False)
    assert r.status_code == 302, (email, r.status_code, r.get_data(as_text=True)[:500])
    return r


def login(c, email, pw=PW):
    return post(c, "/connexion", dict(email=email, password=pw), "/connexion", follow=False)


def mails_to(email):
    return [m for m in SENT if m[0] == email]


def link_in(text, part):
    m = re.search(r"(https?://\S*" + re.escape(part) + r"\S*)", text)
    assert m, (part, text[:600])
    return m.group(1).replace("http://localhost", "")


def new_project(c, name):
    data = dict(name=name, address="Bingerville", lat=str(SITE[0]), lng=str(SITE[1]), radius="100",
                start_date=date.today().isoformat(), pay_mode="manuel", kind="prive", for_org="1")
    for i, (n, a, dd) in enumerate(A.DEFAULT_STEPS[:3]):
        data[f"step_name_{i}"], data[f"step_amount_{i}"], data[f"step_days_{i}"] = n, str(a), str(dd)
    r = post(c, "/chantiers/nouveau", data, "/chantiers/nouveau", follow=False)
    assert r.status_code == 302, r.status_code
    return int(r.headers["Location"].rstrip("/").split("/")[-1].split("?")[0])


def row(sql, *args):
    with A.app.app_context():
        return A.get_db().execute(sql, args).fetchone()


# --------------------------------------------------------------------------
print("1. Moteur d'e-mails")
name, addr = MAIL.sender()
check(addr == "contact@egalyx.com" and name == "ChantierVrai", "expéditeur par défaut : ChantierVrai <contact@egalyx.com>")
os.environ["MAIL_FROM"] = "ChantierVrai <bonjour@chantiervrai.ci>"
check(MAIL.sender() == ("ChantierVrai", "bonjour@chantiervrai.ci"), "MAIL_FROM change l'expéditeur sans toucher au code")
os.environ.pop("MAIL_FROM")
check(MAIL.provider() == "brevo", "Brevo choisi quand BREVO_API_KEY est présente")
txt, html = MAIL.render("Titre <script>", "Bonjour **Awa**,\n\nLigne", "Ouvrir", "https://x.ci/a?b=1&c=2",
                        facts=[("Montant", "1 000 FCFA")])
check("<script>" not in html and "&lt;script&gt;" in html, "le modèle échappe le HTML (pas d'injection)")
check("<strong" in html and "https://x.ci/a?b=1&amp;c=2" in html and "1 000 FCFA" in html, "gras, bouton et tableau rendus")
check("Ouvrir : https://x.ci/a?b=1&c=2" in txt, "version texte avec le lien en clair")
os.environ.pop("BREVO_API_KEY")
st, det = MAIL.send("a@b.ci", "x", "y")
check(st == "simule", "sans fournisseur : envoi simulé, l'application continue")
os.environ["SMTP_HOST"] = "127.0.0.1"; os.environ["SMTP_PORT"] = "1"
st, det = MAIL.send("a@b.ci", "x", "y")
check(st == "echec" and det, "SMTP injoignable : échec propre, sans exception")
os.environ.pop("SMTP_HOST"); os.environ.pop("SMTP_PORT")
os.environ["BREVO_API_KEY"] = "test-brevo"

# --------------------------------------------------------------------------
print("2. Bienvenue et confirmation d'adresse")
own = A.app.test_client()
register(own, "aminata@batir.ci", "proprio", "Aminata Koné")
own.get("/")
w = mails_to("aminata@batir.ci")
check(len(w) == 1 and "Bienvenue" in w[0][1], "e-mail de bienvenue envoyé à la création du compte")
check(w[0][4] == {"name": "ChantierVrai", "email": "contact@egalyx.com"}, "envoyé depuis contact@egalyx.com")
check("<table" in w[0][3] and "Confirmer mon adresse" in w[0][3], "e-mail HTML avec bouton de confirmation")
own.get("/compte"); own.get("/")
check(len(mails_to("aminata@batir.ci")) == 1, "une seule fois, même après plusieurs pages")
check("Confirmez votre adresse e-mail" in own.get("/compte").get_data(as_text=True), "Mon compte propose de confirmer l'adresse")
post(own, "/compte/confirmer-email", {}, "/compte")
check(len(mails_to("aminata@batir.ci")) == 2, "le lien de confirmation peut être renvoyé")
r = own.get(link_in(w[0][2], "/confirmer-email/"), follow_redirects=True)
check(row("SELECT email_confirmed_at FROM users WHERE email = ?", "aminata@batir.ci")[0], "le lien confirme l'adresse")
check("adresse confirmée" in own.get("/compte").get_data(as_text=True), "Mon compte affiche l'adresse confirmée")
check(own.get("/confirmer-email/faux-jeton").status_code == 404, "un lien falsifié est refusé")

# --------------------------------------------------------------------------
print("3. Espace entreprise")
p1 = new_project(own, "Résidence Les Palmiers")
h = own.get("/entreprise").get_data(as_text=True)
check("Créer l'espace de votre entreprise" in h, "page de création de l'espace entreprise")
r = post(own, "/entreprise", dict(action="create", name="Bâtir Ivoire SARL", rccm="CI-ABJ-2026-B-123", city="Abidjan", attach_all="1"))
h = r.get_data(as_text=True)
check("Bâtir Ivoire SARL" in h and "Résidence Les Palmiers" in h, "entreprise créée, chantier existant rattaché")
org = row("SELECT * FROM organizations WHERE name = ?", "Bâtir Ivoire SARL")
check(row("SELECT role FROM org_members WHERE org_id = ?", org["id"])["role"] == "admin", "le créateur est administrateur")
p2 = new_project(own, "Immeuble R+4 Cocody")
check(row("SELECT org_id FROM projects WHERE id = ?", p2)["org_id"] == org["id"], "un nouveau chantier est rattaché à l'entreprise")
check("Entreprise" in own.get("/").get_data(as_text=True) or "Bâtir Ivoire" in own.get("/").get_data(as_text=True), "l'entreprise apparaît dans le menu")

# invitation d'une directrice qui n'a pas de compte
post(own, "/entreprise", dict(action="invite", email="Direction@Batir.ci", role="direction"))
inv_mail = mails_to("direction@batir.ci")
check(len(inv_mail) == 1 and "Bâtir Ivoire SARL" in inv_mail[0][1], "e-mail d'invitation envoyé (adresse normalisée)")
check("Direction" in inv_mail[0][2] and "14" not in inv_mail[0][1], "le rôle figure dans l'invitation")
link = link_in(inv_mail[0][2], "/invitation/")
dirc = A.app.test_client()
r = dirc.get(link, follow_redirects=False)
check(r.status_code == 302 and "inscription" in r.headers["Location"] and "direction@batir.ci" in r.headers["Location"],
      "sans compte : redirigée vers l'inscription, adresse pré-remplie")
check('value="direction@batir.ci"' in dirc.get(r.headers["Location"]).get_data(as_text=True), "le formulaire d'inscription est pré-rempli")
register(dirc, "direction@batir.ci", "pro", "Mariam Traoré", profession="conducteur")
h = dirc.get("/", follow_redirects=True).get_data(as_text=True)
check(row("SELECT role FROM org_members WHERE user_id = (SELECT id FROM users WHERE email = ?)", "direction@batir.ci")["role"] == "direction",
      "compte créé : l'invitation s'applique toute seule")
check(any("a rejoint" in m[1] for m in mails_to("aminata@batir.ci")), "l'administratrice est prévenue par e-mail")
check(dirc.get(f"/chantiers/{p1}").status_code == 200 and dirc.get(f"/chantiers/{p2}").status_code == 200,
      "la direction voit tous les chantiers de l'entreprise")
check(dirc.get(link, follow_redirects=True).status_code == 200 and "déjà été utilisée" in dirc.get(link, follow_redirects=True).get_data(as_text=True),
      "un lien d'invitation ne sert qu'une fois")
check(dirc.post("/entreprise", data=dict(action="invite", email="x@y.ci", role="lecteur", csrf=tok(dirc, "/entreprise"))).status_code == 403,
      "la direction ne gère pas les membres")

# conducteur de travaux existant, un seul chantier confié
cond = A.app.test_client()
register(cond, "yao@batir.ci", "pro", "Yao Kouassi", profession="conducteur")
cond.get("/")
post(own, "/entreprise", dict(action="invite", email="yao@batir.ci", role="conducteur", projects=str(p2)))
link = link_in(mails_to("yao@batir.ci")[-1][2], "/invitation/")
check("déjà un compte" in mails_to("yao@batir.ci")[-1][2], "l'invitation dit qu'il suffit de se connecter")
cond.get(link, follow_redirects=True)
check(cond.get(f"/chantiers/{p2}").status_code == 200, "le conducteur accède au chantier confié")
check(cond.get(f"/chantiers/{p1}").status_code == 403, "… et pas aux autres chantiers")
post(own, "/entreprise", dict(action="assign", user_id=str(row("SELECT id FROM users WHERE email = ?", "yao@batir.ci")[0]), projects=[str(p1), str(p2)]))
check(cond.get(f"/chantiers/{p1}").status_code == 200, "l'administratrice lui confie un deuxième chantier")

# lecture seule
lect = A.app.test_client()
register(lect, "audit@banque.ci", "pro", "Bureau d'audit", profession="comptable")
post(own, "/entreprise", dict(action="invite", email="audit@banque.ci", role="lecteur"))
lect.get(link_in(mails_to("audit@banque.ci")[-1][2], "/invitation/"), follow_redirects=True)
check(lect.get(f"/chantiers/{p1}").status_code == 200, "la lecture seule consulte les chantiers")
check(lect.post(f"/chantiers/{p1}/lots", data=dict(action="create", name="X", csrf=tok(lect, f"/chantiers/{p1}/lots"))).status_code == 403,
      "… sans pouvoir rien modifier")

# mauvaise personne connectée
intrus = A.app.test_client()
register(intrus, "intrus@x.ci", "proprio", "Intrus")
post(own, "/entreprise", dict(action="invite", email="quelquun@batir.ci", role="lecteur"))
h = intrus.get(link_in(mails_to("quelquun@batir.ci")[-1][2], "/invitation/"), follow_redirects=True).get_data(as_text=True)
check("destinée à quelquun@batir.ci" in h, "une invitation ouverte avec un autre compte est refusée")
check(intrus.get(f"/chantiers/{p1}").status_code == 403, "un compte extérieur n'a aucun accès")
check(intrus.get("/entreprise/journal").status_code == 404, "ni au journal de l'entreprise")

# annulation et dernier administrateur
inv = row("SELECT id FROM invites WHERE email = ? AND accepted_at IS NULL", "quelquun@batir.ci")
post(own, "/entreprise", dict(action="revoke", invite_id=str(inv["id"])))
h = A.app.test_client().get(link_in(mails_to("quelquun@batir.ci")[-1][2], "/invitation/"), follow_redirects=True).get_data(as_text=True)
check("annulée" in h, "une invitation annulée ne fonctionne plus")
h = post(own, "/entreprise", dict(action="leave")).get_data(as_text=True)
check("autre administrateur" in h, "le dernier administrateur ne peut pas partir")

# --------------------------------------------------------------------------
print("4. Intervenant sans compte, invité depuis le chantier")
post(own, f"/chantiers/{p1}/membres", dict(email="archi@studio.ci", role="architecte"), f"/chantiers/{p1}?onglet=dossier")
m = mails_to("archi@studio.ci")
check(len(m) == 1 and "Résidence Les Palmiers" in m[0][1], "l'architecte sans compte reçoit une invitation par e-mail")
arch = A.app.test_client()
r = arch.get(link_in(m[0][2], "/invitation/"))
check("profession=architecte" in r.headers["Location"], "l'inscription propose directement le métier d'architecte")
register(arch, "archi@studio.ci", "pro", "Studio Archi", profession="architecte")
arch.get("/")
check(row("SELECT role FROM project_members WHERE project_id = ? AND user_id = (SELECT id FROM users WHERE email = ?)", p1, "archi@studio.ci")["role"] == "architecte",
      "son compte créé, il suit le chantier comme architecte")

# --------------------------------------------------------------------------
print("5. Lots et sous-traitants")
h = own.get(f"/chantiers/{p1}/lots").get_data(as_text=True)
check("Ajouter un lot" in h, "page Lots et sous-traitants")
post(own, f"/chantiers/{p1}/lots", dict(action="create", name="Électricité", company="Elec Plus SARL", contact_email="elec@plus.ci",
                                       amount="12 500 000", paid="2 000 000", progress="30", status="prevu", invite="1"))
lot = row("SELECT * FROM lots WHERE project_id = ?", p1)
check(lot["amount"] == 12500000 and lot["status"] == "en_cours", "lot enregistré, montant lu, état déduit de l'avancement")
m = mails_to("elec@plus.ci")
check(len(m) == 1 and "Électricité" in m[0][2] and "12 500 000 FCFA" in m[0][2], "le sous-traitant reçoit l'invitation avec son lot et son montant")
sub = A.app.test_client()
sub.get(link_in(m[0][2], "/invitation/"))
register(sub, "elec@plus.ci", "pro", "Elec Plus", profession="entrepreneur")
sub.get("/")
check(row("SELECT user_id FROM lots WHERE id = ?", lot["id"])["user_id"], "le lot est relié au compte du sous-traitant")
check("Sur ChantierVrai : Elec Plus" in own.get(f"/chantiers/{p1}/lots").get_data(as_text=True), "la page montre qu'il a rejoint")
check(sub.post(f"/chantiers/{p1}/lots", data=dict(action="create", name="Y", csrf=tok(sub, f"/chantiers/{p1}/lots"))).status_code == 403,
      "le sous-traitant ne modifie pas les lots")
before = len(mails_to("aminata@batir.ci"))
post(cond, f"/chantiers/{p1}/lots", dict(action="save", lot_id=str(lot["id"]), name="Électricité", company="Elec Plus SARL",
                                         contact_email="elec@plus.ci", amount="12500000", paid="9000000", progress="100", status="en_cours"))
check(row("SELECT status FROM lots WHERE id = ?", lot["id"])["status"] == "termine", "à 100 %, le lot passe « Terminé »")
check(len(mails_to("aminata@batir.ci")) > before, "le maître d'ouvrage est prévenu du lot terminé")
h = own.get(f"/chantiers/{p1}/lots").get_data(as_text=True)
check("72 %" in h, "montant réglé en pourcentage")
check(own.get(f"/chantiers/{p1}?onglet=plus").get_data(as_text=True).count("Lots et sous-traitants") >= 1,
      "Lots et Sécurité figurent dans « Toutes les fonctions »")

# --------------------------------------------------------------------------
print("6. Sécurité et pointage")
h = sub.get(f"/chantiers/{p1}/securite").get_data(as_text=True)
check("Pointer une équipe" in h, "le sous-traitant peut pointer son équipe")
post(sub, f"/chantiers/{p1}/securite", dict(action="pointage", lot_id=str(lot["id"]), workers="", names="Koffi\nAwa\nIbrahim", hours="8"))
check(row("SELECT workers FROM attendance WHERE project_id = ?", p1)["workers"] == 3, "pointage : 3 noms = 3 personnes")
post(sub, f"/chantiers/{p1}/securite", dict(action="pointage", lot_id=str(lot["id"]), workers="5"))
check(row("SELECT COUNT(*) FROM attendance WHERE project_id = ?", p1)[0] == 1, "un nouveau pointage du même jour remplace le précédent")
post(own, f"/chantiers/{p1}/securite", dict(action="pointage", workers="12"))
h = own.get(f"/chantiers/{p1}/securite").get_data(as_text=True)
check(re.search(r"aujourd'hui</span><b>17<", h), "effectif du jour : 17 personnes (toutes entreprises)")
before_dir = len(mails_to("direction@batir.ci"))
post(sub, f"/chantiers/{p1}/securite", dict(action="event", kind="accident", level="grave", title="Chute d'échafaudage, ouvrier blessé à la jambe"))
check(len(mails_to("direction@batir.ci")) > before_dir and len([x for x in mails_to("aminata@batir.ci") if "Sécurité" in x[1]]) == 1,
      "accident grave : direction et maître d'ouvrage alertés par e-mail")
check(re.search(r"Jours sans accident</span><b>0<", own.get(f"/chantiers/{p1}/securite").get_data(as_text=True)), "compteur « jours sans accident » remis à 0")
ev = row("SELECT id FROM safety_events WHERE project_id = ? AND kind = 'accident'", p1)
check(sub.post(f"/chantiers/{p1}/securite", data=dict(action="close", event_id=str(ev["id"]), csrf=tok(sub, f"/chantiers/{p1}/securite"))).status_code == 403,
      "le sous-traitant ne clôt pas un incident")
post(cond, f"/chantiers/{p1}/securite", dict(action="close", event_id=str(ev["id"]), action_taken="Garde-corps posés"))
check(row("SELECT status, action FROM safety_events WHERE id = ?", ev["id"])["status"] == "clos", "le conducteur clôt l'incident avec la mesure prise")
post(own, f"/chantiers/{p1}/securite", dict(action="event", kind="causerie", title="Port du harnais", attendees="15"))
check(row("SELECT status, attendees FROM safety_events WHERE kind = 'causerie'")["attendees"] == 15, "causerie notée avec ses participants")
r = post(own, f"/chantiers/{p1}/securite", dict(action="pointage", day=(date.today() + timedelta(days=2)).isoformat(), workers="3"))
check("30 derniers jours" in r.get_data(as_text=True), "pas de pointage dans le futur")
check(lect.post(f"/chantiers/{p1}/securite", data=dict(action="pointage", workers="1", csrf=tok(lect, f"/chantiers/{p1}/securite"))).status_code == 403,
      "la lecture seule ne pointe pas")
h = own.get("/entreprise").get_data(as_text=True)
check("Chantiers de l'entreprise" in h and re.search(r"Sur les chantiers aujourd'hui</span><b>17<", h), "tableau de bord entreprise : effectifs et chantiers")

# --------------------------------------------------------------------------
print("7. Journal d'audit")
bad = A.app.test_client()
post(bad, "/connexion", dict(email="aminata@batir.ci", password="mauvais"), "/connexion")
h = own.get("/entreprise/journal").get_data(as_text=True)
check("Connexion refusée" in h and "Lots et sous-traitants" in h and "Sécurité et pointage" in h, "connexions refusées et actions tracées")
check("Invitation acceptée" in h, "invitations acceptées tracées")
csvr = own.get("/entreprise/journal?csv=1")
check(csvr.mimetype == "text/csv" and "Aminata Koné" in csvr.get_data(as_text=True), "export CSV du journal")
check(dirc.get("/entreprise/journal").status_code == 200 and cond.get("/entreprise/journal").status_code == 403,
      "journal ouvert à l'administration et à la direction, pas aux conducteurs")
autre = A.app.test_client()
register(autre, "boss@autre.ci", "proprio", "Autre Patron")
post(autre, "/entreprise", dict(action="create", name="Autre BTP"))
h = autre.get("/entreprise/journal").get_data(as_text=True)
check("Aminata" not in h and "Résidence Les Palmiers" not in h, "une autre entreprise ne voit rien du journal de la première")
check(autre.get(f"/chantiers/{p1}").status_code == 403, "ni ses chantiers")

# --------------------------------------------------------------------------
print("8. Alertes de sécurité")
post(own, "/compte/securite", dict(action="password", current=PW, password="Nouveau-Mot-2026", password2="Nouveau-Mot-2026"), "/compte/securite")
check(any("Alerte de sécurité" in m[1] for m in mails_to("aminata@batir.ci")), "e-mail d'alerte après un changement de mot de passe")

# --------------------------------------------------------------------------
print("9. Connexion Microsoft / Google")
os.environ.update({"MICROSOFT_CLIENT_ID": "cid", "MICROSOFT_CLIENT_SECRET": "sec", "MICROSOFT_AUTHORITY": "https://idp.test/oauth2"})
check("Continuer avec Microsoft" in A.app.test_client().get("/connexion").get_data(as_text=True), "bouton Microsoft sur la page de connexion")
calls = []


def fake_idp(url, payload=None, headers=None, form=False, **kw):
    calls.append(url)
    if url.endswith("/token"):
        assert payload["code"] == "BON-CODE" and payload["client_secret"] == "sec" and form
        return 200, {"access_token": "AT", "id_token": "x"}
    if "userinfo" in url:
        assert headers["Authorization"] == "Bearer AT"
        return 200, {"email": IDP_EMAIL, "name": "Yao Kouassi"}
    raise AssertionError(url)


ENT.http_json = fake_idp
IDP_EMAIL = "yao@batir.ci"
s = A.app.test_client()
r = s.get("/connexion/sso/microsoft")
check(r.status_code == 302 and r.headers["Location"].startswith("https://idp.test/oauth2/authorize?"), "redirection vers Microsoft")
state = re.search(r"state=([^&]+)", r.headers["Location"]).group(1)
r = s.get(f"/connexion/sso/microsoft/retour?code=BON-CODE&state=FAUX")
check("expiré" in s.get("/connexion").get_data(as_text=True) or r.status_code == 302, "état falsifié refusé")
r = s.get("/connexion/sso/microsoft")
state = re.search(r"state=([^&]+)", r.headers["Location"]).group(1)
r = s.get(f"/connexion/sso/microsoft/retour?code=BON-CODE&state={state}", follow_redirects=False)
check(r.status_code == 302 and s.get(f"/chantiers/{p2}").status_code == 200, "connecté avec Microsoft, accès à ses chantiers")
check(row("SELECT sso_provider FROM users WHERE email = ?", "yao@batir.ci")["sso_provider"] == "microsoft", "compte relié à Microsoft")
r = s.get(f"/connexion/sso/microsoft/retour?code=BON-CODE&state={state}")
check(r.status_code == 302 and "connexion" in r.headers["Location"], "un même retour ne peut pas être rejoué")
IDP_EMAIL = "inconnu@ailleurs.ci"
s2 = A.app.test_client()
r = s2.get("/connexion/sso/microsoft"); state = re.search(r"state=([^&]+)", r.headers["Location"]).group(1)
r = s2.get(f"/connexion/sso/microsoft/retour?code=BON-CODE&state={state}")
check("inscription" in r.headers["Location"] and not row("SELECT 1 FROM users WHERE email = ?", "inconnu@ailleurs.ci"),
      "adresse inconnue sans invitation : pas de compte créé, inscription guidée")
check(A.app.test_client().get("/connexion/sso/google").status_code == 404, "fournisseur non configuré : page introuvable")

# --------------------------------------------------------------------------
print("10. Administration")
with A.app.app_context():
    A.get_db().execute("UPDATE users SET is_admin = 1, staff_role = 'super' WHERE email = ?", ("boss@autre.ci",)); A.get_db().commit()
h = autre.get("/admin/emails").get_data(as_text=True)
check("Brevo" in h and "contact@egalyx.com" in h and "elec@plus.ci" in h, "console : service, expéditeur et derniers e-mails")
n = len(SENT)
post(autre, "/admin/emails", dict(to="test@egalyx.com"))
check(len(SENT) == n + 1 and SENT[-1][0] == "test@egalyx.com", "bouton « Envoyer le test »")
check("Connexion refusée" in autre.get("/admin/journal-audit").get_data(as_text=True), "journal d'audit complet pour le super-admin")
check(own.get("/admin/emails").status_code == 403, "pages réservées à l'équipe ChantierVrai")

# --------------------------------------------------------------------------
print("11. Notifications importantes en HTML")
with A.app.app_context():
    u = A.get_db().execute("SELECT * FROM users WHERE email = ?", ("aminata@batir.ci",)).fetchone()
st, _d = NOTIFY.send("email", u, "Étape à valider", "Le chef déclare la dalle terminée.", "https://cv.ci/chantiers/1")
check(st == "envoye" and "<table" in SENT[-1][3] and "Bonjour Aminata Koné" in SENT[-1][2], "les notifications partent en HTML, avec bonjour")

# --------------------------------------------------------------------------
print("12. Le particulier garde un écran simple")
part = A.app.test_client()
register(part, "kouame@diaspora.fr", "proprio", "Kouamé Diaspora")
pp = new_project(part, "Villa familiale à Yamoussoukro")
check(row("SELECT org_id FROM projects WHERE id = ?", pp)["org_id"] is None, "son chantier reste un chantier privé")
h = part.get("/").get_data(as_text=True)
check('href="/entreprise"' not in h, "pas d'entrée « Entreprise » dans son menu")
h = part.get(f"/chantiers/{pp}?onglet=plus").get_data(as_text=True)
check("Entreprise et sécurité" not in h and "Lots et sous-traitants" in h and "Fonctions éteintes" in h,
      "Lots et Sécurité rangés dans les fonctions éteintes (la recherche les retrouve)")
check("Créer un espace entreprise" in part.get("/compte").get_data(as_text=True), "un lien discret dans Mon compte")
check("Entreprise, lots et sécurité" in part.get("/compte/fonctions").get_data(as_text=True), "le module s'allume dans « Fonctions de l'appli »")
post(part, "/compte/fonctions", dict(f=["vues", "inspection", "qualite", "financement", "rapports", "entreprise"]), "/compte/fonctions")
check("Entreprise et sécurité" in part.get(f"/chantiers/{pp}?onglet=plus").get_data(as_text=True)
      and 'href="/entreprise"' in part.get("/").get_data(as_text=True), "une fois allumé : outils et menu Entreprise visibles")
pro = A.app.test_client()
register(pro, "bet@etudes.ci", "pro", "Bureau d'études", profession="ingenieur")
check('href="/entreprise"' in pro.get("/").get_data(as_text=True), "un professionnel du BTP le voit d'office")

# --------------------------------------------------------------------------
print("Promoteur : situations de travaux des sous-traitants")
import io as _io
dbx = A.connect()
sub_id = row("SELECT id FROM users WHERE email = 'elec@plus.ci'")["id"]
dbx.execute("UPDATE projects SET retention_pct = 5 WHERE id = ?", (p1,))
plo = dbx.execute("INSERT INTO lots (project_id, name, company, amount, paid, progress, status, user_id, created_at) VALUES "
                  "(?,?,?,?,?,?,?,?,?)", (p1, "Plomberie", "Elec Plus SARL", 10_000_000, 0, 0, "prevu", sub_id, A.now_iso())).lastrowid
dbx.commit()
lp = f"/chantiers/{p1}/lots"
sit_url = f"/chantiers/{p1}/lots/situations"
post(own, lp, dict(action="create", name="Gros œuvre", company="BTP Akwaba", amount="90000000", progress="10", status="en_cours"))
check("BTP Akwaba" in own.get(lp).get_data(as_text=True) and "BTP Akwaba" not in sub.get(lp).get_data(as_text=True),
      "le sous-traitant ne voit que ses lots, pas les marchés des autres entreprises")
h = sub.get(lp).get_data(as_text=True)
check("Déposer une situation" in h, "le sous-traitant peut déposer sa situation sur son lot")
r = post(sub, sit_url, dict(lot_id=str(plo), action="soumettre", progress="40", amount="4 200 000", period="2026-11",
                            file=(_io.BytesIO(b"%PDF-1.4 facture"), "facture.pdf")), lp)
st = row("SELECT * FROM lot_situations WHERE lot_id = ?", plo)
check(st and st["amount_computed"] == 4_000_000 and st["retention"] == 200_000 and st["amount_due"] == 3_800_000,
      "montant recalculé par ChantierVrai : 40 % de 10 M = 4 M, moins 5 % de retenue = 3,8 M")
flags_txt = " ".join(A.I18N.render(x) for x in (st["flags"] or "").split("\n"))
check("supérieur au calcul" in flags_txt and st["doc_id"],
      "facture de 4,2 M signalée : au-dessus du calcul ; facture jointe")
check(post(sub, sit_url, dict(lot_id=str(plo), situation_id=str(st["id"]), action="valider"), lp).status_code == 403,
      "le sous-traitant ne valide pas sa propre situation")
h = own.get(f"/chantiers/{p1}?onglet=valider").get_data(as_text=True)
check("Situation à contrôler : Plomberie" in h, "la situation arrive dans « À valider » du maître d'ouvrage")
check("À contrôler sur vos chantiers" in own.get("/entreprise").get_data(as_text=True)
      and "Situation à contrôler : Plomberie" in own.get("/entreprise").get_data(as_text=True).replace("\u00a0", " "),
      "et sur la page de l'entreprise, tous chantiers confondus")
r = post(cond, sit_url, dict(lot_id=str(plo), situation_id=str(st["id"]), action="valider", progress_validated="30"), lp)
check("Expliquez pourquoi" in r.get_data(as_text=True), "baisser l'avancement demande une explication")
post(cond, sit_url, dict(lot_id=str(plo), situation_id=str(st["id"]), action="valider", progress_validated="30",
                         note="Cuisine et salle de bain pas encore raccordées"), lp)
st = row("SELECT * FROM lot_situations WHERE id = ?", st["id"])
lt = row("SELECT * FROM lots WHERE id = ?", plo)
check(st["status"] == "validee" and st["amount_due"] == 2_850_000 and lt["progress"] == 30,
      "validée à 30 % : 2 850 000 FCFA à payer, le lot passe à 30 %")
post(cond, sit_url, dict(lot_id=str(plo), situation_id=str(st["id"]), action="payer", pay_ref="VIR-123"), lp)
check(row("SELECT paid FROM lots WHERE id = ?", plo)["paid"] == 2_850_000, "payée : le réglé du lot est mis à jour")
csv_txt = own.get(f"/chantiers/{p1}/export-comptable.csv").get_data(as_text=True)
check("Situation n° 1 · Plomberie" in csv_txt and "-2850000" in csv_txt and "VIR-123" in csv_txt, "la situation part dans l'export comptable")
post(sub, sit_url, dict(lot_id=str(plo), action="soumettre", progress="90"), lp)
s2 = row("SELECT * FROM lot_situations WHERE lot_id = ? AND number = 2", plo)
check(s2["amount_computed"] == 6_000_000 and "Bond de 60 points" in " ".join(A.I18N.render(x) for x in (s2["flags"] or "").split("\n")),
      "situation n° 2 : seul le nouveau travail est compté (90 % − 30 %), et le bond de 60 points est signalé")
post(own, sit_url, dict(lot_id=str(plo), situation_id=str(s2["id"]), action="refuser", note="Visite de contrôle d'abord"), lp)
check(row("SELECT status FROM lot_situations WHERE id = ?", s2["id"])["status"] == "refusee"
      and row("SELECT COUNT(*) AS n FROM notifications WHERE user_id = ? AND title LIKE ?", sub_id, "%Situation refusée%")["n"] >= 1,
      "refusée avec motif ; le sous-traitant est prévenu")

print(f"\n{ok} vérifications réussies")
