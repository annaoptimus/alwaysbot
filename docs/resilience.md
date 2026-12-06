# Résilience : auto-diagnostic et réparation

En cas de problème, les bots AlwaysBot doivent pouvoir s'auto-diagnostiquer, s'auto-réparer, ou se réparer les uns les autres.

## Objectifs

- Détecter les pannes automatiquement (bot bloqué, erreur répétée, container down, etc.)
- Auto-diagnostic
- Auto-réparation quand possible
- Réparation mutuelle entre bots
- Remontée claire à l'humain si nécessaire
- Ne pas attendre qu'un humain se rende compte que ça bug

## Mécanismes

### 1. Auto-diagnostic (automatique)
- Health checks réguliers et automatiques
- Analyse des logs / erreurs
- Détection de boucles ou blocages
- Les bots se vérifient entre eux en permanence

### 2. Auto-réparation
- Redémarrage du container
- Reset de session
- Rechargement de config
- Nettoyage mémoire si nécessaire

### 3. Réparation mutuelle
- Un bot peut inspecter / redémarrer un autre bot
- Possible via group chat ou routine dédiée
- Permissions contrôlées (owner / manager)
- Déclenchement automatique

### 4. Escalade
- Si la réparation échoue → notification à l'humain
- Logs complets disponibles

## Cas d'usage

- Bot bloqué sur une erreur API → redémarrage automatique
- Container crash → un autre bot le relance automatiquement
- Problème de mémoire → compression / reset

## Implémentation (v1)

1. Health checks basiques automatiques
2. Commandes de restart entre bots
3. Logs centralisés
4. Notifications
5. Plus tard : diagnostic plus intelligent (LLM qui analyse les logs)

## Statut

À intégrer après le cœur bot + providers + partage.
