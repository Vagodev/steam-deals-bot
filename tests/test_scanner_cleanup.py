import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db import Base
from app import scanner as scanner_module
from app.models import (
    CurrentFreePromotion,
    CurrentPromotion,
    Game,
    MaintenanceState,
    Offer,
    PriceObservation,
)


def test_daily_cleanup_preserves_last_valid_promotion_snapshots(monkeypatch):
    async def scenario():
        test_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with test_engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        TestSession = async_sessionmaker(test_engine, expire_on_commit=False)
        monkeypatch.setattr(scanner_module, "SessionLocal", TestSession)

        async with TestSession() as session:
            session.add(Game(app_id=440, name="Team Fortress 2", store_url="https://store.steampowered.com/app/440/"))
            await session.flush()
            session.add_all([
                CurrentPromotion(
                    app_id=440, original_cents=1000, final_cents=500,
                    discount_percent=50, is_free=False,
                ),
                CurrentFreePromotion(
                    app_id=440, kind="free_to_keep", original_cents=1000,
                ),
                Offer(
                    app_id=440, original_cents=1000, final_cents=500,
                    discount_percent=50, is_free=False,
                ),
                PriceObservation(app_id=440, final_cents=500, original_cents=1000),
            ])
            await session.commit()

        result = await scanner_module.run_daily_cleanup()
        assert result["skipped"] is False

        async with TestSession() as session:
            assert await session.scalar(select(CurrentPromotion.app_id)) == 440
            assert await session.scalar(select(CurrentFreePromotion.app_id)) == 440
            assert await session.scalar(select(Offer.id)) is None
            assert await session.scalar(select(PriceObservation.id)) is None
            assert await session.get(MaintenanceState, scanner_module.DAILY_CLEANUP_KEY) is not None

        # A second invocation on the same local date is idempotent and also
        # leaves the last valid dashboard snapshots untouched.
        second = await scanner_module.run_daily_cleanup()
        assert second["skipped"] is True
        async with TestSession() as session:
            assert await session.scalar(select(CurrentPromotion.app_id)) == 440
            assert await session.scalar(select(CurrentFreePromotion.app_id)) == 440

        await test_engine.dispose()

    asyncio.run(scenario())
