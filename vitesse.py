"""Fluidité sur un téléphone lent : pages et fichiers compressés, fichiers versionnés gardés un an par le téléphone.

- gzip pour le HTML, le CSS, le JavaScript, le JSON et le SVG (le CSS passe de ~530 Ko à ~70 Ko) ;
  la version compressée des fichiers statiques est gardée en mémoire (un calcul par fichier et par version).
- un fichier appelé avec sa version (?v=…, fonction asset) ne change jamais : « immutable », un an.
  Le téléphone ne redemande plus rien au serveur pour ses styles et scripts d'une page à l'autre.
"""
import gzip
import os

from flask import request

M = None
TYPES = ("text/html", "text/css", "text/javascript", "application/javascript", "application/json", "image/svg+xml",
         "text/plain", "application/manifest+json")
MIN = 1024
_static = {}


def _compressible(resp):
    ct = (resp.mimetype or "").lower()
    return ct in TYPES or ct.startswith("text/")


def after(resp):
    try:
        if request.endpoint == "static" and resp.status_code in (200, 304):
            fn = (request.view_args or {}).get("filename", "")
            if request.args.get("v"):
                resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            elif fn.startswith(("fonts/", "icons/", "img/")):
                resp.headers["Cache-Control"] = "public, max-age=2592000"       # polices et icônes : un mois
        if (resp.status_code != 200 or "gzip" not in request.headers.get("Accept-Encoding", "").lower()
                or resp.headers.get("Content-Encoding") or request.headers.get("Range") or not _compressible(resp)
                or resp.is_streamed and request.endpoint != "static"):
            return resp
        if request.endpoint == "static":
            path = os.path.join(M.app.static_folder, request.view_args.get("filename", ""))
            try:
                key = (path, os.path.getmtime(path))
            except OSError:
                return resp
            body = _static.get(key)
            if body is None:
                with open(path, "rb") as fh:
                    raw = fh.read()
                if len(raw) < MIN:
                    return resp
                body = gzip.compress(raw, 6)
                if len(_static) > 400:
                    _static.clear()
                _static[key] = body
            resp.direct_passthrough = False
            resp.set_data(body)
        else:
            raw = resp.get_data()
            if len(raw) < MIN:
                return resp
            resp.set_data(gzip.compress(raw, 5))
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers["Content-Length"] = str(len(resp.get_data()))
        vary = resp.headers.get("Vary")
        resp.headers["Vary"] = (vary + ", Accept-Encoding") if vary and "accept-encoding" not in vary.lower() else (vary or "Accept-Encoding")
    except Exception:          # la compression n'empêche jamais une page de s'afficher
        M.app.logger.exception("compression")
    return resp


def init(module):
    global M
    M = module
    M.app.after_request(after)
