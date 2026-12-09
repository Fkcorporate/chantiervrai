"""Photogrammetrie : des photos -> une vue du dessus geolocalisee (orthophoto) et un modele 3D (GLB).

Deux usages :
  aerien : photos d'un passage de drone -> orthophoto a quelques cm par pixel, posee sur la carte, + modele 3D ;
  sol    : photos (ou video) prises en faisant le tour du chantier -> modele 3D ou l'on se deplace.

Moteur : tout service qui parle l'API NodeODM (standard de OpenDroneMap) : NodeODM ou NodeODX installe sur un
serveur (gratuit, logiciel libre), ClusterODM, ou un service en ligne compatible.
  PHOTOGRAMMETRY_URL=https://mon-noeud.exemple:3000   (sans / final)
  PHOTOGRAMMETRY_TOKEN=...                            (si le noeud demande un jeton)
Sans moteur configure : simulation. Les photos de drone sont posees a leur position GPS pour un apercu
assemble, clairement marque « apercu simule » ; aucun modele 3D n'est produit.

Lecture des resultats : orthophoto en PNG (option orthophoto-png) geolocalisee par les balises GeoTIFF de
odm_orthophoto.tif (coordonnees UTM converties ici, sans dependance) ; modele 3D en GLB (option gltf).
"""
import io
import json
import math
import os
import shutil
import tempfile
import zipfile

from . import env

STATUS = {10: "en_file", 20: "calcul", 30: "echec", 40: "termine", 50: "annule"}
# Options demandees au moteur ; seules celles qu'il connait sont envoyees (voir supported_options).
OPTIONS = {
    "aerien": {"orthophoto-png": True, "gltf": True, "auto-boundary": True},
    "sol": {"gltf": True, "skip-orthophoto": True},
}
OUTPUTS = ["odm_orthophoto/odm_orthophoto.tif", "odm_orthophoto/odm_orthophoto.png",
           "odm_texturing/odm_textured_model_geo.glb"]
UPLOAD_BATCH = 10            # photos par envoi (les vols font souvent plusieurs centaines de photos)
MIN_IMAGES = {"aerien": 5, "sol": 15}
M_PER_DEG_LAT = 110_574      # metres par degre de latitude pres de l'equateur (Abidjan : 110 580)


class EngineError(Exception):
    """Le moteur a refuse ou n'a pas repondu (message pour le journal et l'ecran)."""


def configured():
    return bool(env("PHOTOGRAMMETRY_URL"))


def _url(path):
    base = env("PHOTOGRAMMETRY_URL").rstrip("/")
    token = env("PHOTOGRAMMETRY_TOKEN")
    return f"{base}{path}" + (f"?token={token}" if token else "")


def _check(r):
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400 or (isinstance(body, dict) and body.get("error")):
        raise EngineError((body.get("error") if isinstance(body, dict) else None) or f"HTTP {r.status_code}")
    return body


def supported_options(kind):
    """Les options voulues que ce moteur connait (un moteur refuse une option inconnue)."""
    import requests
    wanted = OPTIONS[kind]
    try:
        known = {o.get("name") for o in _check(requests.get(_url("/options"), timeout=30))}
    except (EngineError, requests.RequestException):
        known = set(wanted)
    return [{"name": k, "value": v} for k, v in wanted.items() if k in known]


def submit(paths, kind, name):
    """Envoie les photos au moteur (init, envoi par lots, lancement). Retourne l'identifiant du calcul."""
    import requests
    try:
        # champs en multipart (NodeODM ne lit pas un formulaire urlencoded : les options seraient ignorees)
        fields = {"name": name[:100], "options": json.dumps(supported_options(kind)), "outputs": json.dumps(OUTPUTS)}
        body = _check(requests.post(_url("/task/new/init"), files={k: (None, v) for k, v in fields.items()}, timeout=60))
        uuid = body["uuid"]
        for i in range(0, len(paths), UPLOAD_BATCH):
            handles = [open(p, "rb") for p in paths[i:i + UPLOAD_BATCH]]
            try:
                files = [("images", (os.path.basename(p), h, "image/jpeg")) for p, h in zip(paths[i:i + UPLOAD_BATCH], handles)]
                _check(requests.post(_url(f"/task/new/upload/{uuid}"), files=files, timeout=600))
            finally:
                for h in handles:
                    h.close()
        _check(requests.post(_url(f"/task/new/commit/{uuid}"), timeout=60))
        return uuid
    except requests.RequestException as e:
        raise EngineError(f"moteur injoignable ({e.__class__.__name__})")


