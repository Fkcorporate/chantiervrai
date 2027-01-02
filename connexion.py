"""Connexion sans mot de passe : un code à 6 chiffres (e-mail, SMS ou WhatsApp), puis Face ID / empreinte (clés d'accès).

- /connexion/code-unique : on tape son e-mail ou son numéro, on reçoit un code valable 10 minutes (5 essais).
  La réponse est la même qu'un compte existe ou non. Les comptes de démonstration voient le code à l'écran.
- Clés d'accès (WebAuthn, « passkeys ») : enregistrées depuis le compte ou proposées après la connexion,
  puis un toucher du doigt ou un regard suffit. Vérification faite ici (CBOR et signatures ES256 / RS256),
  sans bibliothèque de plus.
- Le mot de passe reste possible.
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import struct
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from flask import abort, flash, g, jsonify, redirect, render_template, request, session, url_for

M = None
_ = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS login_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0,
    used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS passkeys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cred_id TEXT NOT NULL UNIQUE,
    public_key TEXT NOT NULL,
    alg INTEGER NOT NULL,
    sign_count INTEGER NOT NULL DEFAULT 0,
    name TEXT,
    created_at TEXT NOT NULL,
    last_used_at TEXT
);
"""
CODE_MIN = 10
MAX_TRIES = 5


