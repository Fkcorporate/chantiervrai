"""Glossaire : les mots techniques de l'application, expliqués en une phrase simple.

Dans les pages, ui.js repère la première apparition de chaque mot dans le contenu et en fait
un mot souligné en pointillés : un toucher affiche l'explication dans une bulle.
Chaque entrée : (formes du mot en français, explication, formes en anglais, explication en anglais).
Les formes sont cherchées sans tenir compte des majuscules, en mot entier.
"""

ENTRIES = [
    (["séquestre"],
     "Compte tenu par un partenaire agréé : l'argent y est déposé avant les travaux et versé au chef "
     "seulement quand l'étape est validée.",
     ["escrow"],
     "Account held by a licensed partner: the money is deposited before the work and paid to the site "
     "manager only once the stage is approved."),
    (["paiement suivi"],
     "Vous payez vous-même (Mobile Money ou banque) ; ChantierVrai garde la trace et le bénéficiaire "
     "confirme qu'il a bien reçu.",
     ["tracked payment"],
     "You pay yourself (Mobile Money or bank); ChantierVrai keeps the record and the payee confirms receipt."),
    (["bon à payer"],
     "Document émis quand vous validez une étape : montant, bénéficiaire et numéro où payer.",
     ["payment voucher"],
     "Document issued when you approve a stage: amount, payee and the number to pay."),
    (["non-conformité", "non-conformités", "non conforme"],
     "Écart constaté par un contrôleur entre ce qui est construit et ce qui est prévu (plan, norme). "
     "À corriger avant de payer.",
     ["non-conformity", "non-conformities", "non-compliant"],
     "A gap found by an inspector between what is built and what was planned (drawings, standards). "
     "To be fixed before paying."),
    (["indice de confiance"],
     "Note sur 100 qui résume si le chantier est bien tenu : preuves régulières, contrôles faits, "
     "paiements tracés, qualité.",
     ["trust index"],
     "Score out of 100 summing up how well the site is run: regular proofs, checks done, payments traced, quality."),
    (["contrôleur habilité"],
     "Professionnel dont les qualifications ont été vérifiées par ChantierVrai : lui seul peut valider "
     "un contrôle technique obligatoire.",
     ["certified inspector"],
     "Professional whose qualifications ChantierVrai has checked: only they can sign off a mandatory technical check."),
    (["contrôle obligatoire", "contrôles obligatoires"],
     "Vérification à faire sur place avant de payer l'étape, par exemple le ferraillage avant de couler le béton.",
     ["mandatory check", "mandatory checks"],
     "On-site check required before paying the stage, for example the rebar before pouring concrete."),
    (["ferraillage"],
     "Les barres d'acier placées dans le béton. Une fois le béton coulé, on ne peut plus les voir : "
     "il faut les contrôler avant.",
     ["rebar"],
     "Steel bars placed in the concrete. Once it is poured they can no longer be seen: check them before."),
    (["enrobage"],
     "Épaisseur de béton qui recouvre l'acier. Trop faible, l'acier rouille et la structure s'affaiblit.",
     ["concrete cover"],
     "Thickness of concrete over the steel. Too thin, the steel rusts and the structure weakens."),
    (["procès-verbal de réception", "PV de réception"],
     "Document signé à la fin des travaux : vous acceptez l'ouvrage, avec ou sans réserves.",
     ["handover report"],
     "Document signed at the end of the works: you accept the building, with or without reservations."),
    (["réserves"],
     "Défauts notés à la réception, que l'entreprise doit corriger après la remise des clés.",
     ["reservations"],
     "Defects noted at handover that the contractor must fix after handing over the keys."),
    (["décompte"],
     "Calcul de ce qui est dû à l'entreprise : travaux réalisés moins ce qui a déjà été payé et les retenues.",
     ["payment statement"],
     "Calculation of what is owed to the contractor: work done minus what has been paid and any holdbacks."),
    (["avance de démarrage"],
     "Part de l'étape versée au chef avant les travaux (30 % au plus par défaut) pour acheter et payer les ouvriers. "
     "Il doit la justifier, et elle est retirée du paiement de l'étape.",
     ["start-up advance"],
     "Share of the stage paid to the site manager before the work (30 % at most by default) to buy materials and pay workers. "
     "It must be accounted for and is deducted from the stage payment."),
    (["retenue de garantie", "gardé jusqu'à la fin"],
     "Petite part de chaque paiement (souvent 5 %) gardée de côté et rendue quand tous les défauts de fin de chantier sont réparés.",
     ["retention", "held until the end"],
     "Small share of each payment (often 5 %) kept aside and returned once all end-of-works defects are fixed."),
    (["pénalités de retard"],
     "Somme retirée des paiements quand le chantier finit après la date prévue au contrat, plafonnée.",
     ["late penalties"],
     "Amount deducted from payments when the works finish after the contract date, capped."),
    (["situation de travaux", "situations de travaux"],
     "Demande de paiement d'un sous-traitant : ce qu'il a fait depuis la dernière fois et ce qu'il demande. "
     "ChantierVrai recalcule le montant avant que vous payiez.",
     ["progress statement", "progress statements"],
     "A subcontractor's payment request: what was done since last time and what is claimed. ChantierVrai recalculates it before you pay."),
    (["point d'arrêt"],
     "Moment où le chantier s'arrête pour un contrôle : par exemple, pas de béton coulé tant que le ferraillage n'est pas vérifié.",
     ["hold point"],
     "Point where the works stop for a check: for example no concrete is poured until the rebar is checked."),
    (["éprouvettes", "essai d'affaissement"],
     "Échantillons de béton testés au laboratoire, et mesure de l'eau dans le béton au coulage : ils disent si le béton est solide.",
     ["test cylinders", "slump test"],
     "Concrete samples tested in a lab, and a water check at pouring: they show whether the concrete is strong."),
    (["avenant", "avenants", "travaux en plus"],
     "Travaux ajoutés après le contrat, avec leur prix et leur délai, à accepter ou refuser.",
     ["change order", "change orders", "extra works"],
     "Works added after the contract, with price and time, to accept or refuse."),
    (["note des chantiers", "confiance moyenne"],
     "Note sur 100 : le chantier est-il bien tenu ? Photos régulières, contrôles faits, paiements tracés.",
     ["site score", "average trust"],
     "Score out of 100: is the site well run? Regular photos, checks done, payments traced."),
    (["maître d'ouvrage"],
     "La personne ou l'organisme qui fait construire et qui paie : vous, en général.",
     ["project owner"],
     "The person or body that commissions and pays for the building: usually you."),
    (["titre foncier"],
     "Le document le plus sûr pour un terrain en Côte d'Ivoire : il est inscrit au livre foncier "
     "et ne peut pas être contesté.",
     ["land title"],
     "The safest document for land in Côte d'Ivoire: registered in the land register and cannot be challenged."),
    (["ACD", "arrêté de concession définitive"],
     "Acte de l'État qui donne la pleine propriété d'un terrain, étape avant le titre foncier.",
     ["ACD", "final concession order"],
     "State act granting full ownership of a plot, the step before the land title."),
    (["attestation villageoise"],
     "Document du village qui reconnaît un droit coutumier sur le terrain. Il ne suffit pas seul : "
     "il faut faire avancer la procédure.",
     ["village certificate"],
     "Village document recognising customary rights to the land. Not enough on its own: the procedure must move forward."),
    (["bornage"],
     "Pose des bornes aux coins du terrain par un géomètre, pour fixer ses limites exactes.",
     ["boundary survey"],
     "A surveyor places markers at the corners of the plot to fix its exact limits."),
    (["taux d'endettement"],
     "Part de vos revenus mensuels qui part dans les crédits. Les banques regardent souvent un repère "
     "autour d'un tiers.",
     ["debt ratio"],
     "Share of your monthly income that goes to loans. Banks often look at a benchmark around one third."),
    (["apport"],
     "L'argent que vous mettez vous-même dans le projet, sans emprunter.",
     ["down payment"],
     "The money you put into the project yourself, without borrowing."),
    (["différé"],
     "Période au début du crédit pendant laquelle vous ne remboursez pas encore (ou seulement les intérêts).",
     ["deferral"],
     "Period at the start of the loan when you do not repay yet (or only the interest)."),
    (["trou de trésorerie"],
     "Mois où l'argent disponible ne suffit pas pour payer ce qui est prévu, même si le total finit par suffire.",
     ["cash gap"],
     "A month when the money available does not cover what is due, even if the total is enough in the end."),
    (["RCCM"],
     "Registre du commerce : le numéro qui prouve qu'une entreprise existe officiellement.",
     ["RCCM"],
     "Trade register: the number that proves a company officially exists."),
    (["DAO"],
     "Dossier d'appel d'offres : le document qui décrit un marché public et les règles pour y répondre.",
     ["DAO"],
     "Tender file: the document describing a public contract and the rules for bidding."),
]


def for_lang(lang):
    """[[formes…], explication] pour la langue demandée."""
    out = []
    for fr, fr_def, en, en_def in ENTRIES:
        out.append([en, en_def] if lang == "en" else [fr, fr_def])
    return out
