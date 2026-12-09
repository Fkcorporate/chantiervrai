"""Attestation de l'appareil (applications natives) : prouve que la photo vient de la vraie
application ChantierVrai, installee depuis le store, sur un telephone non modifie.

Deroule : l'application demande un defi (nonce, usage unique) au serveur, le fait signer par le
systeme (Play Integrity sur Android, App Attest sur iPhone) et l'envoie avec la photo.

Statuts enregistres sur la preuve :
  verifiee      appareil et application reconnus
  refusee       jeton invalide, defi incorrect, appareil modifie ou application non officielle
  non_verifiee  jeton recu mais verification non configuree sur ce serveur (ou service injoignable)
  absente       aucun jeton (ancienne version de l'application, ou appareil sans attestation)

Android (Play Integrity, requete « standard » du module @expo/app-integrity) :
  PLAY_INTEGRITY_PACKAGE=ci.chantiervrai.app
  PLAY_INTEGRITY_SERVICE_ACCOUNT=/chemin/compte-de-service.json   (Google Cloud, API Play Integrity activee)
  L'application signe le defi comme « requestHash » ; l'ancien mode « nonce » reste accepte.

iPhone (App Attest) : deux temps, selon la procedure d'Apple.
  1. Une fois par installation : l'application cree une cle dans la puce securisee, Apple l'atteste.
     Le serveur verifie l'attestation (verify_ios_key) et garde la cle publique.
  2. A chaque photo : l'application signe le defi avec cette cle (assertion). Le serveur verifie la
     signature et que le compteur augmente (verify_ios_assertion).
  APP_ATTEST_APP_ID=ABCDE12345.ci.chantiervrai.app      (identifiant d'equipe Apple + identifiant de l'application)
  APP_ATTEST_ROOT_CA=/chemin/Apple_App_Attestation_Root_CA.pem
      (par defaut services/certs/Apple_App_Attestation_Root_CA.pem ; a telecharger une fois sur
       https://www.apple.com/certificateauthority/Apple_App_Attestation_Root_CA.pem)
  APP_ATTEST_DEV=1   accepte aussi les cles de developpement (applications installees depuis Xcode / TestFlight interne)
"""
import base64
import hashlib
import json
import os
import struct
import time
from datetime import datetime, timezone

from . import env, http_json

_google_token = {"value": None, "exp": 0}


