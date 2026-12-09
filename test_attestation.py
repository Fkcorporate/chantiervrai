"""Attestation de l'appareil et captures dans l'application.
- iPhone (App Attest) : chaine de certificats, defi, identifiant de cle, application, compteur, cle de developpement.
  Les certificats d'Apple sont remplaces par une chaine de test construite ici, avec la meme structure.
- Android (Play Integrity, requete standard) : le defi est le requestHash.
- Video filmee dans l'application web (MediaRecorder), video native au fichier date d'hier, copies partielles d'anciennes preuves.
Lancement : CV_SYNC=1 python3 test_attestation.py
"""
import base64, hashlib, io, json, os, random, re, struct, sys, tempfile
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
inst = os.environ.get("CV_TEST_DIR") or tempfile.mkdtemp(prefix="cv_test_")
os.environ["CV_INSTANCE"] = inst

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID, ObjectIdentifier

APP_ID = "ABCDE12345.ci.chantiervrai.app"
os.environ["APP_ATTEST_APP_ID"] = APP_ID
os.environ["APP_ATTEST_ROOT_CA"] = os.path.join(inst, "root.pem")

import app as A
from PIL import Image, ImageDraw, ImageFilter
from services import attestation as AT

A.app.config["TESTING"] = True
ok = 0


def check(cond, msg):
    global ok
    assert cond, msg
    ok += 1
    print("  ✓", msg)


# ---------------------------------------------------------------- chaine de certificats de test
def name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def cert(subject, issuer, pub, key, ca=True, ext=None, days=365):
    now = datetime.now(timezone.utc)
    b = (x509.CertificateBuilder().subject_name(name(subject)).issuer_name(name(issuer)).public_key(pub)
         .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
         .not_valid_after(now + timedelta(days=days))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    if ext:
        b = b.add_extension(x509.UnrecognizedExtension(ObjectIdentifier(AT.APPLE_NONCE_OID), ext), critical=False)
    return b.sign(key, hashes.SHA384() if ca else hashes.SHA256())


root_key = ec.generate_private_key(ec.SECP384R1())
root = cert("Apple App Attestation Root CA", "Apple App Attestation Root CA", root_key.public_key(), root_key)
inter_key = ec.generate_private_key(ec.SECP384R1())
inter = cert("Apple App Attestation CA 1", "Apple App Attestation Root CA", inter_key.public_key(), root_key)
open(os.environ["APP_ATTEST_ROOT_CA"], "wb").write(root.public_bytes(serialization.Encoding.PEM))
# un faussaire : meme nom, mais sa propre racine
fake_root_key = ec.generate_private_key(ec.SECP384R1())
fake_inter = cert("Apple App Attestation CA 1", "Apple App Attestation Root CA", inter_key.public_key(), fake_root_key)


def cbor(v):
    def head(major, n):
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, "big")
    if isinstance(v, bytes):
        return head(2, len(v)) + v
    if isinstance(v, str):
        e = v.encode(); return head(3, len(e)) + e
    if isinstance(v, int):
        return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, list):
        return head(4, len(v)) + b"".join(cbor(x) for x in v)
    if isinstance(v, dict):
        return head(5, len(v)) + b"".join(cbor(k) + cbor(x) for k, x in v.items())
    raise TypeError(v)


def der_nonce(n):
    octet = b"\x04" + bytes([len(n)]) + n
    tagged = b"\xa1" + bytes([len(octet)]) + octet
    return b"\x30" + bytes([len(tagged)]) + tagged


