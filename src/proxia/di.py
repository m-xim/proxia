from collections.abc import AsyncIterator, Iterator

import zapros
from dishka import Provider, Scope, provide

from proxia.api.service import ProxyService
from proxia.api.validator import CheckUrlValidator, JudgeValidator, ProxyValidator
from proxia.classification.service import ClassificationEnricher, ProxyClassifier
from proxia.gateway.controller import MihomoController, MihomoControllerClient
from proxia.pool import ProxyPool
from proxia.settings import UpdaterSettings, load_settings
from proxia.sources.base import CompositeAdapter, ProxyAdapter
from proxia.sources.prechecked import PrecheckedListAdapter
from proxia.sources.psc import ProxyScraperCheckerAdapter
from proxia.storage.repository import ProxyStorage
from proxia.updater import Updater


class ProxiaProvider(Provider):
    def __init__(self, *, settings: UpdaterSettings | None = None) -> None:
        super().__init__()
        self._settings = settings

    @provide(scope=Scope.APP)
    def provide_settings(self) -> UpdaterSettings:
        return self._settings if self._settings is not None else load_settings()

    @provide(scope=Scope.APP)
    async def provide_http_client(self) -> AsyncIterator[zapros.AsyncClient]:
        async with zapros.AsyncClient() as client:
            yield client

    @provide(scope=Scope.APP)
    def provide_pool(self, settings: UpdaterSettings) -> ProxyPool:
        return ProxyPool(max_upstreams_per_profile=settings.max_upstreams_per_profile)

    @provide(scope=Scope.APP)
    def provide_storage(self, settings: UpdaterSettings) -> ProxyStorage | None:
        if settings.db_path is None:
            return None
        return ProxyStorage(settings.db_path)

    @provide(scope=Scope.APP)
    async def provide_adapter(
        self, settings: UpdaterSettings, storage: ProxyStorage | None
    ) -> AsyncIterator[ProxyAdapter]:
        adapters: list[ProxyAdapter] = [
            ProxyScraperCheckerAdapter(
                settings.checker,
                countries=settings.countries,
                storage=storage,
                known_live_max_age_s=settings.known_live_max_age_s,
            )
        ]
        if settings.prechecked.enabled:
            adapters.append(
                PrecheckedListAdapter(
                    settings.prechecked,
                    countries=settings.countries,
                    cache_path=settings.checker.work_dir / "http_cache_prechecked.db",
                )
            )
        adapter: ProxyAdapter = adapters[0] if len(adapters) == 1 else CompositeAdapter(adapters)
        try:
            yield adapter
        finally:
            await adapter.aclose()

    @provide(scope=Scope.APP)
    def provide_classifier(self, settings: UpdaterSettings) -> Iterator[ProxyClassifier]:
        classifier = ClassificationEnricher(
            cache_dir=settings.checker.work_dir,
            ttl_s=settings.classification.cache_ttl_s,
            enabled=settings.classification.enabled,
        )
        try:
            yield classifier
        finally:
            classifier.close()

    @provide(scope=Scope.APP)
    def provide_updater(
        self,
        settings: UpdaterSettings,
        pool: ProxyPool,
        adapter: ProxyAdapter,
        classifier: ProxyClassifier,
        storage: ProxyStorage | None,
        validator: ProxyValidator,
    ) -> Updater:
        return Updater(
            settings,
            pool=pool,
            adapter=adapter,
            classifier=classifier,
            storage=storage,
            validator=validator,
        )

    @provide(scope=Scope.APP)
    def provide_validator(
        self,
        settings: UpdaterSettings,
        pool: ProxyPool,
        client: zapros.AsyncClient,
    ) -> ProxyValidator:
        check_validator = CheckUrlValidator(
            url=settings.checker.check_url,
            timeout_s=settings.checker.timeout_s,
            client=client,
        )
        if settings.judge.enabled and settings.judge.url.strip():
            return JudgeValidator(
                url=settings.judge.url,
                timeout_s=settings.judge.timeout_s,
                client_ip=settings.judge.client_ip,
                pool=pool,
                client=client,
                fallback=check_validator,
            )
        return check_validator

    @provide(scope=Scope.APP)
    def provide_controller(
        self,
        settings: UpdaterSettings,
        client: zapros.AsyncClient,
    ) -> MihomoController | None:
        base_url = settings.gateway.controller_url.strip()
        if not base_url:
            return None
        return MihomoControllerClient(
            base_url=base_url,
            secret=settings.gateway.controller_secret,
            client=client,
        )

    @provide(scope=Scope.APP)
    def provide_service(
        self,
        settings: UpdaterSettings,
        pool: ProxyPool,
        validator: ProxyValidator,
    ) -> ProxyService:
        return ProxyService(pool=pool, countries=settings.countries, validator=validator)
