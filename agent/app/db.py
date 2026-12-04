"""asyncpg pool, plain-SQL migrations (migrations/NNN_*.sql, applied once, in order) and settings."""
import json
import os
from pathlib import Path

import asyncpg

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"
_pool: asyncpg.Pool | None = None


async def _init(conn):
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


async def connect():
    global _pool
    _pool = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=1, max_size=5, init=_init)
    await migrate()


async def close():
    await _pool.close()


def pool() -> asyncpg.Pool:
    return _pool


async def migrate():
    async with _pool.acquire() as conn:
        await conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                           "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
        done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_migrations")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name not in done:
                async with conn.transaction():
                    await conn.execute(path.read_text())
                    await conn.execute("INSERT INTO schema_migrations (name) VALUES ($1)", path.name)


async def get_setting(key: str, default=None):
    value = await _pool.fetchval("SELECT value FROM settings WHERE key = $1", key)
    return default if value is None else value


async def set_setting(key: str, value) -> None:
    await _pool.execute("INSERT INTO settings (key, value) VALUES ($1, $2) "
                        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()", key, value)


async def owner_jid() -> str | None:
    """The chat the dashboard writes to: whoever messaged the bot last, else the first allowed number."""
    jid = await _pool.fetchval("SELECT jid FROM messages WHERE role = 'user' ORDER BY created_at DESC LIMIT 1")
    if jid:
        return jid
    numbers = await get_setting("whitelist", [])
    return f"{numbers[0]}@s.whatsapp.net" if numbers else None
