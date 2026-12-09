# ChantierVrai – application Android et iPhone

Application native construite avec Expo (React Native) : un seul code pour Android et iPhone. Elle parle au serveur ChantierVrai par son API (`/api/v1`).

## Ce que fait l'application

- **Connexion** avec la double authentification, et une langue au choix (français ou anglais, celle du téléphone par défaut).
- **Mes chantiers** : avancement vérifié, retard prévu, étape à valider.
- **Chef de chantier** :
  - photos et vidéos prises par la caméra de l'application ; la galerie est inaccessible (l'application ne demande même pas l'accès aux photos) ;
  - position GPS jointe à chaque preuve ; un faux GPS signalé par Android fait refuser la preuve ;
  - **sans réseau**, la preuve est gardée sur le téléphone et part toute seule au retour du réseau (72 heures maximum) ;
  - déclaration de fin d'étape.
- **Propriétaire** : progression, argent bloqué et versé, alertes, galerie des preuves avec les motifs de refus, validation (avec paiement depuis le séquestre) ou refus d'une étape.
- **Inspecteur** : photos d'inspection contrôlées sur le terrain.
- **Conversation du chantier** (comme WhatsApp, mais rattachée au chantier) : messages, photos avec la distance au chantier,
  notes vocales (appui long sur le micro), et les décisions dans le fil : payer une demande d'achat, accepter des travaux en plus,
  aller valider une étape terminée. Les nouveaux messages arrivent toutes les 5 secondes quand l'application est ouverte.
- **Viseur façon Snapchat** : l'étape en cours est affichée, et on glisse à gauche ou à droite pour dire ce que montre la photo
  (zone du chantier, ou « Ferraillage », « Matériaux », « Problème »…). Flash et vibration au déclenchement.
- **Accueil des métiers** (inspecteur, fournisseur, télépilote) : la prochaine mission en grand avec l'itinéraire, les chiffres
  du mois, la liste « À faire » (l'inspecteur accepte ou refuse une demande sans quitter l'accueil) et « Terminé ».
- **Thèmes** Ivoire, Blanc et Nuit (Réglages → Apparence), appliqués au lancement suivant.
- **Notifications sur le téléphone** (étape à valider, preuve refusée, paiement, nouveau message…). Toucher une notification ouvre le chantier ou la conversation.
- Les fonctions plus rares (satellite, documents, matériaux, litiges, administration) s'ouvrent sur le site web.

## Prérequis

- Node.js 20 ou plus récent.
- Un compte Expo gratuit : <https://expo.dev/signup>.
- Pour publier :
  - **Google Play** : compte développeur (25 $ une fois) ;
  - **App Store** : programme Apple Developer (99 $ par an). Pas besoin de Mac : la compilation se fait dans le cloud d'Expo (EAS).

## Installation

```bash
cd mobile
npm install
npx expo install --fix       # aligne les versions des modules sur la version d'Expo (dont expo-audio et expo-image-picker)
npm install -g eas-cli
eas login
eas init                     # crée le projet Expo et renseigne extra.eas.projectId (notifications)
```

Dans `app.json`, mettez l'adresse de votre serveur dans `extra.apiUrl` (en HTTPS). Elle se change aussi depuis l'écran Réglages, pratique pour tester.

## Essayer sur un téléphone

```bash
eas build -p android --profile preview      # fichier APK à installer directement sur un Android
eas build -p ios --profile preview          # iPhone enregistrés dans votre compte Apple
```

Expo Go ne suffit pas : la caméra, les notifications et le stockage sécurisé demandent une vraie compilation, dite « development build ».

## Comptes pour les testeurs d'Apple et de Google

Sur le serveur en ligne (Shell Render) : `flask compte-revue`. La commande crée le chantier de démonstration s'il n'existe pas,
donne des mots de passe neufs aux comptes propriétaire et chef (et désactive le mot de passe public de la démonstration),
et élargit la zone du chantier de démonstration pour que les testeurs puissent prendre une photo de n'importe où.
Relancez-la après la revue pour changer les mots de passe.

## Suppression du compte

