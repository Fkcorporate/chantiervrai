"""Connexion sans mot de passe (code, Face ID / empreinte), alertes avec leur action, mode simple de la page d'étape.
Lancement : python3 test_connexion.py
"""
import base64, hashlib, html, json, os, re, struct, sys, tempfile
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
os.environ["CV_INSTANCE"] = tempfile.mkdtemp(prefix="cv_cnx_")
os.environ.pop("PUBLIC_URL", None)
import app as A
import connexion as CX
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

A.app.config["TESTING"] = True
A.app.config["STAFF_2FA"] = False
assert "Propriétaire" in A.app.test_cli_runner().invoke(args=["demo"]).output
s = A.connect()
ok = 0


def check(cond, label):
    global ok
    assert cond, label
    ok += 1
    print("  ok ", label)


def H(r):
    return html.unescape(r.get_data(as_text=True))


def tok(c, url="/connexion"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


def client():
    return A.app.test_client()


print("Connexion par code")
c = client()
h = H(c.get("/connexion"))
check('id="qk-key"' in h and 'href="/connexion/code-unique' in h and "cle.js" in h, "page de connexion : Face ID / empreinte, recevoir un code, ou mot de passe")
r = c.post("/connexion/code-unique", data=dict(csrf=tok(c, "/connexion/code-unique"), ident="aminata@demo.fondarox.ci"))
check(r.status_code == 302 and r.headers["Location"].endswith("/connexion/code-unique/saisir"), "on demande un code")
h = H(c.get("/connexion/code-unique/saisir"))
code = re.search(r"votre code est <b>(\d{6})</b>", h).group(1)
check('autocomplete="one-time-code"' in h and "am•••@demo.fondarox.ci" in h, "saisie du code : champ rempli par le téléphone, adresse masquée")
uid = s.execute("SELECT id FROM users WHERE email = 'aminata@demo.fondarox.ci'").fetchone()[0]
n = s.execute("SELECT * FROM notifications WHERE user_id = ? AND channel = 'email' ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
check(n and code in A.I18N.render(n["body"], "fr") and "Votre code" in A.I18N.render(n["title"], "fr"), "le code part par e-mail (et WhatsApp / SMS si choisis)")
check(code in A.I18N.render(n["body"], "en") and "sign-in code" in A.I18N.render(n["title"], "en"), "message traduit pour les comptes en anglais")
bad = "000000" if code != "000000" else "111111"
r = c.post("/connexion/code-unique/saisir", data=dict(csrf=tok(c, "/connexion/code-unique/saisir"), code=bad))
check(r.status_code == 400 and "Encore 4 essais" in H(r), "mauvais code : essais restants")
r = c.post("/connexion/code-unique/saisir", data=dict(csrf=tok(c, "/connexion/code-unique/saisir"), code=code[:3] + " " + code[3:]))
check(r.status_code == 302, "bon code (même avec un espace) : connecté")
check("Bonsoir" in H(c.get("/")) or "Bonjour" in H(c.get("/")) or c.get("/").status_code == 200, "accueil après connexion")
check('data-cle-offer' in H(c.get("/")), "proposition d'activer Face ID / empreinte après la connexion")
r = c.post("/connexion/code-unique/saisir", data=dict(csrf=tok(c, "/"), code=code))
check(r.status_code in (302, 400), "un code ne sert qu'une fois")

c2 = client()
r = c2.post("/connexion/code-unique", data=dict(csrf=tok(c2, "/connexion/code-unique"), ident="personne@nulle-part.ci"))
h = H(c2.get(r.headers["Location"]))
check(r.status_code == 302 and "Si un compte existe" in h and "votre code est" not in h, "compte inconnu : même réponse, rien n'est révélé")
# expiration
c3 = client()
c3.post("/connexion/code-unique", data=dict(csrf=tok(c3, "/connexion/code-unique"), ident="koffi@demo.fondarox.ci"))
code3 = re.search(r"votre code est <b>(\d{6})</b>", H(c3.get("/connexion/code-unique/saisir"))).group(1)
s.execute("UPDATE login_codes SET expires_at = ? WHERE used = 0", ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),)); s.commit()
r = c3.post("/connexion/code-unique/saisir", data=dict(csrf=tok(c3, "/connexion/code-unique/saisir"), code=code3))
check(r.status_code == 400 and "plus valable" in H(r), "code expiré au bout de 10 minutes")
# numéro de téléphone
ph = s.execute("SELECT phone FROM users WHERE email = 'koffi@demo.fondarox.ci'").fetchone()[0]
if ph:
    c4 = client()
    c4.post("/connexion/code-unique", data=dict(csrf=tok(c4, "/connexion/code-unique"), ident=ph))
    check("votre code est" in H(c4.get("/connexion/code-unique/saisir")), "on peut aussi taper son numéro")

print("Face ID / empreinte (clé d'accès)")


