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

from fastapi import Depends, FastAPI, Request, Response
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel

from .. import __version__
from ..alert_config import AlertConfig, AlertConfigAdmin
from ..alerts import AlertEngine
from ..auth import IdentityVerifier, build_verifier
from ..bus import Bus
from ..commands import CommandTracker
from ..config import Role, Settings, SiteConfig, load_site_config
from ..designations import kind as designation_kinds
from ..designations.kind import DesignationType
from ..device_settings import DeviceSettings, DeviceSettingsAdmin
from ..features import Features
from ..ingest import Ingest
from ..kind_schemas import openapi_with_kinds
from ..layout import Layout, Locations
from ..maintenance import MaintenanceTracker
from ..panels import Panels
from ..panels import kind as panel_kinds
from ..panels.kind import PanelContext, PanelKind
from ..push import Notifier
from ..registry import Registry
from ..storage.repo import Storage
from . import problems
from .deps import require
from .problems import PROBLEM_RESPONSES, ApiError
from .routes import router
from .schemas import DeviceSettingsIn, PanelIn, PanelPutIn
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
    panel_context: PanelContext
    commands: CommandTracker
    maintenance: MaintenanceTracker
    features: Features
    alert_admin: AlertConfigAdmin
    tasks: list[asyncio.Task[Any]] = field(default_factory=list)


async def build_services(
    settings: Settings,
    cfg: SiteConfig,
    kinds: list[PanelKind],
    types: list[DesignationType],
    verifier: IdentityVerifier | None = None,
) -> Services:
    storage = await Storage.open(settings.database_url)
    device_settings = DeviceSettings(cfg)
    registry = Registry(cfg, device_settings)
    registry.load_rows(await storage.list_devices())
    bus = Bus()
    layout = Layout(cfg)
    alert_conf = AlertConfig(cfg)
    alerts = AlertEngine(cfg, registry, storage, bus, layout, device_settings, alert_conf)
    ctx = PanelContext(
        cfg, storage, registry, device_settings, {t.kind: t for t in types}, alert_conf
    )
    panels = Panels(cfg, layout, ctx, {k.kind: k for k in kinds})
    locations = Locations(cfg, layout, storage, registry, alerts, bus, panels)
    alert_admin = AlertConfigAdmin(cfg, alert_conf, storage, registry, alerts, bus, locations)
    await alert_admin.start()  # before locations: their start reads which rules are in force
    await locations.start()
    device_settings_admin = DeviceSettingsAdmin(
        cfg, device_settings, storage, registry, alerts, bus, locations
    )
    await device_settings_admin.start()
    await alerts.load()
    notifier = Notifier(settings, cfg, storage, alert_conf)
    features = Features(cfg, settings, storage, bus)
    await features.start()
    alerts.listeners.append(notifier.on_alert)
    await alerts.rescope()  # a config edit can hide a device or unmatch a rule across a restart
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
        ctx,
        ingest.commands,
        MaintenanceTracker(bus),
        features,
        alert_admin,
    )


async def _maintenance(s: Services) -> None:
    while True:
        try:
            await s.storage.rollup()
            await s.storage.prune(s.cfg.retention.raw_messages, s.cfg.retention.readings)
        except Exception:
            log.exception("maintenance failed")
        await asyncio.sleep(600)


def _refuse_uninstalled(
    cfg: SiteConfig, kinds: list[PanelKind], types: list[DesignationType]
) -> None:
    names = {k.kind for k in kinds}
    for p in cfg.panels:
        if p.kind not in names:
            raise ValueError(f"panels.{p.id}.kind: {p.kind!r} is not an installed panel kind")
    tnames = {t.kind for t in types}
    for key, ov in cfg.devices.items():
        d = ov.designation
        if d is not None and d.kind not in tnames:
            raise ValueError(
                f"devices.{key}.designation.kind: {d.kind!r} is not an installed designation type"
            )


def _panel_of(kind: str) -> Any:
    """Resolves the panel a kind's route is reached for: 404 unless it is one of ``kind``."""

    def dep(panel_id: str, request: Request) -> None:
        p = request.app.state.svc.panels.get(panel_id)
        if p is None or p.kind != kind:
            raise ApiError(404, "panel not found")
        request.state.panel = p

    return dep


def create_app(
    settings: Settings | None = None,
    cfg: SiteConfig | None = None,
    *,
    kinds: list[PanelKind] | None = None,
    types: list[DesignationType] | None = None,
    verifier: IdentityVerifier | None = None,
    background: bool = True,
) -> FastAPI:
    """``kinds`` and ``types`` are the installed panel kinds and designation types, discovery's
    when None; ``cfg`` may hold panels and designations of those alone."""
    settings = settings or Settings()
    kinds = panel_kinds.installed() if kinds is None else kinds
    types = designation_kinds.installed() if types is None else types
    cfg = cfg or load_site_config(settings.config_file, kinds, types)
    _refuse_uninstalled(cfg, kinds, types)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        s = await build_services(settings, cfg, kinds, types, verifier)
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
            s.commands.close()
            s.maintenance.close()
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
    for k in kinds:
        if k.router is not None:
            app.include_router(
                k.router,
                prefix="/api/v1/panels/{panel_id}",
                dependencies=[Depends(require(Role.viewer)), Depends(_panel_of(k.kind))],
                responses=PROBLEM_RESPONSES,
            )
    fastapi_openapi = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            doc = fastapi_openapi()
            bodies: list[type[BaseModel]] = [PanelIn, PanelPutIn, DeviceSettingsIn]
            app.openapi_schema = openapi_with_kinds(doc, kinds, types, bodies)
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]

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

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request) -> Response:
        if not request.app.state.svc.features.metrics:
            return problems.problem(404, "not found")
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
