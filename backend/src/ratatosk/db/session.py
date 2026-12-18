from collections.abc import AsyncGenerator

from sqlalchemy import event, inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from ratatosk.core.config import settings

_db_url = settings.resolved_database_url
_is_sqlite = _db_url.startswith("sqlite")

_engine_kwargs: dict = {"echo": settings.debug, "pool_pre_ping": True}
if not _is_sqlite:
    _engine_kwargs["pool_recycle"] = 1800

engine = create_async_engine(_db_url, **_engine_kwargs)

if _is_sqlite:

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


async_session_maker = async_sessionmaker(
    engine, class_=AsyncSession, expire_on_commit=False
)


def sync_schema_columns(sync_conn: Connection) -> None:
    """Safely backfill newly introduced nullable columns on existing tables (zero-Alembic)."""
    insp = inspect(sync_conn)
    table_names = set(insp.get_table_names())
    dialect = sync_conn.dialect.name
    json_sql_type = "JSONB" if dialect == "postgresql" else "JSON"

    if "users" in table_names:
        existing_cols = {col["name"] for col in insp.get_columns("users")}
        if "policy_id" not in existing_cols:
            sync_conn.execute(
                text(
                    "ALTER TABLE users ADD COLUMN policy_id VARCHAR(36) "
                    "REFERENCES access_policies(id) ON DELETE SET NULL"
                )
            )
        if "policy_overrides" not in existing_cols:
            sync_conn.execute(
                text(f"ALTER TABLE users ADD COLUMN policy_overrides {json_sql_type}")
            )

    for tbl in ("rules", "commands"):
        if tbl in table_names:
            existing_cols = {col["name"] for col in insp.get_columns(tbl)}
            if "source_url" not in existing_cols:
                sync_conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN source_url TEXT"))
            if "content_hash" not in existing_cols:
                sync_conn.execute(
                    text(f"ALTER TABLE {tbl} ADD COLUMN content_hash VARCHAR(64)")
                )


async def get_db() -> AsyncGenerator[AsyncSession]:
    async with async_session_maker() as session:
        yield session
