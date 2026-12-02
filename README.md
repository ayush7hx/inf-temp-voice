# Standalone Temporary Voice Bot

This is a separate bot application from REM-AIO. It creates temporary voice rooms from configured creator channels and posts an interactive control panel in each room's voice chat.

## Features

- Joining a creator channel creates a room and moves the member into it.
- Empty temporary rooms are deleted; active rooms survive bot restarts.
- `/setup` creates a category and creator channel, or registers an existing voice channel.
- `/setup_add`, `/setup_remove`, and `/setup_list` manage multiple creator channels per server.
- Room controls support rename, user limit, bitrate, lock/unlock, hide/show, ownership transfer, claiming an abandoned room, allowing/blocking a member, and kicking a member.
- Room ownership and creator-channel configuration are stored in SQLite.

## Create and invite the bot

1. Create a **new application and bot user** in the Discord Developer Portal. Do not reuse the REM-AIO token.
2. Invite it with the `bot` and `applications.commands` scopes.
3. Grant it **Manage Channels**, **Manage Roles**, **Move Members**, **View Channels**, **Connect**, **Send Messages**, and **Embed Links**.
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

- Run `/setup` to create a `Temporary Voice` category and a `Join to Create` channel.
- Run `/setup` with an existing voice channel to register it instead.
- Run `/setup_add` to register additional creator channels, `/setup_remove` to unregister one, and `/setup_list` to view the current list.

Members join a creator channel to receive their room. The control panel appears in that temporary voice channel's text chat. Only the room owner and server managers can use the controls, except another room member can claim an abandoned room.

## Permissions and limits

The bot must be able to create and delete voice channels, move members, and send a message in voice-channel chat. A server may also limit the maximum bitrate based on its boost tier; a requested bitrate above that limit will be rejected by Discord.
