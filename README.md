# Blood Oath Discord Bot

A modular Discord bot built with Python and `discord.py` for server management, tickets, moderation, payments, giveaways, leveling, and optional AI features.

## Features

### Core Features

- Modular Cog architecture
- Prefix commands
- Slash commands
- Server configuration
- Logging
- Ticket management
- Moderation
- Giveaways
- Leveling and XP
- Wallet management
- Payment verification
- Webhook support

### Ticket System

The existing `cogs/tickets.py` handles the main ticket system.

Supported ticket types:

- 🛒 Purchase
- 🛠️ Support
- 🚨 Report
- 🤝 Partnership
- 💱 Currency Exchange
- 🎁 ID Claim Reward

`smart_ticket.py` is an additional AI feature and does not replace `tickets.py`.

### Moderation

The bot supports:

- Kick
- Ban
- Unban
- Timeout / Mute
- Warnings
- Warning management
- Message purge
- Channel lock/unlock
- Quarantine
- Quarantine management

### Leveling

- XP tracking
- User rank
- XP leaderboard
- Level-up announcements
- Level-based roles
- Administrator XP management

### Giveaways

- Create giveaways
- Track participants
- Select winners
- Persistent giveaway data

### Wallet & Payments

The bot includes wallet and payment-related functionality for supported cryptocurrencies.

Payment functionality depends on the configured wallet and payment modules.

### Payment Verification

The verification system can monitor supported blockchain transactions.

Currently supported:

- Litecoin (LTC)
- Solana (SOL)

Verification supports:

- Payment monitoring
- Transaction detection
- Transaction confirmation
- Verification sessions
- Session cancellation
- Session timeout
- Transaction history through the verification database

---

# AI Features

AI functionality is optional and works alongside the existing bot functionality.

```text
cogs/
├── ai_support.py
├── ai_moderation.py
└── smart_ticket.py

utils/
└── ai_utils.py

ai/
└── knowledge.json