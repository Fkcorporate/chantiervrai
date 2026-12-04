"""E-mails de ChantierVrai : un seul moteur, un seul modèle.

Fournisseur, choisi automatiquement selon les variables présentes (dans cet ordre) :
    BREVO_API_KEY           Brevo (API HTTPS)  — fonctionne sur Render gratuit, 300 e-mails/jour offerts
    RESEND_API_KEY          Resend (API HTTPS) — fonctionne sur Render gratuit
    SMTP_HOST (+ SMTP_PORT, SMTP_USER, SMTP_PASSWORD)
                            Serveur SMTP classique (465 = SSL, sinon STARTTLS). Bloqué sur Render gratuit.
Expéditeur :
    MAIL_FROM               adresse d'envoi (défaut : SMTP_FROM, sinon contact@egalyx.com)
    MAIL_FROM_NAME          nom affiché (défaut : ChantierVrai)
    MAIL_REPLY_TO           adresse de réponse (défaut : l'adresse d'envoi)
Sans fournisseur, rien ne part : l'e-mail est seulement noté « simulé », l'application continue.
"""
import html
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from . import env, http_json

DEFAULT_FROM = "contact@egalyx.com"      # adresse Egalyx, en attendant une adresse ChantierVrai : changer MAIL_FROM suffit
BRAND = "ChantierVrai"
# Couleurs de la marque (piste « la photo d'abord ») — les clients mail ne lisent que les styles en ligne
INK, FOREST, GOLD, PAPER, MUTED, LINE = "#111A15", "#0B2219", "#C9A46A", "#F5F3EE", "#5B625E", "#E7E2D8"


def provider():
    if env("BREVO_API_KEY"):
        return "brevo"
    if env("RESEND_API_KEY"):
        return "resend"
    if env("SMTP_HOST"):
        return "smtp"
    return None


def configured():
    return provider() is not None


def sender():
    addr = env("MAIL_FROM") or env("SMTP_FROM") or DEFAULT_FROM
    # SMTP_FROM peut déjà contenir « Nom <adresse> »
    m = re.match(r"\s*(.*?)\s*<([^>]+)>\s*$", addr)
    if m:
        return (m.group(1) or env("MAIL_FROM_NAME", BRAND)), m.group(2).strip()
    return env("MAIL_FROM_NAME", BRAND), addr.strip()


def describe():
    """Pour la console d'administration : où partent les e-mails, sans jamais montrer de secret."""
    name, addr = sender()
    p = provider()
    return {"provider": p or "aucun", "from": f"{name} <{addr}>", "reply_to": env("MAIL_REPLY_TO") or addr,
            "smtp": f"{env('SMTP_HOST')}:{env('SMTP_PORT', '587')}" if p == "smtp" else ""}


# --------------------------------------------------------------------------
# Modèle
# --------------------------------------------------------------------------
def _esc(s):
    return html.escape(str(s or ""), quote=True)


def _para(text):
    """Texte simple -> paragraphes HTML ; **gras** autorisé, tout le reste est échappé."""
    out = []
    for block in str(text or "").split("\n\n"):
        b = _esc(block.strip()).replace("\n", "<br>")
        b = re.sub(r"\*\*(.+?)\*\*", r"<strong style=\"color:%s\">\1</strong>" % INK, b)
        if b:
            out.append(f'<p style="margin:0 0 14px;font-size:15px;line-height:1.6;color:{INK}">{b}</p>')
    return "".join(out)


