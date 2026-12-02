from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

import aiosqlite
import discord

from tempvoice_bot.bot import TempVoiceBot
from tempvoice_bot.store import RoomStore, TemporaryRoom


class RoomStoreTests(IsolatedAsyncioTestCase):
    async def test_creator_channels_and_rooms_persist(self) -> None:
        with TemporaryDirectory() as directory:
            store = RoomStore(Path(directory) / "rooms.sqlite3")
            await store.initialize()
            await store.add_creator_channel(1, 2, 3)
            await store.add_room(1, 4, 5)

            self.assertEqual(await store.creator_channel_ids(1), {2})
            self.assertEqual(await store.creator_channels(1), [(2, 3)])
            self.assertEqual(await store.room(4), TemporaryRoom(1, 4, 5))

            await store.transfer_room(4, 6)
            self.assertEqual(await store.room(4), TemporaryRoom(1, 4, 6))
            self.assertTrue(await store.remove_creator_channel(1, 2))
            await store.remove_room(4)
            self.assertIsNone(await store.room(4))


class RoomControlTests(IsolatedAsyncioTestCase):
    async def test_setup_defers_before_creating_channels(self) -> None:
        bot = TempVoiceBot()
        response = SimpleNamespace(
            defer=AsyncMock(),
            send_message=AsyncMock(),
            is_done=lambda: True,
        )
        followup = SimpleNamespace(send=AsyncMock())
        category = SimpleNamespace(id=10)
        creator = SimpleNamespace(category_id=10, id=11, mention="<#11>")

        async def create_category(name: str) -> SimpleNamespace:
            self.assertEqual(response.defer.await_count, 1)
            return category

        async def create_voice_channel(*args: object, **kwargs: object) -> SimpleNamespace:
            self.assertEqual(response.defer.await_count, 1)
            return creator

        guild = SimpleNamespace(
            id=1,
            default_role=object(),
            create_category=create_category,
            create_voice_channel=create_voice_channel,
        )
        interaction = SimpleNamespace(
            guild=guild,
            user="admin",
            response=response,
            followup=followup,
        )
        bot.store.add_creator_channel = AsyncMock()

        setup = bot.tree.get_command("setup")
        self.assertIsNotNone(setup)
        await setup.callback(interaction)

        response.defer.assert_awaited_once_with(ephemeral=True)
        followup.send.assert_awaited_once()
        bot.store.add_creator_channel.assert_awaited_once_with(1, 11, 10)

    async def test_ownership_transfer_removes_old_moderation_overwrites(self) -> None:
        bot = TempVoiceBot()
        old_owner = SimpleNamespace(id=5)
        new_owner = SimpleNamespace(id=6)
        overwrites = {
            5: discord.PermissionOverwrite(
                view_channel=True,
                connect=True,
                speak=True,
                move_members=True,
                mute_members=True,
                deafen_members=True,
            ),
            6: discord.PermissionOverwrite(),
        }
        channel = SimpleNamespace(
            id=4,
            guild=SimpleNamespace(get_member=lambda member_id: old_owner),
            overwrites_for=lambda member: overwrites[member.id],
            set_permissions=AsyncMock(),
        )
        bot.store.transfer_room = AsyncMock()

        await bot._transfer_room_owner(
            TemporaryRoom(1, 4, 5),
            channel,
            new_owner,
            reason="test",
        )

        calls = channel.set_permissions.await_args_list
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0].kwargs["overwrite"].move_members)
        self.assertIsNone(calls[1].kwargs["overwrite"].move_members)
        self.assertIsNone(calls[1].kwargs["overwrite"].mute_members)
        self.assertIsNone(calls[1].kwargs["overwrite"].deafen_members)
        bot.store.transfer_room.assert_awaited_once_with(4, 6)

    async def test_database_failure_rolls_back_owner_permissions(self) -> None:
        bot = TempVoiceBot()
        old_owner = SimpleNamespace(id=5)
        new_owner = SimpleNamespace(id=6)
        overwrites = {
            5: discord.PermissionOverwrite(move_members=True),
            6: discord.PermissionOverwrite(),
        }

        def overwrite_for(member: SimpleNamespace) -> discord.PermissionOverwrite:
            allow, deny = overwrites[member.id].pair()
            return discord.PermissionOverwrite.from_pair(allow, deny)

        channel = SimpleNamespace(
            id=4,
            guild=SimpleNamespace(get_member=lambda member_id: old_owner),
            overwrites_for=overwrite_for,
            set_permissions=AsyncMock(),
        )
        bot.store.transfer_room = AsyncMock(
            side_effect=aiosqlite.OperationalError("database unavailable")
        )

        with self.assertRaises(aiosqlite.OperationalError):
            await bot._transfer_room_owner(
                TemporaryRoom(1, 4, 5),
                channel,
                new_owner,
                reason="test",
            )

        calls = channel.set_permissions.await_args_list
        self.assertEqual(len(calls), 4)
        self.assertTrue(calls[2].kwargs["overwrite"].move_members)
        self.assertIsNone(calls[3].kwargs["overwrite"].move_members)
