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

from .controls import RoomActionModal, RoomControlView
from .store import RoomStore, TemporaryRoom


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
        @app_commands.command(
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
                        "Join to Create",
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
                "You can run `/setup` again to create another, or use `/setup_add` "
                "to register an existing voice channel.",
                ephemeral=True,
            )

        @app_commands.command(
            name="setup_add",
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

        @app_commands.command(
            name="setup_remove",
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

        @app_commands.command(
            name="setup_list",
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
                else "No creator channels are configured. Run `/setup` first."
            )
            await interaction.response.send_message(message, ephemeral=True)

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

        self.tree.add_command(setup)
        self.tree.add_command(setup_add)
        self.tree.add_command(setup_remove)
        self.tree.add_command(setup_list)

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
        if after.channel is not None and not member.bot:
            creator_ids = await self.store.creator_channel_ids(member.guild.id)
            if after.channel.id in creator_ids:
                await self._create_room(member, after.channel)

        if before.channel is not None:
            await self._delete_room_if_empty(before.channel)

    async def on_guild_channel_delete(
        self, channel: discord.abc.GuildChannel
    ) -> None:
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

            embed = discord.Embed(
                title="Your temporary voice room",
                description=(
                    f"Owner: {member.mention}\n"
                    "Use the buttons below to manage this room. "
                    "It will be removed when everyone leaves."
                ),
                color=discord.Color.blurple(),
            )
            try:
                await channel.send(embed=embed, view=RoomControlView(self))
            except (discord.Forbidden, discord.HTTPException):
                log.exception(
                    "Could not send controls in temporary room %s in %s",
                    channel.id,
                    guild.id,
                )

    async def _delete_room_if_empty(self, channel: discord.VoiceChannel) -> None:
        room = await self.store.room(channel.id)
        if room is None:
            return

        await asyncio.sleep(0.5)
        if channel.members:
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
        await self.store.remove_room(channel.id)

    async def _recover_rooms(self) -> None:
        for room in await self.store.rooms():
            guild = self.get_guild(room.guild_id)
            channel = guild.get_channel(room.channel_id) if guild else None
            if not isinstance(channel, discord.VoiceChannel):
                await self.store.remove_room(room.channel_id)
            elif not channel.members:
                await self._delete_room_if_empty(channel)

    async def _authorized_room(
        self, interaction: discord.Interaction
    ) -> tuple[TemporaryRoom, discord.VoiceChannel] | None:
        guild = interaction.guild
        channel = interaction.channel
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

        user = interaction.user
        is_manager = (
            isinstance(user, discord.Member)
            and user.guild_permissions.manage_channels
        )
        if user.id != room.owner_id and not is_manager:
            await interaction.response.send_message(
                "Only this room's owner or a server manager can use these controls.",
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

    async def toggle_room_permission(
        self, interaction: discord.Interaction, permission_name: str
    ) -> None:
        authorized = await self._authorized_room(interaction)
        if authorized is None:
            return
        _, channel = authorized

        overwrite = channel.overwrites_for(channel.guild.default_role)
        current_value = getattr(overwrite, permission_name)
        new_value = current_value is False
        setattr(overwrite, permission_name, new_value)
        try:
            await channel.set_permissions(
                channel.guild.default_role,
                overwrite=overwrite,
                reason=f"Temporary room {permission_name} toggled by {interaction.user}",
            )
        except (discord.Forbidden, discord.HTTPException):
            log.exception(
                "Failed to toggle %s in temporary room %s",
                permission_name,
                channel.id,
            )
            await interaction.response.send_message(
                "I couldn't update that room setting. Check my Manage Channels permission.",
                ephemeral=True,
            )
            return

        state = "enabled" if new_value else "disabled"
        await interaction.response.send_message(
            f"Room {permission_name.replace('_', ' ')} is now {state}.",
            ephemeral=True,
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

        try:
            await self._transfer_room_owner(
                room,
                channel,
                member,
                reason=f"Temporary room claimed by {member}",
            )
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Failed to grant room ownership in channel %s", channel.id)
            await interaction.response.send_message(
                "I couldn't transfer the room permissions. Check my Manage Channels permission.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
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

        try:
            if action == "rename":
                name = value.strip()
                if not name or len(name) > 100:
                    await interaction.response.send_message(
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
            elif action in {"transfer", "allow", "block", "kick"}:
                target = await self._resolve_member(interaction.guild, value)
                if target is None:
                    await interaction.response.send_message(
                        "I couldn't find that member in this server. Check the user ID.",
                        ephemeral=True,
                    )
                    return
                if target.bot:
                    await interaction.response.send_message(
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
                await interaction.response.send_message(
                    "Unknown room action.", ephemeral=True
                )
                return
        except ValueError:
            expected = "0-99" if action == "limit" else "8-384"
            await interaction.response.send_message(
                f"Enter a whole number in the allowed range ({expected}).",
                ephemeral=True,
            )
            return
        except discord.Forbidden:
            log.warning(
                "Bot lacks permission for room action %s in channel %s",
                action,
                channel.id,
            )
            await interaction.response.send_message(
                "I don't have permission to change that room. Check my Manage Channels and Move Members permissions.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            log.exception("Room action %s failed in channel %s", action, channel.id)
            await interaction.response.send_message(
                "That room update failed. Please try again.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(response, ephemeral=True)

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
            await self._transfer_room_owner(
                room,
                channel,
                target,
                reason=f"Room ownership transferred by {interaction.user}",
            )
            return f"Room ownership transferred to {target.mention}."

        if action == "allow":
            overwrite = channel.overwrites_for(target)
            overwrite.view_channel = True
            overwrite.connect = True
            await channel.set_permissions(
                target,
                overwrite=overwrite,
                reason=f"Member allowed by room owner {interaction.user}",
            )
            return f"{target.mention} can now view and join this room."

        if action == "block":
            overwrite = channel.overwrites_for(target)
            overwrite.connect = False
            await channel.set_permissions(
                target,
                overwrite=overwrite,
                reason=f"Member blocked by room owner {interaction.user}",
            )
            if (
                target.voice is not None
                and target.voice.channel is not None
                and target.voice.channel.id == channel.id
            ):
                await target.move_to(
                    None,
                    reason=f"Removed from room by owner {interaction.user}",
                )
            return f"{target.mention} is blocked from joining this room."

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
    TempVoiceBot().run(token)


if __name__ == "__main__":
    main()
