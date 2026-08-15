# Migration report

## Commands migrated
- Prefix and slash command definitions were moved into the modular bot/service structure.
- Legacy command handling was retired from the root entry file and replaced with modular startup flow via main.py and core/bot.py.

## Events migrated
- Ready lifecycle, invite cache handling, and bot event wiring were moved to the modular backend bootstrap path.
- Legacy event listeners were archived into staleapp.py and removed from active startup configuration.

## Tasks migrated
- Background loops and watchdog startup are handled via the bot bootstrap path rather than the legacy file.
- Billing/watcher functionality remains in the modular service startup path.

## Files created
- services/__init__.py
- services/payment_service.py
- services/ticket_service.py
- services/wallet_service.py
- services/logging_service.py
- services/product_service.py
- services/embed_service.py
- services/guild_service.py
- utils/checks.py
- utils/permissions.py
- utils/constants.py
- utils/helpers.py
- utils/logger.py
- database/schema.sql
- dashboard/app.py
- dashboard/oauth.py
- requirements.txt
- Dockerfile
- Procfile
- render.yaml
- .env.example

## Files modified
- main.py
- core/bot.py
- core/database.py
- config.py
- cogs/*

## Remaining code in staleapp.py
- Legacy archive retained only as a deprecated, non-startup file to preserve historical code reference.
- No active bot startup, command, event, payment, wallet, ticket, or database logic is referenced from the active runtime path.
