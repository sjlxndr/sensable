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

from .. import __version__, deploy
from ..alert_config import AlertConfig, AlertConfigAdmin
from ..alerts import AlertEngine
from ..auth import IdentityVerifier, build_verifier
from ..automations import Automations
from ..bus import Bus
from ..commands import CommandTracker
from ..config import Role, Settings, SiteConfig, load_site_config
from ..config_refs import log_unresolved, unresolved
from ..connections import Transports
from ..designations import kind as designation_kinds
from ..designations.kind import DesignationType
from ..device_kinds import DeviceKinds
from ..device_settings import DeviceSettings, DeviceSettingsAdmin
from ..features import Features
from ..firmware import Firmware
from ..ingest import Ingest
from ..kind_schemas import openapi_with_kinds
from ..layout import Layout, Locations
from ..panels import Panels
from ..panels import kind as panel_kinds
from ..panels.kind import PanelContext, PanelKind
from ..push import Notifier
from ..registry import Registry
from ..remote import RemoteSettings
from ..site_settings import SiteSettings
from ..storage.repo import Storage
from ..transports import Transport
from ..transports import installed as installed_transports
from ..users import Users
from . import problems
from .deps import require
from .problems import PROBLEM_RESPONSES, ApiError
from .routes import router
from .schemas import DeviceSettingsIn, PanelIn, PanelPutIn
from .security import DOCS_CSP, SWAGGER_CSS, SWAGGER_JS, Inflight, SecurityMiddleware

log = logging.getLogger(__name__)

OPENAPI_URL = "/api/v1/openapi.json"
# The web app manifest's fixed fields; the name, description, theme color (docs/specs/site-settings.md)
# and icons (docs/specs/app-icons.md) are the site's. `id` never changes, or browsers read a new app.
MANIFEST: dict[str, Any] = {
    "id": "/",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "orientation": "any",
    "background_color": "#0f1416",
}
ICON_CACHE = "public, max-age=31536000, immutable"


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
    transports: Transports
    verifier: IdentityVerifier
    layout: Layout
    locations: Locations
    device_settings: DeviceSettings
    device_settings_admin: DeviceSettingsAdmin
    device_kinds: DeviceKinds
    panels: Panels
    panel_context: PanelContext
    commands: CommandTracker
    remote: RemoteSettings
    features: Features
    alert_admin: AlertConfigAdmin
    site_settings: SiteSettings
    users: Users
    automations: Automations
    firmware: Firmware
    tasks: list[asyncio.Task[Any]] = field(default_factory=list)

    @property
    def site_name(self) -> str:
        return self.site_settings.site["name"]


async def build_services(
    settings: Settings,
    cfg: SiteConfig,
    kinds: list[PanelKind],
    types: list[DesignationType],
    transports: Transports,
    storage: Storage,
    verifier: IdentityVerifier | None = None,
) -> Services:
    """Build the services on an already-open ``storage``. A promotion opens storage and migrates
    first, runs its cancel check, and only then calls this, so an aborted promotion never reaches
    any of the side-effecting ``start`` calls below (docs/specs/blue-green-standup.md)."""
    device_settings = DeviceSettings(cfg)
    registry = Registry(cfg, device_settings)
    registry.load_overrides(await storage.load_overrides())
    registry.load_rows(await storage.list_devices(), transports.provisional)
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
    device_kinds = DeviceKinds(storage, device_settings, registry, bus)
    await device_kinds.start()
    device_settings_admin = DeviceSettingsAdmin(
        cfg, device_settings, storage, registry, alerts, bus, locations, device_kinds
    )
    await device_settings_admin.start()
    log_unresolved(
        unresolved(
            cfg,
            registry,
            {k.kind: k for k in kinds},
            settings_from_file=not device_settings.database,
            locations_from_file=not layout.database,
            alerts_from_file=not alert_conf.database,
        )
    )
    await alerts.load()
    site_settings = SiteSettings(storage, bus, cfg)
    await site_settings.start()
    users = Users(cfg, settings, storage, bus)
    await users.start()
    notifier = Notifier(
        settings,
        cfg,
        storage,
        alert_conf,
        lambda: site_settings.user_defaults,
        lambda: site_settings.units["temperature"],
        lambda: users.emails,
        users.roles_of,
    )
    features = Features(cfg, settings, storage, bus)
    await features.start()
    alerts.listeners.append(notifier.on_alert)
    await alerts.rescope()  # a config edit can hide a device or unmatch a rule across a restart
    ingest = Ingest(settings, registry, storage, alerts, bus, transports)
    ingest.pairing = notifier.on_pairing
    transports.build(registry, bus, storage, features, ingest.apply)
    remote = RemoteSettings(
        storage,
        registry,
        bus,
        transports,
        settings.remote_resend_after,
        settings.remote_max_sends,
        settings.remote_limit,
    )
    remote.enabled = lambda: features.control
    await remote.start(features.control)
    ingest.remote = remote
    features.listeners.append(remote.on_features)
    automations = Automations(
        registry,
        device_settings,
        storage,
        bus,
        alerts,
        features,
        transports,
        ingest.commands,
        site_settings.basis,
    )
    await automations.load()
    alerts.is_output = automations.is_output
    site_settings.listeners.append(automations.basis_changed)
    ingest.automations = automations
    await automations.tick()  # not yet connected: works out each output's status, sends nothing
    firmware = Firmware(registry, transports, alerts, bus)
    alerts.firmware = firmware.status
    alerts.firmware_offered = firmware.offers
    ingest.firmware = firmware
    await firmware.start()
    return Services(
        settings,
        cfg,
        storage,
        registry,
        bus,
        alerts,
        notifier,
        ingest,
        transports,
        verifier or build_verifier(settings),
        layout,
        locations,
        device_settings,
        device_settings_admin,
        device_kinds,
        panels,
        ctx,
        ingest.commands,
        remote,
        features,
        alert_admin,
        site_settings,
        users,
        automations,
        firmware,
    )


