from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from factories import make_validated as _make_validated

from proxia.classification.heuristics import classify_hosting, classify_mobile
from proxia.classification.rules import ClassificationRules
from proxia.classification.service import ClassificationEnricher
from proxia.models import GeoInfo, ValidatedProxy


def make_validated(
    asn: str = "AS12345",
    *,
    host: str = "5.6.7.8",
    exit_ip: str = "5.6.7.8",
    org: str = "",
) -> ValidatedProxy:
    return _make_validated(host, exit_ip=exit_ip, asn=asn, org=org)


def test_classification_prefers_real_isp_names() -> None:
    assert classify_hosting("Global Internet Solutions LLC", "Hosting")
    assert classify_hosting("Cloudflare, Inc.")
    assert not classify_hosting("JSC ER-Telecom Holding", "ER-Telecom")
    assert classify_mobile("MTS PJSC", "Mobile")
    assert classify_mobile("PJSC MegaFon", "MegaFon")
    assert classify_mobile("Vodafone GmbH")
    assert classify_mobile("T-Mobile USA")
    assert not classify_mobile("Rostelecom", "Broadband")


def test_classification_rules_combine_openasn_merged_and_heuristics() -> None:
    rules = ClassificationRules()

    mmdb_mobile = rules.apply(
        GeoInfo(country_code="DE"),
        openasn_record={"asn": 3209, "as_org": "Vodafone", "mobile_carrier": True, "core_verdict": "mobile"},
    )
    assert mmdb_mobile.asn == "AS3209"
    assert mmdb_mobile.org == "Vodafone"
    assert mmdb_mobile.mobile is True
    assert mmdb_mobile.hosting is False

    mmdb_hosting = rules.apply(
        GeoInfo(country_code="US"),
        openasn_record={"asn": 15169, "as_org": "Google", "datacenter_range": True, "core_verdict": "hosting"},
    )
    assert mmdb_hosting.hosting is True
    assert mmdb_hosting.mobile is False

    merged_tor = rules.apply(
        GeoInfo(country_code="DE"),
        merged_record={
            "asn": {"autonomous_system_number": 60729, "autonomous_system_organization": "Zwiebelfreunde"},
            "proxy": {"is_tor": True, "is_proxy": True, "is_hosting": False},
        },
    )
    assert merged_tor.asn == "AS60729"
    assert merged_tor.org == "Zwiebelfreunde"
    assert merged_tor.hosting is True

    merged_residential_proxy = rules.apply(
        GeoInfo(country_code="RU", org="MTS PJSC"),
        merged_record={"proxy": {"is_proxy": True, "is_hosting": False, "is_vpn": False, "is_tor": False}},
    )
    assert merged_residential_proxy.hosting is False
    assert merged_residential_proxy.mobile is True


@pytest.mark.asyncio
async def test_enricher_uses_cache_and_survives_fetch_failure(tmp_path: Path, mock_clock: Mock) -> None:
    openasn_path = tmp_path / "openasn.mmdb"
    merged_path = tmp_path / "Merged-IP.mmdb"
    openasn_path.write_bytes(b"placeholder")
    merged_path.write_bytes(b"placeholder")

    fetch_mmdb = AsyncMock(return_value=True)
    enricher = ClassificationEnricher(
        cache_dir=tmp_path,
        ttl_s=100.0,
        openasn_path=openasn_path,
        merged_path=merged_path,
        fetch_mmdb=fetch_mmdb,
        clock=mock_clock,
    )

    first = await enricher.enrich([make_validated(org="MTS PJSC"), make_validated(org="Hetzner Online")])
    assert [(item.geo.hosting, item.geo.mobile) for item in first] == [(False, True), (True, False)]
    assert fetch_mmdb.await_count == 2

    # Within TTL: no extra downloads.
    mock_clock.return_value = 1050.0
    await enricher.enrich([make_validated(org="Rostelecom")])
    assert fetch_mmdb.await_count == 2

    mock_clock.return_value = 1200.0
    stale_enricher = ClassificationEnricher(
        cache_dir=tmp_path,
        ttl_s=100.0,
        openasn_path=openasn_path,
        merged_path=merged_path,
        fetch_mmdb=AsyncMock(side_effect=RuntimeError("network is down")),
        clock=mock_clock,
    )
    stale = await stale_enricher.enrich([make_validated(org="MTS PJSC"), make_validated(org="Hetzner Online")])
    assert [(item.geo.hosting, item.geo.mobile) for item in stale] == [(False, True), (True, False)]


@pytest.mark.asyncio
async def test_enricher_disabled_skips_fetch_and_mmdb(tmp_path: Path) -> None:
    fetch_mmdb = AsyncMock(return_value=True)
    enricher = ClassificationEnricher(
        cache_dir=tmp_path,
        ttl_s=100.0,
        enabled=False,
        fetch_mmdb=fetch_mmdb,
    )
    item = make_validated(org="Hetzner Online")
    result = await enricher.enrich([item])
    assert result == [item]
    assert await enricher.enrich([]) == []
    fetch_mmdb.assert_not_awaited()
