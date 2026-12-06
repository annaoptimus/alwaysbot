# Domaines métier et construction de systèmes

AlwaysBot n'est pas seulement un chat. Un bot doit connaître les métiers du monde réel et pouvoir construire les systèmes qui les font tourner.

## Connaissance attendue

| Domaine | Ce que le bot sait faire |
|---------|--------------------------|
| Coding | Architecturer, coder, tester, déployer, maintenir |
| Finance | Marges, cash-flow, pricing, trésorerie, reporting |
| Comptabilité | Factures, TVA, pièces, plan comptable, clôtures |
| E-commerce | Catalogue, panier, paiement, commandes, SAV |
| Dropshipping | Fournisseurs, coûts, fulfilment, tracking, retours |
| CRM / ventes | Leads, devis, relances, pipeline |
| Stocks / logistique | Entrées, sorties, emplacements, réappro |

Les règles locales (TVA, devises, langues, obligations) sont configurables par projet. La connaissance de base est mondiale.

## Systèmes type Odoo

Le bot doit pouvoir construire un back-office complet, pas seulement le décrire :

- CRM, ventes, achats
- Stocks et logistique
- Comptabilité et facturation
- E-commerce et, si besoin, point de vente
- Utilisateurs, rôles, workflows
- Tableaux de bord et exports
- API pour connecter boutiques, banques, transporteurs

Ce n'est pas un clone d'Odoo. C'est la capacité de produire un système du même genre, adapté au projet, dans l'environnement du bot.

## Comment c'est porté

- Skill + instructions par domaine (finance, compta, e-commerce, dropshipping, ERP)
- Computer always-on : code, base de données, serveur web
- Plusieurs bots peuvent se partager les modules d'un même projet (connaissance globale, conversations privées)
- Approvals avant actions sensibles (paiement, écriture comptable, envoi client)

## Statut

Capacité cible. S'appuie sur le coding agent et l'environnement isolé. Pas encore implémentée.
