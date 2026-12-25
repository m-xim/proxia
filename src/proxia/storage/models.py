from sqlalchemy import JSON, Boolean, Float, Index, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class ProxySourceRow(Base):
    __tablename__ = "proxy_sources"

    url: Mapped[str] = mapped_column(String, primary_key=True)
    protocol: Mapped[str] = mapped_column(String(16), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    last_yield: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fetch_ok: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fetch_fail: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_checked_at: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cooldown_until: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)


class ProxyHistoryRow(Base):
    __tablename__ = "proxies"
    __table_args__ = (
        Index("ix_proxies_last_live_at", "last_live_at"),
        Index("ix_proxies_country_live", "country_code", "last_live_at"),
    )

    proxy_key: Mapped[str] = mapped_column(String, primary_key=True)
    protocol: Mapped[str] = mapped_column(String(16), nullable=False)
    host: Mapped[str] = mapped_column(String(64), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    username: Mapped[str] = mapped_column(String, nullable=False, default="")
    password: Mapped[str] = mapped_column(String, nullable=False, default="")
    country_code: Mapped[str] = mapped_column(String(8), nullable=False, default="XX")
    exit_ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    asn: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    isp: Mapped[str] = mapped_column(String, nullable=False, default="")
    org: Mapped[str] = mapped_column(String, nullable=False, default="")
    hosting: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    mobile: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String, nullable=False, default="")
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    ema_latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    successes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    first_seen_at: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    last_seen_at: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    last_live_at: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    anonymity: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    outcomes_json: Mapped[list[bool]] = mapped_column(JSON, nullable=False, default=list)
    cooldown_until: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)


class DomainStabilityRow(Base):
    __tablename__ = "domain_stability"

    domain: Mapped[str] = mapped_column(String, primary_key=True)
    proxy_key: Mapped[str] = mapped_column(String, primary_key=True)
    outcomes_json: Mapped[list[bool]] = mapped_column(JSON, nullable=False, default=list)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quarantine_until: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)


class SourceStabilityRow(Base):
    __tablename__ = "source_stability"

    source: Mapped[str] = mapped_column(String, primary_key=True)
    outcomes_json: Mapped[list[bool]] = mapped_column(JSON, nullable=False, default=list)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
