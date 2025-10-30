# Telegram Membership Management Bot

This project implements a Telegram bot for administering a closed supergroup with limited‑time access.

## Features

* Automatically registers new members when they join a supergroup and records the time of entry (`joined_at_utc`).
* Calculates an expiry date (`expires_at_utc`) 30 days after joining and schedules removal of the member when the deadline is reached.
* Persists membership information in a SQL database (SQLite by default) using SQLAlchemy.
* Provides administrator commands:
  * `/today` – show members who joined “today” (relative to the administrator’s time zone).
  * `/extend <selector> <N|+N>` – extend a member’s access by `N` days or add `N` days to their current expiry.  Selectors can be `@username`, numeric user ID or phone number (E.164 format) if known.
  * `/set <selector> <N>` – set a new expiry date `N` days from the current moment.
  * `/info <selector>` – view membership information including join and expiry times.
* Notifies the owner about join and removal events.
* Restores scheduled removal tasks on restart so no one overstays after downtime.

## Quick Start

1. **Install dependencies**

   From within the project directory, install the required Python packages (Python 3.11+ is recommended):

   ```bash
   pip install -r requirements.txt
   ```

2. **Configure the bot**

   Create a `.env` file in the project root with your Telegram bot token and admin IDs:

   ```env
   TELEGRAM_TOKEN=7081847108:AAF6N5_fXaJnaT_PeTc_foO6b8S5xooEBis
   ADMIN_IDS=123456789,987654321  # comma‑separated list of Telegram user IDs who can use admin commands
   OWNER_ID=123456789             # the primary owner who receives notifications
   TIMEZONE=Europe/Amsterdam
   DATABASE_URL=sqlite:///./bot.db
   ```

3. **Run the bot**

   Simply execute the `main.py` script.  By default, the bot uses long‑polling to receive updates:

   ```bash
   python -m telegram_bot.main
   ```

   The bot will create a local SQLite database (`bot.db`) on first run, schedule expiry tasks and start listening for updates.  Invite it to your supergroup and grant it administrator permissions (kick members, manage invite links, read service messages).

4. **Using admin commands**

* `/today` – list members who joined today (in your configured time zone).
* `/extend <@username|id|phone> <N|+N>` – extend or set a member’s expiry.  Using `+N` adds days to the current expiry; using `N` without a `+` sets a new expiry N days from now.
* `/set <@username|id|phone> <N>` – set the member’s expiry to N days from now.
* `/info <@username|id|phone>` – show join and expiry information.

## Notes

* The project is designed as an MVP and does not implement every feature described in the extended specification (such as CSV export or full webhook integration).  It lays the foundation for such features and provides a solid example of structuring a Telegram bot with persistence, scheduling and administrative capabilities.
* To deploy using webhooks instead of long‑polling, you can integrate the `Application` instance into a FastAPI app and set up a webhook route.  See `telegram_bot/main.py` for an example of how to do this.
