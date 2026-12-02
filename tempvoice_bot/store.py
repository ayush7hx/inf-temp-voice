from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import aiosqlite


@dataclass(frozen=True)
class TemporaryRoom:
    guild_id: int
    channel_id: int
    owner_id: int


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

    async def remove_room(self, channel_id: int) -> None:
        async with aiosqlite.connect(self.path) as db:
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
