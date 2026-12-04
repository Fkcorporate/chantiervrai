# Faire partir les e-mails de ChantierVrai (avec contact@egalyx.com)

Sans configuration, l'application fonctionne mais n'envoie rien : chaque e-mail est noté « simulé » dans
Administration → E-mails. Voici comment les faire partir pour de vrai.

## Pourquoi Brevo et pas le serveur de messagerie d'Egalyx

Depuis septembre 2025, Render bloque l'envoi d'e-mails « classique » (ports SMTP 25, 465 et 587) sur les
services gratuits. Brevo envoie par une adresse web (API), qui passe partout. L'offre gratuite couvre 300 e-mails
par jour, ce qui suffit largement pour démarrer.

Si ChantierVrai passe sur une offre Render payante, le serveur SMTP de votre messagerie Egalyx marche aussi
(variables `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`).

## Étapes (15 minutes)

1. Créez un compte gratuit sur brevo.com.
2. Ajoutez l'expéditeur **contact@egalyx.com** (menu Expéditeurs, domaines et IP dédiées → Expéditeurs) et
   validez-le avec le code reçu dans cette boîte.
3. Recommandé pour ne pas tomber dans les indésirables : authentifiez le domaine **egalyx.com** dans Brevo
   (même menu, onglet Domaines). Brevo affiche 2 ou 3 enregistrements DNS à copier chez l'hébergeur du domaine.
4. Créez une clé d'API (menu SMTP et API → Clés API → Générer une nouvelle clé).
5. Sur Render, service ChantierVrai → **Environment**, ajoutez :

| Variable | Valeur |
|---|---|
| `BREVO_API_KEY` | la clé copiée à l'étape 4 |
| `PUBLIC_URL` | `https://chantiervrai.onrender.com` (adresse des liens dans les e-mails) |

   Facultatif : `MAIL_FROM_NAME` (nom affiché, « ChantierVrai » par défaut), `MAIL_REPLY_TO` (adresse de réponse).
6. Enregistrez (Render redémarre), puis Administration → **E-mails** → « Envoyer le test ».

## Changer d'adresse plus tard

Quand ChantierVrai aura sa propre adresse (par ex. bonjour@chantiervrai.ci), validez-la dans Brevo et ajoutez
la variable `MAIL_FROM` sur Render. Rien d'autre à modifier.

## Ce qui part par e-mail

- Bienvenue à la création du compte, avec le lien de confirmation d'adresse (renvoyable depuis Mon compte).
- Invitations : entreprise, sous-traitant d'un lot, intervenant d'un chantier (architecte, comptable…).
  La personne sans compte le crée depuis l'e-mail ; l'invitation s'applique toute seule.
- Alertes de sécurité : mot de passe changé, double authentification activée ou coupée, connexion Microsoft/Google reliée.
- Mot de passe oublié.
- Notifications importantes : étape à valider, paiement, lot terminé, accident ou fait grave sur le chantier,
  personne qui rejoint l'entreprise… (chacun règle ses alertes dans Mon compte).

## Connexion avec Microsoft 365 ou Google Workspace (facultatif)

Pour un client grand compte qui le demande :

- Microsoft : créez une application dans Microsoft Entra (portail Azure), adresse de retour
  `https://chantiervrai.onrender.com/connexion/sso/microsoft/retour`, puis ajoutez `MICROSOFT_CLIENT_ID`,
  `MICROSOFT_CLIENT_SECRET` (et `MICROSOFT_TENANT` pour limiter à une seule entreprise).
- Google : créez un identifiant OAuth dans Google Cloud, adresse de retour
  `https://chantiervrai.onrender.com/connexion/sso/google/retour`, puis `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`.

Le bouton « Continuer avec Microsoft / Google » apparaît alors sur la page de connexion.
