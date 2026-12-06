# Mémoire et optimisation Cache Hit

AlwaysBot organise progressivement sa mémoire et maximise le prompt caching (cache hit) pour réduire le coût des tokens.

## Objectifs

- Mémoire structurée et évolutive
- Maximise les cache hits (préfixe réutilisable)
- Réduction forte du coût sur les agents long-running
- Contexte stable entre les tours

## Organisation de la mémoire

### Structure recommandée

```
memory/
  system.md          # Instructions fixes (fort cache hit)
  tools.md           # Liste des outils (stable)
  long_term.md       # Faits durables
  short_term.md      # Contexte récent
  episodic/          # Épisodes importants
```

### Principes

- **Stable en premier** : system prompt + tools + mémoire long terme en début de prompt
- **Variable après** : historique récent, messages utilisateur
- Mise à jour progressive (pas de réécriture complète à chaque tour)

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

## Implémentation (v1)

- Structure de mémoire par bot
- Construction de prompt optimisée pour le cache
- Métriques cache hit (quand disponibles)
- Nettoyage / compression progressive de la mémoire

## Statut

À intégrer dès le cœur bot + providers.