def info(uuid):
    """Etat du calcul : dict(status, progress, error)."""
    import requests
    try:
        body = _check(requests.get(_url(f"/task/{uuid}/info"), timeout=30))
    except requests.RequestException as e:
        raise EngineError(f"moteur injoignable ({e.__class__.__name__})")
    st = body.get("status") or {}
    code = st.get("code") if isinstance(st, dict) else st
    return {"status": STATUS.get(code, "calcul"), "progress": round(float(body.get("progress") or 0)),
            "error": (st.get("errorMessage") if isinstance(st, dict) else None) or ""}


def download(uuid, dest):
    import requests
    try:
        with requests.get(_url(f"/task/{uuid}/download/all.zip"), stream=True, timeout=600) as r:
            if r.status_code >= 400:
                raise EngineError(f"telechargement refuse (HTTP {r.status_code})")
            with open(dest, "wb") as fh:
                for chunk in r.iter_content(1 << 20):
                    fh.write(chunk)
    except requests.RequestException as e:
        raise EngineError(f"telechargement impossible ({e.__class__.__name__})")
    return dest


# --------------------------------------------------------------------------
# Lecture des resultats
# --------------------------------------------------------------------------
def extract(zip_path, out_dir):
    """Resultats d'un calcul : dict(ortho=chemin PNG ou None, bounds=(sud, ouest, nord, est) ou None, glb=chemin ou None)."""
    out = {"ortho": None, "bounds": None, "glb": None}
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        pick = lambda suffix: next((n for n in names if n.endswith(suffix)), None)
        tif = pick("odm_orthophoto/odm_orthophoto.tif") or pick("orthophoto.tif")
        png = pick("odm_orthophoto/odm_orthophoto.png") or pick("orthophoto.png")
        glb = pick("odm_textured_model_geo.glb") or next((n for n in names if n.lower().endswith(".glb")), None)
        tmp = tempfile.mkdtemp(prefix="odm_")
        try:
            if tif:
                tif_path = z.extract(tif, tmp)
                out["bounds"] = geotiff_bounds(tif_path)
                if not png:
                    out["ortho"] = os.path.join(out_dir, "ortho_from_tif.png")
                    geotiff_to_png(tif_path, out["ortho"])
            if png:
                out["ortho"] = os.path.join(out_dir, "ortho.png")
                with z.open(png) as src, open(out["ortho"], "wb") as dst:
                    shutil.copyfileobj(src, dst)
            if glb:
                out["glb"] = os.path.join(out_dir, "model.glb")
                with z.open(glb) as src, open(out["glb"], "wb") as dst:
                    shutil.copyfileobj(src, dst)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return out


def _geokeys(tag_value):
    """GeoKeyDirectory -> {cle: valeur} (valeurs courtes seulement, ce qui suffit pour l'EPSG)."""
    v = list(tag_value)
    keys = {}
    for k in range(4, 4 + 4 * v[3], 4):
        key, loc, _count, val = v[k:k + 4]
        if loc == 0:
            keys[key] = val
    return keys


def geotiff_georef(path):
    """(epsg, x0, y0, taille du pixel x, taille du pixel y, largeur, hauteur) d'un GeoTIFF nord en haut."""
    import tifffile
    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        tags = {t.name: t.value for t in page.tags.values()}
        scale = tags.get("ModelPixelScaleTag")
        tie = tags.get("ModelTiepointTag")
        keys = _geokeys(tags.get("GeoKeyDirectoryTag") or (1, 1, 0, 0))
        w, h = page.imagewidth, page.imagelength
    if not scale or not tie:
        raise ValueError("GeoTIFF sans georeferencement")
    epsg = keys.get(3072) or keys.get(2048) or 4326
    i, j, _k, x, y, _z = tie[:6]
    sx, sy = scale[0], scale[1]
    return epsg, x - i * sx, y + j * sy, sx, sy, w, h


def geotiff_bounds(path):
    """(sud, ouest, nord, est) en degres WGS84."""
    epsg, x0, y0, sx, sy, w, h = geotiff_georef(path)
    corners = [(x0, y0), (x0 + w * sx, y0), (x0, y0 - h * sy), (x0 + w * sx, y0 - h * sy)]
    pts = [to_latlng(epsg, x, y) for x, y in corners]
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def to_latlng(epsg, x, y):
    epsg = int(epsg)
    if epsg == 4326:
        return y, x
    if 32601 <= epsg <= 32660:
        return utm_to_latlng(x, y, epsg - 32600, True)
    if 32701 <= epsg <= 32760:
        return utm_to_latlng(x, y, epsg - 32700, False)
    raise ValueError(f"systeme de coordonnees non pris en charge : EPSG {epsg}")