class Phone:
    """Un iPhone : une cle dans la puce securisee, attestee par « Apple » (la chaine de test)."""
    def __init__(self, app_id=APP_ID, aaguid=AT.AAGUID_PROD, inter_cert=inter):
        self.key = ec.generate_private_key(ec.SECP256R1())
        point = self.key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.key_id_raw = hashlib.sha256(point).digest()
        self.key_id = base64.b64encode(self.key_id_raw).decode()
        self.app_id, self.aaguid, self.inter, self.counter = app_id, aaguid, inter_cert, 0

    def attest(self, challenge):
        auth = (hashlib.sha256(self.app_id.encode()).digest() + b"\x40" + struct.pack(">I", 0) + self.aaguid
                + struct.pack(">H", len(self.key_id_raw)) + self.key_id_raw + b"\xa5cose")
        nonce = hashlib.sha256(auth + hashlib.sha256(challenge.encode()).digest()).digest()
        cred = cert("cle", "Apple App Attestation CA 1", self.key.public_key(), inter_key, ca=False, ext=der_nonce(nonce))
        obj = {"fmt": "apple-appattest", "attStmt": {"x5c": [cred.public_bytes(serialization.Encoding.DER),
                                                             self.inter.public_bytes(serialization.Encoding.DER)],
                                                     "receipt": b"recu"}, "authData": auth}
        return base64.b64encode(cbor(obj)).decode()

    def assertion(self, challenge, counter=None):
        self.counter = counter if counter is not None else self.counter + 1
        auth = hashlib.sha256(self.app_id.encode()).digest() + b"\x40" + struct.pack(">I", self.counter)
        msg = hashlib.sha256(auth + hashlib.sha256(challenge.encode()).digest()).digest()
        sig = self.key.sign(msg, ec.ECDSA(hashes.SHA256()))
        return base64.b64encode(cbor({"signature": sig, "authenticatorData": auth})).decode()


# ---------------------------------------------------------------- comptes, chantier, envoi
SITE = (5.3521, -3.8892)
own, cli = A.app.test_client(), A.app.test_client()


