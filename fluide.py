"""Fluidité : pages du chef gardées sans réseau, Leaflet servi par Fondarox quand il est installé, barre de chargement.

- Leaflet : `python tools/vendor_leaflet.py` (lancé au build sur Render) copie Leaflet 1.9.4 dans static/vendor/leaflet.
  S'il manque, les pages reprennent le lien unpkg.com comme avant : rien ne casse.
- Pages gardées : pour un chef connecté, l'accueil, la page du chantier, les étapes, le journal et le stock sont gardés
  par l'application (en-tête X-CV-Offline). Sans réseau, la dernière version vue s'ouvre, avec un bandeau qui le dit.
"""
import os
import re

M = None
LEAFLET_CDN = "https://unpkg.com/leaflet@1.9.4/dist/"
KEEP = re.compile(r"^/(?:|chantiers/\d+|chantiers/\d+/etapes/\d+|chantiers/\d+/journal|chantiers/\d+/stock|chantiers/\d+/photos)$")


def _local(name):
    return os.path.exists(os.path.join(M.app.static_folder, "vendor", "leaflet", name))


def leaflet_js():
    return M.asset("vendor/leaflet/leaflet.js") if _local("leaflet.js") else LEAFLET_CDN + "leaflet.js"


def leaflet_css():
    return M.asset("vendor/leaflet/leaflet.css") if _local("leaflet.css") else LEAFLET_CDN + "leaflet.css"


def _keep(resp):
    from flask import request
    try:
        if (request.method == "GET" and resp.status_code == 200 and resp.mimetype == "text/html"
                and "X-CV-Offline" not in resp.headers and KEEP.match(request.path)
                and not request.args.get("onglet")):
            me = M.current_user()
            if me and me["role"] == "chef":
                resp.headers["X-CV-Offline"] = "1"
    except Exception:      # jamais de page cassée pour un en-tête
        pass
    return resp


def init(module):
    global M
    M = module
    M.app.jinja_env.globals.update(leaflet_js=leaflet_js, leaflet_css=leaflet_css)
    M.app.after_request(_keep)
