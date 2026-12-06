# Vérification point par point

Tout ce qui suit est **spécifié** dans les docs. Rien de cette liste n'est encore codé, sauf le squelette d'installation (Ubuntu, Docker, Tailscale).

Légende : doc = fichier où c'est écrit.

## 1. Cœur

| Point | Doc |
|---|---|
| Bots nommés, permanents, mémoire propre | README, features |
| Un environnement isolé par bot (Docker) | architecture, features |
| Threads, historique, recherche dans l'historique | README |
| Revenir en arrière, brancher, exporter une conversation | README |
| Corriger le bot pendant qu'il travaille (steering) | README |
| Routines : horaire, événement, webhook signé | README, features, capabilities |
| Le bot travaille même si l'ordinateur de l'humain est fermé | features |

## 2. Modèles

| Point | Doc |
|---|---|
| Routing configurable : principal + fallbacks | providers, configs |
| Selon les abonnements de chacun | providers |
| N'importe quelle API OpenAI-compatible | providers |
| Outils spécialisés (Higgsfield, etc.) | providers |
| Modèles locaux (Ollama) | capabilities |
| Cache hit, préfixe stable | memory |

## 3. Partage

| Point | Doc |
|---|---|
| Projet partagé, conversation privée, connaissance globale | sharing |
| Rôles Owner / Manager / Collaborator | sharing |
| Inviter et rejeter, sauf l'owner | sharing |
| Gateways WhatsApp, Telegram, Slack | sharing |
| Location d'agent | sharing |
| Délégation d'approbation, temporaire, révocable | operations |
| Messages multiples regroupés | sharing |
| Messages écrits hors ligne, envoyés au retour, non perdus | operations |

## 4. Accès

| Point | Doc |
|---|---|
| Web, Android, iPhone | sharing, features |
| Depuis n'importe où | architecture |
| Tous les ordinateurs allumés, depuis n'importe lequel | operations |
| Liste en ligne / éteint. La tâche attend si éteint | operations |
| Un seul contrôle d'écran à la fois | operations |
| Notifications téléphone et ordinateur : action ou suivi | capabilities |
| Fuseau horaire de la personne pour les routines | operations |

## 5. Liste

| Point | Doc |
|---|---|
| Épingler une discussion ou un projet, ordre manuel, toujours en haut | inbox |
| Étoile, sans changer l'ordre | inbox |
| Marqueurs de projet : en cours, en attente, bloqué, à relire, terminé | inbox |
| Une activité remonte la ligne, jamais au-dessus des épinglés | inbox |
| Pastille non lu, par personne, style Grok | inbox |
| Remarquer comme non lu pour relire plus tard | inbox |
| Action requise distincte du simple non lu | inbox |
| Muet, archiver, filtres, aperçu, brouillon, bot en train d'écrire | inbox |

## 6. Suivi de projet

| Point | Doc |
|---|---|
| Avancement par projet : fait, en cours, reste, bloqué | projects |
| Charge par personne et par bot, surcharge visible | projects |
| Kanban (À faire, En cours, Terminé, colonnes ajoutables) | projects |
| Gantt : dates, jalons, dépendances | projects |
| Carte mentale, une branche peut devenir une tâche | projects |
| Matrice d'Eisenhower : faire, planifier, déléguer, abandonner | projects |
| Tableau blanc partagé, un post-it peut devenir une tâche | projects |
| Pomodoro sur une tâche, réglable, privé | projects |
| Une seule liste de tâches, plusieurs vues | projects |

## 7. Mémoire

| Point | Doc |
|---|---|
| Mémoire structurée, progressive | memory |
| Graphe neuronal visualisable | memory |
| Tout est visualisable : cache, tokens, graphe | memory |

## 8. Résilience

| Point | Doc |
|---|---|
| Diagnostic et réparation automatiques entre bots | resilience |
| Pause et arrêt d'urgence | operations |
| Pas de double envoi (mail, facture, commande) | operations |
| Mise à jour du logiciel sans perdre les bots. Retour arrière si échec | operations |

## 9. Machine

| Point | Doc |
|---|---|
| Terminal, fichiers, navigateur | features |
| Coding agent, style Claude Code | capabilities |
| Installer des apps dans l'environnement | capabilities |
| Sessions web gardées après redémarrage | operations |
| Vault. Jamais en clair dans le prompt ni dans un backup | operations |
| Disque, réseau, Tailscale, SSH, opt-in | operations |
| SMS via un agent sur le téléphone (Sally) | operations |
| Navigation web interactive, l'humain peut intervenir | capabilities |

## 10. Communication

| Point | Doc |
|---|---|
| Email propre par bot | features |
| Numéro de téléphone, option payante | capabilities |
| Voix, vidéo-conférence, caméra en direct | capabilities |
| Brouillon ou envoi direct | operations |
| Connecteurs : Gmail, Calendar, Drive, GitHub, Slack, Notion | features |
| Plusieurs comptes du même service | operations |
| Plugins MCP | README |
| Récupérer factures, commandes, réservations | operations |

## 11. Métier

| Point | Doc |
|---|---|
| Finance, compta, e-commerce, dropshipping | domains |
| Construire un système type Odoo | domains |
| Mode essai avant le réel | operations |
| Skills réutilisables | capabilities |
| Templates, héritage, transfert avec ou sans données privées | operations |
| Smart home | capabilities |
| Simville | capabilities |
| Robotique, plus tard | capabilities |

## 12. Exploitation

| Point | Doc |
|---|---|
| Avertissement et plafond de dépense. Le bot ne paie pas seul | operations |
| Backup régulier, incrémental, chiffré, restaurable | operations |
| Audit : invités, dépenses, approvals, envois | operations |
| Recherche dans le projet | operations |
| Documents du projet | operations |
| Export et suppression des données. Compta conservée le temps légal | operations |
| Paiement par utilisation ou par mois, pour que le projet tienne | capabilities |

## Écarts

Aucun point discuté n'est absent des docs après cette liste.

Le README d'origine couvre en plus, et il ne faut pas les perdre au moment de coder : revenir en arrière dans une conversation, steering, plusieurs comptes par service, plugins MCP, webhooks signés.

## Ordre de construction

1. Bot + mémoire + un provider
2. Terminal, fichiers, navigateur
3. Routines, connecteurs, notifications
4. Partage (projet, rôles, messages hors ligne) et la liste (non lu, épingles)
5. Suivi visuel : Kanban d'abord, puis Gantt et les autres vues
6. Vault, backups chiffrés, audit, plafond
7. Le reste (vision, voix, smart home, ERP, robotique)