_A, _F, _K0 = 6378137.0, 1 / 298.257223563, 0.9996
_E2 = _F * (2 - _F)
_EP2 = _E2 / (1 - _E2)


def utm_to_latlng(easting, northing, zone, north=True):
    """UTM (WGS84) -> (latitude, longitude) en degres. Formules de Snyder (USGS), precision au centimetre."""
    x = easting - 500000.0
    y = northing if north else northing - 10000000.0
    m = y / _K0
    mu = m / (_A * (1 - _E2 / 4 - 3 * _E2 ** 2 / 64 - 5 * _E2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - _E2)) / (1 + math.sqrt(1 - _E2))
    phi1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu) + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
            + (151 * e1 ** 3 / 96) * math.sin(6 * mu) + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    n1 = _A / math.sqrt(1 - _E2 * math.sin(phi1) ** 2)
    t1 = math.tan(phi1) ** 2
    c1 = _EP2 * math.cos(phi1) ** 2
    r1 = _A * (1 - _E2) / (1 - _E2 * math.sin(phi1) ** 2) ** 1.5
    d = x / (n1 * _K0)
    lat = phi1 - (n1 * math.tan(phi1) / r1) * (d ** 2 / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 ** 2 - 9 * _EP2) * d ** 4 / 24
                                               + (61 + 90 * t1 + 298 * c1 + 45 * t1 ** 2 - 252 * _EP2 - 3 * c1 ** 2) * d ** 6 / 720)
    lng = (d - (1 + 2 * t1 + c1) * d ** 3 / 6 + (5 - 2 * c1 + 28 * t1 - 3 * c1 ** 2 + 8 * _EP2 + 24 * t1 ** 2) * d ** 5 / 120) / math.cos(phi1)
    return math.degrees(lat), (zone - 1) * 6 - 180 + 3 + math.degrees(lng)


