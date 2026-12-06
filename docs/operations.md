# Exploitation, sécurité et continuité

## Plafond de dépense

- Suivi des coûts par bot, par projet et par utilisateur
- Avertissement avant d'atteindre un seuil
- Arrêt optionnel quand le plafond est dépassé (jour, mois ou projet)
- Le plafond est choisi par l'owner

## Backup intelligent

- Sauvegardes régulières et automatiques
- Mémoire, graphe, config, skills, documents, historique
- Incrémental : on ne recopie pas tout à chaque fois
- Export et restore complets (changement de machine inclus)
- Plusieurs points de restauration

## Journal d'audit et monitoring

- Qui a été invité, accepté, rejeté
- Dépenses, routines, approvals, envois
- Consultable par l'owner / manager
- Sert aussi à voir l'avancement sans relire tout le chat

## Recherche

- Dans les conversations, la mémoire, les fichiers et les documents d'un projet

## Documents et comptes externes

- Documents du projet : contrats, factures, fiches, pièces
- Le bot peut se connecter à des comptes pour récupérer des factures, des commandes ou des réservations
- Chaque connexion passe par le vault et les permissions

## Templates, héritage, transfert

- Templates de bots (finance, e-commerce, coding, etc.)
- Héritage : un bot part d'un autre (skills, instructions, routage)
- Transfert de connaissance ou de bot entier
- Avec ou sans les données privées (mémoire, documents, secrets)

## Brouillon ou envoi direct

- Par action et par utilisateur : brouillon (l'humain valide) ou envoi direct
- Vaut pour les mails, factures, commandes, messages

## Pause et arrêt d'urgence

- Pause : le bot s'arrête proprement, on reprend plus tard
- Arrêt d'urgence : stop immédiat, style Claude
- Distinct de l'auto-réparation

## Données personnelles

- Export et suppression pour suivre la loi (Belgique / RGPD)
- Les pièces comptables restent le temps légal, même si le reste est effacé

## Ordinateurs à distance

- Un même bot peut avoir tourné sur plusieurs machines
- Depuis n'importe quel ordinateur, on voit et on utilise ceux qui sont allumés (style Grok)
- S'appuie sur Tailscale
- Si la machine est éteinte, la tâche attend qu'elle se rallume
- Une seule prise de contrôle de l'écran à la fois

## Accès machine (opt-in)

Selon l'ordinateur où le bot tourne, et seulement si l'owner l'autorise :

- Vault (clés, mots de passe, tokens). Jamais recopié en clair dans le prompt
- Disque et réseau de cette machine
- Tailscale et SSH vers les hôtes autorisés
- SMS du téléphone via un agent local (schéma Anna Raspberry / Sally)

## À ne pas renvoyer deux fois

Une routine qui se relance ne doit pas renvoyer le même mail, la même facture ou la même commande.

## Statut

Cible. À implémenter avec le cœur bots, le partage et les connecteurs.