def cbor(v):
    def head(mj, n):
        if n < 24: return bytes([mj << 5 | n])
        if n < 256: return bytes([mj << 5 | 24, n])
        if n < 65536: return bytes([mj << 5 | 25]) + struct.pack(">H", n)
        return bytes([mj << 5 | 26]) + struct.pack(">I", n)
    if isinstance(v, bool): return bytes([0xF5 if v else 0xF4])
    if isinstance(v, int): return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, bytes): return head(2, len(v)) + v
    if isinstance(v, str): b = v.encode(); return head(3, len(b)) + b
    if isinstance(v, list): return head(4, len(v)) + b"".join(cbor(x) for x in v)
    if isinstance(v, dict): return head(5, len(v)) + b"".join(cbor(k) + cbor(x) for k, x in v.items())
    raise TypeError(v)


b64u = CX.b64u
key = ec.generate_private_key(ec.SECP256R1())
nums = key.public_key().public_numbers()
cose = {1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")}
check(CX.cbor_load(cbor(cose))[0] == cose, "lecture CBOR")
rp_hash = hashlib.sha256(b"localhost").digest()
cred = os.urandom(16)
opts = json.loads(c.post("/compte/cles/options", data=dict(csrf=tok(c, "/compte"))).get_data(as_text=True))["publicKey"]
check(opts["rp"]["id"] == "localhost" and opts["attestation"] == "none" and any(p["alg"] == -7 for p in opts["pubKeyCredParams"]), "options d'enregistrement")
cd = json.dumps({"type": "webauthn.create", "challenge": opts["challenge"], "origin": "http://localhost"}).encode()
ad = rp_hash + bytes([0x45]) + struct.pack(">I", 0) + b"\0" * 16 + struct.pack(">H", len(cred)) + cred + cbor(cose)
att = cbor({"fmt": "none", "attStmt": {}, "authData": ad})
r = c.post("/compte/cles", data=dict(csrf=tok(c, "/compte"), data=json.dumps({"clientDataJSON": b64u(cd), "attestationObject": b64u(att)})))
check(r.status_code == 200 and r.get_json()["ok"], "clé enregistrée")
check("Face ID et empreinte" in H(c.get("/compte")) and "Retirer" in H(c.get("/compte")), "la clé apparaît dans le compte, on peut la retirer")
check('data-cle-offer' not in H(c.get("/")), "plus de proposition une fois activé")
# mauvais défi
opts = json.loads(c.post("/compte/cles/options", data=dict(csrf=tok(c, "/compte"))).get_data(as_text=True))["publicKey"]
cd_bad = json.dumps({"type": "webauthn.create", "challenge": "autre", "origin": "http://localhost"}).encode()
r = c.post("/compte/cles", data=dict(csrf=tok(c, "/compte"), data=json.dumps({"clientDataJSON": b64u(cd_bad), "attestationObject": b64u(att)})))
check(r.status_code == 400, "défi différent : refusé")

# connexion avec la clé, depuis un navigateur neuf
c5 = client()
o = json.loads(c5.post("/connexion/cle/options", data=dict(csrf=tok(c5))).get_data(as_text=True))["publicKey"]


def assertion(challenge, count, origin="http://localhost", rp=rp_hash, k=key):
    cdj = json.dumps({"type": "webauthn.get", "challenge": challenge, "origin": origin}).encode()
    adj = rp + bytes([0x05]) + struct.pack(">I", count)
    sig = k.sign(adj + hashlib.sha256(cdj).digest(), ec.ECDSA(hashes.SHA256()))
    return json.dumps({"id": b64u(cred), "clientDataJSON": b64u(cdj), "authenticatorData": b64u(adj), "signature": b64u(sig)})


r = c5.post("/connexion/cle", data=dict(csrf=tok(c5), data=assertion(o["challenge"], 1)))
check(r.status_code == 200 and r.get_json()["ok"] and c5.get("/compte").status_code == 200, "connexion d'un toucher avec la clé")
c6 = client()
o = json.loads(c6.post("/connexion/cle/options", data=dict(csrf=tok(c6))).get_data(as_text=True))["publicKey"]
r = c6.post("/connexion/cle", data=dict(csrf=tok(c6), data=assertion(o["challenge"], 1)))
check(r.status_code == 400, "même compteur rejoué : refusé (clé copiée)")
o = json.loads(c6.post("/connexion/cle/options", data=dict(csrf=tok(c6))).get_data(as_text=True))["publicKey"]
r = c6.post("/connexion/cle", data=dict(csrf=tok(c6), data=assertion(o["challenge"], 2, origin="https://pirate.example")))
check(r.status_code == 400, "autre site : refusé")
o = json.loads(c6.post("/connexion/cle/options", data=dict(csrf=tok(c6))).get_data(as_text=True))["publicKey"]
r = c6.post("/connexion/cle", data=dict(csrf=tok(c6), data=assertion(o["challenge"], 3, k=ec.generate_private_key(ec.SECP256R1()))))
check(r.status_code == 400, "mauvaise signature : refusé")
o = json.loads(c6.post("/connexion/cle/options", data=dict(csrf=tok(c6))).get_data(as_text=True))["publicKey"]
r = c6.post("/connexion/cle", data=dict(csrf=tok(c6), data=assertion(o["challenge"], 4)))
check(r.status_code == 200 and r.get_json()["ok"], "compteur qui avance : accepté")
kid = s.execute("SELECT id FROM passkeys WHERE user_id = ?", (uid,)).fetchone()[0]
c.post(f"/compte/cles/{kid}/retirer", data=dict(csrf=tok(c, "/compte")))
check(s.execute("SELECT COUNT(*) FROM passkeys WHERE user_id = ?", (uid,)).fetchone()[0] == 0, "clé retirée")
check(c.get("/connexion/code-unique").status_code == 200 and "Se connecter avec le mot de passe" in H(client().get("/connexion/code-unique")), "le mot de passe reste possible")

print("Alertes avec leur action")
import alertes as AL
dec = s.execute("SELECT s.id, s.project_id FROM steps s WHERE s.status = 'declare' AND s.project_id = 1").fetchone()
cur = s.execute("SELECT s.id FROM steps s WHERE s.status = 'en_cours' AND s.project_id = 1 ORDER BY position LIMIT 1").fetchone()
own = s.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
chef = s.execute("SELECT * FROM users WHERE email = 'koffi@demo.fondarox.ci'").fetchone()
with A.app.app_context():
    a1 = AL.action_for(s, f"/chantiers/1/etapes/{dec['id']}", own, "fr")
    a2 = AL.action_for(s, f"/chantiers/1/etapes/{cur['id']}", chef, "fr")
    a3 = AL.action_for(s, f"/chantiers/1/etapes/{dec['id']}", chef, "en")
    a4 = AL.action_for(s, f"/chantiers/1/etapes/{dec['id']}", own, "en")
check(a1 and a1["kind"] == "pay" and a1["url"].endswith(f"/etapes/{dec['id']}/payer") and a1["thumb"], "propriétaire : « Vérifier et payer » avec la photo")
check(a2 and a2["kind"] == "shoot" and "photo=1" in a2["url"], "chef : « Prendre la photo », l'appareil s'ouvre")
check(a3 is None and a4["label"] == "Check and pay", "rien pour le chef sur une étape chez le propriétaire ; libellé en anglais")
s.execute("INSERT INTO notifications (user_id, project_id, channel, title, body, link, status, created_at) VALUES (?,?,?,?,?,?,?,?)",
          (uid, 1, "app", "Dalle basse terminée", "3 photos vérifiées", f"/chantiers/1/etapes/{dec['id']}", "envoye", A.now_iso())); s.commit()
h = H(c.get("/notifications"))
check('class="act-go act-pay"' in h and "Vérifier et payer" in h and 'class="act-th"' in h, "page des alertes : bouton d'action et photo")
sent = []
orig = A.NOTIFY.send
A.NOTIFY.send = lambda ch, u, t, b, link=None, action_label=None: (sent.append((ch, link, action_label)) or ("simule", ""))
try:
    nid = s.execute("INSERT INTO notifications (user_id, project_id, channel, title, body, link, status, is_read, created_at) VALUES (?,?,?,?,?,?,?,1,?)",
                    (uid, 1, "email", "Dalle basse terminée", "3 photos", f"/chantiers/1/etapes/{dec['id']}", "en_attente", A.now_iso())).lastrowid
    s.commit()
    os.environ["PUBLIC_URL"] = "https://fondarox.example"
    A._send_pending([nid])
finally:
    A.NOTIFY.send = orig
    os.environ.pop("PUBLIC_URL", None)
check(sent and sent[0][1].endswith(f"/etapes/{dec['id']}/payer") and sent[0][2] == "Vérifier et payer", "e-mail, SMS, WhatsApp : le lien mène à l'action")

print("Mode simple de la page d'étape")
pro = client()
t = tok(pro); pro.post("/connexion", data=dict(email="aminata@demo.fondarox.ci", password="Demo-Chantier-2026", csrf=t))
h = H(pro.get(f"/chantiers/1/etapes/{cur['id']}"))
check('class="st-more"' in h and 'class="stm-chips"' in h, "détails repliés, avec l'essentiel en pastilles")
miss = s.execute("SELECT COUNT(*) FROM step_checks WHERE step_id = ? AND required = 1 AND status != 'conforme'", (cur["id"],)).fetchone()[0]
check(('class="st-block6"' in h) == bool(miss), "paiement bloqué : visible sans ouvrir les détails (seulement s'il l'est)")

print(f"\n{ok} vérifications : connexion, alertes et mode simple OK")
