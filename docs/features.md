# AlwaysBot Features

Target: full parity with **Grok Bot** + **MausBot / OpenMausBot**, plus domain systems (finance, e-commerce, accounting, ERP).

## Comparison

| Feature | Grok Bot | MausBot | AlwaysBot (cible) |
|---------|----------|---------|-------------------|
| Named persistent bots | ✅ | ✅ | ✅ |
| Per-bot memory | ✅ | ✅ | ✅ |
| Shared / per-bot computer | Shared | Both | Both |
| Remote access to every powered-on computer | ✅ | Partial | ✅ |
| Routines (schedule + events) | ✅ | ✅ | ✅ |
| Notifications (phone + desktop, action or progress) | ✅ | Partial | ✅ |
| Connectors (Gmail, Calendar, GitHub, Slack…) | ✅ | ✅ | ✅ |
| Spend warning and optional cap | Partial | ✅ | ✅ |
| Backup / export / restore | ❌ | Partial | ✅ |
| Audit log | Partial | Partial | ✅ |
| Search across project | ✅ | Partial | ✅ |
| Bot templates and inheritance | ❌ | Partial | ✅ |
| Pause and emergency stop | ✅ | ✅ | ✅ |
| Multi-bot groups & handoff | ✅ | ✅ | ✅ |
| Browser + terminal + files | ✅ | ✅ | ✅ |
| Coding agent (Claude Code style) | Partial | ✅ | ✅ |
| Domain systems (finance, ecom, accounting, Odoo-style ERP) | ❌ | Partial | ✅ |
| Own email address per bot | ✅ | Via connectors | ✅ |
| Voice | ✅ | ✅ | ✅ |
| Mobile / PWA | ✅ | ✅ | ✅ |
| Self-hostable | ❌ | ✅ | ✅ |
| Open source | ❌ | ✅ | ✅ |

Details: `docs/operations.md`.

## Core capabilities

### Agents
- Named bots with identity, job, personality, model
- Per-bot memory (readable / editable)
- Multiple threads with full history
- Group rooms and bot-to-bot delegation
- Coding in its own folder, like Claude Code: list, read (line numbers), search, edit an exact snippet, write, run commands; steps shown under the reply
- Domain skills: coding, finance, accounting, e-commerce, dropshipping, ERP
- Templates, inheritance, and transfer with or without private data

### Computers
- Always-on cloud computer (browser, terminal, filesystem)
- Docker / Podman isolation
- Live screen + takeover, one controller at a time
- From any device, reach every computer that is powered on
- If a computer is off, the task waits until it is on
- Opt-in host disk, network, Tailscale, SSH, and phone SMS
- Can build and run business systems (CRM, inventory, invoicing, shop)

### Communication & Identity
- Own email address (receive + send)
- Draft or send directly, per action and per user
- Email-triggered routines
- Slack / other messaging presence
- Calendar and tool access
- Credential vault
- Connectors: Gmail and other mail, Calendar, Drive, GitHub, Slack, Notion, shops, bookings
- Pull invoices, orders, and reservations from connected accounts

### Automation
- Scheduled routines (time, day, cron)
- Event / webhook / connector triggers
- Run history and receipts
- Notify on completion, or only when a human must act
- Do not send the same mail, invoice, or order twice

### Notifications
- Phone push and desktop / web
- Action required (approval, question, blocker) vs progress only
- Per user and per project: all, actions only, or silent

### Operations
- Spend warnings and optional hard caps
- Smart scheduled backups, export, restore
- Audit log: invites, spend, approvals, sends
- Search across chats, memory, files, and documents
- Export and delete personal data (legal retention for accounting records)
- Pause and emergency stop

### Access
- Web + PWA + mobile
- Voice notes and calls
- 24/7 even when the laptop is closed