Réglages → Supprimer mon compte (mot de passe demandé). Exigée par l'App Store. Même règle que sur le site : impossible tant que
de l'argent reste au séquestre d'un chantier ou qu'un litige est en cours.

## Publier sur les stores

```bash
eas build -p android --profile production   # fichier AAB pour Google Play
eas build -p ios --profile production
eas submit -p android
eas submit -p ios
```

Les stores demandent :
- l'adresse de la politique de confidentialité : `https://votre-domaine/confidentialite` ;
- pour Google Play, le formulaire « Sécurité des données » : position précise (vérification des preuves), photos et vidéos (preuves), nom, e-mail et téléphone (compte) ; données chiffrées en transit ; suppression du compte possible depuis le site ;
- pour Apple, la même liste dans « App Privacy » ;
- un compte de démonstration pour les testeurs des stores (propriétaire et chef de chantier sur un chantier d'essai).

## Attestation de l'appareil (recommandé avant le lancement)

C'est le principal intérêt d'une application native contre la fraude : prouver que la photo vient de la vraie application, installée depuis le store, sur un téléphone non modifié. C'est branché dans `src/services/device.js` avec le module `@expo/app-integrity` (Expo, encore en version alpha).

1. Installer le module à la version prévue pour le SDK Expo du projet :
   ```bash
   npx expo install @expo/app-integrity
   ```
2. **Android (Play Integrity)** : activer l'API Play Integrity dans Google Cloud, lier l'application dans la Play Console, puis renseigner le numéro du projet Google Cloud dans `app.json` → `expo.extra.playIntegrityCloudProject`. Côté serveur : `PLAY_INTEGRITY_PACKAGE=ci.chantiervrai.app` et `PLAY_INTEGRITY_SERVICE_ACCOUNT`.
3. **iPhone (App Attest)** : activer la capacité « App Attest » sur l'identifiant `ci.chantiervrai.app` dans le compte Apple Developer. Côté serveur : `APP_ATTEST_APP_ID=<identifiant d'équipe>.ci.chantiervrai.app`, et déposer le certificat racine d'Apple dans `services/certs/Apple_App_Attestation_Root_CA.pem` (téléchargé sur <https://www.apple.com/certificateauthority/Apple_App_Attestation_Root_CA.pem>). Pour les versions installées depuis Xcode ou TestFlight interne : `APP_ATTEST_DEV=1`.

Déroulé sur iPhone : au premier envoi, l'application crée une clé dans la puce sécurisée et la fait attester par Apple ; le serveur vérifie l'attestation et garde la clé publique (`/api/v1/attestation/cle`). Ensuite chaque photo est signée avec cette clé, et le serveur vérifie la signature et le compteur (une signature rejouée est refusée).

Sans configuration, ou si le service Apple/Google ne répond pas, les preuves partent quand même et sont marquées « attestation absente » ou « non vérifiée ». Une attestation présente mais fausse fait refuser la preuve.

À vérifier sur un vrai iPhone : que le module hache bien le défi en SHA-256 avant de le signer, comme le recommande Apple (c'est ce que le serveur attend).

## Tests

```bash
npm test          # traductions, file hors ligne, et parcours complet contre un vrai serveur ChantierVrai
npm run check     # vérification de la syntaxe
```

Le parcours complet lance le serveur Python du dossier parent : il faut Python et ses dépendances installés.

## Organisation

```
App.js                    navigation, envoi automatique des preuves au retour du réseau, notifications
src/core/                 logique sans dépendance au téléphone (testée avec Node)
  apiClient.js            appels à l'API du serveur
  queue.js                file d'attente hors ligne
  i18n.js                 textes français et anglais
src/services/             session, stockage sécurisé, fichiers, position, notifications, attestation
src/screens/              écrans
app.json, eas.json        configuration Expo et compilation
```

## Limites de cette version

- Testée sur ordinateur (logique, API, rendu des écrans), pas encore sur un vrai téléphone : faites un essai complet sur un Android et un iPhone avant la publication.
- Attestation de l'appareil à brancher (voir plus haut).
- La création de compte et le mot de passe oublié ouvrent le site web.
