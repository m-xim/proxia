from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import Mock

import pytest
import pytest_asyncio

from proxia.pool import ProxyPool
from proxia.storage.repository import ProxyStorage


@pytest.fixture
def pool() -> ProxyPool:
    return ProxyPool()


@pytest.fixture
def make_pool() -> type[ProxyPool]:
    return ProxyPool


@pytest.fixture
def mock_clock() -> Mock:
    return Mock(return_value=1000.0)


@pytest_asyncio.fixture
async def storage(tmp_path: Path) -> AsyncIterator[ProxyStorage]:
    repo = ProxyStorage(tmp_path / "proxia.db")
    await repo.initialize()
    try:
        yield repo
    finally:
        await repo.close()
