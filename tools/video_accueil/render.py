"""Refait la vidéo d'ouverture de la page d'accueil avec le moteur 3D de Fondarox (static/maison3d.js).
Usage : python3 tools/video_accueil/render.py [d|p]   (d = ordinateur 1920x1080, p = téléphone 720x1280)
Besoin : playwright + Chrome, ffmpeg. Écrit static/produit/accueil.mp4 ou accueil-mobile.mp4."""
import os, subprocess, sys
from playwright.sync_api import sync_playwright
HERE = os.path.dirname(os.path.abspath(__file__)); STATIC = os.path.join(HERE, "..", "..", "static", "produit")
portrait = (sys.argv[1:] or ["d"])[0] == "p"
W, H = (720, 1280) if portrait else (1920, 1080)
FPS, DUR = 30, 20
out = os.path.join(STATIC, "accueil-mobile" if portrait else "accueil")
with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox", "--allow-file-access-from-files"])
    p = b.new_page(viewport={"width": W, "height": H})
    p.goto("file://" + os.path.join(HERE, "film.html") + ("?p=1" if portrait else "")); p.wait_for_timeout(600)
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-",
                           "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an",
                           out + ".tmp.mp4"], stdin=subprocess.PIPE)
    for i in range(FPS * DUR):
        p.evaluate(f"frameAt({i / FPS})")
        ff.stdin.write(p.screenshot(type="jpeg", quality=92))
    ff.stdin.close()
    if ff.wait() == 0:
        os.replace(out + ".tmp.mp4", out + ".mp4")
        p.evaluate(f"frameAt({DUR - 0.8})"); p.screenshot(path=out.replace("accueil", "accueil-poster") + ".jpg", type="jpeg", quality=82)
    b.close()
