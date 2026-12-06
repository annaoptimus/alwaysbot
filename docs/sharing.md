# Partage d'agents et Team Bots

AlwaysBot permet de partager des bots et des projets. Le style principal est proche de Megatron (conversations privées par utilisateur, mais le bot a la connaissance globale du projet).

## Objectifs

- Partager un bot ou un projet avec d'autres personnes
- Plusieurs personnes peuvent travailler sur le même projet et demander aux bots
- Conversations privées par utilisateur
- Le bot a la connaissance de tout le projet (mémoire / contexte partagé)
- Accès simple (lien, invitation, ou canal type WhatsApp / Telegram)
- **Invitation et rejet** : on peut inviter des gens, et les rejeter (sauf l'admin qui ne peut pas être rejeté)
- Location / accès temporaire possible
- Accès web + apps mobiles (Android / iPhone)
- Gestion intelligente des messages multiples (style Grok)

## Modes de partage

### 1. Projet partagé (style Megatron)
- On lance un projet avec des bots
- Plusieurs personnes peuvent y travailler et poser des questions aux bots
- Chaque utilisateur a sa propre conversation
- Le bot a la connaissance globale de tout ce qui se passe dans le projet (mémoire partagée)
- Rôles : Owner / Manager / Collaborator
- Invitation par lien
- **Rejet possible** : Owner / Manager peuvent rejeter des membres (l'admin/Owner ne peut pas être rejeté)

### 2. Canal externe (style Megatron / WhatsApp)
- Le bot peut être contacté via WhatsApp, Telegram, Slack, etc.
- Utile pour partager un agent avec des gens qui n'ont pas AlwaysBot
- Mémoire et contexte communs ou isolés selon config

### 3. Accès web + mobile
- Interface web (comme Grok)
- Apps Android et iPhone
- Même bot, même session partout
- Notifications push

### 4. Location d'agent
- Donner un accès temporaire ou permanent
- Possibilité de facturer plus tard
- L'utilisateur voit le bot comme un assistant personnel

## Gestion des messages multiples (style Grok)

Quand l'utilisateur envoie plusieurs messages avant que le bot réponde :
- Les messages sont regroupés intelligemment
- Le bot traite le contexte complet (pas une réponse par message isolé)
- Meilleure expérience que OpenClaw (qui répond parfois trop tôt)

## Cas d'usage

- Toi + Othman sur Megatron (WhatsApp) → même chose avec AlwaysBot
- Projet partagé où plusieurs personnes demandent aux bots
- Équipe qui travaille sur le même contexte
- Accès depuis le téléphone ou le web
- Service de location d'agents

## Implémentation (v1)

1. Invitation simple par lien
2. Rôles de base (owner / member)
3. Mémoire et contexte partagés au niveau du projet
4. Conversations isolées par utilisateur
5. Passerelle WhatsApp / Telegram
6. Interface web
7. Gestion multi-messages (buffer + regroupement)
8. Apps mobiles (plus tard)
9. Permissions fines + facturation (plus tard)
10. Rejet de membres (sauf admin)

## Statut

Priorité haute. À implémenter dès que le cœur bot + providers est stable.
