"""Controles des preuves photo et video : verdict lisible, doublons difficiles, videos, analyse IA, prediction.
Lancement : CV_SYNC=1 python3 test_preuves.py
"""
import io, os, random, re, sys, tempfile
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ["CV_SYNC"] = "1"
inst = os.environ.get("CV_TEST_DIR") or tempfile.mkdtemp(prefix="cv_test_")
os.environ["CV_INSTANCE"] = inst

import app as A
from PIL import Image, ImageDraw, ImageFilter
from services import predict as PRED

A.app.config["TESTING"] = True
own, chef = A.app.test_client(), A.app.test_client()
SITE = (5.3521, -3.8892)
ok = 0


def check(cond, msg):
    global ok
    assert cond, msg
    ok += 1
    print("  ✓", msg)


def tok(c, url="/"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


def post(c, url, data, page="/", files=False):
    data = dict(data); data["csrf"] = tok(c, page)
    return c.post(url, data=data, follow_redirects=True, content_type="multipart/form-data" if files else None)


def scene(seed, size=(1200, 900)):
    """Image structuree (pas du bruit) : des formes, comme une vraie photo de chantier pour l'empreinte visuelle."""
    rnd = random.Random(seed)
    im = Image.new("RGB", size, (rnd.randint(120, 200),) * 3)
    d = ImageDraw.Draw(im)
    for _ in range(60):
        x, y = rnd.randint(0, size[0] - 100), rnd.randint(0, size[1] - 100)
        d.rectangle([x, y, x + rnd.randint(30, 300), y + rnd.randint(30, 220)], fill=tuple(rnd.randint(0, 255) for _ in range(3)))
    return im.filter(ImageFilter.GaussianBlur(3))


def jpg(im, lat=SITE[0], lng=SITE[1]):
    ex = Image.Exif()
    dms = lambda x: (float(int(abs(x))), float(int((abs(x) % 1) * 60)), round(((abs(x) % 1) * 60 % 1) * 60, 4))
    ex[0x8825] = {1: "N" if lat >= 0 else "S", 2: dms(lat), 3: "E" if lng >= 0 else "W", 4: dms(lng)}
    ex.get_ifd(0x8769)[0x9003] = datetime.now(timezone.utc).strftime("%Y:%m:%d %H:%M:%S")
    b = io.BytesIO(); im.convert("RGB").save(b, "JPEG", quality=90, exif=ex.tobytes()); return b.getvalue()


def up(raw, name="p.jpg", **extra):
    d = dict(tz_offset="0", note="test", photo=(io.BytesIO(raw), name)); d.update(extra)
    return post(chef, f"/chantiers/{pid}/preuves", d, f"/chantiers/{pid}", files=True).get_data(as_text=True)


def last():
    return A.connect().execute("SELECT * FROM proofs ORDER BY id DESC LIMIT 1").fetchone()


# --- Comptes et chantier en paiement suivi ---
for c, role, email in [(own, "proprio", "po@x.ci"), (chef, "chef", "ch@x.ci")]:
    post(c, "/inscription", dict(terms="1", role=role, name=email[:2].upper(), email=email, password="Bingerville-2026",
                                 phone="0700000000"), "/inscription")
data = dict(name="Maison test", address="Bingerville", lat=str(SITE[0]), lng=str(SITE[1]), radius="100",
            start_date=(datetime.now().date() - timedelta(days=20)).isoformat(), pay_mode="suivi", kind="prive")
for i, (n, a, dd) in enumerate(A.DEFAULT_STEPS):
    data[f"step_name_{i}"], data[f"step_amount_{i}"], data[f"step_days_{i}"] = n, str(a), str(dd)
r = own.post("/chantiers/nouveau", data={**data, "csrf": tok(own, "/chantiers/nouveau")})
pid = int(r.headers["Location"].rstrip("/").split("/")[-1])
code = re.search(r'class="code">(\w+)<', own.get(f"/chantiers/{pid}").get_data(as_text=True)).group(1)
post(chef, "/rejoindre", dict(code=code))

print("Verdict lisible")
base = scene(1)
h = up(jpg(base))
check("Preuve vérifiée et envoyée" in h, "photo normale acceptée")
v = A.proof_verdict(last())
check(v["level"] == "ok" and [t for _s, t, _d in v["lines"]][:3] == ["Lieu", "Date", "Originalité"],
      "verdict « Fiable » avec une ligne par contrôle : lieu, date, originalité")
page = own.get(f"/chantiers/{pid}?onglet=preuves").get_data(as_text=True)
check("verdict-lines" in page and "Fiable" in page and "Jamais envoyée" in page, "le propriétaire lit le verdict sur la carte de la preuve")

print("Doublons difficiles")
w, hgt = base.size
h = up(jpg(base.crop((0, 0, int(w * .8), int(hgt * .8))).resize((1200, 900))))
pr = last()
check(pr["ok"] == 1 and pr["suspect"] == 1 and "partie" in "".join(A.I18N.render_list(pr["warnings"])),
      "coin recadré d'une ancienne preuve : acceptée mais « à vérifier »")
check(A.proof_verdict(pr)["level"] == "doute", "verdict « À vérifier »")
h = up(jpg(scene(1).rotate(5)))
pr = last()
check(pr["ok"] == 1 and pr["suspect"] == 1, "photo d'écran prise de travers (5°) : « à vérifier »")
h = up(jpg(scene(7)))
check(last()["suspect"] == 0, "une autre vue du chantier n'est pas signalée")

print("Vidéos")
import cv2, numpy as np
vid = os.path.join(inst, "nodate.mp4")
wr = cv2.VideoWriter(vid, cv2.VideoWriter_fourcc(*"mp4v"), 10, (320, 240))
for i in range(20):
    wr.write(np.asarray(scene(30 + i // 10, (320, 240)))[:, :, ::-1].copy())
wr.release()
_which = A.MEDIA.shutil.which
A.MEDIA.shutil.which = lambda n: None                          # serveur sans ffmpeg
now_ms = str(datetime.now(timezone.utc).timestamp() * 1000)
h = up(open(vid, "rb").read(), "v.mp4", lat=str(SITE[0]), lng=str(SITE[1]), last_modified=now_ms, client_now=now_ms)
pr = last()
check(pr["kind"] == "video" and pr["thumb"] and pr["duration"], "sans ffmpeg : image d'aperçu et durée lues par OpenCV")
check(pr["feat"] is not None, "la vidéo passe donc aussi le contrôle de doublon visuel")
post(own, f"/chantiers/{pid}/reglages", {"setting": "capture", "on": "1"}, f"/chantiers/{pid}")
h = up(open(vid, "rb").read()[:-1] + b"\x00", "v2.mp4", lat=str(SITE[0]), lng=str(SITE[1]), last_modified=now_ms, client_now=now_ms)
pr = last()
check(pr["ok"] == 0 and "Vidéo importée" in "".join(A.I18N.render_list(pr["reasons"])),
      "caméra exigée : une vidéo choisie dans les fichiers est refusée")
check(A.proof_verdict(pr)["lines"][1][0] == "refus", "le refus apparaît sur la ligne « Date »")
post(own, f"/chantiers/{pid}/reglages", {"setting": "capture"}, f"/chantiers/{pid}")
A.MEDIA.shutil.which = _which

print("Analyse IA")
seen = {}
steps = A.connect().execute("SELECT name FROM steps WHERE project_id = ? ORDER BY position", (pid,)).fetchall()
first, second = A.I18N.render(steps[0]["name"], "fr"), A.I18N.render(steps[1]["name"], "fr")


def fake_ai(img, ref_img, names, current):
    seen.update(ref=ref_img.size if ref_img else None, current=current)
    return {"construction": True, "same_site": True, "step": first, "confidence": 0.9, "description": "Fouilles ouvertes."}


A.VISION.ai_enabled = lambda: True
A.VISION.analyse_photo = fake_ai
db = A.connect()
db.execute("UPDATE steps SET status = 'versement' WHERE project_id = ? AND position = 0", (pid,))
db.execute("UPDATE steps SET status = 'en_cours', started_at = ? WHERE project_id = ? AND position = 1",
           (A.now_iso(), pid))
db.commit()
up(jpg(scene(42)))
pr = last()
check(seen["current"] == second, "l'IA reçoit l'étape déclarée")
check(seen["ref"] == (320, 240), "photo de référence : la dernière preuve vérifiée (ici la vidéo), pas la toute première photo")
check(pr["ai_status"] == "ok" and "pas encore" in "".join(A.I18N.render_list(pr["ai_doubts"])) and pr["suspect"] == 1,
      "étape visible en retard sur l'étape déclarée : doute enregistré")
check(A.connect().execute("SELECT 1 FROM notifications WHERE title LIKE ? ORDER BY id DESC", ("%douteuse%",)).fetchone() is not None,
      "le propriétaire est alerté")
check(A.proof_verdict(pr)["lines"][-1][0] == "doute", "le doute apparaît sur la ligne « Analyse IA »")

print("Prédiction en paiement suivi")
start = datetime.now(timezone.utc) - timedelta(days=30)
proj = {"start_date": start.date().isoformat()}
st = [{"name": "A", "status": "versement", "planned_days": 10, "started_at": start.isoformat(),
       "declared_at": (start + timedelta(days=20)).isoformat(), "paid_at": None},
      {"name": "B", "status": "attente", "planned_days": 10, "started_at": None, "declared_at": None, "paid_at": None}]
r = PRED.predict(proj, st)
check(r and any("plus que prévu" in str(x) for x in r["reasons"]),
      "une étape validée en attente de paiement compte dans le rythme du chantier")

print(f"\nTOUS LES TESTS DES PREUVES PASSENT ({ok} vérifications)")
