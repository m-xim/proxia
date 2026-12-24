import asyncio
import logging
import sys

import structlog
import uvicorn
from dishka import make_async_container

from proxia.api.app import create_app
from proxia.di import ProxiaProvider
from proxia.gateway.config import write_gateway_config
from proxia.gateway.controller import MihomoController, run_mihomo_poller
from proxia.settings import load_settings
from proxia.updater import Updater

LOG_LEVEL = logging.INFO


def configure_logging(*, json_output: bool) -> None:
    renderer = structlog.processors.JSONRenderer() if json_output else structlog.dev.ConsoleRenderer()
    shared_processors = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.format_exc_info,
    ]
    structlog.configure(
        processors=[*shared_processors, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        wrapper_class=structlog.make_filtering_bound_logger(LOG_LEVEL),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(formatter)
    root_logger = logging.getLogger()
    root_logger.handlers[:] = [handler]
    root_logger.setLevel(LOG_LEVEL)


async def run_main() -> None:
    settings = load_settings()
    configure_logging(json_output=settings.log_json)
    async with make_async_container(ProxiaProvider(settings=settings)) as container:
        updater = await container.get(Updater)
        try:
            write_gateway_config(settings)
            controller = await container.get(MihomoController | None)  # type: ignore[arg-type]
            app = create_app(settings=settings, container=container)
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host=settings.api.host,
                    port=settings.api.port,
                    log_config=None,
                )
            )
            async with asyncio.TaskGroup() as tg:
                bg_tasks: list[asyncio.Task[None]] = [tg.create_task(updater.run_forever())]
                if controller is not None:
                    bg_tasks.append(
                        tg.create_task(
                            run_mihomo_poller(
                                updater.pool,
                                controller,
                                interval_s=settings.gateway.controller_poll_interval_s,
                            )
                        )
                    )
                try:
                    await server.serve()
                finally:
                    for task in bg_tasks:
                        task.cancel()
        finally:
            await updater.close()


if __name__ == "__main__":
    asyncio.run(run_main())
