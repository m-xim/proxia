from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import MetaData, delete, event, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from proxia.models import AnonymityLevel, GeoInfo, ProxyAddress, ProxyProtocol, ValidatedProxy
from proxia.pool import ProxyPool, StabilityRecord
from proxia.storage.models import Base, DomainStabilityRow, ProxyHistoryRow, ProxySourceRow, SourceStabilityRow

EMA_ALPHA = 0.3
MAX_CONSECUTIVE_FAILURES = 15
SCHEMA_VERSION = 2


@dataclass(frozen=True, slots=True)
class SourceOutcome:
    url: str
    protocol: str
    ok: bool
    live_yield: int
    retry_after_s: float | None = None


@dataclass(frozen=True, slots=True)
class PoolSnapshot:
    entries: list[ValidatedProxy]
    stability: dict[str, StabilityRecord]
    sources: dict[str, StabilityRecord]
    domain_stability: dict[tuple[str, str], StabilityRecord]
    domain_quarantine: dict[tuple[str, str], float]


def configure_sqlite_connection(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.execute("PRAGMA temp_store=MEMORY")
    cursor.close()


def _decode_outcomes(raw: object) -> tuple[bool, ...]:
    return tuple(bool(item) for item in raw) if isinstance(raw, list) else ()


def _build_stability_record(outcomes: tuple[bool, ...], consecutive_failures: int) -> StabilityRecord:
    successes = sum(1 for ok in outcomes if ok)
    return StabilityRecord(
        outcomes=outcomes,
        consecutive_failures=consecutive_failures,
        successes=successes,
        failures=len(outcomes) - successes,
    )


def _row_to_validated(row: ProxyHistoryRow) -> ValidatedProxy | None:
    try:
        protocol = ProxyProtocol(row.protocol)
    except ValueError:
        return None
    return ValidatedProxy(
        proxy=ProxyAddress(protocol, row.host, row.port, row.username, row.password),
        source=row.source or "sqlite-cache",
        exit_ip=row.exit_ip or row.host,
        latency_ms=row.ema_latency_ms or row.latency_ms,
        geo=GeoInfo(
            country_code=row.country_code,
            isp=row.isp,
            org=row.org,
            asn=row.asn,
            hosting=row.hosting,
            mobile=row.mobile,
        ),
        anonymity=AnonymityLevel(row.anonymity) if row.anonymity in AnonymityLevel else AnonymityLevel.UNKNOWN,
    )


class ProxyStorage:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.engine: AsyncEngine | None = None
        self.session_factory: async_sessionmaker[AsyncSession] | None = None

    async def initialize(self) -> None:
        if self.engine is not None:
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        engine = create_async_engine(f"sqlite+aiosqlite:///{self.db_path}", echo=False)
        event.listen(engine.sync_engine, "connect", configure_sqlite_connection)
        async with engine.begin() as conn:
            await conn.run_sync(self.ensure_schema)
        self.engine = engine
        self.session_factory = async_sessionmaker(engine, expire_on_commit=False)

    @staticmethod
    def ensure_schema(connection: Any) -> None:
        current_version = connection.execute(text("PRAGMA user_version")).scalar_one()
        if current_version != SCHEMA_VERSION:
            existing = MetaData()
            existing.reflect(bind=connection)
            existing.drop_all(bind=connection)
            Base.metadata.create_all(connection)
            connection.execute(text(f"PRAGMA user_version = {SCHEMA_VERSION}"))
        else:
            Base.metadata.create_all(connection)

    async def close(self) -> None:
        if self.engine is not None:
            await self.engine.dispose()
            self.engine = None
            self.session_factory = None

    def _require_session(self) -> async_sessionmaker[AsyncSession]:
        if self.session_factory is None:
            raise RuntimeError("ProxyStorage is not initialized")
        return self.session_factory

    async def get_source_scores(self) -> dict[str, float]:
        async with self._require_session()() as session:
            rows = (await session.execute(select(ProxySourceRow))).scalars().all()
            return {row.url: float(row.score) for row in rows}

    async def get_cooled_down_sources(self, *, now: float) -> frozenset[str]:
        async with self._require_session()() as session:
            rows = (
                (await session.execute(select(ProxySourceRow).where(ProxySourceRow.cooldown_until > now)))
                .scalars()
                .all()
            )
            return frozenset(row.url for row in rows)

    async def record_source_outcomes(self, outcomes: Sequence[SourceOutcome], now: float) -> None:
        if not outcomes:
            return
        async with self._require_session()() as session, session.begin():
            existing = {row.url: row for row in (await session.execute(select(ProxySourceRow))).scalars().all()}
            for item in outcomes:
                cooldown_until = now + item.retry_after_s if item.retry_after_s is not None else 0.0
                row = existing.get(item.url)
                if row is None:
                    initial_score = (
                        1.0 if item.retry_after_s is not None else (float(item.live_yield) if item.ok else 0.5)
                    )
                    session.add(
                        ProxySourceRow(
                            url=item.url,
                            protocol=item.protocol,
                            score=initial_score,
                            last_yield=item.live_yield,
                            fetch_ok=int(item.ok),
                            fetch_fail=int(not item.ok),
                            last_checked_at=now,
                            cooldown_until=cooldown_until,
                        )
                    )
                    continue
                row.protocol = item.protocol
                if item.retry_after_s is not None:
                    row.cooldown_until = cooldown_until
                else:
                    target_score = float(item.live_yield) if item.ok else 0.0
                    row.score = round((1.0 - EMA_ALPHA) * row.score + EMA_ALPHA * target_score, 4)
                    if item.ok:
                        row.cooldown_until = 0.0
                row.last_yield = item.live_yield
                row.fetch_ok += int(item.ok)
                row.fetch_fail += int(not item.ok)
                row.last_checked_at = now

    async def sync_cycle(self, live_proxies: Sequence[ValidatedProxy], now: float, proxy_ttl_s: float) -> None:
        live_by_key = {str(item.proxy): item for item in live_proxies}
        async with self._require_session()() as session, session.begin():
            missing_stmt = update(ProxyHistoryRow).values(
                failures=ProxyHistoryRow.failures + 1,
                consecutive_failures=ProxyHistoryRow.consecutive_failures + 1,
                last_seen_at=now,
            )
            if live_by_key:
                missing_stmt = missing_stmt.where(ProxyHistoryRow.proxy_key.not_in(live_by_key))
            await session.execute(missing_stmt)

            if live_by_key:
                existing = {
                    row.proxy_key: row for row in (await session.execute(select(ProxyHistoryRow))).scalars().all()
                }
                for key, entry in live_by_key.items():
                    row = existing.get(key)
                    if row is None:
                        session.add(
                            ProxyHistoryRow(
                                proxy_key=key,
                                protocol=entry.proxy.protocol.value,
                                host=entry.proxy.host,
                                port=entry.proxy.port,
                                username=entry.proxy.username,
                                password=entry.proxy.password,
                                country_code=entry.geo.country_code,
                                exit_ip=entry.exit_ip,
                                asn=entry.geo.asn,
                                isp=entry.geo.isp,
                                org=entry.geo.org,
                                hosting=entry.geo.hosting,
                                mobile=entry.geo.mobile,
                                source=entry.source,
                                latency_ms=entry.latency_ms,
                                ema_latency_ms=entry.latency_ms,
                                successes=1,
                                failures=0,
                                consecutive_failures=0,
                                first_seen_at=now,
                                last_seen_at=now,
                                last_live_at=now,
                                anonymity=entry.anonymity.value,
                                outcomes_json=[],
                                cooldown_until=0.0,
                            )
                        )
                        continue
                    row.country_code = entry.geo.country_code
                    row.exit_ip = entry.exit_ip
                    row.asn = entry.geo.asn
                    row.isp = entry.geo.isp
                    row.org = entry.geo.org
                    row.hosting = entry.geo.hosting
                    row.mobile = entry.geo.mobile
                    row.source = entry.source
                    row.latency_ms = entry.latency_ms
                    row.ema_latency_ms = round((1.0 - EMA_ALPHA) * row.ema_latency_ms + EMA_ALPHA * entry.latency_ms, 2)
                    row.successes += 1
                    row.consecutive_failures = 0
                    row.last_seen_at = now
                    row.last_live_at = now

            cutoff = now - proxy_ttl_s
            await session.execute(
                delete(ProxyHistoryRow).where(
                    (ProxyHistoryRow.last_live_at < cutoff)
                    | (ProxyHistoryRow.consecutive_failures >= MAX_CONSECUTIVE_FAILURES)
                )
            )

    async def load_known_live(self, now: float, max_age_s: float, limit: int = 5000) -> dict[ProxyProtocol, list[str]]:
        cutoff = now - max_age_s
        result: dict[ProxyProtocol, list[str]] = {ProxyProtocol.HTTP: [], ProxyProtocol.SOCKS5: []}
        async with self._require_session()() as session:
            stmt = (
                select(ProxyHistoryRow)
                .where(
                    ProxyHistoryRow.last_live_at >= cutoff,
                    ProxyHistoryRow.consecutive_failures < MAX_CONSECUTIVE_FAILURES,
                )
                .order_by(
                    ProxyHistoryRow.hosting.asc(),
                    ProxyHistoryRow.consecutive_failures.asc(),
                    ProxyHistoryRow.ema_latency_ms.asc(),
                )
                .limit(limit)
            )
            for row in (await session.execute(stmt)).scalars().all():
                try:
                    protocol = ProxyProtocol(row.protocol)
                except ValueError:
                    continue
                if protocol in result:
                    result[protocol].append(f"{row.host}:{row.port}")
        return result

    async def load_recent_validated(self, now: float, max_age_s: float, limit: int = 5000) -> list[ValidatedProxy]:
        cutoff = now - max_age_s
        async with self._require_session()() as session:
            stmt = (
                select(ProxyHistoryRow)
                .where(ProxyHistoryRow.last_live_at >= cutoff, ProxyHistoryRow.consecutive_failures == 0)
                .order_by(ProxyHistoryRow.hosting.asc(), ProxyHistoryRow.ema_latency_ms.asc())
                .limit(limit)
            )
            rows = (await session.execute(stmt)).scalars().all()
        return [item for row in rows if (item := _row_to_validated(row)) is not None]

    async def save_pool_state(self, pool: ProxyPool, now: float) -> None:
        async with self._require_session()() as session, session.begin():
            by_key = {row.proxy_key: row for row in (await session.execute(select(ProxyHistoryRow))).scalars().all()}
            for entry in pool.entries.values():
                if (row := by_key.get(str(entry.proxy))) is not None:
                    row.anonymity = entry.anonymity.value
            for key, record in pool.stability.items():
                if (row := by_key.get(key)) is not None:
                    row.outcomes_json = list(record.outcomes)
                    row.consecutive_failures = record.consecutive_failures
                    row.cooldown_until = record.cooldown_until

            await session.execute(delete(SourceStabilityRow))
            session.add_all(
                SourceStabilityRow(
                    source=source,
                    outcomes_json=list(record.outcomes),
                    consecutive_failures=record.consecutive_failures,
                    updated_at=now,
                )
                for source, record in pool.sources.items()
            )

            await session.execute(delete(DomainStabilityRow))
            for domain, proxy_key in set(pool.domain_stability) | set(pool.domain_quarantine):
                d_record = pool.domain_stability.get((domain, proxy_key), StabilityRecord())
                quarantine_until = pool.domain_quarantine.get((domain, proxy_key), 0.0)
                if not d_record.outcomes and quarantine_until <= now:
                    continue
                session.add(
                    DomainStabilityRow(
                        domain=domain,
                        proxy_key=proxy_key,
                        outcomes_json=list(d_record.outcomes),
                        consecutive_failures=d_record.consecutive_failures,
                        quarantine_until=quarantine_until,
                        updated_at=now,
                    )
                )

    async def load_pool_state(self, now: float, max_age_s: float) -> PoolSnapshot:
        entries = await self.load_recent_validated(now=now, max_age_s=max_age_s)
        async with self._require_session()() as session:
            proxy_rows = (await session.execute(select(ProxyHistoryRow))).scalars().all()
            source_rows = (await session.execute(select(SourceStabilityRow))).scalars().all()
            domain_rows = (await session.execute(select(DomainStabilityRow))).scalars().all()

        stability: dict[str, StabilityRecord] = {}
        for row in proxy_rows:
            outcomes = _decode_outcomes(row.outcomes_json)
            if outcomes or row.cooldown_until > now or row.successes or row.failures:
                successes = sum(1 for ok in outcomes if ok) if outcomes else row.successes
                failures = len(outcomes) - successes if outcomes else row.failures
                stability[row.proxy_key] = StabilityRecord(
                    outcomes=outcomes,
                    consecutive_failures=row.consecutive_failures,
                    cooldown_until=row.cooldown_until,
                    successes=successes,
                    failures=failures,
                )

        sources = {
            row.source: _build_stability_record(_decode_outcomes(row.outcomes_json), row.consecutive_failures)
            for row in source_rows
        }

        domain_stability: dict[tuple[str, str], StabilityRecord] = {}
        domain_quarantine: dict[tuple[str, str], float] = {}
        for d_row in domain_rows:
            key = (d_row.domain, d_row.proxy_key)
            if outcomes := _decode_outcomes(d_row.outcomes_json):
                domain_stability[key] = _build_stability_record(outcomes, d_row.consecutive_failures)
            if d_row.quarantine_until > now:
                domain_quarantine[key] = d_row.quarantine_until

        return PoolSnapshot(
            entries=entries,
            stability=stability,
            sources=sources,
            domain_stability=domain_stability,
            domain_quarantine=domain_quarantine,
        )
