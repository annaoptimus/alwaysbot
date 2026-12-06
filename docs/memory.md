# Mémoire et optimisation Cache Hit

AlwaysBot organise progressivement sa mémoire et maximise le prompt caching (cache hit) pour réduire le coût des tokens.

## Objectifs

- Mémoire structurée et évolutive
- Maximise les cache hits (préfixe réutilisable)
- Réduction forte du coût sur les agents long-running
- Contexte stable entre les tours
- **Système neuronal visualisable** (tout doit être visible pour optimiser)

## Organisation de la mémoire

### Structure recommandée

```
memory/
  system.md          # Instructions fixes (fort cache hit)
  tools.md           # Liste des outils (stable)
  long_term.md       # Faits durables
  short_term.md      # Contexte récent
  episodic/          # Épisodes importants
  graph/             # Graphe neuronal (nœuds + liens)
```

### Système neuronal visualisable

La mémoire est représentée comme un graphe :

- **Nœuds** : faits, concepts, épisodes, personnes, projets
- **Liens** : relations (utilise, concerne, dépend de, rappelé par…)
- **Poids** : importance / fréquence d'usage
- **Visualisation** : graphe interactif (web UI) pour voir et éditer

Tout doit être visualisable :
- Graphe de mémoire
- Taux de cache hit par provider
- Tokens utilisés / économisés
- Parties stables vs variables du prompt

### Principes

- **Stable en premier** : system prompt + tools + mémoire long terme en début de prompt
- **Variable après** : historique récent, messages utilisateur
- Mise à jour progressive (pas de réécriture complète à chaque tour)
- Le graphe permet de sélectionner intelligemment ce qui entre dans le prompt

## Cache Hit

La plupart des providers (DeepSeek, Qwen, MiMo, Anthropic, MiniMax…) supportent le prompt caching.

- Préfixe identique → cache hit (~99 % moins cher)
- Très efficace pour :
  - System prompt fixe
  - Liste d'outils
  - Mémoire long terme
  - Conversations multi-tours

### Stratégie AlwaysBot

1. Construire le prompt avec les parties stables en premier
2. Ne modifier le préfixe que quand c'est nécessaire
3. Tracker le taux de cache hit par provider
4. Adapter le routing si un provider a un meilleur cache
5. Afficher les métriques dans l'UI

## Implémentation (v1)

- Structure de mémoire par bot
- Construction de prompt optimisée pour le cache
- Métriques cache hit (quand disponibles)
- Nettoyage / compression progressive de la mémoire
- Graphe neuronal + visualisation web (plus tard)

## Statut

À intégrer dès le cœur bot + providers. Visualisation dans l'UI web.
