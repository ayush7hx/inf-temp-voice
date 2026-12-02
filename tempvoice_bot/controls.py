from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord

if TYPE_CHECKING:
    from .bot import TempVoiceBot


log = logging.getLogger("tempvoice")


class RoomActionModal(discord.ui.Modal):
    def __init__(
        self,
        bot: TempVoiceBot,
        action: str,
        *,
        title: str,
        label: str,
        placeholder: str,
        max_length: int = 100,
    ) -> None:
        super().__init__(title=title, timeout=300)
        self.bot = bot
        self.action = action
        self.value = discord.ui.TextInput(
            label=label,
            placeholder=placeholder,
            max_length=max_length,
        )
        self.add_item(self.value)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.bot.handle_room_action(
            interaction,
            self.action,
            self.value.value,
        )

    async def on_error(
        self, interaction: discord.Interaction, error: Exception
    ) -> None:
        log.error(
            "Room action modal failed",
            exc_info=(type(error), error, error.__traceback__),
        )
        message = (
            "The bot is missing a required channel permission."
            if isinstance(error, discord.Forbidden)
            else "That room action failed. Please try again."
        )
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


class _RoomView(discord.ui.View):
    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ) -> None:
        log.error(
            "Room control %s failed",
            item.custom_id,
            exc_info=(type(error), error, error.__traceback__),
        )
        message = (
            "The bot is missing a required channel permission."
            if isinstance(error, discord.Forbidden)
            else "That room control failed. Please try again."
        )
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


class RoomControlView(_RoomView):
    def __init__(self, bot: TempVoiceBot) -> None:
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(
        label="Name",
        emoji="🔤",
        style=discord.ButtonStyle.secondary,
        custom_id="tempvoice:rename",
        row=0,
    )
    async def rename(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.open_room_modal(
            interaction,
            "rename",
            title="Rename your room",
            label="New room name",
            placeholder="Type a channel name",
        )

    @discord.ui.button(
        label="Limit",
        emoji="👥",
        style=discord.ButtonStyle.secondary,
        custom_id="tempvoice:user-limit",
        row=0,
    )
    async def user_limit(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.open_room_modal(
            interaction,
            "limit",
            title="Set the user limit",
            label="Limit (0 for unlimited)",
            placeholder="For example: 8",
            max_length=2,
        )

    @discord.ui.button(
        label="Privacy",
        emoji="🔒",
        style=discord.ButtonStyle.primary,
        custom_id="tempvoice:lock",
        row=0,
    )
    async def privacy(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.toggle_room_permission(interaction, "privacy")

    @discord.ui.button(
        label="Waiting",
        emoji="🕘",
        style=discord.ButtonStyle.primary,
        custom_id="tempvoice:waiting",
        row=0,
    )
    async def waiting(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.toggle_waiting_room(interaction)

    @discord.ui.button(
        label="Chat",
        emoji="💬",
        style=discord.ButtonStyle.secondary,
        custom_id="tempvoice:chat",
        row=0,
    )
    async def chat(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.toggle_room_permission(interaction, "chat")

    @discord.ui.button(
        label="Trust",
        emoji="✅",
        style=discord.ButtonStyle.success,
        custom_id="tempvoice:trust",
        row=1,
    )
    async def trust(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.open_room_modal(
            interaction,
            "trust",
            title="Trust a member",
            label="Member's user ID",
            placeholder="Paste their Discord user ID",
            max_length=20,
        )

    @discord.ui.button(
        label="Untrust",
        emoji="🚫",
        style=discord.ButtonStyle.secondary,
        custom_id="tempvoice:untrust",
        row=1,
    )
    async def untrust(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.open_room_modal(
            interaction,
            "untrust",
            title="Remove a trusted member",
            label="Member's user ID",
            placeholder="Paste their Discord user ID",
            max_length=20,
        )

    @discord.ui.button(
        label="Invite",
        emoji="🔗",
        style=discord.ButtonStyle.secondary,
        custom_id="tempvoice:invite",
        row=1,
    )
    async def invite(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.handle_room_action(interaction, "invite", "")

    @discord.ui.button(
        label="Kick",
        emoji="👢",
        style=discord.ButtonStyle.danger,
        custom_id="tempvoice:kick",
        row=1,
    )
    async def kick(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.open_room_modal(
            interaction,
            "kick",
            title="Move a member out",
            label="Member's user ID",
            placeholder="Paste their Discord user ID",
            max_length=20,
        )

    @discord.ui.button(
        label="Region",
        emoji="🌐",
        style=discord.ButtonStyle.secondary,
        custom_id="tempvoice:region",
        row=1,
    )
    async def region(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.open_room_modal(
            interaction,
            "region",
            title="Set the voice region",
            label="Region (or auto)",
            placeholder="For example: us-west or auto",
            max_length=32,
        )

    @discord.ui.button(
        label="Block",
        emoji="⛔",
        style=discord.ButtonStyle.danger,
        custom_id="tempvoice:block",
        row=2,
    )
    async def block(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.open_room_modal(
            interaction,
            "block",
            title="Block a member",
            label="Member's user ID",
            placeholder="Paste their Discord user ID",
            max_length=20,
        )

    @discord.ui.button(
        label="Unblock",
        emoji="🔓",
        style=discord.ButtonStyle.secondary,
        custom_id="tempvoice:unblock",
        row=2,
    )
    async def unblock(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.open_room_modal(
            interaction,
            "unblock",
            title="Unblock a member",
            label="Member's user ID",
            placeholder="Paste their Discord user ID",
            max_length=20,
        )

    @discord.ui.button(
        label="Claim",
        emoji="👑",
        style=discord.ButtonStyle.success,
        custom_id="tempvoice:claim",
        row=2,
    )
    async def claim(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.claim_room(interaction)

    @discord.ui.button(
        label="Transfer",
        emoji="🔁",
        style=discord.ButtonStyle.success,
        custom_id="tempvoice:transfer",
        row=2,
    )
    async def transfer(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.open_room_modal(
            interaction,
            "transfer",
            title="Transfer room ownership",
            label="New owner's user ID",
            placeholder="Paste their Discord user ID",
            max_length=20,
        )

    @discord.ui.button(
        label="Delete",
        emoji="🗑️",
        style=discord.ButtonStyle.danger,
        custom_id="tempvoice:delete",
        row=2,
    )
    async def delete(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.confirm_room_deletion(interaction)


class WaitingRoomView(_RoomView):
    def __init__(self, bot: TempVoiceBot, channel_id: int) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.channel_id = channel_id

    @discord.ui.select(
        cls=discord.ui.UserSelect,
        placeholder="Choose waiting members to approve",
        min_values=1,
        max_values=25,
        row=0,
    )
    async def approve_members(
        self,
        interaction: discord.Interaction,
        select: discord.ui.UserSelect,
    ) -> None:
        await self.bot.approve_waiting_members(
            interaction,
            self.channel_id,
            select.values,
        )

    @discord.ui.button(
        label="Disable waiting room",
        style=discord.ButtonStyle.danger,
        row=1,
    )
    async def disable_waiting(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.disable_waiting_room(interaction, self.channel_id)


class DeleteRoomConfirmView(_RoomView):
    def __init__(self, bot: TempVoiceBot, channel_id: int) -> None:
        super().__init__(timeout=60)
        self.bot = bot
        self.channel_id = channel_id

    @discord.ui.button(label="Confirm delete", style=discord.ButtonStyle.danger)
    async def confirm(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.delete_room(interaction, self.channel_id)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.edit_message(
            content="Room deletion cancelled.",
            view=None,
        )
