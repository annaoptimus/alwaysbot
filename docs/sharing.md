# Partage d'agents et Team Bots

AlwaysBot permet de partager des bots comme des teammates (style Grok Bot Team Bots) et de les exposer facilement sur des canaux (style partage Megatron via WhatsApp).

## Objectifs

- Partager un bot ou un projet avec d'autres personnes (teammates)
- Agents communs avec mémoire / ordinateur partagés
- Chaque utilisateur garde sa conversation privée
- Accès simple (lien, invitation, ou canal type WhatsApp / Telegram)
- Location / accès temporaire possible

## Modes de partage

### 1. Team Bot (style Grok)
- Un bot partagé entre plusieurs personnes
- Même configuration, skills, fichiers, apps
- Conversations privées par utilisateur
- Rôles : Owner / Manager / Collaborator
- Invitation par lien ou email

### 2. Canal externe (style Megatron / WhatsApp)
- Le bot peut être contacté via WhatsApp, Telegram, Slack, etc.
- Utile pour partager un agent avec des gens qui n'ont pas AlwaysBot
- Mémoire et contexte communs ou isolés selon config

### 3. Location d'agent
- Donner un accès temporaire ou permanent
- Possibilité de facturer plus tard
- L'utilisateur voit le bot comme un assistant personnel

## Cas d'usage

- Toi + Othman sur Megatron (WhatsApp) → même chose avec AlwaysBot
- Équipe qui partage un bot de projet
- Service de location d'agents

## Implémentation (v1)

1. Invitation simple par lien
2. Rôles de base (owner / member)
3. Mémoire et ordinateur partagés pour les bots invités
4. Passerelle WhatsApp / Telegram (plus tard)
5. Permissions fines + facturation (plus tard)

## Statut

Priorité haute. À implémenter dès que le cœur bot + providers est stable.
