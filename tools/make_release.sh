#!/bin/sh
# Fabrique la livraison : manifeste des fichiers (contrôlé par le serveur au démarrage), puis le zip complet.
set -e
cd "$(dirname "$0")/.."
python3 - <<'PY'
import json, subprocess, datetime, deploy_check as D
files = [f for f in subprocess.check_output(["git", "ls-files"], text=True).split("\n") if f]
v = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
json.dump({"version": v, "files": D.build(files)}, open(D.NAME, "w"), indent=0, sort_keys=True)
print("manifeste", v, len(files))
PY
