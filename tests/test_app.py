import json
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from factories import make_validated

from proxia.models import Profile, ProxyAddress, ProxyProtocol, ValidatedProxy
from proxia.pool import ProxyPool
from proxia.settings import ApiSettings, CheckerSettings, UpdaterSettings
from proxia.sources.prechecked import PrecheckedListAdapter
from proxia.updater import Updater

PRECHECKED_SOURCE = PrecheckedListAdapter.name

PROXY_A = ProxyAddress(ProxyProtocol.HTTP, "5.6.7.8", 8080)
PROXY_B = ProxyAddress(ProxyProtocol.SOCKS5, "5.6.7.9", 1080)


class FakeAdapter:
    name = "fake"

    def __init__(self, validated: list[ValidatedProxy]) -> None:
        self.validated = list(validated)
        self.calls = 0
        self.fail = False

    async def collect(self) -> list[ValidatedProxy]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("checker is down")
        return list(self.validated)

    async def aclose(self) -> None:
        return None


class FakeClassifier:
    async def ensure_databases(self) -> None:
        return None

    async def enrich(self, records: Sequence[ValidatedProxy]) -> list[ValidatedProxy]:
        return list(records)

    def close(self) -> None:
        return None


def make_settings(tmp_path: Path, *, db_path: Path | None = None) -> UpdaterSettings:
    return UpdaterSettings(
        api=ApiSettings(host="127.0.0.1", port=18080),
        checker=CheckerSettings(work_dir=tmp_path / "checker"),
        status_path=tmp_path / "status.json",
        check_interval_s=60.0,
        scrape_interval_s=600.0,
        db_path=db_path,
        pool_snapshot_max_age_s=3600.0,
    )


@pytest.fixture
def settings(tmp_path: Path) -> UpdaterSettings:
    return make_settings(tmp_path)


@pytest.mark.asyncio
async def test_updater_cycle_refreshes_pool_and_status(
    tmp_path: Path,
    settings: UpdaterSettings,
    pool: ProxyPool,
) -> None:
    adapter = FakeAdapter([make_validated(PROXY_A, 50.0), make_validated(PROXY_B, 100.0)])
    updater = Updater(settings, pool=pool, adapter=adapter, classifier=FakeClassifier())

    first = await updater.cycle(force_check=True)
    assert first.checked == 2
    assert first.live == 2
    assert first.profiles[Profile.BEST] == 2
    status = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))
    assert status["live"] == 2
    assert status["countries"] == ["RU"]
    assert status["api"] == {"host": "127.0.0.1", "port": 18080}
    assert adapter.calls == 1

    second = await updater.cycle()
    assert second.checked == 0
    assert adapter.calls == 1

    adapter.validated = [make_validated(PROXY_B, 100.0)]
    third = await updater.cycle(force_check=True)
    assert third.live == 1
    assert [entry.proxy for entry in updater.pool.live_sorted()] == [PROXY_B]
    assert adapter.calls == 2


@pytest.mark.asyncio
async def test_updater_keeps_pool_when_adapter_fails(
    settings: UpdaterSettings,
    pool: ProxyPool,
    mock_clock: Mock,
) -> None:
    mock_clock.return_value = 0.0
    adapter = FakeAdapter([make_validated(PROXY_A, 50.0)])
    updater = Updater(
        settings,
        pool=pool,
        adapter=adapter,
        classifier=FakeClassifier(),
        clock=mock_clock,
    )

    await updater.cycle(force_check=True)
    mock_clock.return_value = 601.0
    adapter.fail = True
    failed = await updater.cycle()
    assert failed.checked == 0
    assert failed.live == 1

    adapter.fail = False
    mock_clock.return_value = 662.0
    restored = await updater.cycle()
    assert restored.checked == 1
    assert adapter.calls == 3


@pytest.mark.asyncio
async def test_updater_persists_and_restores_pool_from_sqlite(
    tmp_path: Path,
    make_pool: type[ProxyPool],
    mock_clock: Mock,
) -> None:
    db_path = tmp_path / "proxia.db"
    adapter = FakeAdapter([make_validated(PROXY_A, 50.0), make_validated(PROXY_B, 100.0)])
    updater = Updater(
        make_settings(tmp_path, db_path=db_path),
        pool=make_pool(),
        adapter=adapter,
        classifier=FakeClassifier(),
        wall_clock=mock_clock,
    )
    await updater.cycle(force_check=True)
    await updater.close()

    mock_clock.return_value = 1_100.0
    restored = Updater(
        make_settings(tmp_path, db_path=db_path),
        pool=make_pool(),
        adapter=adapter,
        classifier=FakeClassifier(),
        wall_clock=mock_clock,
    )
    restored.next_check = float("inf")
    await restored.cycle()
    try:
        assert restored.pool.live == 2
        assert [entry.proxy for entry in restored.pool.live_sorted()] == [PROXY_A, PROXY_B]
    finally:
        await restored.close()

    # Records older than pool_snapshot_max_age_s (3600s) are ignored on restore.
    mock_clock.return_value = 5_000.0
    stale = Updater(
        make_settings(tmp_path, db_path=db_path),
        pool=make_pool(),
        adapter=adapter,
        classifier=FakeClassifier(),
        wall_clock=mock_clock,
    )
    stale.next_check = float("inf")
    await stale.cycle()
    try:
        assert stale.pool.live == 0
    finally:
        await stale.close()


@pytest.mark.asyncio
async def test_updater_revalidates_pool_and_verifies_prechecked(
    settings: UpdaterSettings,
    make_pool: type[ProxyPool],
    mock_clock: Mock,
) -> None:
    good_prechecked = make_validated(PROXY_A, 100.0, source=PRECHECKED_SOURCE)
    dead_prechecked = make_validated(PROXY_B, 50.0, source=PRECHECKED_SOURCE)

    class MixedAdapter:
        name = "mixed"

        async def collect(self) -> list[ValidatedProxy]:
            return [good_prechecked, dead_prechecked]

        async def aclose(self) -> None:
            return None

    alive_set = {PROXY_A}
    fake_validator = AsyncMock(side_effect=lambda entry: entry.proxy in alive_set)

    mock_clock.return_value = 100.0
    updater = Updater(
        settings,
        pool=make_pool(clock=mock_clock),
        adapter=MixedAdapter(),
        classifier=FakeClassifier(),
        validator=fake_validator,
        clock=mock_clock,
        wall_clock=mock_clock,
    )
    try:
        first = await updater.cycle()
        assert first.checked == 1
        assert [e.proxy for e in updater.pool.live_sorted()] == [PROXY_A]

        # Between scrapes, revalidation detects when PROXY_A dies and puts it in cooldown after 3 failures.
        updater.next_check = 1000.0
        alive_set.clear()
        mock_clock.return_value = 190.0
        await updater.cycle()
        assert updater.pool.stability[str(PROXY_A)].consecutive_failures == 1

        mock_clock.return_value = 280.0
        updater.next_check = 1000.0
        await updater.cycle()
        assert updater.pool.stability[str(PROXY_A)].consecutive_failures == 2

        mock_clock.return_value = 370.0
        updater.next_check = 1000.0
        await updater.cycle()
        assert updater.pool.is_in_cooldown(PROXY_A)
        assert updater.pool.candidates() == []
    finally:
        await updater.close()