def tok(c, url="/"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


for c, role, email in [(own, "proprio", "pa@x.ci"), (cli, "chef", "ca@x.ci")]:
    c.post("/inscription", data=dict(terms="1", role=role, name=email[:2].upper(), email=email, password="Bingerville-2026",
                                     phone="0700000000", csrf=tok(c, "/inscription")))
data = dict(name="Chantier attestation", address="Bingerville", lat=str(SITE[0]), lng=str(SITE[1]), radius="100",
            start_date=datetime.now().date().isoformat(), pay_mode="suivi", kind="prive", csrf=tok(own, "/chantiers/nouveau"))
for i, (n, a, dd) in enumerate(A.DEFAULT_STEPS):
    data[f"step_name_{i}"], data[f"step_amount_{i}"], data[f"step_days_{i}"] = n, str(a), str(dd)
pid = int(own.post("/chantiers/nouveau", data=data).headers["Location"].rstrip("/").split("/")[-1])
code = A.connect().execute("SELECT invite_code FROM projects WHERE id = ?", (pid,)).fetchone()[0]
api = A.app.test_client()
H = {"Authorization": "Bearer " + api.post("/api/v1/connexion", json=dict(email="ca@x.ci", password="Bingerville-2026")).json["token"]}
api.post("/api/v1/rejoindre", json={"code": code}, headers=H)
capture_token = api.get(f"/api/v1/chantiers/{pid}", headers=H).json["project"]["capture_token"]
seed = [100]


def scene(n, size=(900, 675)):
    rnd = random.Random(n)
    im = Image.new("RGB", size, (rnd.randint(120, 200),) * 3)
    d = ImageDraw.Draw(im)
    for _ in range(50):
        x, y = rnd.randint(0, size[0] - 80), rnd.randint(0, size[1] - 80)
        d.rectangle([x, y, x + rnd.randint(30, 250), y + rnd.randint(30, 180)], fill=tuple(rnd.randint(0, 255) for _ in range(3)))
    return im.filter(ImageFilter.GaussianBlur(3))


def photo():
    seed[0] += 1
    b = io.BytesIO(); scene(seed[0]).save(b, "JPEG", quality=90); return b.getvalue()


def nonce():
    return api.post("/api/v1/attestation/defi", headers=H).json["nonce"]


def send(raw=None, name="p.jpg", platform="ios", **extra):
    now_ms = datetime.now(timezone.utc).timestamp() * 1000
    d = dict(capture="native", capture_token=capture_token, captured_at=str(round(now_ms)), client_now=str(round(now_ms)),
             tz_offset="0", lat=str(SITE[0]), lng=str(SITE[1]), acc="8", platform=platform)
    d.update(extra)
    d["photo"] = (io.BytesIO(raw or photo()), name)
    r = api.post(f"/api/v1/chantiers/{pid}/preuves", data=d, headers=H, content_type="multipart/form-data")
    pr = A.connect().execute("SELECT * FROM proofs ORDER BY id DESC LIMIT 1").fetchone()
    return r, pr


def register(phone):
    n = nonce()
    return api.post("/api/v1/attestation/cle", json={"key_id": phone.key_id, "attestation": phone.attest(n), "nonce": n}, headers=H)


print("iPhone : enregistrement de la cle (App Attest)")
check(AT.ios_configured(), "racine Apple et identifiant d'application chargés")
iphone = Phone()
r = register(iphone)
check(r.status_code == 200 and r.json["status"] == "verifiee", "clé attestée par Apple : acceptée et gardée")
n = nonce()
r = api.post("/api/v1/attestation/cle", json={"key_id": iphone.key_id, "attestation": iphone.attest(n), "nonce": n}, headers=H)
r = api.post("/api/v1/attestation/cle", json={"key_id": iphone.key_id, "attestation": iphone.attest(n), "nonce": n}, headers=H)
check(r.status_code == 400, "défi déjà utilisé : refusé")
n = nonce()
r = api.post("/api/v1/attestation/cle", json={"key_id": iphone.key_id, "attestation": iphone.attest("autre-defi"), "nonce": n}, headers=H)
check(r.status_code == 400 and r.json["status"] == "refusee", "attestation faite pour un autre défi : refusée")
check(register(Phone(app_id="ZZZZZ99999.com.faux.app")).json["status"] == "refusee", "autre application (identifiant Apple différent) : refusée")
check(register(Phone(inter_cert=fake_inter)).json["status"] == "refusee", "chaîne de certificats qui ne remonte pas à Apple : refusée")
check(register(Phone(aaguid=AT.AAGUID_DEV)).json["status"] == "refusee", "clé de développement refusée en production")
os.environ["APP_ATTEST_DEV"] = "1"
check(register(Phone(aaguid=AT.AAGUID_DEV)).json["status"] == "verifiee", "clé de développement acceptée si APP_ATTEST_DEV=1")
del os.environ["APP_ATTEST_DEV"]
liar = Phone(); n = nonce()
r = api.post("/api/v1/attestation/cle", json={"key_id": Phone().key_id, "attestation": liar.attest(n), "nonce": n}, headers=H)
check(r.json["status"] == "refusee", "identifiant de clé qui ne correspond pas à la clé attestée : refusé")

print("iPhone : chaque photo signée par la clé")
n = nonce()
r, pr = send(attestation=iphone.assertion(n), attestation_nonce=n, attestation_key=iphone.key_id)
check(r.status_code == 201 and pr["attestation"] == "verifiee", "photo signée par la clé : appareil certifié")
check(any(t == "Appareil" and s == "ok" for s, t, _d in A.proof_verdict(pr)["lines"]), "le verdict affiche « Téléphone et application certifiés »")
n = nonce()
r, pr = send(attestation=iphone.assertion(n, counter=1), attestation_nonce=n, attestation_key=iphone.key_id)
check(pr["attestation"] == "refusee" and pr["ok"] == 0, "compteur qui n'avance pas (assertion rejouée) : preuve refusée")
n1, n2 = nonce(), nonce()
r, pr = send(attestation=iphone.assertion(n1), attestation_nonce=n2, attestation_key=iphone.key_id)
check(pr["attestation"] == "refusee", "signature faite pour un autre défi : refusée")
other = Phone(); n = nonce()
r, pr = send(attestation=other.assertion(n), attestation_nonce=n, attestation_key=iphone.key_id)
check(pr["attestation"] == "refusee", "signée par une autre clé que celle enregistrée : refusée")
n = nonce()
r, pr = send(attestation=other.assertion(n), attestation_nonce=n, attestation_key=other.key_id)
check(pr["attestation"] == "non_verifiee" and pr["ok"] == 1, "clé jamais enregistrée (base restaurée) : non vérifiée, sans bloquer le chef")
n = nonce()
r, pr = send(attestation=iphone.assertion(n), attestation_nonce=n, attestation_key=iphone.key_id)
check(pr["attestation"] == "verifiee", "la clé continue de fonctionner après une tentative refusée")

print("Android : Play Integrity, requête standard")
os.environ["PLAY_INTEGRITY_PACKAGE"] = "ci.chantiervrai.app"
os.environ["PLAY_INTEGRITY_SERVICE_ACCOUNT"] = "/inutile.json"
verdict = {}
AT._google_access_token = lambda: "jeton"
AT.http_json = lambda url, body, **kw: (200, {"tokenPayloadExternal": {
    "requestDetails": {"requestPackageName": "ci.chantiervrai.app", "requestHash": verdict["hash"]},
    "appIntegrity": {"appRecognitionVerdict": "PLAY_RECOGNIZED"},
    "deviceIntegrity": {"deviceRecognitionVerdict": verdict.get("device", ["MEETS_DEVICE_INTEGRITY"])}}})
n = nonce(); verdict["hash"] = n
r, pr = send(platform="android", attestation="jeton-play", attestation_nonce=n)
check(pr["attestation"] == "verifiee", "le défi signé comme requestHash est reconnu")
n = nonce(); verdict["hash"] = n; verdict["device"] = []
r, pr = send(platform="android", attestation="jeton-play", attestation_nonce=n)
check(pr["attestation"] == "refusee" and pr["ok"] == 0, "téléphone modifié (intégrité non reconnue) : refusée")

print("Vidéos filmées dans l'application")
import cv2, numpy as np
webm = os.path.join(inst, "rec.webm")
wr = cv2.VideoWriter(webm, cv2.VideoWriter_fourcc(*"VP80"), 10, (320, 240))
for i in range(20):
    wr.write(np.asarray(scene(500 + i // 10, (320, 240)))[:, :, ::-1].copy())
wr.release()
web = A.app.test_client()
web.post("/connexion", data=dict(email="ca@x.ci", password="Bingerville-2026", csrf=tok(web, "/connexion")))
db = A.connect(); db.execute("UPDATE projects SET require_app_capture = 1 WHERE id = ?", (pid,)); db.commit()
page = web.get(f"/chantiers/{pid}").get_data(as_text=True)
web_token = re.search(r'name="capture_token" value="([^"]+)"', page).group(1)
now_ms = datetime.now(timezone.utc).timestamp() * 1000
d = dict(csrf=tok(web, f"/chantiers/{pid}"), capture="app", capture_token=web_token, captured_at=str(round(now_ms - 40000)),
         client_now=str(round(now_ms)), tz_offset="0", lat=str(SITE[0]), lng=str(SITE[1]),
         photo=(io.BytesIO(open(webm, "rb").read()), "capture.webm"))
h = web.post(f"/chantiers/{pid}/preuves", data=d, content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
pr = A.connect().execute("SELECT * FROM proofs ORDER BY id DESC LIMIT 1").fetchone()
check(pr["kind"] == "video" and pr["ok"] == 1 and pr["capture"] == "app",
      "vidéo filmée dans le navigateur (MediaRecorder, webm) : acceptée comme capture de l'application")
check(pr["thumb"] is not None and A.proof_verdict(pr)["lines"][1][2].startswith("Prise à l'instant avec la caméra"),
      "image d'aperçu extraite, verdict « prise avec la caméra de l'application »")
d.update(csrf=tok(web, f"/chantiers/{pid}"), capture="fichier", photo=(io.BytesIO(open(webm, "rb").read()[:-2] + b"\0\0"), "galerie.webm"))
web.post(f"/chantiers/{pid}/preuves", data=d, content_type="multipart/form-data", follow_redirects=True)
pr = A.connect().execute("SELECT * FROM proofs ORDER BY id DESC LIMIT 1").fetchone()
check(pr["ok"] == 0 and "Vidéo importée" in "".join(A.I18N.render_list(pr["reasons"])),
      "caméra exigée : vidéo choisie dans les fichiers refusée")
db = A.connect(); db.execute("UPDATE projects SET require_app_capture = 0 WHERE id = ?", (pid,)); db.commit()
import shutil, subprocess
if shutil.which("ffmpeg"):
    old = os.path.join(inst, "hier.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=10",
                    "-metadata", "creation_time=" + (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    old], check=True)
    r, pr = send(open(old, "rb").read(), "capture.mp4", platform="")
    check(pr["ok"] == 0 and "ancien fichier" in "".join(A.I18N.render_list(pr["reasons"])),
          "vidéo d'hier présentée comme filmée à l'instant par l'application : refusée")

print("Date écrite dans la photo par l'appareil")
def exif_photo(when, offset):
    seed[0] += 1
    ex = Image.Exif(); ifd = ex.get_ifd(0x8769); ifd[0x9003] = when.strftime("%Y:%m:%d %H:%M:%S"); ifd[0x9011] = offset
    b = io.BytesIO(); scene(seed[0]).save(b, "JPEG", quality=90, exif=ex.tobytes()); return b.getvalue()
utc = datetime.now(timezone.utc).replace(tzinfo=None)
r, pr = send(exif_photo(utc + timedelta(hours=5), "+05:00"), platform="")
check(pr["ok"] == 1, "heure locale + fuseau écrits par l'appareil (UTC+5) : reconnus même si le formulaire annonce UTC")
r, pr = send(exif_photo(utc - timedelta(days=1), "+00:00"), platform="")
check(pr["ok"] == 0 and "ancien fichier" in "".join(A.I18N.render_list(pr["reasons"])),
      "photo d'hier présentée comme prise à l'instant par l'application : refusée")

print("Copies partielles")
import sys as _s; _s.path.insert(0, os.path.join(BASE, "recette"))
import outils as O
base = O.scene_layers(4242)
b = io.BytesIO(); base.save(b, "JPEG", quality=90)
r, pr = send(b.getvalue(), platform="")
w, h = base.size
part = base.crop((int(w * .2), int(h * .05), int(w * .8), int(h * .65))).resize((w, h))   # milieu du bord haut
b2 = io.BytesIO(); part.save(b2, "JPEG", quality=80)
r, pr2 = send(b2.getvalue(), platform="")
check(pr2["ok"] == 1 and pr2["suspect"] == 1 and pr2["sim_ref"] == pr["id"],
      "partie d'une ancienne preuve (ni centrée ni dans un coin) : signalée, avec la photo comparée")
check("en tout ou en partie" in "".join(A.I18N.render_list(pr2["warnings"])), "motif lisible sur la ligne « Originalité »")
check(A.connect().execute("SELECT 1 FROM notifications WHERE title = 'Preuve à vérifier' OR title LIKE '%vérifier%'").fetchone() is not None,
      "le propriétaire est alerté")
tilted = O.screen_tilted(base, 7)
b3 = io.BytesIO(); tilted.save(b3, "JPEG", quality=85)
r, pr3 = send(b3.getvalue(), platform="")
check(pr3["suspect"] == 1, "photo d'écran prise de travers avec perspective : signalée")
day3 = O.reshoot_real(4242, 3)
b4 = io.BytesIO(); day3.save(b4, "JPEG", quality=88)
r, pr4 = send(b4.getvalue(), platform="")
check(pr4["ok"] == 1 and pr4["suspect"] == 0, "vraie photo du même endroit trois jours plus tard : acceptée sans alerte")

print(f"\nTOUS LES TESTS D'ATTESTATION PASSENT ({ok} vérifications)")
