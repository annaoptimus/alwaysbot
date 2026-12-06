# AlwaysBot Features

Target: full parity with **Grok Bot** + **MausBot / OpenMausBot**, plus domain systems (finance, e-commerce, accounting, ERP).

## Comparison

| Feature | Grok Bot | MausBot | AlwaysBot (cible) |
|---------|----------|---------|-------------------|
| Named persistent bots | ✅ | ✅ | ✅ |
| Per-bot memory | ✅ | ✅ | ✅ |
| Shared / per-bot computer | Shared | Both | Both |
| Routines (schedule + events) | ✅ | ✅ | ✅ |
| Notifications (phone + desktop, action or progress) | ✅ | Partial | ✅ |
| Connectors (Gmail, Calendar, GitHub, Slack…) | ✅ | ✅ | ✅ |
| Multi-bot groups & handoff | ✅ | ✅ | ✅ |
| Browser + terminal + files | ✅ | ✅ | ✅ |
| Coding agent (Claude Code style) | Partial | ✅ | ✅ |
| Domain systems (finance, ecom, accounting, Odoo-style ERP) | ❌ | Partial | ✅ |
| Own email address per bot | ✅ | Via connectors | ✅ |
| Voice | ✅ | ✅ | ✅ |
| Mobile / PWA | ✅ | ✅ | ✅ |
| Self-hostable | ❌ | ✅ | ✅ |
| Open source | ❌ | ✅ | ✅ |

## Core capabilities

### Agents
- Named bots with identity, job, personality, model
- Per-bot memory (readable / editable)
- Multiple threads with full history
- Group rooms and bot-to-bot delegation
- Domain skills: coding, finance, accounting, e-commerce, dropshipping, ERP

### Computers
- Always-on cloud computer (browser, terminal, filesystem)
- Docker / Podman isolation
- Live screen + takeover
- Opt-in host control
- Can build and run business systems (CRM, inventory, invoicing, shop)

### Communication & Identity
- Own email address (receive + send)
- Email-triggered routines
- Slack / other messaging presence
- Calendar and tool access
- Credential vault
- Connectors: Gmail and other mail, Calendar, Drive, GitHub, Slack, Notion, and more

### Automation
- Scheduled routines (time, day, cron)
- Event / webhook / connector triggers
- Run history and receipts
- Notify on completion, or only when a human must act

### Notifications
- Phone push and desktop / web
- Action required (approval, question, blocker) vs progress only
- Per user and per project: all, actions only, or silent

### Access
- Web + PWA + mobile
- Voice notes and calls
- 24/7 even when laptop is closed
