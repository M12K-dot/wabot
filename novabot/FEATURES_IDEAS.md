# NOVA — Catalogue d'idées de fonctionnalités à ajouter

> Bot WhatsApp 100 % local : clone de style via **Ollama** (repli **Groq**), bridge **whatsmeow** (REST `localhost:8080`), panneau web (`panel.py`), stockage JSON + lecture seule de la base `messages.db`.
> **État actuel : ~231 commandes.** Ce document ne liste QUE des fonctionnalités **nouvelles** (rien de déjà implémenté).

### Légende des tags de faisabilité
- **[LOCAL]** : réalisable avec ce qui est déjà en place (stdlib, Ollama, bridge, JSON/SQLite). Aucun ajout externe.
- **[OUTIL requis: …]** : besoin d'un binaire/lib local (ex. `ffmpeg`, `ImageMagick`, `yt-dlp`, `qrencode`, `tesseract`, un modèle Ollama précis).
- **[API/clé]** : besoin d'un service externe + clé (optionnel, dégrade proprement si absent).
- **[ENDPOINT bridge requis]** : nécessite un nouvel endpoint à ajouter côté bridge whatsmeow (Go).

Chaque idée : description · tag · **Priorité** (Haute / Moyenne / Basse) · **Impact attendu**.

---

## ⭐ TOP 10 QUICK WINS (fort impact · faible effort · 100 % local)

