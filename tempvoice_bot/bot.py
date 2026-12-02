from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from .controls import DeleteRoomConfirmView, RoomActionModal, RoomControlView, WaitingRoomView
from .store import RoomSettings, RoomStore, TemporaryRoom


BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

_database_path = Path(
    os.getenv("TEMPVOICE_DATABASE", str(BASE_DIR / "data" / "tempvoice.sqlite3"))
)
DATABASE_PATH = _database_path if _database_path.is_absolute() else BASE_DIR / _database_path
GUILD_ID = os.getenv("TEMPVOICE_GUILD_ID", "").strip()
log = logging.getLogger("tempvoice")


def _owner_overwrite() -> discord.PermissionOverwrite:
    return discord.PermissionOverwrite(
        view_channel=True,
        connect=True,
        speak=True,
        move_members=True,
        mute_members=True,
        deafen_members=True,
    )


class TempVoiceBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.voice_states = True
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
        )
        self.store = RoomStore(DATABASE_PATH)
        self._room_creation_locks: dict[tuple[int, int], asyncio.Lock] = {}
        self._rooms_recovered = False
        self._register_setup_commands()

    def _register_setup_commands(self) -> None:
        voice = app_commands.Group(
            name="voice",
            description="Set up and manage temporary voice rooms.",
        )

        @voice.command(
            name="setup",
            description="Create a join-to-create channel or register an existing one.",
        )
        @app_commands.guild_only()
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(
            creator_channel="Register an existing voice channel instead of creating one.",
            category="Category for the new join-to-create channel.",
        )
        async def setup(
            interaction: discord.Interaction,
            creator_channel: discord.VoiceChannel | None = None,
            category: discord.CategoryChannel | None = None,
        ) -> None:
            guild = interaction.guild
            if guild is None:
                await interaction.response.send_message(
                    "Run this command inside a server.", ephemeral=True
                )
                return

            await interaction.response.defer(ephemeral=True)
            created_category = False
            created_creator_channel = False
            try:
                if creator_channel is None:
                    if category is None:
                        category = await guild.create_category("Temporary Voice")
                        created_category = True
                    creator_channel = await guild.create_voice_channel(
                        "Create Your Own VC",
                        category=category,
                        overwrites={
                            guild.default_role: discord.PermissionOverwrite(
                                view_channel=True,
                                connect=True,
                            )
                        },
                        reason=f"Temporary voice setup by {interaction.user}",
                    )
                    created_creator_channel = True
                elif category is not None and creator_channel.category_id != category.id:
                    await interaction.followup.send(
                        "The selected creator channel is not inside that category.",
                        ephemeral=True,
                    )
                    return

                await self.store.add_creator_channel(
                    guild.id,
                    creator_channel.id,
                    creator_channel.category_id,
                )
            except (
                aiosqlite.Error,
                discord.Forbidden,
                discord.HTTPException,
            ) as error:
                log.exception("Failed to configure temporary voice in guild %s", guild.id)
                if created_creator_channel and creator_channel is not None:
                    try:
                        await creator_channel.delete(
                            reason="Temporary voice setup failed"
                        )
                    except (discord.Forbidden, discord.HTTPException):
                        log.exception(
                            "Could not remove creator channel %s in guild %s",
                            creator_channel.id,
                            guild.id,
                        )
                if created_category and category is not None:
                    try:
                        await category.delete(reason="Temporary voice setup failed")
                    except (discord.Forbidden, discord.HTTPException):
                        log.exception(
                            "Could not remove empty setup category %s in guild %s",
                            category.id,
                            guild.id,
                        )
                await interaction.followup.send(
                    (
                        "Setup failed while saving configuration. Check database access."
                        if isinstance(error, aiosqlite.Error)
                        else "Setup failed. Check the bot's Manage Channels permission."
                    ),
                    ephemeral=True,
                )
                return

            await interaction.followup.send(
                f"{creator_channel.mention} is now a join-to-create channel. "
                "You can run `/voice setup` again to create another, or use `/voice add` "
                "to register an existing voice channel.",
                ephemeral=True,
            )

        @voice.command(
            name="add",
            description="Register another existing join-to-create voice channel.",
        )
        @app_commands.guild_only()
        @app_commands.checks.has_permissions(manage_guild=True)
        async def setup_add(
            interaction: discord.Interaction,
            creator_channel: discord.VoiceChannel,
        ) -> None:
            guild = interaction.guild
            if guild is None:
                await interaction.response.send_message(
                    "Run this command inside a server.", ephemeral=True
                )
                return
            await self.store.add_creator_channel(
                guild.id,
                creator_channel.id,
                creator_channel.category_id,
            )
            await interaction.response.send_message(
                f"{creator_channel.mention} is now a join-to-create channel.",
                ephemeral=True,
            )

        @voice.command(
            name="remove",
            description="Stop a voice channel from creating temporary rooms.",
        )
        @app_commands.guild_only()
        @app_commands.checks.has_permissions(manage_guild=True)
        async def setup_remove(
            interaction: discord.Interaction,
            creator_channel: discord.VoiceChannel,
        ) -> None:
            guild = interaction.guild
            if guild is None:
                await interaction.response.send_message(
                    "Run this command inside a server.", ephemeral=True
                )
                return
            removed = await self.store.remove_creator_channel(
                guild.id, creator_channel.id
            )
            message = (
                f"{creator_channel.mention} no longer creates temporary rooms."
                if removed
                else "That channel was not configured as a creator channel."
            )
            await interaction.response.send_message(message, ephemeral=True)

        @voice.command(
            name="list",
            description="List this server's join-to-create channels.",
        )
        @app_commands.guild_only()
        @app_commands.checks.has_permissions(manage_guild=True)
        async def setup_list(interaction: discord.Interaction) -> None:
            guild = interaction.guild
            if guild is None:
                await interaction.response.send_message(
                    "Run this command inside a server.", ephemeral=True
                )
                return
            configured = await self.store.creator_channels(guild.id)
            channels = [
                f"<#{channel_id}>"
                for channel_id, _ in configured
                if guild.get_channel(channel_id) is not None
            ]
            message = (
                "Configured creator channels:\n" + "\n".join(channels)
                if channels
                else "No creator channels are configured. Run `/voice setup` first."
            )
            await interaction.response.send_message(message, ephemeral=True)

        @voice.command(name="panel", description="Post another room control panel here.")
        async def panel(interaction: discord.Interaction) -> None:
            authorized = await self._authorized_room(interaction)
            if authorized is None:
                return
            room, channel = authorized
            await interaction.response.defer(ephemeral=True)
            settings = await self.store.room_settings(channel.id)
            await channel.send(
                embed=self._room_embed(room, channel, settings),
                view=RoomControlView(self),
            )
            await interaction.followup.send(
                "Room control panel posted in this voice channel.",
                ephemeral=True,
            )

        @voice.command(name="name", description="Rename your temporary voice room.")
        @app_commands.describe(name="New room name.")
        async def room_name(
            interaction: discord.Interaction, name: str
        ) -> None:
            await self.handle_room_action(interaction, "rename", name)

        @voice.command(name="limit", description="Set the room's user limit.")
        @app_commands.describe(limit="Use 0 for unlimited.")
        async def room_limit(
            interaction: discord.Interaction,
            limit: app_commands.Range[int, 0, 99],
        ) -> None:
            await self.handle_room_action(interaction, "limit", str(limit))

        @voice.command(name="bitrate", description="Set the room bitrate in kbps.")
        @app_commands.describe(bitrate="Maximum depends on server boost level.")
        async def room_bitrate(
            interaction: discord.Interaction,
            bitrate: app_commands.Range[int, 8, 384],
        ) -> None:
            await self.handle_room_action(interaction, "bitrate", str(bitrate))

        @voice.command(
            name="privacy",
            description="Cycle public, locked, and hidden room modes.",
        )
        async def room_privacy(interaction: discord.Interaction) -> None:
            await self.toggle_room_permission(interaction, "privacy")

        @voice.command(
            name="waiting",
            description="Create/manage a lobby where room members approve arrivals.",
        )
        async def room_waiting(interaction: discord.Interaction) -> None:
            await self.toggle_waiting_room(interaction)

        @voice.command(
            name="chat",
            description="Toggle who can write in the voice channel chat.",
        )
        async def room_chat(interaction: discord.Interaction) -> None:
            await self.toggle_room_permission(interaction, "chat")

        @voice.command(name="trust", description="Trust a member to manage this room.")
        async def room_trust(
            interaction: discord.Interaction, member: discord.Member
        ) -> None:
            await self.handle_room_action(
                interaction, "trust", str(member.id)
            )

        @voice.command(
            name="untrust",
            description="Remove a member's trusted room access.",
        )
        async def room_untrust(
            interaction: discord.Interaction, member: discord.Member
        ) -> None:
            await self.handle_room_action(
                interaction, "untrust", str(member.id)
            )

        @voice.command(name="invite", description="Create a room invite link.")
        async def room_invite(interaction: discord.Interaction) -> None:
            await self.handle_room_action(interaction, "invite", "")

        @voice.command(name="kick", description="Move a member out of this room.")
        async def room_kick(
            interaction: discord.Interaction, member: discord.Member
        ) -> None:
            await self.handle_room_action(interaction, "kick", str(member.id))

        @voice.command(name="region", description="Set a voice region, or use auto.")
        async def room_region(
            interaction: discord.Interaction,
            region: app_commands.Range[str, 2, 32],
        ) -> None:
            await self.handle_room_action(interaction, "region", region)

        @voice.command(name="block", description="Block a member from joining.")
        async def room_block(
            interaction: discord.Interaction, member: discord.Member
        ) -> None:
            await self.handle_room_action(interaction, "block", str(member.id))

        @voice.command(name="unblock", description="Allow a blocked member to join.")
        async def room_unblock(
            interaction: discord.Interaction, member: discord.Member
        ) -> None:
            await self.handle_room_action(interaction, "unblock", str(member.id))

        @voice.command(
            name="approve",
            description="Move a waiting member into your temporary room.",
        )
        async def room_approve(
            interaction: discord.Interaction, member: discord.Member
        ) -> None:
            await self.approve_waiting_members(
                interaction,
                None,
                [member],
            )

        @voice.command(name="claim", description="Claim an abandoned room you joined.")
        async def room_claim(interaction: discord.Interaction) -> None:
            await self.claim_room(interaction)

        @voice.command(
            name="transfer",
            description="Transfer room ownership to another member.",
        )
        async def room_transfer(
            interaction: discord.Interaction, member: discord.Member
        ) -> None:
            await self.handle_room_action(
                interaction, "transfer", str(member.id)
            )

        @voice.command(
            name="delete",
            description="Delete your temporary room after confirmation.",
        )
        async def room_delete(interaction: discord.Interaction) -> None:
            await self.confirm_room_deletion(interaction)

        @self.tree.error
        async def on_app_command_error(
            interaction: discord.Interaction,
            error: app_commands.AppCommandError,
        ) -> None:
            original_error = (
                error.original
                if isinstance(error, app_commands.CommandInvokeError)
                else error
            )
            if isinstance(original_error, app_commands.MissingPermissions):
                message = "You need the Manage Server permission to run setup commands."
            elif isinstance(error, app_commands.CheckFailure):
                message = "You don't have permission to run that command."
            else:
                log.error(
                    "Unhandled application command error",
                    exc_info=(
                        type(original_error),
                        original_error,
                        original_error.__traceback__,
                    ),
                )
                message = "The command failed unexpectedly. Please try again."

            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)

        self.tree.add_command(voice)

    async def setup_hook(self) -> None:
        await self.store.initialize()
        self.add_view(RoomControlView(self))
        if GUILD_ID:
            guild = discord.Object(id=int(GUILD_ID))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()

    async def on_ready(self) -> None:
        if not self._rooms_recovered:
            await self._recover_rooms()
            self._rooms_recovered = True
        log.info("Temporary voice bot ready as %s", self.user)

    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        joined_new_channel = after.channel is not None and (
            before.channel is None or before.channel.id != after.channel.id
        )
        if joined_new_channel and not member.bot:
            creator_ids = await self.store.creator_channel_ids(member.guild.id)
            if after.channel.id in creator_ids:
                await self._create_room(member, after.channel)
            waiting_room = await self.store.waiting_room(after.channel.id)
            if waiting_room is not None:
                main_channel = member.guild.get_channel(waiting_room.channel_id)
                if isinstance(main_channel, discord.VoiceChannel):
                    try:
                        await main_channel.send(
                            f"{member.mention} is waiting to join. "
                            "Use the Waiting button or "
                            "`/voice approve member:<member>` to let them in."
                        )
                    except (discord.Forbidden, discord.HTTPException):
                        log.exception(
                            "Could not notify room %s about waiting member %s",
                            main_channel.id,
                            member.id,
                        )

        if before.channel is not None:
            waiting_room = await self.store.waiting_room(before.channel.id)
            if waiting_room is not None:
                main_channel = member.guild.get_channel(waiting_room.channel_id)
                if isinstance(main_channel, discord.VoiceChannel):
                    await self._delete_room_if_empty(main_channel)
            elif isinstance(before.channel, discord.VoiceChannel):
                await self._delete_room_if_empty(before.channel)

    async def on_guild_channel_delete(
        self, channel: discord.abc.GuildChannel
    ) -> None:
        waiting_room = await self.store.waiting_room(channel.id)
        if waiting_room is not None:
            await self.store.set_waiting_room(
                waiting_room.channel_id,
                waiting_channel_id=None,
                enabled=False,
            )
            main_channel = channel.guild.get_channel(waiting_room.channel_id)
            if isinstance(main_channel, discord.VoiceChannel):
                settings = await self.store.room_settings(main_channel.id)
                await self._set_default_connect(
                    main_channel,
                    settings.privacy_mode == "public",
                )
                await self._delete_room_if_empty(main_channel)
        room = await self.store.room(channel.id)
        if room is not None:
            settings = await self.store.room_settings(channel.id)
            waiting_channel = (
                channel.guild.get_channel(settings.waiting_channel_id)
                if settings.waiting_channel_id is not None
                else None
            )
            if isinstance(waiting_channel, discord.VoiceChannel):
                try:
                    await waiting_channel.delete(
                        reason="Temporary room was deleted"
                    )
                except discord.NotFound:
                    pass
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Could not delete waiting room %s",
                        waiting_channel.id,
                    )
        await self.store.remove_creator_channel(channel.guild.id, channel.id)
        await self.store.remove_room(channel.id)

    async def _create_room(
        self, member: discord.Member, creator: discord.VoiceChannel
    ) -> None:
        key = (member.guild.id, member.id)
        lock = self._room_creation_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if (
                member.voice is None
                or member.voice.channel is None
                or member.voice.channel.id != creator.id
            ):
                return

            guild = member.guild
            name = f"{member.display_name.strip() or 'Member'}'s room"[:100]
            overwrites: dict[
                discord.Role | discord.Member, discord.PermissionOverwrite
            ] = {
                guild.default_role: discord.PermissionOverwrite(
                    view_channel=True,
                    connect=True,
                    speak=True,
                ),
                member: _owner_overwrite(),
            }
            if guild.me is not None:
                overwrites[guild.me] = discord.PermissionOverwrite(
                    view_channel=True,
                    connect=True,
                    send_messages=True,
                    embed_links=True,
                    manage_channels=True,
                    manage_roles=True,
                    move_members=True,
                )

            channel: discord.VoiceChannel | None = None
            room_saved = False
            try:
                channel = await guild.create_voice_channel(
                    name,
                    category=creator.category,
                    bitrate=creator.bitrate,
                    overwrites=overwrites,
                    reason=f"Temporary room for {member} created from {creator.id}",
                )
                await self.store.add_room(guild.id, channel.id, member.id)
                room_saved = True
                await member.move_to(channel, reason="Joined a temporary voice room")
            except (aiosqlite.Error, discord.Forbidden, discord.HTTPException):
                log.exception(
                    "Could not create or move member %s into a temporary room in %s",
                    member.id,
                    guild.id,
                )
                if room_saved and channel is not None:
                    try:
                        await self.store.remove_room(channel.id)
                    except aiosqlite.Error:
                        log.exception(
                            "Could not remove failed room %s from the database",
                            channel.id,
                        )
                if channel is not None:
                    try:
                        await channel.delete(reason="Temporary room setup failed")
                    except (discord.Forbidden, discord.HTTPException):
                        log.exception(
                            "Could not remove failed temporary room %s in %s",
                            channel.id,
                            guild.id,
                        )
                try:
                    await member.send(
                        f"I couldn't create a temporary voice room in **{guild.name}**. "
                        "Please ask an admin to check my permissions and database access."
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.info("Could not notify member %s about room creation failure", member.id)
                return

            try:
                settings = await self.store.room_settings(channel.id)
                await channel.send(
                    embed=self._room_embed(
                        TemporaryRoom(guild.id, channel.id, member.id),
                        channel,
                        settings,
                    ),
                    view=RoomControlView(self),
                )
            except (discord.Forbidden, discord.HTTPException):
                log.exception(
                    "Could not send controls in temporary room %s in %s",
                    channel.id,
                    guild.id,
                )

    @staticmethod
    def _room_embed(
        room: TemporaryRoom,
        channel: discord.VoiceChannel,
        settings: RoomSettings,
    ) -> discord.Embed:
        description = (
            f"Owner: <@{room.owner_id}>\n"
            "Change the name, limit, privacy, and room access with the buttons below. "
            "More options are available with `/voice` commands."
        )
        if settings.waiting_enabled and settings.waiting_channel_id is not None:
            description += (
                f"\nWaiting room: <#{settings.waiting_channel_id}>"
            )
        embed = discord.Embed(
            title="TempVoice Interface",
            description=description,
            color=discord.Color.blurple(),
        )
        embed.set_footer(text=f"Room: {channel.name}")
        return embed

    async def _delete_room_if_empty(self, channel: discord.VoiceChannel) -> None:
        room = await self.store.room(channel.id)
        if room is None:
            return

        await asyncio.sleep(0.5)
        settings = await self.store.room_settings(channel.id)
        waiting_channel = (
            channel.guild.get_channel(settings.waiting_channel_id)
            if settings.waiting_channel_id is not None
            else None
        )
        if channel.members or (
            isinstance(waiting_channel, discord.VoiceChannel)
            and waiting_channel.members
        ):
            return
        try:
            await channel.delete(reason="Temporary room is empty")
        except discord.NotFound:
            pass
        except (discord.Forbidden, discord.HTTPException):
            log.exception(
                "Could not delete empty temporary room %s in %s",
                channel.id,
                channel.guild.id,
            )
            return
        if isinstance(waiting_channel, discord.VoiceChannel):
            try:
                await waiting_channel.delete(
                    reason="Temporary voice room is empty"
                )
            except discord.NotFound:
                pass
            except (discord.Forbidden, discord.HTTPException):
                log.exception(
                    "Could not delete waiting room %s in guild %s",
                    waiting_channel.id,
                    channel.guild.id,
                )
        await self.store.remove_room(channel.id)

    async def _recover_rooms(self) -> None:
        for room in await self.store.rooms():
            guild = self.get_guild(room.guild_id)
            channel = guild.get_channel(room.channel_id) if guild else None
            if not isinstance(channel, discord.VoiceChannel):
                await self.store.remove_room(room.channel_id)
                continue
            settings = await self.store.room_settings(channel.id)
            waiting_channel = (
                guild.get_channel(settings.waiting_channel_id)
                if guild is not None and settings.waiting_channel_id is not None
                else None
            )
            if settings.waiting_enabled and not isinstance(
                waiting_channel, discord.VoiceChannel
            ):
                await self.store.set_waiting_room(
                    channel.id,
                    waiting_channel_id=None,
                    enabled=False,
                )
                await self._set_default_connect(
                    channel,
                    settings.privacy_mode == "public",
                )
            if not channel.members:
                await self._delete_room_if_empty(channel)

    async def _authorized_room(
        self, interaction: discord.Interaction
    ) -> tuple[TemporaryRoom, discord.VoiceChannel] | None:
        guild = interaction.guild
        channel = interaction.channel
        user = interaction.user
        if not isinstance(channel, discord.VoiceChannel):
            channel = (
                user.voice.channel
                if isinstance(user, discord.Member)
                and user.voice is not None
                and isinstance(user.voice.channel, discord.VoiceChannel)
                else None
            )
        if guild is None or not isinstance(channel, discord.VoiceChannel):
            await interaction.response.send_message(
                "These controls only work in a temporary voice channel.",
                ephemeral=True,
            )
            return None

        room = await self.store.room(channel.id)
        if room is None:
            await interaction.response.send_message(
                "This channel is not a temporary room managed by this bot.",
                ephemeral=True,
            )
            return None

        is_manager = (
            isinstance(user, discord.Member)
            and (
                user.guild_permissions.manage_channels
                or user.guild_permissions.administrator
            )
        )
        is_trusted = await self.store.is_trusted(channel.id, user.id)
        is_blocked = await self.store.is_blocked(channel.id, user.id)
        if is_blocked and user.id != room.owner_id and not is_manager:
            await interaction.response.send_message(
                "You are blocked from managing or joining this room.",
                ephemeral=True,
            )
            return None
        if user.id != room.owner_id and not is_manager and not is_trusted:
            await interaction.response.send_message(
                "Only this room's owner, a trusted member, or a server "
                "manager can use these controls.",
                ephemeral=True,
            )
            return None
        return room, channel

    async def open_room_modal(
        self,
        interaction: discord.Interaction,
        action: str,
        *,
        title: str,
        label: str,
        placeholder: str,
        max_length: int = 100,
    ) -> None:
        if await self._authorized_room(interaction) is None:
            return
        await interaction.response.send_modal(
            RoomActionModal(
                self,
                action,
                title=title,
                label=label,
                placeholder=placeholder,
                max_length=max_length,
            )
        )

    async def _set_default_connect(
        self, channel: discord.VoiceChannel, allowed: bool
    ) -> None:
        overwrite = channel.overwrites_for(channel.guild.default_role)
        overwrite.connect = allowed
        await channel.set_permissions(
            channel.guild.default_role,
            overwrite=overwrite,
            reason="Temporary voice room access updated",
        )

    async def toggle_room_permission(
        self, interaction: discord.Interaction, permission_name: str
    ) -> None:
        authorized = await self._authorized_room(interaction)
        if authorized is None:
            return
        _, channel = authorized
        settings = await self.store.room_settings(channel.id)
        await interaction.response.defer(ephemeral=True)
        try:
            if permission_name == "privacy":
                modes = ("public", "locked", "hidden")
                mode = modes[(modes.index(settings.privacy_mode) + 1) % len(modes)]
                previous = channel.overwrites_for(channel.guild.default_role)
                default_overwrite = channel.overwrites_for(channel.guild.default_role)
                default_overwrite.connect = (
                    mode == "public" and not settings.waiting_enabled
                )
                default_overwrite.view_channel = mode != "hidden"
                await channel.set_permissions(
                    channel.guild.default_role,
                    overwrite=default_overwrite,
                    reason=f"Room privacy changed by {interaction.user}",
                )
                try:
                    await self.store.set_privacy_mode(channel.id, mode)
                except aiosqlite.Error:
                    try:
                        await channel.set_permissions(
                            channel.guild.default_role,
                            overwrite=previous,
                            reason="Rolling back failed privacy update",
                        )
                    except (discord.Forbidden, discord.HTTPException):
                        log.exception(
                            "Could not roll back privacy setting for %s",
                            channel.id,
                        )
                    raise
                state_message = {
                    "public": "visible and open",
                    "locked": "visible but locked",
                    "hidden": "hidden and locked",
                }[mode]
                message = f"Room privacy is now **{state_message}**."
            elif permission_name == "chat":
                enabled = not settings.chat_enabled
                previous = channel.overwrites_for(channel.guild.default_role)
                overwrite = channel.overwrites_for(channel.guild.default_role)
                overwrite.send_messages = enabled
                await channel.set_permissions(
                    channel.guild.default_role,
                    overwrite=overwrite,
                    reason=f"Room chat toggled by {interaction.user}",
                )
                try:
                    await self.store.set_chat_enabled(channel.id, enabled)
                except aiosqlite.Error:
                    try:
                        await channel.set_permissions(
                            channel.guild.default_role,
                            overwrite=previous,
                            reason="Rolling back failed chat setting",
                        )
                    except (discord.Forbidden, discord.HTTPException):
                        log.exception(
                            "Could not roll back chat setting for %s",
                            channel.id,
                        )
                    raise
                message = "Room chat is enabled." if enabled else "Room chat is disabled."
            else:
                await interaction.followup.send(
                    "Unknown room setting.", ephemeral=True
                )
                return
        except aiosqlite.Error:
            log.exception("Could not save room settings for channel %s", channel.id)
            await interaction.followup.send(
                "I couldn't save that room setting. Check database access.",
                ephemeral=True,
            )
            return
        except (discord.Forbidden, discord.HTTPException):
            log.exception(
                "Failed to update room setting %s in channel %s",
                permission_name,
                channel.id,
            )
            await interaction.followup.send(
                "I couldn't update that room setting. Check Manage Channels and Manage Roles.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(message, ephemeral=True)

    async def toggle_waiting_room(
        self, interaction: discord.Interaction
    ) -> None:
        authorized = await self._authorized_room(interaction)
        if authorized is None:
            return
        _, channel = authorized
        settings = await self.store.room_settings(channel.id)
        waiting_channel = (
            channel.guild.get_channel(settings.waiting_channel_id)
            if settings.waiting_channel_id is not None
            else None
        )
        if settings.waiting_enabled and isinstance(
            waiting_channel, discord.VoiceChannel
        ):
            await interaction.response.send_message(
                f"Waiting room: {waiting_channel.mention}\n"
                "Select members below to approve them, or disable the waiting room.",
                ephemeral=True,
                view=WaitingRoomView(self, channel.id),
            )
            return

        await interaction.response.defer(ephemeral=True)
        created_channel: discord.VoiceChannel | None = None
        permissions_changed = False
        try:
            overwrites: dict[
                discord.Role | discord.Member, discord.PermissionOverwrite
            ] = {
                channel.guild.default_role: discord.PermissionOverwrite(
                    view_channel=True,
                    connect=True,
                    speak=False,
                )
            }
            if channel.guild.me is not None:
                overwrites[channel.guild.me] = discord.PermissionOverwrite(
                    view_channel=True,
                    connect=True,
                    speak=True,
                    send_messages=True,
                    embed_links=True,
                    manage_channels=True,
                    manage_roles=True,
                    move_members=True,
                )
            waiting_name = f"{channel.name[:80]} Waiting Room"[:100]
            created_channel = await channel.guild.create_voice_channel(
                waiting_name,
                category=channel.category,
                bitrate=channel.bitrate,
                overwrites=overwrites,
                reason=f"Waiting lobby for temporary room {channel.id}",
            )
            await self._set_default_connect(channel, False)
            permissions_changed = True
            await self.store.set_waiting_room(
                channel.id,
                waiting_channel_id=created_channel.id,
                enabled=True,
            )
        except aiosqlite.Error:
            log.exception("Could not save waiting room for channel %s", channel.id)
            if permissions_changed:
                try:
                    await self._set_default_connect(
                        channel,
                        settings.privacy_mode == "public"
                        and not settings.waiting_enabled,
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Could not restore room access for channel %s", channel.id
                    )
            if created_channel is not None:
                try:
                    await created_channel.delete(
                        reason="Waiting room setup failed"
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Could not remove waiting room %s", created_channel.id
                    )
            await interaction.followup.send(
                "I couldn't save waiting room settings. Check database access.",
                ephemeral=True,
            )
            return
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Could not create waiting room for channel %s", channel.id)
            if permissions_changed:
                try:
                    await self._set_default_connect(
                        channel,
                        settings.privacy_mode == "public"
                        and not settings.waiting_enabled,
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Could not restore room access for channel %s", channel.id
                    )
            if created_channel is not None:
                try:
                    await created_channel.delete(
                        reason="Waiting room setup failed"
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Could not remove waiting room %s", created_channel.id
                    )
            await interaction.followup.send(
                "I couldn't create the waiting room. Check Manage Channels and Manage Roles.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            f"Waiting room enabled: {created_channel.mention}\n"
            "Members can join this lobby; approve them from this room's panel.",
            ephemeral=True,
        )

    async def approve_waiting_members(
        self,
        interaction: discord.Interaction,
        channel_id: int | None,
        members: list[discord.Member | discord.User],
    ) -> None:
        authorized = await self._authorized_room(interaction)
        if authorized is None:
            return
        _, channel = authorized
        if channel_id is not None and channel.id != channel_id:
            await interaction.response.send_message(
                "Use the waiting-room controls from the room's own panel.",
                ephemeral=True,
            )
            return

        settings = await self.store.room_settings(channel.id)
        waiting_channel = (
            channel.guild.get_channel(settings.waiting_channel_id)
            if settings.waiting_enabled and settings.waiting_channel_id is not None
            else None
        )
        if not isinstance(waiting_channel, discord.VoiceChannel):
            await interaction.response.send_message(
                "This room does not have an active waiting room.",
                ephemeral=True,
            )
            return

        waiting_member_ids = {member.id for member in waiting_channel.members}
        approved: list[discord.Member] = []
        for member in members:
            if (
                isinstance(member, discord.Member)
                and member.id in waiting_member_ids
                and member.voice is not None
                and member.voice.channel is not None
                and member.voice.channel.id == waiting_channel.id
                and not await self.store.is_blocked(channel.id, member.id)
            ):
                approved.append(member)
        if not approved:
            await interaction.response.send_message(
                "Select at least one member currently in the waiting room.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        moved: list[str] = []
        failed: list[str] = []
        for member in approved:
            try:
                overwrite = channel.overwrites_for(member)
                overwrite.view_channel = True
                overwrite.connect = True
                await channel.set_permissions(
                    member,
                    overwrite=overwrite,
                    reason=f"Waiting-room access approved by {interaction.user}",
                )
                await member.move_to(
                    channel,
                    reason=f"Approved by room owner {interaction.user}",
                )
                moved.append(member.mention)
            except (discord.Forbidden, discord.HTTPException):
                log.exception(
                    "Could not approve waiting member %s for room %s",
                    member.id,
                    channel.id,
                )
                failed.append(member.mention)

        result = (
            "Moved into the room: " + ", ".join(moved)
            if moved
            else "No waiting members could be moved."
        )
        if failed:
            result += "\nCould not move: " + ", ".join(failed)
        await interaction.followup.send(result, ephemeral=True)

    async def disable_waiting_room(
        self, interaction: discord.Interaction, channel_id: int
    ) -> None:
        authorized = await self._authorized_room(interaction)
        if authorized is None:
            return
        _, channel = authorized
        if channel.id != channel_id:
            await interaction.response.send_message(
                "Use the waiting-room controls from the room's own panel.",
                ephemeral=True,
            )
            return
        settings = await self.store.room_settings(channel.id)
        waiting_channel = (
            channel.guild.get_channel(settings.waiting_channel_id)
            if settings.waiting_channel_id is not None
            else None
        )
        if not isinstance(waiting_channel, discord.VoiceChannel):
            await interaction.response.defer(ephemeral=True)
            try:
                await self.store.set_waiting_room(
                    channel.id,
                    waiting_channel_id=None,
                    enabled=False,
                )
                await self._set_default_connect(
                    channel, settings.privacy_mode == "public"
                )
            except aiosqlite.Error:
                log.exception(
                    "Could not save disabled waiting-room state for %s",
                    channel.id,
                )
                await interaction.followup.send(
                    "I couldn't save this change. Check database access.",
                    ephemeral=True,
                )
                return
            except (discord.Forbidden, discord.HTTPException):
                log.exception(
                    "Could not restore room access for %s",
                    channel.id,
                )
                await interaction.followup.send(
                    "I couldn't update this room. Check Manage Channels.",
                    ephemeral=True,
                )
                return
            await interaction.followup.send(
                "Waiting room disabled.", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)
        for member in list(waiting_channel.members):
            try:
                if await self.store.is_blocked(channel.id, member.id):
                    await member.move_to(
                        None,
                        reason="Blocked member removed while disabling waiting room",
                    )
                    continue
                overwrite = channel.overwrites_for(member)
                overwrite.view_channel = True
                overwrite.connect = True
                await channel.set_permissions(
                    member,
                    overwrite=overwrite,
                    reason="Waiting room disabled",
                )
                await member.move_to(
                    channel,
                    reason="Waiting room disabled",
                )
            except (discord.Forbidden, discord.HTTPException):
                log.exception(
                    "Could not move waiting member %s while disabling room %s",
                    member.id,
                    channel.id,
                )
                await interaction.followup.send(
                    f"Couldn't move {member.mention}; waiting room remains enabled.",
                    ephemeral=True,
                )
                return

        try:
            await waiting_channel.delete(reason="Waiting room disabled")
            await self._set_default_connect(
                channel, settings.privacy_mode == "public"
            )
            await self.store.set_waiting_room(
                channel.id,
                waiting_channel_id=None,
                enabled=False,
            )
        except aiosqlite.Error:
            log.exception("Could not save waiting-room state for %s", channel.id)
            await interaction.followup.send(
                "Waiting-room changes could not be saved. Check database access.",
                ephemeral=True,
            )
            return
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Could not disable waiting room for %s", channel.id)
            await interaction.followup.send(
                "I couldn't finish disabling the waiting room. Check Manage Channels.",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            "Waiting room disabled; waiting members were moved into the room.",
            ephemeral=True,
        )

    async def confirm_room_deletion(
        self, interaction: discord.Interaction
    ) -> None:
        authorized = await self._authorized_room(interaction)
        if authorized is None:
            return
        room, channel = authorized
        if not self._is_room_owner_or_manager(interaction, room):
            await interaction.response.send_message(
                "Only the room owner or a server manager can delete this room.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"Delete **{channel.name}** and its waiting room? This disconnects everyone in them.",
            ephemeral=True,
            view=DeleteRoomConfirmView(self, channel.id),
        )

    async def delete_room(
        self, interaction: discord.Interaction, channel_id: int
    ) -> None:
        authorized = await self._authorized_room(interaction)
        if authorized is None:
            return
        room, channel = authorized
        if channel.id != channel_id:
            await interaction.response.send_message(
                "This delete confirmation belongs to another room.",
                ephemeral=True,
            )
            return
        if not self._is_room_owner_or_manager(interaction, room):
            await interaction.response.send_message(
                "Only the room owner or a server manager can delete this room.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        settings = await self.store.room_settings(channel.id)
        waiting_channel = (
            channel.guild.get_channel(settings.waiting_channel_id)
            if settings.waiting_channel_id is not None
            else None
        )
        if isinstance(waiting_channel, discord.VoiceChannel):
            try:
                await waiting_channel.delete(
                    reason=f"Temporary room deleted by {interaction.user}"
                )
            except discord.NotFound:
                pass
            except (discord.Forbidden, discord.HTTPException):
                log.exception(
                    "Could not delete waiting room %s", waiting_channel.id
                )
                await interaction.followup.send(
                    "I couldn't delete the waiting room. Check Manage Channels permission.",
                    ephemeral=True,
                )
                return

        try:
            await channel.delete(
                reason=f"Temporary room deleted by {interaction.user}"
            )
        except discord.NotFound:
            pass
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Could not delete temporary room %s", channel.id)
            await interaction.followup.send(
                "I couldn't delete this room. Check Manage Channels permission.",
                ephemeral=True,
            )
            return

        try:
            await self.store.remove_room(channel.id)
        except aiosqlite.Error:
            log.exception("Could not remove deleted room %s from storage", channel.id)
            await interaction.followup.send(
                "The room was deleted, but its saved settings could not be cleared.",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            "Temporary room deleted.", ephemeral=True
        )

    async def claim_room(self, interaction: discord.Interaction) -> None:
        authorized = await self._authorized_room_for_claim(interaction)
        if authorized is None:
            return
        room, channel, member = authorized
        if any(voice_member.id == room.owner_id for voice_member in channel.members):
            await interaction.response.send_message(
                "The current owner is still in the room.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await self._transfer_room_owner(
                room,
                channel,
                member,
                reason=f"Temporary room claimed by {member}",
            )
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Failed to grant room ownership in channel %s", channel.id)
            await interaction.followup.send(
                "I couldn't transfer the room permissions. Check my Manage Channels permission.",
                ephemeral=True,
            )
            return
        except aiosqlite.Error:
            log.exception("Could not save room ownership in channel %s", channel.id)
            await interaction.followup.send(
                "I couldn't save the new room owner. Check database access.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            "You are now the owner of this temporary room.",
            ephemeral=True,
        )

    async def _transfer_room_owner(
        self,
        room: TemporaryRoom,
        channel: discord.VoiceChannel,
        new_owner: discord.Member,
        *,
        reason: str,
    ) -> None:
        previous_new_owner_overwrite = channel.overwrites_for(new_owner)
        new_owner_overwrite = channel.overwrites_for(new_owner)
        new_owner_overwrite.view_channel = True
        new_owner_overwrite.connect = True
        new_owner_overwrite.speak = True
        new_owner_overwrite.move_members = True
        new_owner_overwrite.mute_members = True
        new_owner_overwrite.deafen_members = True
        await channel.set_permissions(
            new_owner,
            overwrite=new_owner_overwrite,
            reason=reason,
        )

        old_owner = channel.guild.get_member(room.owner_id)
        previous_old_owner_overwrite: discord.PermissionOverwrite | None = None
        if old_owner is not None and old_owner.id != new_owner.id:
            previous_old_owner_overwrite = channel.overwrites_for(old_owner)
            old_owner_overwrite = channel.overwrites_for(old_owner)
            for permission in (
                "move_members",
                "mute_members",
                "deafen_members",
            ):
                setattr(old_owner_overwrite, permission, None)
            try:
                await channel.set_permissions(
                    old_owner,
                    overwrite=old_owner_overwrite,
                    reason=f"Room ownership transferred to {new_owner}",
                )
            except (discord.Forbidden, discord.HTTPException):
                try:
                    await channel.set_permissions(
                        new_owner,
                        overwrite=previous_new_owner_overwrite,
                        reason="Rolling back failed room ownership transfer",
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Could not roll back owner permissions in channel %s",
                        channel.id,
                    )
                raise

        try:
            await self.store.transfer_room(channel.id, new_owner.id)
        except aiosqlite.Error:
            if old_owner is not None and previous_old_owner_overwrite is not None:
                try:
                    await channel.set_permissions(
                        old_owner,
                        overwrite=previous_old_owner_overwrite,
                        reason="Rolling back failed room ownership transfer",
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Could not restore former owner permissions in channel %s",
                        channel.id,
                    )
            try:
                await channel.set_permissions(
                    new_owner,
                    overwrite=previous_new_owner_overwrite,
                    reason="Rolling back failed room ownership transfer",
                )
            except (discord.Forbidden, discord.HTTPException):
                log.exception(
                    "Could not roll back owner permissions in channel %s",
                    channel.id,
                )
            raise

    async def _authorized_room_for_claim(
        self, interaction: discord.Interaction
    ) -> tuple[TemporaryRoom, discord.VoiceChannel, discord.Member] | None:
        guild = interaction.guild
        channel = interaction.channel
        member = interaction.user
        if not isinstance(channel, discord.VoiceChannel) and isinstance(
            member, discord.Member
        ):
            channel = (
                member.voice.channel
                if member.voice is not None
                and isinstance(member.voice.channel, discord.VoiceChannel)
                else None
            )
        if (
            guild is None
            or not isinstance(channel, discord.VoiceChannel)
            or not isinstance(member, discord.Member)
        ):
            await interaction.response.send_message(
                "Claim is only available to a member in a temporary voice room.",
                ephemeral=True,
            )
            return None
        room = await self.store.room(channel.id)
        if room is None:
            await interaction.response.send_message(
                "This channel is not a temporary room managed by this bot.",
                ephemeral=True,
            )
            return None
        if await self.store.is_blocked(channel.id, member.id):
            await interaction.response.send_message(
                "You are blocked from this room and cannot claim it.",
                ephemeral=True,
            )
            return None
        if member.id not in {voice_member.id for voice_member in channel.members}:
            await interaction.response.send_message(
                "Join the room before claiming it.",
                ephemeral=True,
            )
            return None
        if member.id == room.owner_id:
            await interaction.response.send_message(
                "You already own this room.",
                ephemeral=True,
            )
            return None
        return room, channel, member

    async def handle_room_action(
        self,
        interaction: discord.Interaction,
        action: str,
        value: str,
    ) -> None:
        authorized = await self._authorized_room(interaction)
        if authorized is None:
            return
        room, channel = authorized
        is_room_admin = self._is_room_owner_or_manager(interaction, room)
        if action in {"transfer", "trust", "untrust"} and not is_room_admin:
            await interaction.response.send_message(
                "Only the room owner or a server manager can change these permissions.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            if action == "rename":
                name = value.strip()
                if not name or len(name) > 100:
                    await interaction.followup.send(
                        "Room names must contain 1 to 100 characters.",
                        ephemeral=True,
                    )
                    return
                await channel.edit(name=name, reason=f"Renamed by {interaction.user}")
                response = f"Room renamed to **{discord.utils.escape_markdown(name)}**."
            elif action == "limit":
                limit = int(value.strip())
                if not 0 <= limit <= 99:
                    raise ValueError
                await channel.edit(
                    user_limit=limit,
                    reason=f"User limit changed by {interaction.user}",
                )
                response = f"Room user limit set to **{limit or 'unlimited'}**."
            elif action == "bitrate":
                bitrate = int(value.strip())
                if not 8 <= bitrate <= 384:
                    raise ValueError
                await channel.edit(
                    bitrate=bitrate * 1000,
                    reason=f"Bitrate changed by {interaction.user}",
                )
                response = f"Room bitrate set to **{bitrate} kbps**."
            elif action == "region":
                region = value.strip().lower()
                if region != "auto" and (
                    len(region) > 32
                    or not region.replace("-", "").isalnum()
                ):
                    raise ValueError
                await channel.edit(
                    rtc_region=None if region == "auto" else region,
                    reason=f"Voice region changed by {interaction.user}",
                )
                response = (
                    "Voice region set to automatic."
                    if region == "auto"
                    else f"Voice region set to **{region}**."
                )
            elif action == "invite":
                invite = await channel.create_invite(
                    max_age=3600,
                    max_uses=0,
                    unique=True,
                    reason=f"Room invite created by {interaction.user}",
                )
                response = f"Room invite (expires in 1 hour): {invite.url}"
            elif action in {
                "transfer",
                "trust",
                "untrust",
                "block",
                "unblock",
                "kick",
            }:
                target = await self._resolve_member(interaction.guild, value)
                if target is None:
                    await interaction.followup.send(
                        "I couldn't find that member in this server. Check the user ID.",
                        ephemeral=True,
                    )
                    return
                if target.bot:
                    await interaction.followup.send(
                        "This action is only available for server members.",
                        ephemeral=True,
                    )
                    return
                response = await self._apply_member_action(
                    interaction,
                    room,
                    channel,
                    target,
                    action,
                )
                if response is None:
                    return
            else:
                await interaction.followup.send(
                    "Unknown room action.", ephemeral=True
                )
                return
        except ValueError:
            message = (
                "Enter a whole number in the allowed range (0-99)."
                if action == "limit"
                else (
                    "Enter a whole number in the allowed range (8-384)."
                    if action == "bitrate"
                    else "Enter a valid Discord voice region, or `auto`."
                )
            )
            await interaction.followup.send(
                message,
                ephemeral=True,
            )
            return
        except aiosqlite.Error:
            log.exception(
                "Could not save room action %s in channel %s",
                action,
                channel.id,
            )
            await interaction.followup.send(
                "I couldn't save that room change. Check database access.",
                ephemeral=True,
            )
            return
        except discord.Forbidden:
            log.warning(
                "Bot lacks permission for room action %s in channel %s",
                action,
                channel.id,
            )
            await interaction.followup.send(
                "I don't have permission for that action. Check Manage Channels, "
                "Manage Roles, Move Members, and Create Invite.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            log.exception("Room action %s failed in channel %s", action, channel.id)
            await interaction.followup.send(
                "That room update failed. Please try again.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(response, ephemeral=True)

    @staticmethod
    def _is_room_owner_or_manager(
        interaction: discord.Interaction,
        room: TemporaryRoom,
    ) -> bool:
        user = interaction.user
        return user.id == room.owner_id or (
            isinstance(user, discord.Member)
            and (
                user.guild_permissions.manage_channels
                or user.guild_permissions.administrator
            )
        )

    async def _apply_member_action(
        self,
        interaction: discord.Interaction,
        room: TemporaryRoom,
        channel: discord.VoiceChannel,
        target: discord.Member,
        action: str,
    ) -> str | None:
        if action == "transfer":
            if target.id == room.owner_id:
                return "That member already owns this room."
            if await self.store.is_blocked(channel.id, target.id):
                return "Unblock the new owner before transferring this room."
            await self._transfer_room_owner(
                room,
                channel,
                target,
                reason=f"Room ownership transferred by {interaction.user}",
            )
            return f"Room ownership transferred to {target.mention}."

        if action == "trust":
            if target.id == room.owner_id:
                return "The current owner is already trusted."
            if await self.store.is_blocked(channel.id, target.id):
                return "Unblock this member before trusting them."
            previous = channel.overwrites_for(target)
            overwrite = channel.overwrites_for(target)
            overwrite.view_channel = True
            overwrite.connect = True
            await channel.set_permissions(
                target,
                overwrite=overwrite,
                reason=f"Member trusted by room owner {interaction.user}",
            )
            try:
                await self.store.trust_member(channel.id, target.id)
            except aiosqlite.Error:
                try:
                    await channel.set_permissions(
                        target,
                        overwrite=previous,
                        reason="Rolling back failed trust update",
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Could not roll back trust permissions in room %s",
                        channel.id,
                    )
                raise
            return f"{target.mention} is trusted and can manage this room."

        if action == "untrust":
            if target.id == room.owner_id:
                return "The room owner cannot be untrusted."
            is_blocked = await self.store.is_blocked(channel.id, target.id)
            previous = channel.overwrites_for(target)
            overwrite = channel.overwrites_for(target)
            overwrite.view_channel = None
            overwrite.connect = False if is_blocked else None
            await channel.set_permissions(
                target,
                overwrite=overwrite,
                reason=f"Trusted access removed by {interaction.user}",
            )
            try:
                removed = await self.store.untrust_member(channel.id, target.id)
            except aiosqlite.Error:
                try:
                    await channel.set_permissions(
                        target,
                        overwrite=previous,
                        reason="Rolling back failed untrust update",
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Could not roll back untrust permissions in room %s",
                        channel.id,
                    )
                raise
            return (
                f"{target.mention} is no longer trusted."
                if removed
                else f"{target.mention} was not trusted."
            )

        if action == "block":
            if target.id == room.owner_id:
                return "The room owner cannot be blocked."
            previous = channel.overwrites_for(target)
            overwrite = channel.overwrites_for(target)
            overwrite.connect = False
            await channel.set_permissions(
                target,
                overwrite=overwrite,
                reason=f"Member blocked by room owner {interaction.user}",
            )
            settings = await self.store.room_settings(channel.id)
            waiting_channel = (
                channel.guild.get_channel(settings.waiting_channel_id)
                if settings.waiting_channel_id is not None
                else None
            )
            if isinstance(waiting_channel, discord.VoiceChannel):
                previous_waiting = waiting_channel.overwrites_for(target)
                waiting_overwrite = waiting_channel.overwrites_for(target)
                waiting_overwrite.connect = False
                await waiting_channel.set_permissions(
                    target,
                    overwrite=waiting_overwrite,
                    reason=f"Member blocked by room owner {interaction.user}",
                )
            try:
                await self.store.block_member(channel.id, target.id)
            except aiosqlite.Error:
                if isinstance(waiting_channel, discord.VoiceChannel):
                    try:
                        await waiting_channel.set_permissions(
                            target,
                            overwrite=previous_waiting,
                            reason="Rolling back failed block update",
                        )
                    except (discord.Forbidden, discord.HTTPException):
                        log.exception(
                            "Could not roll back waiting-room block in %s",
                            waiting_channel.id,
                        )
                try:
                    await channel.set_permissions(
                        target,
                        overwrite=previous,
                        reason="Rolling back failed block update",
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Could not roll back block permissions in room %s",
                        channel.id,
                    )
                raise
            if (
                target.voice is not None
                and target.voice.channel is not None
                and target.voice.channel.id
                in {
                    channel.id,
                    settings.waiting_channel_id,
                }
            ):
                await target.move_to(
                    None,
                    reason=f"Removed from room by owner {interaction.user}",
                )
            return f"{target.mention} is blocked from joining this room."

        if action == "unblock":
            if target.id == room.owner_id:
                return "The room owner cannot be blocked."
            previous = channel.overwrites_for(target)
            overwrite = channel.overwrites_for(target)
            overwrite.connect = None
            await channel.set_permissions(
                target,
                overwrite=overwrite,
                reason=f"Member unblocked by room owner {interaction.user}",
            )
            settings = await self.store.room_settings(channel.id)
            waiting_channel = (
                channel.guild.get_channel(settings.waiting_channel_id)
                if settings.waiting_channel_id is not None
                else None
            )
            if isinstance(waiting_channel, discord.VoiceChannel):
                previous_waiting = waiting_channel.overwrites_for(target)
                waiting_overwrite = waiting_channel.overwrites_for(target)
                waiting_overwrite.connect = None
                await waiting_channel.set_permissions(
                    target,
                    overwrite=waiting_overwrite,
                    reason=f"Member unblocked by room owner {interaction.user}",
                )
            try:
                removed = await self.store.unblock_member(channel.id, target.id)
            except aiosqlite.Error:
                if isinstance(waiting_channel, discord.VoiceChannel):
                    try:
                        await waiting_channel.set_permissions(
                            target,
                            overwrite=previous_waiting,
                            reason="Rolling back failed unblock update",
                        )
                    except (discord.Forbidden, discord.HTTPException):
                        log.exception(
                            "Could not roll back waiting-room unblock in %s",
                            waiting_channel.id,
                        )
                try:
                    await channel.set_permissions(
                        target,
                        overwrite=previous,
                        reason="Rolling back failed unblock update",
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.exception(
                        "Could not roll back unblock permissions in room %s",
                        channel.id,
                    )
                raise
            return (
                f"{target.mention} can join this room again."
                if removed
                else f"{target.mention} was not blocked."
            )

        if action == "kick":
            if (
                target.voice is None
                or target.voice.channel is None
                or target.voice.channel.id != channel.id
            ):
                return f"{target.mention} is not in this room."
            await target.move_to(
                None,
                reason=f"Removed from room by owner {interaction.user}",
            )
            return f"{target.mention} was moved out of the room."

        return None

    @staticmethod
    async def _resolve_member(
        guild: discord.Guild | None, raw_id: str
    ) -> discord.Member | None:
        if guild is None:
            return None
        try:
            member_id = int(raw_id.strip().strip("<@!>"))
        except ValueError:
            return None
        member = guild.get_member(member_id)
        if member is not None:
            return member
        try:
            return await guild.fetch_member(member_id)
        except discord.NotFound:
            return None


def main() -> None:
    token = os.getenv("TEMPVOICE_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "Set TEMPVOICE_TOKEN in .env before starting the bot."
        )

    logging.basicConfig(
        level=os.getenv("TEMPVOICE_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(_run_service(token))


async def _handle_health_request(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    bot: TempVoiceBot,
) -> None:
    try:
        request_line = await asyncio.wait_for(reader.readline(), timeout=5)
        parts = request_line.decode("ascii", "replace").split()
        if len(parts) < 2:
            status, reason = 400, "Bad Request"
            body = b'{"error":"invalid request"}'
        elif parts[0] not in {"GET", "HEAD"}:
            status, reason = 405, "Method Not Allowed"
            body = b'{"error":"method not allowed"}'
        elif parts[1].split("?", 1)[0] in {"/", "/health"}:
            status, reason = 200, "OK"
            body = (
                b'{"service":"inf-temp-voice","discord_ready":'
                + (b"true" if bot.is_ready() else b"false")
                + b"}"
            )
        else:
            status, reason = 404, "Not Found"
            body = b'{"error":"not found"}'

        response_body = b"" if parts and parts[0] == "HEAD" else body
        writer.write(
            f"HTTP/1.1 {status} {reason}\r\n".encode("ascii")
            + b"Content-Type: application/json\r\n"
            + f"Content-Length: {len(body)}\r\n".encode("ascii")
            + b"Connection: close\r\n\r\n"
            + response_body
        )
        await writer.drain()
    except asyncio.TimeoutError:
        log.debug("Health-check request timed out")
    except ConnectionError:
        log.debug("Health-check client disconnected")
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except ConnectionError:
            log.debug("Health-check connection closed by client")


async def _run_service(token: str) -> None:
    bot = TempVoiceBot()
    port = int(os.getenv("PORT", "10000"))
    server = await asyncio.start_server(
        lambda reader, writer: _handle_health_request(reader, writer, bot),
        host="0.0.0.0",
        port=port,
    )
    log.info("Health endpoint listening on port %s", port)
    try:
        await bot.start(token)
    finally:
        server.close()
        await server.wait_closed()
        await bot.close()


if __name__ == "__main__":
    main()
