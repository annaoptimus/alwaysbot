# Exploitation, sécurité et continuité

## Plafond de dépense

- Suivi des coûts par bot, par projet et par utilisateur
- Avertissement avant d'atteindre un seuil
- Arrêt optionnel quand le plafond est dépassé (jour, mois ou projet)
- Le plafond est choisi par l'owner
- Un plafond bloque la dépense. Le bot ne paie pas tout seul

## Backup intelligent

- Sauvegardes régulières et automatiques
- Mémoire, graphe, config, skills, documents, historique
- Incrémental : on ne recopie pas tout à chaque fois
- Export et restore complets (changement de machine inclus)
- Plusieurs points de restauration
- **Chiffré.** Le vault n'est jamais en clair dans une sauvegarde
- La restauration demande la clé

## Journal d'audit et monitoring

- Qui a été invité, accepté, rejeté
- Dépenses, routines, approvals, envois, délégations
- Consultable par l'owner / manager
- Sert aussi à voir l'avancement sans relire tout le chat

## Recherche

- Dans les conversations, la mémoire, les fichiers et les documents d'un projet

## Documents et comptes externes

- Documents du projet : contrats, factures, fiches, pièces
- Le bot peut se connecter à des comptes pour récupérer des factures, des commandes ou des réservations
- Chaque connexion passe par le vault et les permissions
- Plusieurs comptes du même service (deux Gmail, par exemple)

## Templates, héritage, transfert

- Templates de bots (finance, e-commerce, coding, etc.)
- Héritage : un bot part d'un autre (skills, instructions, routage)
- Transfert de connaissance ou de bot entier
- Avec ou sans les données privées (mémoire, documents, secrets)

## Brouillon ou envoi direct

- Par action et par utilisateur : brouillon (l'humain valide) ou envoi direct
- Vaut pour les mails, factures, commandes, messages

## Mode essai

- Facture, commande ou écriture comptable d'abord sur des données fictives
- Rien n'est envoyé à un vrai client ni écrit dans la vraie compta tant qu'on n'a pas basculé en réel

## Pause et arrêt d'urgence

- Pause : le bot s'arrête proprement, on reprend plus tard
- Arrêt d'urgence : stop immédiat, style Claude
- Distinct de l'auto-réparation

## Délégation

- L'owner peut laisser quelqu'un approuver à sa place, pour une durée
- Cette personne ne devient pas owner
- Révocable. Noté dans l'audit

## Données personnelles

- Export et suppression pour suivre la loi (Belgique / RGPD)
- Les pièces comptables restent le temps légal, même si le reste est effacé

## Hors ligne

Sans réseau, la personne choisit une fois. Le choix reste visible, en trois phrases :

- **Demander avant d'envoyer.** Le message est gardé. Au retour du réseau, on demande s'il faut l'envoyer. Rien ne part sans un oui.
- **Répondre sur cet appareil.** Réponse tout de suite, avec la mémoire locale. Ce message n'est pas renvoyé au modèle en ligne.
- **Répondre ici, améliorer au retour.** Réponse tout de suite sur l'appareil. Au retour du réseau, la même demande est refaite avec le modèle en ligne. On prévient seulement si la réponse a changé, en montrant l'avant et l'après.

Plusieurs messages en attente d'envoi sont regroupés. L'état affiché est : en ligne, hors ligne, en attente, ou réponse améliorée.

En avion, on ne choisit pas un mode à chaque message. Avant le décollage, « Préparer le hors-ligne » embarque l'objectif, le plan et les fichiers. Pendant le vol, une ligne : « Avion. Tu travailles sur cet appareil. » Au sol, le même objectif reprend. Voir `docs/muse.md`.

- Si l'ordinateur du bot est éteint, le message attend qu'il se rallume
- L'utilisateur voit l'état : en attente, envoyé, traité

## Fuseau horaire

- Chaque personne a son fuseau
- Une routine à 9 h est 9 h pour cette personne, pas l'heure du serveur

## Ordinateurs à distance

- Un même bot peut avoir tourné sur plusieurs machines
- Depuis n'importe quel ordinateur, on voit et on utilise ceux qui sont allumés (style Grok)
- Liste des appareils en ligne ou éteints
- S'appuie sur Tailscale
- Le travail va sur la machine qui a la ressource : ce PC, le Spark ou le UGREEN. Voir `docs/hosts.md`
- Si la machine est éteinte, la tâche attend qu'elle se rallume
- Une seule prise de contrôle de l'écran à la fois

## Sessions gardées

- WhatsApp Web, boutique, boîte mail : la connexion reste après un redémarrage du bot
- Pas de nouvelle connexion à chaque fois

## Accès machine (opt-in)

Selon l'ordinateur où le bot tourne, et seulement si l'owner l'autorise :

- Vault (clés, mots de passe, tokens). Jamais recopié en clair dans le prompt
- Disque et réseau de cette machine
- Tailscale et SSH vers les hôtes autorisés
- SMS du téléphone via un agent local (schéma Anna Raspberry / Sally)

## À ne pas renvoyer deux fois

Une routine qui se relance ne doit pas renvoyer le même mail, la même facture ou la même commande.

## Mise à jour du logiciel

- AlwaysBot se met à jour sans effacer les bots, la mémoire ni les backups
- Si la mise à jour échoue, retour à la version précédente

## Statut

Spécifié. Pas encore codé. À implémenter avec le cœur bots, le partage et les connecteurs.