# ------------------------------------------------------------------ outils
def b64u(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64u(s):
    s = str(s or "")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def cbor_load(data, i=0):
    """Décodeur CBOR minimal (ce qu'utilisent les clés d'accès : entiers, octets, textes, listes, tables)."""
    ib = data[i]
    major, info = ib >> 5, ib & 31
    i += 1
    if info < 24:
        val = info
    elif info == 24:
        val = data[i]; i += 1
    elif info == 25:
        val = struct.unpack(">H", data[i:i + 2])[0]; i += 2
    elif info == 26:
        val = struct.unpack(">I", data[i:i + 4])[0]; i += 4
    elif info == 27:
        val = struct.unpack(">Q", data[i:i + 8])[0]; i += 8
    else:
        raise ValueError("cbor")
    if major == 0:
        return val, i
    if major == 1:
        return -1 - val, i
    if major == 2:
        return bytes(data[i:i + val]), i + val
    if major == 3:
        return bytes(data[i:i + val]).decode(), i + val
    if major == 4:
        out = []
        for _k in range(val):
            v, i = cbor_load(data, i); out.append(v)
        return out, i
    if major == 5:
        out = {}
        for _k in range(val):
            k, i = cbor_load(data, i); v, i = cbor_load(data, i); out[k] = v
        return out, i
    if major == 7:
        return {20: False, 21: True, 22: None}.get(info), i
    raise ValueError("cbor")


def _rp():
    """Identifiant du site pour les clés d'accès, et origines acceptées."""
    base = M.env("PUBLIC_URL") or request.host_url
    host = urlsplit(base).hostname or request.host.split(":")[0]
    return host


def _origin_ok(origin):
    u = urlsplit(origin or "")
    if u.hostname != _rp():
        return False
    return u.scheme == "https" or u.hostname in ("localhost", "127.0.0.1")


def _pubkey(cose):
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    kty, alg = cose.get(1), cose.get(3)
    if kty == 2 and alg == -7:
        x, y = cose[-2], cose[-3]
        return ec.EllipticCurvePublicNumbers(int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1()).public_key(), alg
    if kty == 3 and alg == -257:
        return rsa.RSAPublicNumbers(int.from_bytes(cose[-2], "big"), int.from_bytes(cose[-1], "big")).public_key(), alg
    raise ValueError("clé non prise en charge")


def _verify(cose_b64, alg, sig, data):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, padding
    key, _a = _pubkey(cbor_load(unb64u(cose_b64))[0])
    if alg == -7:
        key.verify(sig, data, ec.ECDSA(hashes.SHA256()))
    else:
        key.verify(sig, data, padding.PKCS1v15(), hashes.SHA256())


def _client_data(raw, kind):
    cd = json.loads(raw.decode())
    want = session.pop("wa_challenge", None)
    if cd.get("type") != kind or not want or not hmac.compare_digest(cd.get("challenge", ""), want):
        raise ValueError("défi")
    if not _origin_ok(cd.get("origin")):
        raise ValueError("origine")
    return cd


def _auth_data(ad):
    rp_hash, flags, count = ad[:32], ad[32], struct.unpack(">I", ad[33:37])[0]
    if not hmac.compare_digest(rp_hash, hashlib.sha256(_rp().encode()).digest()):
        raise ValueError("site")
    if not flags & 0x01:
        raise ValueError("présence")
    return flags, count


def _now():
    return datetime.now(timezone.utc)


def _find(ident):
    ident = (ident or "").strip()
    db = M.get_db()
    if "@" in ident:
        return db.execute("SELECT * FROM users WHERE email = ? AND deleted = 0", (ident.lower(),)).fetchone()
    digits = re.sub(r"\D", "", ident)
    if len(digits) < 8:
        return None
    for u in db.execute("SELECT * FROM users WHERE phone IS NOT NULL AND deleted = 0").fetchall():
        if re.sub(r"\D", "", u["phone"] or "").endswith(digits[-8:]):
            return u
    return None


def _finish(user, how):
    if user["blocked"]:
        flash(_('Ce compte est suspendu. Contactez le support.'), "error")
        return redirect(url_for("login"))
    nxt = M.local_url(session.get("otp_next") or request.args.get("next"))
    if user["totp_on"]:                             # comptes de l'équipe : le second facteur reste demandé
        chosen = session.get("lang")
        session.clear()
        if chosen:
            session["lang"] = chosen
        session["pending_2fa"] = user["id"]
        session["pending_next"] = nxt
        return redirect(url_for("login_code"))
    M.start_session(user)
    session["login_via"] = how
    return redirect(nxt)


# ------------------------------------------------------------------ code à usage unique
def otp_start():
    if request.method == "POST":
        ident = request.form.get("ident", "").strip()
        key = "otp:" + ident.lower()
        if M.too_many_attempts(key):
            flash(_("Trop d'essais. Réessayez dans 15 minutes."), "error")
            return render_template("login_otp.html", step="ident"), 429
        M.record_failure(key)
        user = _find(ident)
        session["otp_ident"] = ident
        session["otp_next"] = request.args.get("next")
        session.pop("otp_demo", None)
        if user and not user["blocked"]:
            db = M.get_db()
            code = f"{secrets.randbelow(1_000_000):06d}"
            db.execute("UPDATE login_codes SET used = 1 WHERE user_id = ? AND used = 0", (user["id"],))
            db.execute("INSERT INTO login_codes (user_id, code_hash, created_at, expires_at) VALUES (?,?,?,?)",
                       (user["id"], hashlib.sha256(f"{user['id']}:{code}".encode()).hexdigest(), _now().isoformat(),
                        (_now() + timedelta(minutes=CODE_MIN)).isoformat()))
            ids = []
            for ch in ("email", "whatsapp", "sms"):
                if ch == "email" or (user[f"notify_{ch}"] and user["phone"]):
                    cur = db.execute("INSERT INTO notifications (user_id, channel, title, body, link, status, is_read, created_at) "
                                     "VALUES (?,?,?,?,?,?,1,?)",
                                     (user["id"], ch, M.I18N.store(M.L("Votre code de connexion Fondarox")),
                                      M.I18N.store(M.L("Code : %(c)s. Valable %(n)s minutes. Si vous n'avez rien demandé, ignorez ce message.", c=code, n=CODE_MIN)),
                                      None, "en_attente", M.now_iso()))
                    ids.append(cur.lastrowid)
            db.commit()
            M.run_async(M._send_pending, ids)
            if (user["email"] or "").endswith("@demo.fondarox.ci"):
                session["otp_demo"] = code              # comptes de démonstration : le code s'affiche
        return redirect(url_for("login_otp_code"))
    return render_template("login_otp.html", step="ident")


def _mask(ident):
    if "@" in ident:
        a, _s, b = ident.partition("@")
        return (a[:2] + "•••@" + b) if a else ident
    d = re.sub(r"\D", "", ident)
    return "•• •• " + d[-4:] if len(d) >= 4 else ident


def otp_code():
    ident = session.get("otp_ident")
    if not ident:
        return redirect(url_for("login_otp"))
    if request.method == "POST":
        code = re.sub(r"\D", "", request.form.get("code", ""))
        user = _find(ident)
        db = M.get_db()
        row = user and db.execute("SELECT * FROM login_codes WHERE user_id = ? AND used = 0 ORDER BY id DESC LIMIT 1",
                                  (user["id"],)).fetchone()
        if row and row["tries"] < MAX_TRIES and datetime.fromisoformat(row["expires_at"]) > _now():
            if hmac.compare_digest(row["code_hash"], hashlib.sha256(f"{user['id']}:{code}".encode()).hexdigest()):
                db.execute("UPDATE login_codes SET used = 1 WHERE id = ?", (row["id"],))
                db.commit()
                session.pop("otp_ident", None); session.pop("otp_demo", None)
                return _finish(user, "code")
            db.execute("UPDATE login_codes SET tries = tries + 1 WHERE id = ?", (row["id"],))
            db.commit()
            left = MAX_TRIES - row["tries"] - 1
            if left > 0:
                flash(M.I18N.pl(left, "Code incorrect. Encore %(k)s essai(s).", k=left), "error")
                return render_template("login_otp.html", step="code", dest=_mask(ident), demo=session.get("otp_demo")), 400
        flash(_("Ce code n'est plus valable. Demandez-en un nouveau."), "error")
        return render_template("login_otp.html", step="code", dest=_mask(ident), demo=session.get("otp_demo")), 400
    return render_template("login_otp.html", step="code", dest=_mask(ident), demo=session.get("otp_demo"))


# ------------------------------------------------------------------ clés d'accès (Face ID, empreinte)
def pk_register_options():
    me = M.current_user()
    ch = b64u(secrets.token_bytes(32))
    session["wa_challenge"] = ch
    have = [r["cred_id"] for r in M.get_db().execute("SELECT cred_id FROM passkeys WHERE user_id = ?", (me["id"],))]
    return jsonify(publicKey=dict(
        challenge=ch, rp=dict(id=_rp(), name="Fondarox"),
        user=dict(id=b64u(f"fx-{me['id']}".encode()), name=me["email"] or f"user{me['id']}", displayName=me["name"] or "Fondarox"),
        pubKeyCredParams=[dict(type="public-key", alg=-7), dict(type="public-key", alg=-257)],
        authenticatorSelection=dict(residentKey="preferred", requireResidentKey=False, userVerification="preferred"),
        timeout=60000, attestation="none", excludeCredentials=[dict(type="public-key", id=c) for c in have]))


def pk_register():
    me = M.current_user()
    data = _payload()
    try:
        _client_data(unb64u(data.get("clientDataJSON")), "webauthn.create")
        att = cbor_load(unb64u(data.get("attestationObject")))[0]
        ad = att["authData"]
        flags, count = _auth_data(ad)
        if not flags & 0x40:
            raise ValueError("données")
        clen = struct.unpack(">H", ad[53:55])[0]
        cred_id = ad[55:55 + clen]
        cose, _end = cbor_load(ad, 55 + clen)
        _key, alg = _pubkey(cose)
    except Exception:
        return jsonify(ok=False, error=_("Cette clé n'a pas pu être enregistrée. Réessayez.")), 400
    # la clé publique est gardée au format COSE, tel que le téléphone l'a donnée
    raw_cose = ad[55 + clen:_end]
    name = (data.get("name") or request.headers.get("User-Agent", ""))[:120]
    db = M.get_db()
    db.execute("INSERT INTO passkeys (user_id, cred_id, public_key, alg, sign_count, name, created_at) VALUES (?,?,?,?,?,?,?)",
               (me["id"], b64u(cred_id), b64u(raw_cose), alg, count, _device_name(name), M.now_iso()))
    db.commit()
    session.pop("login_via", None)
    return jsonify(ok=True)


def _payload():
    """Les réponses du téléphone arrivent en JSON dans un champ de formulaire (avec le jeton de sécurité)."""
    try:
        return json.loads(request.form.get("data") or "{}")
    except ValueError:
        return {}


def _device_name(ua):
    for k, v in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Mac OS", "Mac"), ("Windows", "Windows")):
        if k in ua:
            return v
    return _("Cet appareil")


def pk_login_options():
    ch = b64u(secrets.token_bytes(32))
    session["wa_challenge"] = ch
    session["otp_next"] = request.args.get("next")
    return jsonify(publicKey=dict(challenge=ch, rpId=_rp(), timeout=60000, userVerification="preferred", allowCredentials=[]))


def pk_login():
    data = _payload()
    db = M.get_db()
    row = db.execute("SELECT * FROM passkeys WHERE cred_id = ?", (data.get("id") or "",)).fetchone()
    try:
        if not row:
            raise ValueError("inconnue")
        raw_cd = unb64u(data.get("clientDataJSON"))
        _client_data(raw_cd, "webauthn.get")
        ad = unb64u(data.get("authenticatorData"))
        _flags, count = _auth_data(ad)
        _verify(row["public_key"], row["alg"], unb64u(data.get("signature")), ad + hashlib.sha256(raw_cd).digest())
        if count and row["sign_count"] and count <= row["sign_count"]:
            raise ValueError("compteur")               # clé copiée : on refuse
    except Exception:
        M.record_failure("passkey")
        return jsonify(ok=False, error=_("Connexion refusée. Utilisez le code ou le mot de passe.")), 400
    db.execute("UPDATE passkeys SET sign_count = ?, last_used_at = ? WHERE id = ?", (count, M.now_iso(), row["id"]))
    db.commit()
    user = db.execute("SELECT * FROM users WHERE id = ? AND deleted = 0", (row["user_id"],)).fetchone()
    if not user:
        return jsonify(ok=False, error=_("Compte introuvable.")), 400
    resp = _finish(user, "cle")
    return jsonify(ok=True, next=resp.location)


def pk_delete(key_id):
    me = M.current_user()
    db = M.get_db()
    db.execute("DELETE FROM passkeys WHERE id = ? AND user_id = ?", (key_id, me["id"]))
    db.commit()
    flash(_("Clé retirée : cet appareil ne pourra plus se connecter sans code ou mot de passe."), "ok")
    return redirect(url_for("account") + "#cles")


def my_passkeys(user):
    if not user:
        return []
    return M.get_db().execute("SELECT id, name, created_at, last_used_at FROM passkeys WHERE user_id = ? ORDER BY id DESC",
                              (user["id"],)).fetchall()


def init(module):
    global M, _
    M = module
    _ = M._
    M.SCHEMA += SCHEMA
    app = M.app
    app.add_url_rule("/connexion/code-unique", "login_otp", otp_start, methods=["GET", "POST"])
    app.add_url_rule("/connexion/code-unique/saisir", "login_otp_code", otp_code, methods=["GET", "POST"])
    app.add_url_rule("/connexion/cle/options", "passkey_login_options", pk_login_options, methods=["POST"])
    app.add_url_rule("/connexion/cle", "passkey_login", pk_login, methods=["POST"])
    app.add_url_rule("/compte/cles/options", "passkey_register_options", M.login_required(pk_register_options), methods=["POST"])
    app.add_url_rule("/compte/cles", "passkey_register", M.login_required(pk_register), methods=["POST"])
    app.add_url_rule("/compte/cles/<int:key_id>/retirer", "passkey_delete", M.login_required(pk_delete), methods=["POST"])
    app.jinja_env.globals.update(my_passkeys=my_passkeys)