| # | Idée | Tag | Pourquoi c'est un quick win |
|---|------|-----|------------------------------|
| 1 | **`.ask`/persona avec mémoire persistante par contact** (résumé « ce que je sais de X » auto-mis à jour en JSON, réinjecté dans le prompt) | [LOCAL] | Rend le clone nettement plus crédible ; réutilise `notes` déjà présent et `gen_reply_for`. Effort = un fichier `memory.json` + un appel de synthèse. |
| 2 | **Quiet hours intelligentes / anti-nuit** par contact (ne répond pas 23h-7h mais met en file et répond au réveil) | [LOCAL] | Évite les réponses à 3h du matin qui trahissent un bot. `within_active_hours` existe déjà, à passer par-contact + file d'attente. |
| 3 | **Commande `.resumechat` / digest quotidien** d'un groupe ou DM (« voici ce que tu as raté ») | [LOCAL] | `sum` existe mais ponctuel ; un digest programmé via `reminders` + Ollama a une valeur énorme pour les groupes actifs. |
| 4 | **Détecteur de langue → réponse dans la langue de l'interlocuteur** (FR/EN/pidgin) dans le persona | [LOCAL] | `langue` existe déjà comme commande ; l'injecter dans `_build_system` est trivial et évite les réponses FR à un msg EN. |
| 5 | **`.note` / bloc-notes personnel** (sauver/lister/chercher des notes rapides en JSON, cherchables) | [LOCAL] | `task`/`save` existent mais limités ; un vrai carnet cherchable est très demandé et 100 % stdlib. |
| 6 | **Auto-réponse « occupé » contextuelle** générée par l'IA (au lieu du message AFK fixe) | [LOCAL] | Réutilise AFK + Ollama ; réponse variée = beaucoup moins détectable qu'un texte figé. |
| 7 | **Carte de visite / `.vcard`** : générer et envoyer un contact vCard à partir d'un numéro | [LOCAL] | Format `.vcf` = texte pur, envoyable via `/api/send` media. Zéro dépendance. |
| 8 | **`.sondagerapide` local avec agrégation** (compte les réponses texte « 1/2/3 » dans un JSON et affiche le total) | [LOCAL] | Complète le `poll` natif WhatsApp par un sondage persistant piloté par le bot, utile en groupe. |
| 9 | **Export conversation en `.txt`/`.md`** (archiver un DM/groupe en fichier et se l'envoyer) | [LOCAL] | Lecture seule `messages.db` déjà maîtrisée ; un dump formaté + `send_media`. Très utile, très simple. |
| 10 | **Statistiques enrichies dans le panneau** (graphe messages/jour, top contacts, heures d'activité) | [LOCAL] | `stats.json` + `messages.db` contiennent déjà la donnée ; un petit canvas/SVG dans `panel.py`. Gros effet « waouh ». |

---

## 1. Intelligence / Clone IA

| Idée | Tag | Prio | Impact |
|------|-----|------|--------|
| Mémoire longue par contact (faits appris, résumés roulants réinjectés) | [LOCAL] | Haute | Clone bien plus crédible et cohérent dans le temps |
| Détection de langue → réponse dans la même langue (FR/EN/pidgin camerounais) | [LOCAL] | Haute | Évite le décalage FR/EN qui trahit le bot |
| Auto-réponse « occupé »/AFK générée par IA (variée) au lieu du texte fixe | [LOCAL] | Haute | Beaucoup moins détectable |
| Mode « brouillon » : le bot propose une réponse, l'owner valide d'un emoji avant envoi | [LOCAL] + [ENDPOINT bridge requis: lire réactions] | Haute | Sécurité : garde l'humain dans la boucle sur les contacts sensibles |
| Calibrage automatique de longueur/ton selon l'heure et l'historique du contact | [LOCAL] | Moyenne | Réponses plus naturelles |
| Résumé / digest programmé d'un groupe (« ce que tu as raté ») | [LOCAL] | Haute | Valeur forte pour groupes actifs |
| Analyse d'intention (question / demande d'argent / rdv / spam) avant de répondre | [LOCAL] | Moyenne | Route mieux vers persona / skip / alerte owner |
| Détection d'urgence (mots-clés + IA) → notifie l'owner en priorité | [LOCAL] | Haute | Évite de rater un message important derrière le bot |
| Multi-modèles : bascule auto Ollama→Groq selon charge/latence, fallback transparent | [LOCAL] | Moyenne | Fiabilité ; la plomberie Groq existe déjà |
| Few-shot dynamique : sélectionner les meilleurs exemples de style par similarité | [LOCAL] | Moyenne | Clone plus fidèle sans ré-entraînement |
| Correcteur anti-hallucination : vérifie que la réponse ne contient pas de fait inventé | [LOCAL] | Moyenne | Renforce le garde-fou `skip_uncertain` existant |
| RAG local sur `messages.db` : répondre en citant d'anciennes conversations | [OUTIL requis: embeddings Ollama + sqlite-vec ou numpy] | Moyenne | « Tu te souviens quand… » → réponses ancrées |
| Analyse de personnalité d'un contact (ton, sujets, fréquence) sur demande | [LOCAL] | Basse | Gadget utile, insight social |
| OCR : lire le texte d'une image reçue et répondre dessus | [OUTIL requis: tesseract] | Moyenne | Factures, captures, affiches → réponses pertinentes |
| Transcription des notes vocales reçues (speech-to-text) | [OUTIL requis: whisper.cpp / faster-whisper] | Haute | Énorme en Afrique où le vocal domine ; lit les vocaux à ta place |
| Réponse vocale clonée (TTS avec voix proche de l'owner) | [OUTIL requis: Piper/Coqui ; voicestudio] | Moyenne | Immersion ; complète le `tts` SAPI existant |

## 2. Commerce & Paiement Mobile Money (contexte 237)

| Idée | Tag | Prio | Impact |
|------|-----|------|--------|
| Catalogue produits (`.produit add/list`) stocké en JSON, envoi fiche + photo | [LOCAL] | Haute | Transforme NOVA en vendeur WhatsApp ; marché réel |
| Générateur de facture / reçu PDF (client, articles, total) | [OUTIL requis: ImageMagick ou reportlab] | Haute | Pro ; très demandé par les commerçants |
| Panier & commande conversationnelle (le client commande en langage naturel) | [LOCAL] | Haute | Automatise la vente de bout en bout |
| Instructions de paiement MTN MoMo / Orange Money (numéro marchand + montant) | [LOCAL] | Haute | Cœur du commerce local ; simple texte formaté |
| Lien/USSD de paiement + code QR MoMo à envoyer au client | [OUTIL requis: qrencode] ou [API/clé: MoMo/OM Collection] | Haute | Encaissement direct dans le chat |
| Suivi de paiement : marquer « payé/en attente » par commande (JSON) | [LOCAL] | Moyenne | Comptabilité de base sans outil tiers |
| Confirmation de paiement par capture : l'owner valide, reçu auto-envoyé | [LOCAL] | Moyenne | Flux marchand complet |
| Relance automatique des paniers/commandes non payés | [LOCAL] | Moyenne | Récupère du chiffre d'affaires |
| Convertisseur de devises XAF/USD/EUR intégré au flux de vente | [API/clé] (fallback taux manuel [LOCAL]) | Basse | `convert` existe ; version orientée prix produits |
| Mini-boutique web dans le panneau (gestion catalogue/commandes) | [LOCAL] | Moyenne | Interface de gestion sans ligne de commande |

## 3. Gestion de groupes

| Idée | Tag | Prio | Impact |
|------|-----|------|--------|
| Anti-spam avancé : seuil de flood configurable + mute temporaire | [LOCAL] (le compteur) | Moyenne | Complète `antispam` config déjà présent |
| Règles d'entrée : captcha/question à l'arrivée, kick si pas de réponse | [LOCAL] + [ENDPOINT bridge requis: kick déjà ok] | Moyenne | Filtre les bots/intrus |
| Planificateur de messages de groupe (annonces récurrentes) | [LOCAL] | Haute | Réutilise `reminders` ; très utile pour admins |
| Modération par IA (toxicité/insultes) au-delà de la liste de mots | [LOCAL] | Moyenne | Détection sémantique vs `antiword` littéral |
| Résumé d'activité de groupe hebdomadaire (top membres, sujets) | [LOCAL] | Moyenne | Engagement ; data déjà en base |
| Système de rôles/karma/points par membre | [LOCAL] | Basse | Gamification communautaire |
| Journal d'audit des actions admin (qui a kické/promu quand) | [LOCAL] | Basse | Traçabilité |
| Auto-archivage : kick des inactifs après N jours (confirmation owner) | [LOCAL] | Basse | `inactive` existe ; ajoute l'action |
| Bienvenue enrichie : carte image personnalisée avec le nom du nouveau | [OUTIL requis: ImageMagick] | Basse | Complète `welcome` ; effet pro |
| Anti-lien intelligent : whitelist de domaines autorisés | [LOCAL] | Moyenne | Affine `antilink` (trop binaire aujourd'hui) |
| `.forward` / transfert de message vers un autre chat | [ENDPOINT bridge requis: forward] | Moyenne | Manquant (noté 🌉 dans le portage) |
| Tag programmé / rappel de réunion de groupe avec mentions | [LOCAL] | Moyenne | Combine `tagall` + `reminders` |

## 4. Automatisations

| Idée | Tag | Prio | Impact |
|------|-----|------|--------|
| Déclencheurs multi-conditions (si heure X et contact Y → action Z) | [LOCAL] | Moyenne | Moteur de règles au-dessus des `filters` |
| Filtres avec réponse média (image/audio/sticker), pas seulement texte | [LOCAL] | Moyenne | Enrichit `filters` |
| Filtres regex / variables (`{name}`, `{time}`) dans les réponses | [LOCAL] | Moyenne | Réponses dynamiques |
| Rappels récurrents (tous les jours/semaines) | [LOCAL] | Haute | `reminders` est one-shot ; le récurrent manque |
| Rappels avec destinataire choisi (rappeler à quelqu'un d'autre) | [LOCAL] | Basse | Petit ajout utile |
| Auto-réponse selon statut de présence (en ligne/absent) | [LOCAL] + [ENDPOINT bridge requis: présence entrante] | Basse | Plus fin que AFK |
| Chaînes d'actions / « workflows » déclenchables par commande | [LOCAL] | Basse | Pouvoir pour power-users |
| Veille RSS/mots-clés → alerte dans un chat | [LOCAL] | Moyenne | `news` existe ; version push programmée |
| Sauvegarde auto des réglages/JSON (rotation horodatée) | [LOCAL] | Moyenne | Résilience des données |
| Scheduler cron-like dans le panneau (UI pour tâches programmées) | [LOCAL] | Moyenne | Rend les automatisations accessibles aux non-techniciens |

## 5. Médias & création

| Idée | Tag | Prio | Impact |
|------|-----|------|--------|
| Sticker animé depuis GIF/vidéo courte | [OUTIL requis: ffmpeg] | Moyenne | Très populaire ; `sticker` ne fait que l'image fixe |
| Sticker texte / meme (texte sur image) | [OUTIL requis: ImageMagick] | Moyenne | Création de memes dans le chat |
| Suppression d'arrière-plan d'image (`rmbg`) | [OUTIL requis: rembg] ou [API/clé] | Moyenne | Noté 🔧 non fait ; demandé |
| Upscale / amélioration IA d'image | [OUTIL requis: Real-ESRGAN] ou [API/clé] | Basse | Au-delà du `-sharpen` de `enhance` |
| Génération d'image par IA (texte→image) | [API/clé] ou [OUTIL requis: Stable Diffusion local] | Moyenne | `dall`/`img` notés 🔧 ; forte valeur |
| Collage / montage de plusieurs images | [OUTIL requis: ImageMagick] | Basse | `merge` noté 🌉 |
| Fusion audio + image → vidéo (clip) | [OUTIL requis: ffmpeg] | Basse | Création de contenu |
| Watermark sur image/vidéo | [OUTIL requis: ffmpeg/ImageMagick] | Basse | Protection de contenu marchand |
| Vectorisation image→SVG | [OUTIL requis: potrace] | Basse | `vector` noté 🔧 |
| Screenshot d'une page web (`ss`/`fullss`) | [OUTIL requis: navigateur headless] | Basse | Noté 🔧 non fait |
| Conversion de formats média (webm→mp4, etc.) | [OUTIL requis: ffmpeg] | Basse | Utilitaire |
| Lecture/retrait de métadonnées EXIF réelles | [OUTIL requis: exiftool] | Basse | `exif` actuel est best-effort |

## 6. CRM & Contacts

| Idée | Tag | Prio | Impact |
|------|-----|------|--------|
| Fiches contact enrichies (tags, segments, dernière interaction) | [LOCAL] | Haute | Base d'un vrai CRM ; `contacts` existe déjà en partie |
| Segmentation + diffusion ciblée (par tag, pas seulement « activés ») | [LOCAL] | Haute | `broadcast` existe ; le ciblage manque |
| Rappel de suivi (« relancer X dans 3 jours ») lié au contact | [LOCAL] | Moyenne | Combine contacts + reminders |
| Détection de contact « en froid » (pas parlé depuis longtemps) | [LOCAL] | Moyenne | `messages.db` a les timestamps |
| Anniversaires / dates clés par contact + rappel auto | [LOCAL] | Moyenne | Relationnel fort, simple JSON |
| Notes d'appel/réunion rattachées au contact | [LOCAL] | Basse | Complète le champ `notes` |
| Import/export CSV des contacts (panneau) | [LOCAL] | Basse | Portabilité des données |
| Fusion de contacts (dédoublonnage @lid/numéro) | [LOCAL] | Basse | `equiv_jids` existe ; UI de fusion |
| Scoring de lead (chaud/tiède/froid) via IA sur l'historique | [LOCAL] | Basse | Priorise les ventes |

## 7. Analytics & Tableau de bord

| Idée | Tag | Prio | Impact |
|------|-----|------|--------|
| Graphiques dans le panneau (messages/jour, heures d'activité) | [LOCAL] | Haute | Data déjà là ; gros effet visuel |
| Top contacts / top groupes par volume | [LOCAL] | Moyenne | Insight d'usage |
| Taux de réponse du bot & temps de réponse moyen | [LOCAL] | Moyenne | Mesure l'efficacité du clone |
| Suivi des coûts/tokens si Groq utilisé | [LOCAL] | Basse | Maîtrise du budget cloud |
| Journal des réponses du persona (ce qui a été envoyé, consultable) | [LOCAL] | Haute | Audit/confiance : voir ce que le bot a dit en ton nom |
| Alertes de santé (bridge/Ollama hors ligne) → notif propre | [LOCAL] | Moyenne | `state()` détecte déjà ; ajouter l'alerte |
| Export de rapport PDF/HTML hebdomadaire | [OUTIL requis: ImageMagick] ou [LOCAL HTML] | Basse | Reporting |
| Heatmap d'activité par contact/groupe | [LOCAL] | Basse | Visualisation avancée |
| Détection d'anomalies (pic de messages, spam entrant) | [LOCAL] | Basse | Sécurité/monitoring |

## 8. Intégrations

| Idée | Tag | Prio | Impact |
|------|-----|------|--------|
| Google Agenda / iCal : créer un event depuis un message, rappels | [API/clé] | Moyenne | Combine rdv détectés + calendrier |
| Email : envoyer/recevoir un résumé par email | [API/clé: SMTP/IMAP] | Basse | Pont vers l'email |
| Webhooks sortants (poster un event vers une URL externe) | [LOCAL] | Basse | Intégration avec d'autres systèmes |
| API REST locale pour piloter NOVA depuis une autre app | [LOCAL] | Moyenne | Le panneau a déjà un serveur HTTP ; exposer une API |
| Google Sheets : logguer commandes/finances dans un tableur | [API/clé] | Basse | Comptabilité partagée |
| Traduction hors-ligne de meilleure qualité | [OUTIL requis: modèle de traduction Ollama/argos] | Basse | `tr` dépend de l'IA générique |
| Recherche web réelle (résultats, pas juste résumé d'URL) | [API/clé: SearXNG local ou Brave/Exa] | Moyenne | `resumeweb` existe ; vraie recherche manque |
| Météo/alertes localisées programmées | [LOCAL] (wttr.in déjà utilisé) | Basse | Push météo du matin |
| Intégration carte/itinéraire (adresse → lien Maps) | [LOCAL] | Basse | Pratique en commerce/livraison |

## 9. Sécurité & Anti-ban

| Idée | Tag | Prio | Impact |
|------|-----|------|--------|
| Délais/typing plus humains et aléatoires (déjà partiel) + variation par heure | [LOCAL] | Haute | Réduit le risque de détection ; `simulate_typing` existe |
| Plafond quotidien global d'envois (pas seulement par heure/contact) | [LOCAL] | Haute | Anti-ban : limite le volume total |
| Liste noire / ne jamais répondre à certains numéros | [LOCAL] | Moyenne | Évite pièges/arnaques connues |
| Détection de numéros suspects / arnaques courantes (patterns 237) | [LOCAL] | Moyenne | Protège l'owner |
| Mode « premier contact prudent » : ne clone pas un inconnu avant validation | [LOCAL] | Haute | Empêche le bot de parler en ton nom à des inconnus |
| Chiffrement au repos des fichiers JSON sensibles | [LOCAL] | Basse | Protection des données locales |
| Authentification du panneau (mot de passe/token) | [LOCAL] | Haute | Le panneau est ouvert sur localhost sans auth |
| Kill-switch d'urgence (stoppe tout envoi instantanément) | [LOCAL] | Moyenne | `pause` existe ; version « hard stop » + alerte |
| Détection d'auto-boucle (bot qui se parle à lui-même) renforcée | [LOCAL] | Moyenne | `_is_bot_echo` existe ; durcir |
| Warm-up : montée progressive du volume après reconnexion | [LOCAL] | Moyenne | Bonnes pratiques anti-ban |
| Journalisation des secrets absente des logs (audit) | [LOCAL] | Basse | Hygiène de sécurité |

## 10. Expérience / Panneau

| Idée | Tag | Prio | Impact |
|------|-----|------|--------|
| Éditeur de persona/prompt dans le panneau (tester en live) | [LOCAL] | Haute | Rend le réglage du clone accessible |
| Aperçu de réponse pour n'importe quel message (pas juste le dernier) | [LOCAL] | Moyenne | `preview_reply` existe ; généraliser |
| Envoi manuel de message depuis le panneau | [LOCAL] | Haute | Transforme le panneau en vrai client |
| Terminal de commandes dans le panneau (tester `.cmd` sans WhatsApp) | [LOCAL] | Moyenne | Debug/essais rapides |
| Notifications navigateur (nouveau message important) | [LOCAL] | Basse | Réactivité |
| Internationalisation du panneau (FR/EN) | [LOCAL] | Basse | Ouverture |
| Onboarding guidé (première config pas à pas) | [LOCAL] | Moyenne | Adoption par non-techniciens |
| Thèmes / personnalisation UI (déjà clair/sombre) | [LOCAL] | Basse | Confort |
| Gestion des filtres/automatisations par glisser-déposer | [LOCAL] | Basse | Ergonomie |
| Journal temps réel filtrable par contact/type | [LOCAL] | Moyenne | `log` existe ; enrichir le filtrage |
| Panneau responsive / PWA mobile | [LOCAL] | Moyenne | Piloter NOVA depuis le téléphone |

## 11. Tontines / Cotisations (contexte 237)

| Idée | Tag | Prio | Impact |
|------|-----|------|--------|
| Gestion de tontine : membres, tour de rôle, montant, échéances | [LOCAL] | Haute | Usage social majeur au Cameroun ; forte valeur |
| Rappels automatiques de cotisation aux membres (via mentions) | [LOCAL] | Haute | Combine reminders + tagall ; résout un vrai problème |
| Suivi des versements (qui a payé, qui doit) en JSON | [LOCAL] | Haute | Transparence de la caisse |
| Calcul automatique du bénéficiaire du tour + annonce | [LOCAL] | Moyenne | Automatise la logistique de tontine |
| Caisse/cagnotte commune avec solde et historique | [LOCAL] | Moyenne | Étend le module `finance` existant |
| Reçus de cotisation individuels | [OUTIL requis: ImageMagick] | Basse | Preuve de versement |
| Rapport de tontine (bilan de cycle) exportable | [LOCAL] | Basse | Clôture de cycle propre |
| Intégration MoMo pour collecte des cotisations | [API/clé: MoMo/OM] | Moyenne | Boucle complète collecte→suivi |
| Gestion multi-tontines (plusieurs groupes/caisses) | [LOCAL] | Basse | Passage à l'échelle |

---

## 🗺️ Feuille de route suggérée (3 phases)

### Phase 1 — Quick wins & crédibilité du clone (1–2 semaines)
Objectif : rendre le bot plus naturel, plus sûr, et exploiter la donnée déjà présente, sans aucune dépendance nouvelle.
- Les **10 quick wins** (mémoire par contact, quiet hours, digest, langue, notes, AFK IA, vCard, sondage local, export conversation, analytics panneau).
- Sécurité de base : **authentification du panneau**, **plafond quotidien d'envois**, **mode premier-contact prudent**.
- Fiabilité : **fallback Ollama→Groq** propre, **sauvegarde auto des JSON**.
> Tout en [LOCAL]. Fort gain de qualité et de sécurité pour un effort minimal.

### Phase 2 — Monétisation & relationnel (2–4 semaines)
Objectif : transformer NOVA en outil business pour le contexte local.
- **Commerce** : catalogue produits, panier conversationnel, instructions MoMo/OM, factures PDF, suivi des paiements.
- **Tontines/cotisations** : membres, tours, rappels auto, suivi des versements (extension de `finance`).
- **CRM** : fiches enrichies, segmentation, diffusion ciblée, rappels de suivi.
- **Médias** demandés : transcription des vocaux (whisper), OCR (tesseract), stickers animés/meme.
> Mix [LOCAL] + quelques [OUTIL requis] ; valeur économique directe.

### Phase 3 — Intelligence avancée & intégrations (1–2 mois)
Objectif : différenciation et ouverture de l'écosystème.
- **IA** : RAG local sur l'historique, voix clonée (TTS), génération d'images, modération sémantique de groupe.
- **Intégrations** : calendrier, vraie recherche web (SearXNG local), API REST locale, webhooks.
- **Bridge** : nouveaux endpoints (**forward**, présence entrante, réactions entrantes pour le mode brouillon).
- **Panneau** : éditeur de persona live, envoi manuel, PWA mobile, rapports exportables.
> Investissement plus lourd ([API/clé], [OUTIL requis], [ENDPOINT bridge]) mais fort facteur de différenciation.
