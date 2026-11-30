# SPDX-License-Identifier: Apache-2.0
"""Application factory and background-task lifecycle."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .. import __version__
from ..alerts import AlertEngine
from ..auth import IdentityVerifier, build_verifier
from ..bus import Bus
from ..config import Settings, SiteConfig, load_site_config
from ..device_settings import DeviceSettings, DeviceSettingsAdmin
from ..ingest import Ingest
from ..layout import Layout, Locations
from ..panels import Panels
from ..push import Notifier
from ..registry import Registry
from ..storage.repo import Storage
from . import problems
from .routes import router
from .security import DOCS_CSP, SecurityMiddleware

log = logging.getLogger(__name__)

OPENAPI_URL = "/api/v1/openapi.json"


@dataclass
class Services:
    settings: Settings
    cfg: SiteConfig
    storage: Storage
    registry: Registry
    bus: Bus
    alerts: AlertEngine
    notifier: Notifier
    ingest: Ingest
    verifier: IdentityVerifier
    layout: Layout
    locations: Locations
    device_settings: DeviceSettings
    device_settings_admin: DeviceSettingsAdmin
    panels: Panels
    tasks: list[asyncio.Task[Any]] = field(default_factory=list)


async def build_services(
    settings: Settings, cfg: SiteConfig, verifier: IdentityVerifier | None = None
) -> Services:
    storage = await Storage.open(settings.database_url)
    device_settings = DeviceSettings(cfg)
    registry = Registry(cfg, device_settings)
    registry.load_rows(await storage.list_devices())
    bus = Bus()
    layout = Layout(cfg)
    alerts = AlertEngine(cfg, registry, storage, bus, layout, device_settings)
    panels = Panels(cfg, layout, device_settings, registry)
    locations = Locations(cfg, layout, storage, registry, alerts, bus, panels)
    await locations.start()
    device_settings_admin = DeviceSettingsAdmin(
        cfg, device_settings, storage, registry, alerts, bus, locations
    )
    await device_settings_admin.start()
    await alerts.load()
    notifier = Notifier(settings, cfg, storage)
    alerts.listeners.append(notifier.on_alert)
    ingest = Ingest(settings, registry, storage, alerts, bus)
    return Services(
        settings,
        cfg,
        storage,
        registry,
        bus,
        alerts,
        notifier,
        ingest,
        verifier or build_verifier(settings),
        layout,
        locations,
        device_settings,
        device_settings_admin,
        panels,
    )


async def _maintenance(s: Services) -> None:
    while True:
        try:
            await s.storage.rollup()
            await s.storage.prune(s.cfg.retention.raw_messages, s.cfg.retention.readings)
        except Exception:
            log.exception("maintenance failed")
        await asyncio.sleep(600)


def create_app(
    settings: Settings | None = None,
    cfg: SiteConfig | None = None,
    *,
    verifier: IdentityVerifier | None = None,
    background: bool = True,
) -> FastAPI:
    settings = settings or Settings()
    cfg = cfg or load_site_config(settings.config_file)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        s = await build_services(settings, cfg, verifier)
        app.state.svc = s
        if background:
            s.tasks = [
                asyncio.create_task(s.ingest.run(), name="ingest"),
                asyncio.create_task(s.alerts.run(), name="alerts"),
                asyncio.create_task(_maintenance(s), name="maintenance"),
            ]
        log.info(
            "zbui started",
            extra={"version": __version__, "site": cfg.site.name, "users": len(cfg.auth.users)},
        )
        try:
            yield
        finally:
            for t in s.tasks:
                t.cancel()
            await asyncio.gather(*s.tasks, return_exceptions=True)
            await s.storage.close()

    app = FastAPI(
        title="zbui API",
        version=__version__,
        lifespan=lifespan,
        openapi_url=OPENAPI_URL,
        docs_url=None,
        redoc_url=None,
        description="Zigbee2MQTT monitoring API. Errors are RFC 9457 Problem Details; "
        "timestamps RFC 3339 UTC; values SI/metric.",
        license_info={"name": "Apache-2.0", "identifier": "Apache-2.0"},
    )
    app.add_middleware(
        SecurityMiddleware,
        public_origin=settings.public_origin,
        hsts=settings.public_url.startswith("https://"),
    )
    problems.install(app)
    app.include_router(router)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    async def readyz(request: Request) -> JSONResponse:
        s: Services = request.app.state.svc
        checks = {"database": await s.storage.ping(), "mqtt": s.ingest.connected}
        ok = all(checks.values())
        return JSONResponse(
            {"status": "ok" if ok else "unavailable", "checks": checks},
            status_code=200 if ok else 503,
        )

    if settings.api_docs_enabled:

        @app.get("/api/v1/docs", include_in_schema=False)
        async def api_docs() -> HTMLResponse:
            resp = get_swagger_ui_html(
                openapi_url=OPENAPI_URL,
                title=f"{app.title} - Swagger UI",
                swagger_favicon_url="/favicon.ico",
            )
            resp.headers["Content-Security-Policy"] = DOCS_CSP
            return resp

    if settings.metrics_enabled:

        @app.get("/metrics", include_in_schema=False)
        async def metrics() -> Response:
            return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    _mount_spa(app, settings.static_dir)
    return app


def _mount_spa(app: FastAPI, static: Path | None) -> None:
    """Serve the built PWA. Unknown non-API paths return index.html (client-side routing)."""
    if not static or not (static / "index.html").exists():
        return
    index = static / "index.html"
    if (static / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")
    root = static.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> Response:
        if path.startswith(("api/", "healthz", "readyz", "metrics")):
            return problems.problem(404, "not found")
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root):
            headers = {}
            if candidate.name in ("sw.js", "index.html", "manifest.webmanifest"):
                headers["Cache-Control"] = "no-cache"  # must revalidate to pick up new builds
            media = "application/manifest+json" if candidate.suffix == ".webmanifest" else None
            return FileResponse(candidate, headers=headers, media_type=media)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
