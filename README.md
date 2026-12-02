# Standalone Temporary Voice Bot

This is a standalone Discord bot. Members join **Create Your Own VC** to get their own temporary voice room; the bot moves them there and posts a persistent control panel in that room's voice chat.

## Features

- Joining a creator channel creates a room and moves the member into it.
- Empty temporary rooms are deleted; active rooms survive bot restarts.
- `/voice setup` creates a category and **Create Your Own VC** channel, or registers an existing voice channel.
- `/voice add`, `/voice remove`, and `/voice list` manage multiple creator channels per server.
- Every generated room gets a persistent button panel: rename, user limit, privacy (public/locked/hidden), waiting-room approvals, chat, trust/untrust, invite, kick, region, block/unblock, claim, transfer, and delete.
- The same actions are available as `/voice` subcommands; `/voice panel` posts another control panel.
- Room ownership, creator channels, trusted/blocked members, and settings are stored in SQLite.

## Create and invite the bot

1. Create a **new application and bot user** in the Discord Developer Portal. Do not reuse the REM-AIO token.
2. Invite it with the `bot` and `applications.commands` scopes.
3. Grant it **Manage Channels**, **Manage Roles**, **Move Members**, **Create Invite**, **View Channels**, **Connect**, **Send Messages**, and **Embed Links**.
4. Copy `.env.example` to `.env` and set `TEMPVOICE_TOKEN`. Never commit or share the token.

No privileged Gateway intents are required. The bot uses guild and voice-state events.

## Run

From the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -m tempvoice_bot.bot
```

Set `TEMPVOICE_GUILD_ID` while developing to make slash commands available in one server quickly. Leave it empty to sync globally.

## Set up a server

- Run `/voice setup` to create a `Temporary Voice` category and a `Create Your Own VC` channel.
- Or run `/voice setup creator_channel:<channel>` to register an existing voice channel.
- Use `/voice add`, `/voice remove`, and `/voice list` for additional creator channels.

Members join a creator channel to receive their room. The control panel appears in that temporary voice channel's text chat. Only the room owner, trusted members, and server managers can use controls; another room member can claim an abandoned room.

## Deploy on Render 24/7

The included `render.yaml` defines a **Web Service** that runs the Discord bot and serves `/health` for Render health checks and UptimeRobot. The service listens on Render's `PORT` environment variable. Connect this repository to Render and create a Blueprint from the repository. Set `TEMPVOICE_TOKEN` as a secret environment variable when prompted; do not put the bot token in Git.

A persistent disk is included for SQLite, so the Blueprint uses a paid Render plan. Configure UptimeRobot to monitor `https://<your-service>.onrender.com/health` if you want an external keep-alive check. Render's free service and ephemeral filesystem do not guarantee always-on operation or preserve the bot's saved room configuration. After deployment, invite the bot to Discord and run `/voice setup`.

## Permissions and limits

The bot must be able to create and delete voice channels, edit permission overwrites, move members, create invites, and send a message in voice-channel chat. A server may also limit the maximum bitrate based on its boost tier; a requested bitrate above that limit will be rejected by Discord.