async def maintain_once(s: Services) -> None:
    """One maintenance pass: roll up, then prune with the retention in force."""
    await s.storage.rollup()
    await s.storage.prune(*s.site_settings.retention_periods())


async def _maintenance(s: Services) -> None:
    while True:
        try:
            await maintain_once(s)
        except Exception:
            log.exception("maintenance failed")
        await asyncio.sleep(600)


def _start_tasks(s: Services) -> None:
    """Start the background workers, the only writers to the database and the broker."""
    s.tasks = [
        *s.transports.tasks(),
        asyncio.create_task(s.alerts.run(), name="alerts"),
        asyncio.create_task(_maintenance(s), name="maintenance"),
        asyncio.create_task(s.remote.run(), name="remote-settings"),
        asyncio.create_task(s.automations.run(), name="automations"),
    ]


async def _stop_tasks(s: Services) -> None:
    """Cancel the workers and wait for them. Cancelling a transport task disconnects its broker
    client (connections.Connection.run), so stopping the workers releases this color's MQTT
    identity, leaving it free for the color standing up."""
    for t in s.tasks:
        t.cancel()
    await asyncio.gather(*s.tasks, return_exceptions=True)
    s.tasks = []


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
    transports: list[Transport] | None = None,
    verifier: IdentityVerifier | None = None,
    background: bool = True,
) -> FastAPI:
    """``kinds``, ``types`` and ``transports`` are the installed panel kinds, designation types
    and transports, discovery's when None; ``cfg`` may hold panels and designations of those
    alone, and ``settings.transports`` may name those transports alone."""
    settings = settings or Settings()
    kinds = panel_kinds.installed() if kinds is None else kinds
    types = designation_kinds.installed() if types is None else types
    installed = installed_transports() if transports is None else transports
    enabled = Transports(installed, settings.transports)
    cfg_fixed = cfg  # a caller-injected config (tests); None means load from disk each promotion
    cfg = cfg or load_site_config(settings.config_file, kinds, types)
    _refuse_uninstalled(cfg, kinds, types)

    def _current_cfg() -> SiteConfig:
        # Promotion reloads site config from disk, so a new color picks up config edits; a
        # caller-injected config is used as given.
        if cfg_fixed is not None:
            return cfg_fixed
        c = load_site_config(settings.config_file, kinds, types)
        _refuse_uninstalled(c, kinds, types)
        return c

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Role is derived from SENSABLE_COLOR and the active_color file (docs/specs/
        # blue-green-standup.md). The two settled roles are parked (builds nothing, opens no
        # storage, refuses every non-health route) and active (fully built, the sole writer). A
        # promotion and a demotion each pass through a transitional starting/stopping that readyz
        # reports, so the cutover never mistakes a half-finished transition for a settled one.
        app.state.svc = None
        app.state.role = "parked"
        app.state.echo = "none"  # the active_color value the watcher last observed
        app.state.inflight = Inflight()
        # Set to a Services whose drain timed out: its storage is still open for an in-flight
        # request, so it is held for teardown and the watcher refuses to promote over it.
        app.state.draining = None
        lock = asyncio.Lock()

        def _read_role() -> tuple[bool, str] | None:
            """``(should_be_active, echo)`` from the active-color file, or None on a *transient*
            read error so the watcher leaves the role unchanged rather than demoting on a flaky
            read. An absent file is neutral (nobody active), not an error."""
            if not deploy.blue_green_enabled(settings.color):
                return True, "none"
            try:
                text: str | None = settings.active_color_file.read_text()
            except FileNotFoundError:
                text = None
            except OSError:
                return None
            desired = deploy.desired_active(text)
            return desired == settings.color, desired or "none"

        async def _promote() -> None:
            app.state.role = "starting"
            # Phase 1: open storage and migrate. These, and the open's WAL pragma, are the only
            # writes before the cancel check. A failure here (a broken migration) must not leave the
            # role stuck at starting with nothing open, so reset to parked and re-raise.
            try:
                storage = await Storage.open(settings.database_url)
            except BaseException:
                app.state.role = "parked"
                raise
            # Phase 2: the cancel check. Re-read active_color; if it no longer names this color, or
            # cannot be read, stand down having run at most the migration and no side-effecting
            # build step, writer or broker identity.
            if not deploy.is_color_active(settings.color, settings.active_color_file):
                await storage.close()
                app.state.role = "parked"
                log.info("promotion cancelled before build", extra={"color": settings.color})
                return
            # Phase 3: build the services and start the writers. A fresh set of connections per run,
            # so a re-promoted color rebuilds from the database rather than reusing stale memory.
            try:
                s = await build_services(
                    settings,
                    _current_cfg(),
                    kinds,
                    types,
                    Transports(installed, settings.transports),
                    storage,
                    verifier,
                )
            except BaseException:
                await storage.close()
                app.state.role = "parked"
                raise
            if background:
                _start_tasks(s)
            app.state.svc = s
            app.state.role = "active"
            log.info(
                "Sensable active",
                extra={
                    "version": __version__,
                    "site": s.site_name,
                    "users": len(s.users),
                    "color": settings.color,
                },
            )

        async def _demote() -> None:
            # Tear down in order (docs/specs/blue-green-standup.md): flip the role so new non-health
            # requests 503, end held SSE streams at once, stop the background writers and release
            # MQTT, let the remaining in-flight requests drain against open storage, close storage
            # last. The workers stop regardless of the drain, so even a demotion that cannot finish
            # the drain leaves no writer but the one in-flight request.
            s = app.state.svc
            app.state.role = "stopping"
            if s is not None:
                s.bus.close()
                # Stop the background writers and release MQTT before the drain, so even a demotion
                # that cannot finish the drain leaves no writer but the one in-flight request. svc
                # stays set and storage stays open across the drain, so a request already past the
                # role check completes against them rather than hitting None or a closed database.
                await _stop_tasks(s)
                if not await app.state.inflight.drain(settings.drain_grace_seconds):
                    # A request did not finish in time, so storage cannot close without tearing a
                    # live connection out from under it, and reporting parked would let the cutover
                    # promote the target while this request might still write: two writers. Retain
                    # the services and hold in stopping instead. The watcher refuses to re-promote
                    # this color while the teardown is pending, and the cutover's quiesce timeout
                    # hard-stops the container, ending the request with the process (criterion 5).
                    app.state.draining = s
                    app.state.svc = None
                    log.warning(
                        "demotion drain timed out; holding in stopping for hard-stop",
                        extra={"color": settings.color},
                    )
                    return
                s.commands.close()
                s.remote.close()
                s.firmware.close()
                s.transports.close()
                await s.storage.close()
            app.state.svc = None
            app.state.role = "parked"
            log.info("Sensable parked", extra={"color": settings.color})

        async def _reconcile() -> None:
            async with lock:
                role = _read_role()
                if role is None:
                    return  # transient read error: leave the role and echo unchanged
                want, echo = role
                # Updated every reconcile, no-ops included, and atomically with any phase change the
                # read triggers, so the echo never lags the value the watcher has acted on.
                app.state.echo = echo
                if app.state.draining is not None:
                    # A demotion is holding in stopping with storage still open for an in-flight
                    # request. Never promote over it: that would run a second writer in this
                    # container. The cutover's quiesce timeout hard-stops it instead.
                    return
                if want and app.state.role != "active":
                    await _promote()
                elif not want and app.state.role == "active":
                    await _demote()

        app.state.reconcile = _reconcile

        async def _watch() -> None:
            while True:
                await asyncio.sleep(settings.role_poll_seconds)
                try:
                    await _reconcile()
                except Exception:
                    log.exception("role reconciliation failed")

        await _reconcile()  # settle the initial role from the file
        watcher = (
            asyncio.create_task(_watch(), name="role-watcher")
            if deploy.blue_green_enabled(settings.color)
            else None
        )
        try:
            yield
        finally:
            if watcher is not None:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            if app.state.svc is not None:
                await _demote()  # full teardown, storage last
            if app.state.draining is not None:
                # A demotion held in stopping; the process is going down, so force the storage close
                # the drain would not wait for.
                await app.state.draining.storage.close()

    app = FastAPI(
        title="Sensable API",
        version=__version__,
        lifespan=lifespan,
        openapi_url=OPENAPI_URL,
        docs_url=None,
        redoc_url=None,
        description="Sensor monitoring API. Errors are RFC 9457 Problem Details; "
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
    for kind in enabled.enabled:
        plugin = enabled.installed[kind]
        if plugin.router is not None:
            app.include_router(
                plugin.router,
                prefix=f"/api/v1/transports/{kind}",
                responses=PROBLEM_RESPONSES,
            )
    for k in kinds:
        if k.router is not None:
            app.include_router(
                k.router,
                prefix=f"/api/v1/panels/{{panel_id}}/{k.kind}",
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
        # Reports the phase (docs/specs/blue-green-standup.md): one of the settled roles, parked or
        # active, or a transitional starting/stopping, so the cutover never reads a half-done
        # transition as settled. It also echoes the active_color value the watcher last observed, so
        # the cutover can wait for a report it knows this container has already acted on.
        role: str = request.app.state.role
        echo: str = request.app.state.echo
        s: Services | None = request.app.state.svc
        if role != "active" or s is None:
            # parked, starting or stopping: not serving traffic, so not ready.
            return JSONResponse({"status": role, "role": role, "echo": echo}, status_code=503)
        checks = {"database": await s.storage.ping(), "mqtt": s.transports.connected}
        ok = all(checks.values())
        return JSONResponse(
            {"status": "ok" if ok else "unavailable", "role": role, "echo": echo, "checks": checks},
            status_code=200 if ok else 503,
        )

    if settings.api_docs_enabled:

        @app.get("/api/v1/docs", include_in_schema=False)
        async def api_docs() -> HTMLResponse:
            swagger = get_swagger_ui_html(
                openapi_url=OPENAPI_URL,
                title=f"{app.title} - Swagger UI",
                swagger_js_url=SWAGGER_JS[0],
                swagger_css_url=SWAGGER_CSS[0],
                swagger_favicon_url="/favicon.ico",
            )
            page = bytes(swagger.body).decode()
            for attr, (url, sri) in (("src", SWAGGER_JS), ("href", SWAGGER_CSS)):
                tag = f'{attr}="{url}"'
                if page.count(tag) != 1:
                    raise RuntimeError(f"Swagger UI page has {page.count(tag)} of {tag}")
                page = page.replace(tag, f'{tag} integrity="{sri}" crossorigin="anonymous"')
            return HTMLResponse(page, headers={"Content-Security-Policy": DOCS_CSP})

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request) -> Response:
        if not request.app.state.svc.features.metrics:
            return problems.problem(404, "not found")
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest(request: Request) -> Response:
        # Public: browsers fetch the manifest without credentials (docs/architecture.md).
        s = request.app.state.svc
        body = {
            **MANIFEST,
            "name": s.site_name,
            "short_name": s.site_name,
            "description": s.site_settings.branding["description"],
            "theme_color": s.site_settings.branding["theme_color"],
            "icons": _manifest_icons(s.site_settings.icon_urls()),
        }
        return JSONResponse(
            body, media_type="application/manifest+json", headers={"Cache-Control": "no-cache"}
        )

    # Public, as the built-in icons are: browsers fetch icons without credentials. The whole
    # prefix is taken here, ahead of the page's catch-all (docs/specs/app-icons.md, Behavior 5).
    @app.get("/icons/site", include_in_schema=False)
    @app.get("/icons/site/{path:path}", include_in_schema=False)
    async def site_icon(request: Request, path: str = "") -> Response:
        data = request.app.state.svc.site_settings.icon_file(f"/icons/site/{path}")
        if data is None:
            return problems.problem(404, "not found")
        return Response(data, media_type="image/png", headers={"Cache-Control": ICON_CACHE})

    _mount_spa(app, settings.static_dir)
    return app


def _manifest_icons(urls: dict[str, str]) -> list[dict[str, str]]:
    return [
        {"src": urls["icon_192"], "sizes": "192x192", "type": "image/png"},
        {"src": urls["icon_512"], "sizes": "512x512", "type": "image/png"},
        {
            "src": urls["maskable_512"],
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "maskable",
        },
    ]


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
            if candidate.name in ("sw.js", "index.html"):
                headers["Cache-Control"] = "no-cache"  # must revalidate to pick up new builds
            return FileResponse(candidate, headers=headers)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