def _google_access_token():
    if _google_token["value"] and _google_token["exp"] > time.time() + 60:
        return _google_token["value"]
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    with open(env("PLAY_INTEGRITY_SERVICE_ACCOUNT"), encoding="utf-8") as fh:
        sa = json.load(fh)
    b64 = lambda d: base64.urlsafe_b64encode(d).rstrip(b"=")
    now = int(time.time())
    head = b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = b64(json.dumps({"iss": sa["client_email"], "scope": "https://www.googleapis.com/auth/playintegrity",
                             "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3600}).encode())
    key = serialization.load_pem_private_key(sa["private_key"].encode(), password=None)
    sig = b64(key.sign(head + b"." + claims, padding.PKCS1v15(), hashes.SHA256()))
    code, body = http_json("https://oauth2.googleapis.com/token", {
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": (head + b"." + claims + b"." + sig).decode()}, form=True)
    if code != 200:
        raise RuntimeError(f"Google OAuth : {code}")
    _google_token["value"], _google_token["exp"] = body["access_token"], now + int(body.get("expires_in", 3600))
    return _google_token["value"]


def _verify_android(token, nonce):
    pkg = env("PLAY_INTEGRITY_PACKAGE")
    code, body = http_json(f"https://playintegrity.googleapis.com/v1/{pkg}:decodeIntegrityToken",
                           {"integrity_token": token}, headers={"Authorization": f"Bearer {_google_access_token()}"})
    if code != 200 or not isinstance(body, dict):
        return "refusee"
    p = body.get("tokenPayloadExternal", {})
    rd = p.get("requestDetails", {})
    # requete standard : le defi est le requestHash ; requete classique : le nonce
    ok_nonce = nonce.rstrip("=") in (rd.get("requestHash", ""), rd.get("nonce", "").rstrip("="))
    ok_pkg = rd.get("requestPackageName") == pkg
    ok_app = p.get("appIntegrity", {}).get("appRecognitionVerdict") == "PLAY_RECOGNIZED"
    ok_dev = "MEETS_DEVICE_INTEGRITY" in p.get("deviceIntegrity", {}).get("deviceRecognitionVerdict", [])
    return "verifiee" if ok_nonce and ok_pkg and ok_app and ok_dev else "refusee"


# --------------------------------------------------------------------------
# iPhone : App Attest
# --------------------------------------------------------------------------
class AttestError(Exception):
    """Attestation ou assertion invalide (le message dit pourquoi, pour le journal)."""


def cbor_decode(data):
    """Decodeur CBOR minimal (entiers, octets, textes, listes, dictionnaires) : suffit pour App Attest."""
    def item(i):
        head = data[i]; major, info = head >> 5, head & 0x1F; i += 1
        if info < 24:
            val = info
        elif info in (24, 25, 26, 27):
            n = 1 << (info - 24)
            val = int.from_bytes(data[i:i + n], "big"); i += n
        else:
            raise AttestError("CBOR : longueur indefinie non prise en charge")
        if major == 0:
            return val, i
        if major == 1:
            return -1 - val, i
        if major in (2, 3):
            raw = data[i:i + val]
            if len(raw) != val:
                raise AttestError("CBOR tronque")
            return (raw if major == 2 else raw.decode("utf-8")), i + val
        if major == 4:
            out = []
            for _ in range(val):
                v, i = item(i); out.append(v)
            return out, i
        if major == 5:
            out = {}
            for _ in range(val):
                k, i = item(i); v, i = item(i); out[k] = v
            return out, i
        raise AttestError(f"CBOR : type {major} non pris en charge")
    try:
        value, end = item(0)
    except IndexError:
        raise AttestError("CBOR tronque")
    return value


def _b64(s):
    s = s.strip()
    return base64.b64decode(s + "=" * (-len(s) % 4), altchars=b"-_" if ("-" in s or "_" in s) else None)


def _ios_app_id():
    return env("APP_ATTEST_APP_ID")


def ios_root_path():
    return env("APP_ATTEST_ROOT_CA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "certs",
                                                    "Apple_App_Attestation_Root_CA.pem")


_root_cache = {}


def _ios_root():
    """Certificat racine d'Apple pour App Attest, verifie a la lecture (auto-signe, bon nom)."""
    from cryptography import x509
    path = ios_root_path()
    if path in _root_cache:
        return _root_cache[path]
    if not os.path.exists(path):
        return None
    with open(path, "rb") as fh:
        root = x509.load_pem_x509_certificate(fh.read())
    root.verify_directly_issued_by(root)
    cn = root.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
    if not cn or cn[0].value != "Apple App Attestation Root CA":
        raise AttestError("Le fichier racine n'est pas « Apple App Attestation Root CA »")
    _root_cache[path] = root
    return root


def ios_configured():
    try:
        return bool(_ios_app_id() and _ios_root())
    except Exception:
        return False


APPLE_NONCE_OID = "1.2.840.113635.100.8.2"
AAGUID_PROD = b"appattest" + b"\x00" * 7
AAGUID_DEV = b"appattestdevelop"


def _der_nonce(ext_value):
    """Extension Apple : SEQUENCE { [1] { OCTET STRING nonce } } -> nonce (32 octets)."""
    def tlv(b, i):
        tag = b[i]; ln = b[i + 1]; i += 2
        if ln & 0x80:
            n = ln & 0x7F; ln = int.from_bytes(b[i:i + n], "big"); i += n
        return tag, b[i:i + ln], i + ln
    tag, seq, _ = tlv(ext_value, 0)
    if tag != 0x30:
        raise AttestError("extension nonce : SEQUENCE attendue")
    i = 0
    while i < len(seq):
        tag, val, i = tlv(seq, i)
        if tag == 0xA1:
            t2, octets, _ = tlv(val, 0)
            if t2 == 0x04:
                return octets
    raise AttestError("extension nonce absente")


def _auth_data(raw):
    if len(raw) < 37:
        raise AttestError("authenticatorData trop court")
    return {"rp_id_hash": raw[:32], "flags": raw[32], "counter": struct.unpack(">I", raw[33:37])[0], "rest": raw[37:]}


def verify_ios_key(key_id_b64, attestation_b64, challenge, app_id=None, root=None, now=None):
    """Etape 1 : verifie l'attestation d'une cle. Retourne (cle publique PEM, compteur) ou leve AttestError.
    challenge : le defi envoye par le serveur (texte) ; l'application passe ce texte a attestKeyAsync."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.x509.oid import ObjectIdentifier
    app_id = app_id or _ios_app_id()
    root = root or _ios_root()
    if not app_id or root is None:
        raise AttestError("App Attest non configure")
    att = cbor_decode(_b64(attestation_b64))
    if not isinstance(att, dict) or att.get("fmt") != "apple-appattest":
        raise AttestError("format d'attestation inattendu")
    x5c = att.get("attStmt", {}).get("x5c") or []
    if len(x5c) < 2:
        raise AttestError("chaine de certificats incomplete")
    cred, inter = x509.load_der_x509_certificate(x5c[0]), x509.load_der_x509_certificate(x5c[1])
    # 1. chaine : certificat de la cle <- intermediaire Apple <- racine Apple, tous en cours de validite
    try:
        inter.verify_directly_issued_by(root)
        cred.verify_directly_issued_by(inter)
    except Exception as e:
        raise AttestError(f"chaine de certificats non signee par Apple ({e.__class__.__name__})")
    now = now or datetime.now(timezone.utc)
    for c in (cred, inter, root):
        if not (c.not_valid_before_utc <= now <= c.not_valid_after_utc):
            raise AttestError("certificat expire ou pas encore valide")
    # 2-4. le nonce du certificat = SHA256(authData || SHA256(defi))
    auth_raw = att.get("authData") or b""
    client_hash = hashlib.sha256(challenge.encode()).digest()
    expected = hashlib.sha256(auth_raw + client_hash).digest()
    try:
        ext = cred.extensions.get_extension_for_oid(ObjectIdentifier(APPLE_NONCE_OID)).value.value
    except x509.ExtensionNotFound:
        raise AttestError("extension nonce absente")
    if _der_nonce(ext) != expected:
        raise AttestError("le defi ne correspond pas")
    # 5. identifiant de la cle = SHA256(cle publique)
    pub = cred.public_key()
    point = pub.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    key_id = _b64(key_id_b64)
    if hashlib.sha256(point).digest() != key_id:
        raise AttestError("identifiant de cle incoherent")
    # 6-9. authenticatorData : application, compteur a zero, environnement, identifiant de la cle
    ad = _auth_data(auth_raw)
    if ad["rp_id_hash"] != hashlib.sha256(app_id.encode()).digest():
        raise AttestError("application differente (identifiant)")
    if ad["counter"] != 0:
        raise AttestError("compteur initial non nul")
    rest = ad["rest"]
    aaguid = rest[:16]
    if aaguid != AAGUID_PROD and not (aaguid == AAGUID_DEV and env("APP_ATTEST_DEV") == "1"):
        raise AttestError("cle de developpement refusee en production" if aaguid == AAGUID_DEV else "environnement inconnu")
    cred_len = int.from_bytes(rest[16:18], "big")
    if rest[18:18 + cred_len] != key_id:
        raise AttestError("identifiant de cle different dans authenticatorData")
    pem = pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return pem, 0


def verify_ios_assertion(public_pem, last_counter, assertion_b64, challenge, app_id=None):
    """Etape 2 : verifie l'assertion jointe a une photo. Retourne le nouveau compteur ou leve AttestError."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    app_id = app_id or _ios_app_id()
    a = cbor_decode(_b64(assertion_b64))
    if not isinstance(a, dict) or "signature" not in a or "authenticatorData" not in a:
        raise AttestError("assertion mal formee")
    auth_raw = a["authenticatorData"]
    nonce = hashlib.sha256(auth_raw + hashlib.sha256(challenge.encode()).digest()).digest()
    key = serialization.load_pem_public_key(public_pem.encode())
    try:
        key.verify(a["signature"], nonce, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise AttestError("signature invalide")
    ad = _auth_data(auth_raw)
    if ad["rp_id_hash"] != hashlib.sha256(app_id.encode()).digest():
        raise AttestError("application differente (identifiant)")
    if ad["counter"] <= (last_counter or 0):
        raise AttestError("compteur non croissant (assertion rejouee)")
    return ad["counter"]


def verify_ios(token, nonce, key_row):
    """Statut d'une preuve iPhone et nouveau compteur de la cle : (statut, compteur ou None)."""
    if not token:
        return "absente", None
    if not nonce:
        return "refusee", None
    if not ios_configured():
        return "non_verifiee", None
    if key_row is None:
        # Cle inconnue (jamais attestee, ou base restauree) : traitee comme une absence d'attestation.
        # La refuser bloquerait un vrai chef sans gener un tricheur, qui peut simplement ne rien envoyer.
        return "non_verifiee", None
    try:
        return "verifiee", verify_ios_assertion(key_row["public_key"], key_row["sign_count"], token, nonce)
    except AttestError:
        return "refusee", None
    except Exception:
        return "non_verifiee", None


def verify(platform, token, nonce):
    """Statut d'une preuve Android (Play Integrity)."""
    if not token:
        return "absente"
    if not nonce:
        return "refusee"
    try:
        if platform == "android" and env("PLAY_INTEGRITY_PACKAGE") and env("PLAY_INTEGRITY_SERVICE_ACCOUNT"):
            return _verify_android(token, nonce)
    except Exception:
        return "non_verifiee"          # service injoignable : on n'accuse pas l'utilisateur
    return "non_verifiee"
