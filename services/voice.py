"""Notes vocales du chantier : transcription puis resume.

Transcription : OPENAI_API_KEY (modele TRANSCRIBE_MODEL, whisper-1 par defaut), langue detectee.
Resume et classement : ANTHROPIC_API_KEY (AI_MODEL). Sans cle, la note est gardee et ecoutable telle quelle.
"""
import json
import re
import secrets
import urllib.error
import urllib.request

from . import env, http_json

CATEGORIES = ("avancement", "probleme", "materiaux", "question", "autre")
CATEGORY_LABEL = {"avancement": {"fr": "Avancement", "en": "Progress"}, "probleme": {"fr": "Problème", "en": "Problem"},
                  "materiaux": {"fr": "Matériaux", "en": "Materials"}, "question": {"fr": "Question", "en": "Question"},
                  "autre": {"fr": "Autre", "en": "Other"}}


def can_transcribe():
    return bool(env("OPENAI_API_KEY"))


def transcribe(raw, filename="note.ogg", content_type="audio/ogg"):
    """Texte de la note vocale, ou None sans service configure."""
    if not can_transcribe():
        return None
    boundary = "----cv" + secrets.token_hex(8)
    parts = []
    for name, value in (("model", env("TRANSCRIBE_MODEL", "whisper-1")),):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                 f"Content-Type: {content_type}\r\n\r\n".encode() + raw + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request("https://api.openai.com/v1/audio/transcriptions", data=b"".join(parts), method="POST",
                                 headers={"Authorization": "Bearer " + env("OPENAI_API_KEY"),
                                          "Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            body = json.loads(r.read())
    except (urllib.error.URLError, ValueError) as e:
        raise RuntimeError(f"Transcription : {e}")
    return (body.get("text") or "").strip() or None


def summarise(text, project_name, step_name, lang="fr"):
    """{resume, categorie, urgent, materiaux} a partir de la transcription. Sans IA : debut du texte."""
    text = (text or "").strip()
    if not text:
        return None
    if not env("ANTHROPIC_API_KEY"):
        return simple(text)
    prompt = (f"Note vocale d'un chef de chantier (chantier « {project_name} », étape « {step_name} »), transcrite :\n\n{text}\n\n"
              "Réponds uniquement par un objet JSON : "
              f'{{"resume": "1 ou 2 phrases claires pour le propriétaire, en {"anglais" if lang == "en" else "français"}", '
              '"categorie": "avancement"|"probleme"|"materiaux"|"question"|"autre", '
              '"urgent": true|false (accident, danger, arrêt du chantier, décision attendue sous 48 h), '
              '"materiaux": [{"materiau": "...", "quantite": "..."}] (besoins ou livraisons cités), '
              '"journal": {"ouvriers": nombre ou null, "meteo": "soleil"|"nuageux"|"pluie"|"forte_pluie"|null, '
              '"arret": true|false, "motif_arret": "..." ou null, "fait": "travaux faits, en français" ou null, '
              '"problemes": "..." ou null} (ce qui sert au journal du jour ; null si la note n\'en parle pas)}')
    code, body = http_json("https://api.anthropic.com/v1/messages",
                           {"model": env("AI_MODEL", "claude-sonnet-5-5"), "max_tokens": 500,
                            "messages": [{"role": "user", "content": prompt}]},
                           headers={"x-api-key": env("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01"}, timeout=60)
    if code != 200 or not isinstance(body, dict):
        raise RuntimeError(f"Résumé : {code}")
    out = "".join(b.get("text", "") for b in body.get("content", []) if b.get("type") == "text")
    m = re.search(r"\{.*\}", out, re.S)
    r = json.loads(m.group(0)) if m else {}
    cat = r.get("categorie") if r.get("categorie") in CATEGORIES else guess_category(text)
    journal = journal_from_text(text)
    aj = r.get("journal") if isinstance(r.get("journal"), dict) else {}
    for k_ai, k in (("ouvriers", "workers"), ("meteo", "weather"), ("motif_arret", "stop_reason"), ("fait", "done"),
                    ("problemes", "problems")):
        if aj.get(k_ai) not in (None, ""):
            journal[k] = aj[k_ai]
    if aj.get("arret") is not None:
        journal["stopped"] = bool(aj["arret"])
    return {"resume": str(r.get("resume") or text[:220])[:600], "categorie": cat, "urgent": bool(r.get("urgent")),
            "materiaux": [x for x in (r.get("materiaux") or []) if isinstance(x, dict)][:10], "journal": clean_journal(journal)}


def simple(text):
    """Resume sans IA : debut du texte, categorie et urgence devinees par mots-cles."""
    text = (text or "").strip()
    short = text if len(text) <= 220 else text[:217].rsplit(" ", 1)[0] + "…"
    return {"resume": short, "categorie": guess_category(text),
            "urgent": bool(re.search(r"urgent|accident|bless|effondr|danger|injur|collapse", text, re.I)), "materiaux": [],
            "journal": clean_journal(journal_from_text(text))}


NUMBERS = {"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8, "neuf": 9,
           "dix": 10, "onze": 11, "douze": 12, "quinze": 15, "vingt": 20}
SKY_KEYS = ("soleil", "nuageux", "pluie", "forte_pluie")


def journal_from_text(text):
    """Journal du jour deviné dans une note du chef, sans IA (le chef vérifie avant d'enregistrer)."""
    t = (text or "").strip()
    low = t.lower()
    out = {}
    m = re.search(r"\b(\d{1,3}|" + "|".join(NUMBERS) + r")\s+(?:ouvriers?|maçons?|macons?|gars|personnes|manœuvres?|manoeuvres?|travailleurs?)", low)
    if m:
        out["workers"] = int(m.group(1)) if m.group(1).isdigit() else NUMBERS[m.group(1)]
    if re.search(r"orage|forte pluie|grosse pluie|beaucoup plu|il a plu fort", low):
        out["weather"] = "forte_pluie"
    elif re.search(r"pluie|pleut|plu\b|pleuvait", low):
        out["weather"] = "pluie"
    elif re.search(r"nuag|couvert", low):
        out["weather"] = "nuageux"
    elif re.search(r"soleil|beau temps|il fait beau", low):
        out["weather"] = "soleil"
    if re.search(r"chantier (?:est )?(?:arrêté|arrete|fermé|ferme)|on (?:n'a|na) pas (?:pu )?travaill|pas de travail aujourd|on a arrêté|on a arrete|arrêt du chantier", low):
        out["stopped"] = True
        reason = re.search(r"(?:à cause d[eu]s?|a cause d[eu]s?|parce qu[e']|car)\s+([^.!?]{3,120})", low)
        out["stop_reason"] = reason.group(1).strip() if reason else None
    sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+", t) if x.strip()]
    probs = [x for x in sentences if re.search(r"probl|fissur|fuite|cass|manque|bless|accident|retard", x.lower())]
    done = [x for x in sentences if x not in probs and re.search(r"fini|termin|coul|mont|pos|fait|avanc|ferraill|coffr|enduit|carrel", x.lower())]
    if probs:
        out["problems"] = " ".join(probs)[:1500]
    if done:
        out["done"] = " ".join(done)[:1500]
    return out


def clean_journal(j):
    """Valeurs sûres pour le formulaire du journal."""
    out = {}
    try:
        if j.get("workers") is not None and 0 <= int(j["workers"]) <= 500:
            out["workers"] = int(j["workers"])
    except (TypeError, ValueError):
        pass
    if j.get("weather") in SKY_KEYS:
        out["weather"] = j["weather"]
    if j.get("stopped"):
        out["stopped"] = True
    for k, n in (("stop_reason", 300), ("done", 1500), ("problems", 1500)):
        if isinstance(j.get(k), str) and j[k].strip():
            out[k] = j[k].strip()[:n]
    return out


def guess_category(text):
    t = text.lower()
    if re.search(r"probl|fissur|fuite|cass|retard|pluie|bless|accident|manque", t):
        return "probleme"
    if re.search(r"ciment|sac|fer|agglo|sable|gravier|livr|command|tôle|tole", t):
        return "materiaux"
    if "?" in t:
        return "question"
    if re.search(r"fini|termin|coul|mont|pos|avanc", t):
        return "avancement"
    return "autre"
