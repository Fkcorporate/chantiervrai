"""Copie Leaflet 1.9.4 dans static/vendor/leaflet, pour que les cartes ne dépendent plus d'unpkg.com.

Lancé au build (render.yaml). Sans réseau, il ne fait rien et les pages gardent le lien unpkg.com.
"""
import os
import sys
import urllib.request

BASE = "https://unpkg.com/leaflet@1.9.4/dist/"
FILES = ["leaflet.js", "leaflet.css", "images/layers.png", "images/layers-2x.png", "images/marker-icon.png",
         "images/marker-icon-2x.png", "images/marker-shadow.png"]
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "vendor", "leaflet")


def main():
    try:
        got = {}
        for f in FILES:
            with urllib.request.urlopen(BASE + f, timeout=20) as r:
                got[f] = r.read()
        if b"Leaflet" not in got["leaflet.js"][:400]:
            raise ValueError("leaflet.js inattendu")
    except Exception as e:     # pas de réseau : on garde le lien unpkg.com
        print("Leaflet non copié (%s) : les cartes utilisent unpkg.com." % e)
        return 0
    for f, data in got.items():
        p = os.path.join(OUT, f)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(data)
    print("Leaflet copié dans static/vendor/leaflet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
