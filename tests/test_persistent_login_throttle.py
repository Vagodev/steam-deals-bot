import asyncio

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db import Base
from app import dashboard as dashboard_module


def test_persistent_login_throttle_is_shared_by_database_and_isolated_per_client(monkeypatch):
    async def scenario():
        test_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with test_engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        TestSession = async_sessionmaker(test_engine, expire_on_commit=False)
        monkeypatch.setattr(dashboard_module, "SessionLocal", TestSession)

        for _ in range(dashboard_module.LOGIN_ATTEMPT_LIMIT):
            assert await dashboard_module.persistent_login_retry_after(
                "client-a", record_failure=True
            ) == 0

        assert await dashboard_module.persistent_login_retry_after("client-a") > 0
        assert await dashboard_module.persistent_login_retry_after("client-b") == 0

        await dashboard_module.persistent_login_retry_after("client-a", clear=True)
        assert await dashboard_module.persistent_login_retry_after("client-a") == 0

        await test_engine.dispose()

    asyncio.run(scenario())
