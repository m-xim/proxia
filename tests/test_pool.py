from collections.abc import Iterable
from unittest.mock import Mock

from factories import make_validated

from proxia.models import AnonymityLevel, Profile, ProxyAddress, ProxyProtocol, ValidatedProxy
from proxia.pool import PoolStats, ProxyPool


def proxies(entries: Iterable[ValidatedProxy]) -> list[ProxyAddress]:
    return [entry.proxy for entry in entries]


def test_ranks_residential_above_hosting_and_sorts_by_latency(pool: ProxyPool) -> None:
    residential = make_validated("5.6.7.8", 300.0)
    fast_hosting = make_validated("5.6.7.9", 50.0, hosting=True)
    slow_hosting = make_validated("5.6.7.10", 100.0, hosting=True)

    pool.replace([residential, fast_hosting, slow_hosting])

    assert proxies(pool.live_sorted()) == [residential.proxy, fast_hosting.proxy, slow_hosting.proxy]


def test_filters_entries_by_profile_and_reports_stats(pool: ProxyPool) -> None:
    residential = make_validated("5.6.7.8", 200.0)
    mobile = make_validated("5.6.7.9", 100.0, mobile=True)
    datacenter = make_validated("5.6.7.10", 10.0, hosting=True)

    pool.replace([residential, mobile, datacenter])

    assert set(proxies(pool.live_for_profile(Profile.BEST))) == {
        residential.proxy,
        mobile.proxy,
        datacenter.proxy,
    }
    assert proxies(pool.live_for_profile(Profile.RESIDENTIAL)) == [residential.proxy]
    assert proxies(pool.live_for_profile(Profile.MOBILE)) == [mobile.proxy]
    assert set(proxies(pool.live_for_profile(Profile.CONSUMER))) == {residential.proxy, mobile.proxy}
    assert proxies(pool.live_for_profile(Profile.DATACENTER)) == [datacenter.proxy]
    assert pool.stats() == PoolStats(
        live=3,
        profiles={
            Profile.BEST: 3,
            Profile.RESIDENTIAL: 1,
            Profile.MOBILE: 1,
            Profile.CONSUMER: 2,
            Profile.DATACENTER: 1,
        },
    )


def test_limits_upstreams_per_profile(make_pool: type[ProxyPool]) -> None:
    pool = make_pool(max_upstreams_per_profile=1)
    slow = make_validated("5.6.7.8", 200.0)
    fast = make_validated("5.6.7.9", 20.0)

    pool.replace([slow, fast])

    assert proxies(pool.live_for_profile(Profile.BEST)) == [fast.proxy]
    assert pool.stats().profiles[Profile.BEST] == 1


def test_candidates_filter_by_country_protocol_exclude_and_limit(pool: ProxyPool) -> None:
    ru_http = make_validated("5.6.7.8", 10.0, protocol=ProxyProtocol.HTTP, port=8080)
    ru_socks = make_validated("5.6.7.9", 20.0, protocol=ProxyProtocol.SOCKS5, port=1080)
    kz_http = make_validated("5.6.7.10", 30.0, country="KZ")

    pool.replace([ru_http, ru_socks, kz_http])

    assert proxies(pool.candidates(country="RU")) == [ru_http.proxy, ru_socks.proxy]
    assert proxies(pool.candidates(country="KZ")) == [kz_http.proxy]
    assert proxies(pool.candidates(country="RU", protocol=ProxyProtocol.SOCKS5)) == [ru_socks.proxy]
    assert proxies(pool.candidates(country="RU", exclude={"5.6.7.8:8080"})) == [ru_socks.proxy]
    assert proxies(pool.candidates(country="RU", limit=1)) == [ru_http.proxy]
    assert pool.candidates(protocol=ProxyProtocol.HTTP, profile=Profile.MOBILE) == []


def test_replace_removes_missing_proxies(pool: ProxyPool) -> None:
    first = make_validated("5.6.7.8", 20.0)
    second = make_validated("5.6.7.9", 10.0)

    pool.replace([first, second])
    assert proxies(pool.live_sorted()) == [second.proxy, first.proxy]

    pool.replace([second])
    assert proxies(pool.live_sorted()) == [second.proxy]
    assert pool.stats().live == 1


def test_missing_proxy_in_replace_records_failure_and_demotes_rank(pool: ProxyPool) -> None:
    fast = make_validated("5.6.7.8", 10.0)
    reliable = make_validated("5.6.7.9", 100.0)

    pool.replace([fast, reliable])
    assert proxies(pool.live_sorted()) == [fast.proxy, reliable.proxy]

    pool.replace([reliable])
    pool.replace([fast, reliable])

    assert pool.stability_snapshot()[str(fast.proxy)].outcomes == (True, False, True)
    assert proxies(pool.live_sorted()) == [reliable.proxy, fast.proxy]


def test_penalizes_sources_when_their_proxies_drop(pool: ProxyPool) -> None:
    unstable = make_validated("5.6.7.8", 50.0, source="unstable")
    stable = make_validated("5.6.7.9", 50.0, source="stable")
    fresh = make_validated("5.6.7.10", 10.0, source="unstable")

    pool.replace([unstable, stable])
    pool.replace([stable])
    pool.replace([fresh, make_validated("5.6.7.9", 100.0, source="stable")])

    rates = pool.source_failure_rates()
    assert rates["stable"] == 0.0
    assert rates["unstable"] > rates["stable"]
    assert proxies(pool.live_sorted()) == [stable.proxy, fresh.proxy]