def render(title, body, button=None, link=None, preheader=None, facts=None, footer=None, lang="fr"):
    """Construit (texte, html). body : paragraphes séparés par une ligne vide. facts : [(libellé, valeur)]."""
    pre = preheader or str(body).split("\n")[0][:110]
    rows = ""
    if facts:
        cells = "".join(
            f'<tr><td style="padding:9px 0;border-top:1px solid {LINE};font-size:13px;color:{MUTED};width:42%">{_esc(k)}</td>'
            f'<td style="padding:9px 0;border-top:1px solid {LINE};font-size:14px;color:{INK};font-weight:600;text-align:right">{_esc(v)}</td></tr>'
            for k, v in facts)
        rows = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:4px 0 18px">{cells}</table>'
    btn = ""
    if button and link:
        btn = (f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:8px 0 22px"><tr><td style="border-radius:14px;background:{FOREST}">'
               f'<a href="{_esc(link)}" style="display:inline-block;padding:15px 26px;font-size:15px;font-weight:700;color:#FFFFFF;'
               f'text-decoration:none;border-radius:14px;font-family:Arial,Helvetica,sans-serif">{_esc(button)}&nbsp;&rarr;</a></td></tr></table>'
               f'<p style="margin:0 0 18px;font-size:12px;line-height:1.5;color:{MUTED}">'
               + ("If the button does not work, copy this link:" if lang == "en" else "Si le bouton ne marche pas, copiez ce lien :")
               + f'<br><a href="{_esc(link)}" style="color:{MUTED};word-break:break-all">{_esc(link)}</a></p>')
    foot = footer or ("You receive this e-mail because you use ChantierVrai. Manage your alerts in My account."
                      if lang == "en" else
                      "Vous recevez cet e-mail parce que vous utilisez ChantierVrai. Réglez vos alertes dans Mon compte.")
    html_doc = f"""<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>{_esc(title)}</title></head>
<body style="margin:0;padding:0;background:{PAPER};font-family:Arial,Helvetica,sans-serif;-webkit-text-size-adjust:100%">
<div style="display:none;max-height:0;overflow:hidden;opacity:0">{_esc(pre)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{PAPER}"><tr><td align="center" style="padding:28px 14px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px">
<tr><td style="background:{FOREST};border-radius:20px 20px 0 0;padding:22px 28px">
<table role="presentation" cellpadding="0" cellspacing="0"><tr>
<td style="width:30px;height:30px;border-radius:9px;background:{GOLD};text-align:center;vertical-align:middle;font-weight:800;color:{FOREST};font-size:15px">C</td>
<td style="padding-left:11px;font-size:16px;font-weight:700;color:#FFFFFF;letter-spacing:.2px">{BRAND}</td></tr></table></td></tr>
<tr><td style="background:#FFFFFF;padding:30px 28px 10px;border-radius:0 0 20px 20px">
<h1 style="margin:0 0 16px;font-size:22px;line-height:1.3;color:{INK};font-weight:800">{_esc(title)}</h1>
{_para(body)}{rows}{btn}
</td></tr>
<tr><td style="padding:18px 10px 0;text-align:center;font-size:12px;line-height:1.6;color:{MUTED}">{_esc(foot)}<br>{BRAND} · Egalyx</td></tr>
</table></td></tr></table></body></html>"""
    text = f"{title}\n\n{body}\n"
    if facts:
        text += "\n" + "\n".join(f"{k} : {v}" for k, v in facts) + "\n"
    if button and link:
        text += f"\n{button} : {link}\n"
    text += f"\n—\n{foot}\n"
    return text, html_doc


# --------------------------------------------------------------------------
# Envoi
# --------------------------------------------------------------------------
def send(to, subject, text, html_doc=None, reply_to=None):
    """Envoie un e-mail. Retourne (statut, détail) avec statut in envoye|simule|echec. Ne lève jamais d'exception."""
    to = (to or "").strip()
    if not to or "@" not in to:
        return "echec", "Adresse e-mail absente"
    p = provider()
    if p is None:
        return "simule", f"À {to} (aucun service d'e-mail configuré)"
    name, addr = sender()
    reply = reply_to or env("MAIL_REPLY_TO") or addr
    try:
        if p == "brevo":
            payload = {"sender": {"name": name, "email": addr}, "to": [{"email": to}], "subject": subject,
                       "textContent": text, "replyTo": {"email": reply}}
            if html_doc:
                payload["htmlContent"] = html_doc
            code, resp = http_json("https://api.brevo.com/v3/smtp/email", payload,
                                   headers={"api-key": env("BREVO_API_KEY"), "accept": "application/json"})
            if code in (200, 201, 202):
                return "envoye", (resp.get("messageId", "") if isinstance(resp, dict) else "")[:200]
            return "echec", f"Brevo {code} : {(resp.get('message') if isinstance(resp, dict) else resp)}"[:200]
        if p == "resend":
            payload = {"from": formataddr((name, addr)), "to": [to], "subject": subject, "text": text, "reply_to": reply}
            if html_doc:
                payload["html"] = html_doc
            code, resp = http_json("https://api.resend.com/emails", payload,
                                   headers={"Authorization": "Bearer " + env("RESEND_API_KEY")})
            if code in (200, 201, 202):
                return "envoye", (resp.get("id", "") if isinstance(resp, dict) else "")[:200]
            return "echec", f"Resend {code} : {(resp.get('message') if isinstance(resp, dict) else resp)}"[:200]
        # SMTP
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"], msg["Reply-To"] = subject, formataddr((name, addr)), to, reply
        msg["Message-ID"] = make_msgid(domain=addr.split("@")[-1])
        msg.set_content(text)
        if html_doc:
            msg.add_alternative(html_doc, subtype="html")
        port = int(env("SMTP_PORT", "587"))
        ctx = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(env("SMTP_HOST"), port, timeout=20, context=ctx) as s:
                if env("SMTP_USER"):
                    s.login(env("SMTP_USER"), env("SMTP_PASSWORD"))
                s.send_message(msg)
        else:
            with smtplib.SMTP(env("SMTP_HOST"), port, timeout=20) as s:
                s.starttls(context=ctx)
                if env("SMTP_USER"):
                    s.login(env("SMTP_USER"), env("SMTP_PASSWORD"))
                s.send_message(msg)
        return "envoye", ""
    except Exception as e:      # réseau, identifiants, port bloqué : l'application continue
        detail = str(e)[:180]
        if p == "smtp" and ("unreachable" in detail.lower() or "timed out" in detail.lower()):
            detail += " — port SMTP bloqué ? Sur Render gratuit, utilisez BREVO_API_KEY."
        return "echec", detail[:200]
