# Setup AlwaysBot sur mini-PC (Ubuntu)

## Prérequis
- Mini-PC avec Ubuntu Server ou Desktop (22.04 ou 24.04 recommandé)
- Accès internet
- Compte Tailscale (gratuit)

## Installation rapide

```bash
# Sur la machine Ubuntu
curl -fsSL https://raw.githubusercontent.com/annaoptimus/alwaysbot/main/install.sh | bash
```

Puis :
1. Reconnecte-toi pour activer le groupe docker
2. `sudo tailscale up` et connecte-toi
3. Clone le repo et suis les étapes ci-dessous

## Architecture multi-modèles

AlwaysBot est conçu pour être **modulaire** :

- **Core** : identité des bots, mémoire, routines, ordinateur (Docker)
- **Model Provider** : interface interchangeable (Claude, GPT, Grok, local, etc.)
- **Connectors** : email, Slack, GitHub, etc.
- **Access** : Web, API, Tailscale (utilisable de partout)

Les bots gardent leur mémoire et leur historique quel que soit le modèle utilisé.

## Migration

Tout est basé sur Docker + volumes.  
Pour migrer vers une autre machine :
1. Copie les volumes Docker
2. Relance les conteneurs
3. Reconnecte Tailscale

## Prochaines étapes (en cours)
- [ ] Docker Compose de base
- [ ] Interface multi-providers
- [ ] Premier bot de test
