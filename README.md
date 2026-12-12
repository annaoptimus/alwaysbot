# AlwaysBot

**Always-on AI teammates with persistent computers.**

AlwaysBot is an open-source alternative inspired by **Grok Bot** and **MausBot / OpenMausBot**.  
Named long-lived agents, each with its own memory, that share an always-on computer (browser, terminal, files), run routines while you’re away, and collaborate.

Domain: [alwaysbot.ai](https://alwaysbot.ai)

## Quick Start (mini-PC / Ubuntu)

```bash
curl -fsSL https://raw.githubusercontent.com/annaoptimus/alwaysbot/main/install.sh | bash
```

Then follow [docs/setup.md](docs/setup.md).

On the Windows PC:

```powershell
powershell -ExecutionPolicy Bypass -File .\install-windows.ps1
```

See [docs/windows.md](docs/windows.md).

## Features (Grok Bot + MausBot parity)

### Agents & Conversations
- Named bots with their own identity, job, personality, model and instructions
- Per-bot memory (readable, editable, deletable)
- Multiple threads / tasks per bot with full searchable history
- Edit, branch, rewind, pin, react, export conversations
- Group rooms / multi-agent collaboration
- Explicit bot-to-bot delegation
- Queueing and steering while a bot is already working
- Token & cost visibility per task

### Sharing & Collaboration
- Shared bots and projects between multiple users
- Invitation by link
- Agent rental / service offering
- Common memory and computer for shared bots
- See [docs/sharing.md](docs/sharing.md)

### Computers & Tools
- Shared or per-bot always-on cloud computer
- Browser + terminal + filesystem
- Isolated Docker / Podman desktops
- Self-hosted Linux VPS (SSH / Docker)
- Live screen preview and desktop takeover
- Opt-in control of the user’s own computer
- Connected apps via Composio (Gmail, Slack, Notion, Drive, Calendar, GitHub, etc.)
- Multiple labeled accounts per service
- Custom MCP / plugins

### Identité & Communication
- **Adresse email propre** par bot (réception + envoi)
- Routines déclenchées par email
- Présence Slack / autres messageries
- Accès calendrier et outils métier
- Vault de credentials sécurisé
- Voice notes, dictation et call mode

### Automation
- Routines: one-time, scheduled (cron / weekdays), event-triggered
- Webhook endpoints with secrets
- Fresh context + durable run receipts
- Notifications for actions that need attention

### Voice & Access
- Spoken replies (multiple voice engines)
- Web app + PWA + mobile companion (chat, approvals, computer view)
- Available 24/7 even when the user’s laptop is closed

### Security & Control
- Approval gates (ask / auto-accept / rules)
- Credential vault
- Per-bot or shared computer isolation
- Audit of actions

## Architecture

AlwaysBot is designed to be **modular and multi-model** :

- **Core** : bot identity, memory, routines, always-on computer (Docker)
- **Model Provider** : pluggable interface (Claude, GPT, Grok, local models, etc.)
- **Connectors** : email, Slack, GitHub, Calendar, etc.
- **Access** : Web, API, Tailscale (usable from anywhere)

Bots keep their memory and history regardless of the underlying model.

Computers: Docker desktops or VMs. Secure access via Tailscale. Fully migratable.

## Status

Early development. Goal: full feature parity with Grok Bot + MausBot, self-hostable and cloud-ready.

## Roadmap

- [x] Basic install script + Docker skeleton
- [x] Sharing & agent rental documentation
- [ ] Multi-bot chat + memory + threads
- [ ] Persistent computers (Docker)
- [ ] Routines + webhooks + email triggers
- [ ] Core connectors (Gmail, Calendar, Slack, Notion)
- [ ] Own email address per bot
- [ ] Voice
- [ ] Mobile / PWA
- [ ] Team bots / sharing implementation

## License

Apache 2.0 (recommended, same as OpenMausBot)
