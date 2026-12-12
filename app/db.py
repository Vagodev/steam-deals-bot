from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import text
from app.config import settings

url = settings.database_url
if url.startswith("postgres://"):
    url = url.replace("postgres://", "postgresql+asyncpg://", 1)
elif url.startswith("postgresql://") and "+asyncpg" not in url:
    url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
engine = create_async_engine(url, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

class Base(DeclarativeBase):
    pass

async def init_db():
    from app import models
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        def ensure_game_metadata(sync_conn):
            from sqlalchemy import inspect
            columns = {column["name"] for column in inspect(sync_conn).get_columns("games")}
            if "categories" not in columns:
                sync_conn.execute(text("ALTER TABLE games ADD COLUMN categories TEXT NOT NULL DEFAULT '[]'"))
            if "popular_tags" not in columns:
                sync_conn.execute(text("ALTER TABLE games ADD COLUMN popular_tags TEXT NOT NULL DEFAULT '[]'"))
            if "genres" not in columns:
                sync_conn.execute(text("ALTER TABLE games ADD COLUMN genres TEXT NOT NULL DEFAULT '[]'"))
            if "itad_tags" not in columns:
                sync_conn.execute(text("ALTER TABLE games ADD COLUMN itad_tags TEXT NOT NULL DEFAULT '[]'"))
            if "itad_checked_at" not in columns:
                sync_conn.execute(text("ALTER TABLE games ADD COLUMN itad_checked_at TIMESTAMPTZ NULL"))
            if "genres_checked_at" not in columns:
                sync_conn.execute(text("ALTER TABLE games ADD COLUMN genres_checked_at TIMESTAMPTZ NULL"))
            if "popular_tags_checked_at" not in columns:
                sync_conn.execute(text("ALTER TABLE games ADD COLUMN popular_tags_checked_at TIMESTAMPTZ NULL"))
            if "popular_tags_status" not in columns:
                sync_conn.execute(text("ALTER TABLE games ADD COLUMN popular_tags_status VARCHAR(16) NOT NULL DEFAULT 'unknown'"))
            if "lowest_price_cents" not in columns:
                sync_conn.execute(text("ALTER TABLE games ADD COLUMN lowest_price_cents INTEGER NULL"))
            # Preserva o menor preço já observado antes da limpeza diária do histórico.
            sync_conn.execute(text("""
                UPDATE games
                SET lowest_price_cents = (
                    SELECT MIN(price_history.final_cents)
                    FROM price_history
                    WHERE price_history.app_id = games.app_id
                )
                WHERE lowest_price_cents IS NULL
                  AND EXISTS (
                    SELECT 1 FROM price_history
                    WHERE price_history.app_id = games.app_id
                  )
            """))
        await conn.run_sync(ensure_game_metadata)
