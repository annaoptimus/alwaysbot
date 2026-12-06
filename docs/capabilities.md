# Capacités avancées

## Coding agent (style Claude Code)

Les bots doivent pouvoir faire ce qu'on fait avec Claude Code (et équivalents : Cursor, etc.) :

- Lire, écrire et éditer des fichiers de code
- Exécuter des commandes dans le terminal
- Naviguer dans un projet / codebase
- Débugger, tester, commit, etc.
- Conscience du projet et modifications multi-fichiers
- Utiliser des outils de développement dans leur environnement isolé

C'est une capacité de base (via le computer always-on + terminal + filesystem).

## Connaissance métier (monde réel)

Les bots doivent connaître et appliquer, pas seulement discuter :

- **Coding** : architecture, bases de données, APIs, déploiement, sécurité
- **Finance** : trésorerie, marges, pricing, cash-flow, reporting
- **Comptabilité** : plan comptable, factures, TVA, clôtures, pièces justificatives
- **E-commerce** : catalogue, commandes, paiements, stocks, expédition, SAV
- **Dropshipping** : fournisseurs, marges, fulfilment, tracking, retours
- Autres domaines métier au besoin (CRM, RH, logistique, marketing)

La connaissance est mondiale (règles et pratiques locales configurables : TVA, devises, langues).

## Construire des systèmes (style Odoo)

Un bot doit pouvoir concevoir, coder et faire tourner des systèmes complets, pas seulement conseiller :

- ERP / back-office type Odoo : CRM, ventes, achats, stocks, comptabilité, facturation, e-commerce, POS
- Modules connectés (catalogue, commandes, paiements, expéditions, reporting)
- Interfaces web + API
- Données persistantes, rôles, et workflows métier
- Déploiement dans l'environnement du bot, puis migration si besoin

Un bot spécialisé (skill + instructions) peut être un expert finance, un expert e-commerce, ou un builder de système. Plusieurs bots peuvent se répartir les modules d'un même projet.

Voir aussi `docs/domains.md`.

## Notifications (téléphone et ordinateur)

L'humain doit être prévenu sans avoir à ouvrir le chat :

- Sur le **téléphone** (push app) et sur l'**ordinateur** (desktop / web)
- Deux types :
  - **Action requise** : le bot attend une décision (approval, question, erreur bloquante)
  - **Suivi** : avancement d'un projet, routine terminée, résumé, rien à faire
- Réglable par utilisateur et par projet (tout, actions seulement, silencieux)
- Même notification accessible depuis le web, l'app et les gateways

## Connecteurs

Les bots se branchent sur les services déjà utilisés, comme Grok Bot / MausBot :

- Gmail et autres mails
- Calendar, Drive, GitHub, Slack, Notion, et autres via un registre de connecteurs
- Chaque connexion est dans le vault, avec les permissions de l'utilisateur
- Un bot n'utilise un connecteur que s'il y est autorisé

## Routines automatiques

Un bot peut travailler sans qu'on lui reparle :

- Planification (heure, jour, cron)
- Déclencheurs : mail reçu, webhook, événement d'un connecteur, fin d'une autre routine
- Historique des runs (succès, échec, ce qui a été fait)
- Notification à la fin, ou seulement si une action humaine est nécessaire

## Smart Home (style Home Assistant)

- Contrôle d'appareils connectés
- Intégration Home Assistant ou équivalent
- Scènes, automatisations, capteurs
- Le bot peut piloter la maison

## Interfaces graphiques

- UI web principale (chat + gestion)
- Visualisation mémoire (graphe neuronal)
- Dashboards personnalisés
- Interfaces pour contrôle (smart home, monitoring, etc.)
- UI/UX inspirée de Grok Bot ou Hermes Desktop

## Simville (ou équivalent amélioré)

- Environnement simulé / monde virtuel
- Le bot peut y agir et apprendre
- Améliorable (basé sur le projet Simville commencé)

## Navigation internet (style Grok Bot)

- Le bot peut naviguer sur le web
- Browser intégré dans son environnement
- **Interaction** : l'humain peut voir et intervenir pendant la navigation
- Apprentissage des navigations (patterns, sites fréquents)
- WhatsApp Web, autres web apps

## Installation d'apps dans l'environnement

- Chaque bot a son propre environnement (container / VM)
- Possibilité d'installer des applications
- Isolation (un bot ne casse pas les autres)
- Persistance

## Conférence / Multi-bots

- Un bot peut parler avec un ou plusieurs autres bots en même temps (style conférence)
- Group chats multi-bots
- Orchestration : lancer des projets différents avec différents bots (style Grok Bot)

## Communication & Voice / Video

- Emails propres par bot
- Numéros de téléphone (en option, payant)
- Discussion vocale
- **Vidéo-conférence** : parler à un ou plusieurs bots en même temps
- **Vision en direct** : le bot peut accéder à la caméra, voir en temps réel, analyser et commenter

## Permissions / Approvals

- Configurable par utilisateur (style Claude ou Grok)
- Niveaux : Ask / Auto / Full access

## Skills

- Système de skills réutilisables (calqué sur MausBot / Hermes)
- Skills métier : finance, comptabilité, e-commerce, dropshipping, ERP

## Coût & Viabilité financière

- Suivi du coût par bot
- Système de paiement (par utilisation, par mois, ou autre)
- Pour rendre le projet viable financièrement

## Accès mondial

- Utiliser le bot depuis n'importe où dans le monde (style Grok Bot)

## Modèles locaux

- Support modèles locaux (style Hermes / Ollama)

## Robotique (futur)

- Les bots pourront être mis dans des robots
- Leur donner des corps matériels
- Rejoindre le projet robotic

## Cas d'usage

- Contrôle maison connectée
- Navigation assistée + apprentissage
- WhatsApp Web depuis le bot
- Environnement custom avec apps installées
- Interface visuelle pour tout piloter
- Conférences multi-bots
- Projets orchestrés
- Vidéo-conférence avec vision en direct
- Coding agent (style Claude Code)
- Construire et opérer un back-office type Odoo (finance, stocks, e-commerce, compta)
- Être notifié sur le téléphone ou l'ordi qu'une action est requise, ou juste de l'avancement

## Statut

À intégrer après le cœur (bots + providers + partage + mémoire).
