from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import aiosqlite


@dataclass(frozen=True)
class TemporaryRoom:
    guild_id: int
    channel_id: int
    owner_id: int


@dataclass(frozen=True)
class RoomSettings:
    channel_id: int
    waiting_channel_id: int | None = None
    waiting_enabled: bool = False
    privacy_mode: str = "public"
    chat_enabled: bool = True


class RoomStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    async def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.path) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute(
                """CREATE TABLE IF NOT EXISTS creator_channels (
                    guild_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    category_id INTEGER,
                    PRIMARY KEY (guild_id, channel_id)
                )"""
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS temporary_rooms (
                    guild_id INTEGER NOT NULL,
                    channel_id INTEGER PRIMARY KEY,
                    owner_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )"""
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS room_settings (
                    channel_id INTEGER PRIMARY KEY,
                    waiting_channel_id INTEGER,
                    waiting_enabled INTEGER NOT NULL DEFAULT 0,
                    privacy_mode TEXT NOT NULL DEFAULT 'public',
                    chat_enabled INTEGER NOT NULL DEFAULT 1
                )"""
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS trusted_members (
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    PRIMARY KEY (channel_id, user_id)
                )"""
            )
            await db.execute(
                """CREATE TABLE IF NOT EXISTS blocked_members (
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    PRIMARY KEY (channel_id, user_id)
                )"""
            )
            await db.execute(
                """INSERT OR IGNORE INTO room_settings (channel_id)
                    SELECT channel_id FROM temporary_rooms"""
            )
            await db.commit()

    async def add_creator_channel(
        self, guild_id: int, channel_id: int, category_id: int | None
    ) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT OR REPLACE INTO creator_channels
                    (guild_id, channel_id, category_id) VALUES (?, ?, ?)""",
                (guild_id, channel_id, category_id),
            )
            await db.commit()

    async def remove_creator_channel(self, guild_id: int, channel_id: int) -> bool:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                "DELETE FROM creator_channels WHERE guild_id = ? AND channel_id = ?",
                (guild_id, channel_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def creator_channel_ids(self, guild_id: int) -> set[int]:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                "SELECT channel_id FROM creator_channels WHERE guild_id = ?",
                (guild_id,),
            ) as cursor:
                return {row[0] for row in await cursor.fetchall()}

    async def creator_channels(self, guild_id: int) -> list[tuple[int, int | None]]:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                """SELECT channel_id, category_id FROM creator_channels
                    WHERE guild_id = ? ORDER BY channel_id""",
                (guild_id,),
            ) as cursor:
                return [(row[0], row[1]) for row in await cursor.fetchall()]

    async def add_room(self, guild_id: int, channel_id: int, owner_id: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT OR REPLACE INTO temporary_rooms
                    (guild_id, channel_id, owner_id) VALUES (?, ?, ?)""",
                (guild_id, channel_id, owner_id),
            )
            await db.execute(
                "INSERT OR IGNORE INTO room_settings (channel_id) VALUES (?)",
                (channel_id,),
            )
            await db.commit()

    async def room(self, channel_id: int) -> TemporaryRoom | None:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                """SELECT guild_id, channel_id, owner_id FROM temporary_rooms
                    WHERE channel_id = ?""",
                (channel_id,),
            ) as cursor:
                row = await cursor.fetchone()
        return TemporaryRoom(*row) if row else None

    async def transfer_room(self, channel_id: int, owner_id: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "UPDATE temporary_rooms SET owner_id = ? WHERE channel_id = ?",
                (owner_id, channel_id),
            )
            await db.commit()

    async def room_settings(self, channel_id: int) -> RoomSettings:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                """SELECT waiting_channel_id, waiting_enabled, privacy_mode,
                    chat_enabled FROM room_settings WHERE channel_id = ?""",
                (channel_id,),
            ) as cursor:
                row = await cursor.fetchone()
        if row is None:
            return RoomSettings(channel_id)
        return RoomSettings(
            channel_id=channel_id,
            waiting_channel_id=row[0],
            waiting_enabled=bool(row[1]),
            privacy_mode=row[2],
            chat_enabled=bool(row[3]),
        )

    async def set_waiting_room(
        self, channel_id: int, waiting_channel_id: int | None, enabled: bool
    ) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT INTO room_settings
                    (channel_id, waiting_channel_id, waiting_enabled)
                    VALUES (?, ?, ?)
                    ON CONFLICT(channel_id) DO UPDATE SET
                        waiting_channel_id = excluded.waiting_channel_id,
                        waiting_enabled = excluded.waiting_enabled""",
                (channel_id, waiting_channel_id, int(enabled)),
            )
            await db.commit()

    async def set_privacy_mode(self, channel_id: int, mode: str) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT INTO room_settings (channel_id, privacy_mode)
                    VALUES (?, ?)
                    ON CONFLICT(channel_id) DO UPDATE SET
                        privacy_mode = excluded.privacy_mode""",
                (channel_id, mode),
            )
            await db.commit()

    async def set_chat_enabled(self, channel_id: int, enabled: bool) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT INTO room_settings (channel_id, chat_enabled)
                    VALUES (?, ?)
                    ON CONFLICT(channel_id) DO UPDATE SET
                        chat_enabled = excluded.chat_enabled""",
                (channel_id, int(enabled)),
            )
            await db.commit()

    async def waiting_room(self, waiting_channel_id: int) -> TemporaryRoom | None:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                """SELECT rooms.guild_id, rooms.channel_id, rooms.owner_id
                    FROM temporary_rooms AS rooms
                    JOIN room_settings AS settings
                      ON settings.channel_id = rooms.channel_id
                    WHERE settings.waiting_channel_id = ?
                      AND settings.waiting_enabled = 1""",
                (waiting_channel_id,),
            ) as cursor:
                row = await cursor.fetchone()
        return TemporaryRoom(*row) if row else None

    async def trust_member(self, channel_id: int, user_id: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT OR IGNORE INTO trusted_members (channel_id, user_id)
                    VALUES (?, ?)""",
                (channel_id, user_id),
            )
            await db.commit()

    async def untrust_member(self, channel_id: int, user_id: int) -> bool:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                """DELETE FROM trusted_members
                    WHERE channel_id = ? AND user_id = ?""",
                (channel_id, user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def is_trusted(self, channel_id: int, user_id: int) -> bool:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                """SELECT 1 FROM trusted_members
                    WHERE channel_id = ? AND user_id = ?""",
                (channel_id, user_id),
            ) as cursor:
                return await cursor.fetchone() is not None

    async def block_member(self, channel_id: int, user_id: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """INSERT OR IGNORE INTO blocked_members (channel_id, user_id)
                    VALUES (?, ?)""",
                (channel_id, user_id),
            )
            await db.execute(
                "DELETE FROM trusted_members WHERE channel_id = ? AND user_id = ?",
                (channel_id, user_id),
            )
            await db.commit()

    async def unblock_member(self, channel_id: int, user_id: int) -> bool:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                """DELETE FROM blocked_members
                    WHERE channel_id = ? AND user_id = ?""",
                (channel_id, user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def is_blocked(self, channel_id: int, user_id: int) -> bool:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                """SELECT 1 FROM blocked_members
                    WHERE channel_id = ? AND user_id = ?""",
                (channel_id, user_id),
            ) as cursor:
                return await cursor.fetchone() is not None

    async def remove_room(self, channel_id: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "DELETE FROM trusted_members WHERE channel_id = ?",
                (channel_id,),
            )
            await db.execute(
                "DELETE FROM blocked_members WHERE channel_id = ?",
                (channel_id,),
            )
            await db.execute(
                "DELETE FROM room_settings WHERE channel_id = ?",
                (channel_id,),
            )
            await db.execute(
                "DELETE FROM temporary_rooms WHERE channel_id = ?",
                (channel_id,),
            )
            await db.commit()

    async def rooms(self) -> list[TemporaryRoom]:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                "SELECT guild_id, channel_id, owner_id FROM temporary_rooms"
            ) as cursor:
                return [TemporaryRoom(*row) for row in await cursor.fetchall()]