def latlng_to_utm(lat, lng, zone=None):
    """(latitude, longitude) -> (easting, northing, zone, nord). Sert aux tests et aux recadrages."""
    zone = zone or int((lng + 180) // 6) + 1
    phi, lam0 = math.radians(lat), math.radians((zone - 1) * 6 - 180 + 3)
    n = _A / math.sqrt(1 - _E2 * math.sin(phi) ** 2)
    t, c = math.tan(phi) ** 2, _EP2 * math.cos(phi) ** 2
    a = math.cos(phi) * (math.radians(lng) - lam0)
    m = _A * ((1 - _E2 / 4 - 3 * _E2 ** 2 / 64 - 5 * _E2 ** 3 / 256) * phi - (3 * _E2 / 8 + 3 * _E2 ** 2 / 32 + 45 * _E2 ** 3 / 1024) * math.sin(2 * phi)
              + (15 * _E2 ** 2 / 256 + 45 * _E2 ** 3 / 1024) * math.sin(4 * phi) - (35 * _E2 ** 3 / 3072) * math.sin(6 * phi))
    e = _K0 * n * (a + (1 - t + c) * a ** 3 / 6 + (5 - 18 * t + t ** 2 + 72 * c - 58 * _EP2) * a ** 5 / 120) + 500000.0
    nn = _K0 * (m + n * math.tan(phi) * (a ** 2 / 2 + (5 - t + 9 * c + 4 * c ** 2) * a ** 4 / 24
                                         + (61 - 58 * t + t ** 2 + 600 * c - 330 * _EP2) * a ** 6 / 720))
    return e, (nn if lat >= 0 else nn + 10000000.0), zone, lat >= 0


def read_raster(path, max_pixels=400_000_000):
    """Image d'un GeoTIFF (ou JPEG/PNG) en RVB 8 bits, PIL. Les images 16 bits sont etirees (2-98 %)."""
    import numpy as np
    from PIL import Image
    if path.lower().endswith((".tif", ".tiff")):
        import tifffile
        arr = tifffile.imread(path)
        if arr.ndim == 3 and arr.shape[0] in (3, 4) and arr.shape[-1] not in (3, 4):
            arr = np.moveaxis(arr, 0, -1)                       # bandes en premier -> en dernier
        if arr.ndim == 2:
            arr = np.stack([arr] * 3, axis=-1)
        arr = arr[..., :3]
        if arr.dtype != np.uint8:
            lo, hi = np.percentile(arr[arr > 0] if (arr > 0).any() else arr, (2, 98))
            arr = np.clip((arr.astype(np.float32) - lo) / max(hi - lo, 1) * 255, 0, 255).astype(np.uint8)
        return Image.fromarray(arr)
    Image.MAX_IMAGE_PIXELS = max_pixels
    with Image.open(path) as im:
        return im.convert("RGB")


def geotiff_to_png(tif_path, png_path):
    read_raster(tif_path).save(png_path, "PNG")


def crop_latlng(img, bounds, south, west, north, east, max_side=1024):
    """Morceau d'une image (sud, ouest, nord, est) -> image PIL, ou None si hors de l'image.
    Sur quelques kilometres, la projection est assimilee a un rectangle en degres (ecart negligeable)."""
    s0, w0, n0, e0 = bounds
    W, H = img.size
    fx = lambda lng: (lng - w0) / (e0 - w0) * W
    fy = lambda lat: (n0 - lat) / (n0 - s0) * H
    x1, x2 = max(0, fx(west)), min(W, fx(east))
    y1, y2 = max(0, fy(north)), min(H, fy(south))
    if x2 - x1 < 8 or y2 - y1 < 8:
        return None
    part = img.crop((int(x1), int(y1), int(x2), int(y2)))
    part.thumbnail((max_side, max_side))
    return part


# --------------------------------------------------------------------------
# Simulation (sans moteur)
# --------------------------------------------------------------------------
def simulate_mosaic(points, out_path, footprint_m=40, side=1400):
    """Apercu assemble : chaque photo posee a sa position GPS. points = [(chemin, lat, lng)].
    Retourne (sud, ouest, nord, est). Ce n'est pas une orthophoto : l'ecran le dit."""
    from PIL import Image, ImageDraw
    lats = [p[1] for p in points]
    lngs = [p[2] for p in points]
    mlat = sum(lats) / len(lats)
    m_per_deg_lng = 111320 * math.cos(math.radians(mlat))
    pad_lat, pad_lng = footprint_m / M_PER_DEG_LAT, footprint_m / m_per_deg_lng
    s, n = min(lats) - pad_lat, max(lats) + pad_lat
    w, e = min(lngs) - pad_lng, max(lngs) + pad_lng
    span_x, span_y = (e - w) * m_per_deg_lng, (n - s) * M_PER_DEG_LAT
    scale = side / max(span_x, span_y)
    W, H = max(64, int(span_x * scale)), max(64, int(span_y * scale))
    canvas = Image.new("RGB", (W, H), (231, 228, 220))
    tile = max(24, int(footprint_m * scale))
    for path, lat, lng in points:
        try:
            with Image.open(path) as im:
                t = im.convert("RGB")
                t.thumbnail((tile, tile))
        except Exception:
            continue
        cx, cy = (lng - w) * m_per_deg_lng * scale, (n - lat) * M_PER_DEG_LAT * scale
        canvas.paste(t, (int(cx - t.width / 2), int(cy - t.height / 2)))
    d = ImageDraw.Draw(canvas)
    # Petite mention discrète : c'est un assemblage des photos, pas une vue calculée.
    d.rectangle([6, 6, 128, 24], fill=(14, 90, 58))
    d.text((12, 10), "Apercu assemble", fill=(255, 255, 255))
    canvas.save(out_path, "PNG")
    return (s, w, n, e)


def video_frames(path, out_dir, every_s=0.6, max_frames=180):
    """Images extraites d'une video (OpenCV), une toutes les every_s secondes. Retourne les chemins."""
    import cv2
    cap = cv2.VideoCapture(path)
    out = []
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 25
        step = max(1, int(round(fps * every_s)))
        i = 0
        while len(out) < max_frames:
            ok, frame = cap.read()
            if not ok:
                break
            if i % step == 0:
                p = os.path.join(out_dir, f"frame_{len(out):04d}.jpg")
                cv2.imwrite(p, frame, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
                out.append(p)
            i += 1
    finally:
        cap.release()
    return out


def is_glb(path):
    with open(path, "rb") as fh:
        return fh.read(4) == b"glTF"


def zip_bytes(files):
    """Petit utilitaire de test : {nom: octets} -> zip en memoire."""
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return b.getvalue()
