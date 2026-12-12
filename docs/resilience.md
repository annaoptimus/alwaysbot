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

En place pour les bots (v1). Un bot est en panne seulement dans ces cas, pour éviter les faux signaux :

- le modèle échoue trois fois de suite
- les outils échouent trois fois de suite, sans outil réussi entre les deux
- une réponse reste bloquée trop longtemps (20 minutes, le temps d'une longue commande)
- une erreur inattendue échappe au traitement
- une discussion est marquée en cours alors qu'aucun message n'attend

Une pause d'urgence, ou un bot caché, n'est pas une panne. Le bot en panne est marqué dans la liste, avec la raison et depuis quand. Une notification part une fois par panne. Un autre bot sain le relance (au plus trois fois pour la même panne) ; le propriétaire ou un manager peut aussi appuyer sur Relancer, ce qui passe par un autre bot sain ou par le service. La relance libère la génération bloquée et efface l'état d'erreur. Les discussions, la mémoire et les instructions restent. Qui a relancé, et si ça a marché, est noté. Après trois relances automatiques insuffisantes, le signal reste et le dit.

Les machines sont un autre sujet : elles se déclarent déjà, et une machine éteinte ne bloque pas les autres. Le diagnostic par un modèle qui lit les journaux viendra plus tard. Il n'y a pas de redémarrage de conteneur : un bot n'est pas un conteneur.
