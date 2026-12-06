# Setup AlwaysBot sur mini-PC (Ubuntu)

## Prérequis
- Mini-PC avec Ubuntu Server ou Desktop (22.04 ou 24.04 recommandé)
- Accès internet
- Compte Tailscale (gratuit)
- Une clé API OpenAI-compatible (MiniMax, ou DeepSeek en repli)

## Installation rapide

```bash
curl -fsSL https://raw.githubusercontent.com/annaoptimus/alwaysbot/main/install.sh | bash
```

Puis :
1. Reconnecte-toi pour activer le groupe docker
2. `sudo tailscale up` et connecte-toi
3. Clone le repo
4. Copie `.env.example` en `.env` et mets `MINIMAX_API_KEY`
5. `docker compose up -d --build`

Le cœur écoute sur le port 8787. La page est sur `/`.

```bash
curl http://127.0.0.1:8787/health
curl -X POST http://127.0.0.1:8787/v1/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"bonjour"}'
```

Sans Docker, avec Python 3.12 :

```bash
export PYTHONPATH=src
export MINIMAX_API_KEY=...
python -m alwaysbot health
python -m alwaysbot remember "Le projet s'appelle AlwaysBot"
python -m alwaysbot chat "bonjour"
python -m unittest tests.test_core
```

## Ce que cette version fait

- Un bot nommé, avec sa mémoire sur disque
- Instructions stables en début de prompt, pour le cache
- Faits en graphe, choisis selon les mots de la question
- Modèle principal, puis repli si la clé manque ou si l'appel échoue

## Ce que cette version ne fait pas encore

Terminal, fichiers, navigateur, routines, partage, liste, Kanban. C'est l'étape suivante.

## Migration

Tout est basé sur Docker + volumes.
Pour migrer vers une autre machine :
1. Copie les volumes Docker
2. Relance les conteneurs
3. Reconnecte Tailscale
