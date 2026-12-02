from __future__ import annotations

from typing import TYPE_CHECKING

import discord

if TYPE_CHECKING:
    from .bot import TempVoiceBot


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


class RoomControlView(discord.ui.View):
    def __init__(self, bot: TempVoiceBot) -> None:
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(
        label="Rename",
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
        label="User limit",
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
        label="Bitrate",
        style=discord.ButtonStyle.secondary,
        custom_id="tempvoice:bitrate",
        row=0,
    )
    async def bitrate(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.open_room_modal(
            interaction,
            "bitrate",
            title="Set the voice bitrate",
            label="Bitrate in kbps",
            placeholder="For example: 96",
            max_length=3,
        )

    @discord.ui.button(
        label="Toggle lock",
        style=discord.ButtonStyle.primary,
        custom_id="tempvoice:lock",
        row=0,
    )
    async def lock(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.toggle_room_permission(interaction, "connect")

    @discord.ui.button(
        label="Toggle hide",
        style=discord.ButtonStyle.primary,
        custom_id="tempvoice:hide",
        row=0,
    )
    async def hide(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.toggle_room_permission(interaction, "view_channel")

    @discord.ui.button(
        label="Transfer owner",
        style=discord.ButtonStyle.success,
        custom_id="tempvoice:transfer",
        row=1,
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
        label="Claim room",
        style=discord.ButtonStyle.success,
        custom_id="tempvoice:claim",
        row=1,
    )
    async def claim(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.claim_room(interaction)

    @discord.ui.button(
        label="Allow member",
        style=discord.ButtonStyle.secondary,
        custom_id="tempvoice:allow",
        row=1,
    )
    async def allow(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.bot.open_room_modal(
            interaction,
            "allow",
            title="Allow a member",
            label="Member's user ID",
            placeholder="Paste their Discord user ID",
            max_length=20,
        )

    @discord.ui.button(
        label="Block member",
        style=discord.ButtonStyle.danger,
        custom_id="tempvoice:block",
        row=1,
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
        label="Kick member",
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
