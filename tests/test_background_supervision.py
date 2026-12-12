import asyncio

import pytest

from app import main as main_module


def test_background_supervisor_retries_after_unexpected_exception(monkeypatch):
    async def scenario():
        calls = []
        delays = []

        async def task_factory():
            calls.append(True)
            raise RuntimeError("simulated worker failure")

        async def stop_after_first_retry(delay):
            delays.append(delay)
            raise asyncio.CancelledError

        monkeypatch.setattr(main_module.asyncio, "sleep", stop_after_first_retry)
        with pytest.raises(asyncio.CancelledError):
            await main_module._supervise_background_task("test-worker", task_factory)

        assert calls == [True]
        assert delays == [5.0]

    asyncio.run(scenario())


def test_background_supervisor_retries_if_task_returns_normally(monkeypatch):
    async def scenario():
        calls = []
        delays = []

        async def task_factory():
            calls.append(True)

        async def stop_after_first_retry(delay):
            delays.append(delay)
            raise asyncio.CancelledError

        monkeypatch.setattr(main_module.asyncio, "sleep", stop_after_first_retry)
        with pytest.raises(asyncio.CancelledError):
            await main_module._supervise_background_task("test-worker", task_factory)

        assert calls == [True]
        assert delays == [5.0]

    asyncio.run(scenario())
