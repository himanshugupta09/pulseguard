import asyncio
import os

from alembic import context
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import async_database_url
from app.core.database import metadata


def database_url():
    value = os.getenv("DATABASE_URL") or context.config.get_main_option(
        "sqlalchemy.url"
    )
    if not value:
        raise RuntimeError("Set DATABASE_URL before running Alembic")
    return async_database_url(value)


def run_on_connection(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    engine = create_async_engine(database_url(), poolclass=pool.NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_on_connection)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(url=database_url(), target_metadata=metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
elif (connection := context.config.attributes.get("connection")) is not None:
    run_on_connection(connection)
else:
    asyncio.run(run_online())