def test_sliding_window_caps_history_at_16_and_evicts_old_failures(pool: ProxyPool) -> None:
    recovering = make_validated("5.6.7.8", 10.0)
    consistently_bad = make_validated("5.6.7.9", 10.0)
    pool.replace([recovering, consistently_bad])

    pool.record_health(recovering.proxy, healthy=False)
    for _ in range(5):
        pool.record_health(consistently_bad.proxy, healthy=False)

    assert pool.stability[str(recovering.proxy)].failure_rate < pool.stability[str(consistently_bad.proxy)].failure_rate
    assert proxies(pool.live_sorted()) == [recovering.proxy, consistently_bad.proxy]

    for _ in range(16):
        pool.record_health(recovering.proxy, healthy=True)

    record = pool.stability[str(recovering.proxy)]
    assert len(record.outcomes) == 16
    assert record.failure_rate == 0.0


def test_cooldown_activates_on_consecutive_failures_and_clears_on_success(
    make_pool: type[ProxyPool],
    mock_clock: Mock,
) -> None:
    pool = make_pool(clock=mock_clock, cooldown_threshold=3, cooldown_duration_s=120.0)
    flaky = make_validated("5.6.7.8", 10.0)
    healthy = make_validated("5.6.7.9", 100.0)
    pool.replace([flaky, healthy])

    pool.record_health(flaky.proxy, healthy=False)
    pool.record_health(flaky.proxy, healthy=False)
    assert not pool.is_in_cooldown(flaky.proxy)

    pool.record_health(flaky.proxy, healthy=False)
    assert pool.is_in_cooldown(flaky.proxy)
    assert proxies(pool.candidates()) == [healthy.proxy]

    pool.record_health(flaky.proxy, healthy=True)
    assert not pool.is_in_cooldown(flaky.proxy)
    assert flaky.proxy in proxies(pool.candidates())


def test_domain_quarantine_is_isolated_per_domain_and_demotes_after_expiry(
    make_pool: type[ProxyPool],
    mock_clock: Mock,
) -> None:
    pool = make_pool(clock=mock_clock, domain_quarantine_duration_s=300.0)
    proxy_a = make_validated("5.6.7.8", 10.0)
    proxy_b = make_validated("5.6.7.9", 50.0)
    pool.replace([proxy_a, proxy_b])

    pool.quarantine_domain(proxy_a.proxy, "Example.COM:443")

    assert proxies(pool.candidates(domain="example.com")) == [proxy_b.proxy]
    assert proxies(pool.candidates(domain="other.org")) == [proxy_a.proxy, proxy_b.proxy]
    assert proxies(pool.candidates()) == [proxy_a.proxy, proxy_b.proxy]

    mock_clock.return_value += 400.0
    assert proxies(pool.candidates(domain="example.com")) == [proxy_b.proxy, proxy_a.proxy]


def test_transparent_proxies_excluded_from_residential_and_mobile(pool: ProxyPool) -> None:
    elite_res = make_validated("5.6.7.8", 20.0)
    trans_res = make_validated("5.6.7.9", 10.0)
    trans_mob = make_validated("5.6.7.10", 10.0, mobile=True)
    pool.replace([elite_res, trans_res, trans_mob])

    pool.set_anonymity(elite_res.proxy, AnonymityLevel.ELITE)
    pool.set_anonymity(trans_res.proxy, AnonymityLevel.TRANSPARENT)
    pool.set_anonymity(trans_mob.proxy, AnonymityLevel.TRANSPARENT)

    assert proxies(pool.live_for_profile(Profile.RESIDENTIAL)) == [elite_res.proxy]
    assert proxies(pool.live_for_profile(Profile.MOBILE)) == []
    assert proxies(pool.live_for_profile(Profile.CONSUMER)) == [elite_res.proxy]
    assert len(pool.live_for_profile(Profile.BEST)) == 3


def test_reliable_datacenter_outranks_flaky_residential(pool: ProxyPool) -> None:
    flaky_res = make_validated("5.6.7.8", 100.0)
    stable_dc = make_validated("5.6.7.9", 200.0, hosting=True)
    pool.replace([flaky_res, stable_dc])

    pool.record_health(flaky_res.proxy, healthy=False)

    assert proxies(pool.live_sorted()) == [stable_dc.proxy, flaky_res.proxy]


def test_update_latency_applies_ema(pool: ProxyPool) -> None:
    entry = make_validated("5.6.7.8", 200.0, hosting=True)
    pool.replace([entry])

    pool.update_latency(entry.proxy, 50.0)

    assert pool.entries[entry.proxy].latency_ms == 140.0


def test_fast_proven_proxy_outranks_slow_untested_proxy(pool: ProxyPool) -> None:
    fast_proven = make_validated("5.6.7.8", 250.0)
    slow_fresh = make_validated("5.6.7.9", 4000.0)
    pool.replace([fast_proven, slow_fresh])

    pool.record_health(fast_proven.proxy, healthy=False)
    for _ in range(5):
        pool.record_health(fast_proven.proxy, healthy=True)

    assert proxies(pool.live_sorted()) == [fast_proven.proxy, slow_fresh.proxy]
