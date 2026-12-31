# Test Shop Bot

An original, minimal Telegram shop prototype for the first end-to-end test.

## Features
- Telegram inline button colors: blue (primary), green (success), and red (danger)
- Optional Telegram Premium custom emoji icons on buttons
- English customer menu and product catalog
- Two sample products seeded automatically on first launch
- Admin dashboard inside Telegram (`/admin`)
- Add products, enable/disable products, and configure BTC/LTC wallet addresses
- Customer orders and manual admin approve/reject workflow
- SQLite persistence

## Payment test mode
BTC and LTC are selectable payment methods. If a wallet address is not configured, the bot clearly labels the order as test mode. This prototype does **not** connect to a blockchain or payment processor and does not automatically verify transactions. Every order requires manual admin review. Do not use it to claim a payment has been received.

## Run locally
Python 3.11+ is recommended.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export BOT_TOKEN="your-telegram-bot-token"
export ADMIN_IDS="123456789"
python main.py
```

On Windows PowerShell, use:
```powershell
$env:BOT_TOKEN="your-telegram-bot-token"
$env:ADMIN_IDS="123456789"
python main.py
```

## Railway
Deploy this repository as a Python service. Set these variables in Railway:
- `BOT_TOKEN`: token from BotFather
- `ADMIN_IDS`: comma-separated numeric Telegram user IDs, e.g. `123456789,987654321`
- Optional `DB_PATH`: SQLite file path (default `shop.sqlite3`)
- Optional Premium button icon IDs: `EMOJI_SHOP`, `EMOJI_ORDERS`, `EMOJI_ADMIN`, `EMOJI_PAYMENTS`, `EMOJI_BACK`, `EMOJI_BUY`, `EMOJI_APPROVE`, `EMOJI_REJECT`, `EMOJI_ADD`. Set each to a Telegram `custom_emoji_id` from your chosen emoji pack. The bot owner's Telegram Premium eligibility is required for custom emoji icons.

Set the start command to `python main.py`. Attach a persistent volume and set `DB_PATH` to a path on that volume before relying on the bot for persistent orders. Never commit secrets or wallet private keys.

## Admin
Send `/admin` from an ID listed in `ADMIN_IDS`. Product prices are stored in USD. Wallet addresses can be entered from Payment settings. Approval is manual.
