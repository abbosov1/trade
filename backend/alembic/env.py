import asyncio
from logging.config import fileConfig
import sqlalchemy as sa
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.schema import CreateColumn
from alembic import context

from backend.app.core.config import settings
from backend.app.models import Base

# Compatibility compiler hook for cross-database boolean server_defaults (e.g. SQLite '0' vs PostgreSQL 'false')
@compiles(CreateColumn, "postgresql")
def _compile_create_column_pg(element, compiler, **kw):
    col = element.element
    if isinstance(col.type, sa.Boolean) and col.server_default is not None:
        sd = col.server_default.arg
        sd_text = str(sd.text) if hasattr(sd, "text") else str(sd)
        if sd_text == "0":
            col.server_default = sa.DefaultClause(sa.false())
        elif sd_text == "1":
            col.server_default = sa.DefaultClause(sa.true())
    return compiler.visit_create_column(element, **kw)

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

# Override URL with application configuration or CLI -x url=...
x_args = context.get_x_argument(as_dictionary=True)
custom_url = x_args.get("url")
config.set_main_option("sqlalchemy.url", custom_url or settings.DATABASE_URL)


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine and associate a connection with the context."""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
