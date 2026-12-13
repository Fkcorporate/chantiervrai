"""Premier lancement guidé : trois écrans, une seule fois, selon le profil. Passable à tout moment.

Un module à part, branché sur l'application par init(module) à la fin de app.py (comme qualite.py).
La visite s'affiche sur l'accueil tant que users.tour_done vaut 0 ; « Passer » ou « C'est parti » l'éteint.
"""
from flask import g, jsonify, redirect, request, url_for

from services.i18n import L, _

M = None

MIGRATIONS = {"users": [("tour_done", "INTEGER NOT NULL DEFAULT 0")]}

# Trois écrans par profil : icône, titre, texte. Une idée par écran, des mots de tous les jours.
SLIDES = {
    "proprio": [
        ("cam", L("Votre chantier en photos"),
         L("Le chef envoie des photos depuis le terrain. ChantierVrai vérifie qu'elles sont prises sur votre parcelle, le jour même, et jamais deux fois.")),
        ("check", L("Vous décidez, puis vous payez"),
         L("Quand une étape est finie, vous voyez ses photos et ce qui a été vérifié. Un geste pour valider : rien n'est payé sans votre accord.")),
        ("bell", L("Une seule chose à regarder"),
         L("En haut de l'accueil : ce que vous devez faire maintenant. S'il n'y a rien, le chantier avance et vous serez prévenu.")),
    ],
    "chef": [
        ("cam", L("Une photo, c'est une preuve"),
         L("Prenez vos photos dans l'application : le lieu et l'heure sont vérifiés tout seuls. Le propriétaire les voit tout de suite.")),
        ("steps", L("Le journal en 30 secondes"),
         L("Chaque soir : combien d'ouvriers, le temps qu'il a fait, ce qui a été fait. Vous pouvez aussi le dicter.")),
        ("wallet", L("L'argent, simplement"),
         L("Une avance pour démarrer l'étape, l'argent des achats sur demande, et le reste quand l'étape est validée.")),
    ],
    "pro": [
        ("grid", L("Vos chantiers au même endroit"),
         L("Chaque chantier où vous travaillez, avec ce qui vous concerne : vos lots, vos photos, vos paiements.")),
        ("bill", L("Demandez à être payé"),
         L("Déposez votre demande de paiement avec votre facture. ChantierVrai calcule le montant et le transmet à qui décide.")),
        ("bell", L("Vous êtes prévenu"),
         L("Validation, paiement ou refus : vous recevez une alerte, avec la raison s'il y en a une.")),
    ],
}


def tour_slides():
    """Les écrans à montrer à la personne connectée, ou None (déjà vue, autre page, autre profil)."""
    me = M.current_user()
    if not me or request.endpoint != "home" or request.args.get("visite") == "non":
        return None
    keys = me.keys()
    if "tour_done" in keys and me["tour_done"]:
        return None
    slides = SLIDES.get(me["role"])
    if not slides:
        return None
    return [{"ic": ic, "title": M.I18N.render(t), "text": M.I18N.render(x)} for ic, t, x in slides]


def tour_done():
    me = M.current_user()
    if me:
        db = M.get_db()
        db.execute("UPDATE users SET tour_done = 1 WHERE id = ?", (me["id"],))
        db.commit()
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True)
    return redirect(url_for("home"))


def init(module):
    global M
    M = module
    for t, cols in MIGRATIONS.items():
        M.MIGRATIONS.setdefault(t, []).extend(cols)
    M.app.add_url_rule("/compte/visite-vue", "tour_done", M.login_required(tour_done), methods=["POST"])
    M.app.jinja_env.globals.update(tour_slides=tour_slides)
