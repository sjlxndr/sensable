# SPDX-License-Identifier: Apache-2.0
"""REST API, versioned under /api/v1."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Annotated, Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse

from .. import __version__
from .. import cycles as cyc
from ..auth import Principal, authorize
from ..config import Panel, Role, fmt_duration
from ..device_settings import DeviceSettingsError
from ..layout import LocationError
from ..naming import clean_name, name_refs, name_taken
from ..push import merged_prefs
from ..registry import Device
from ..storage.repo import utcnow
from .problems import PROBLEM_RESPONSES, ApiError
from .schemas import (
    AlertEventOut,
    AlertOut,
    BridgeOut,
    CommandIn,
    CommandOut,
    CompareSeriesOut,
    CyclesCompareOut,
    CyclesOut,
    CyclesSettingsOut,
    CyclesSummaryOut,
    DailyCyclesItemOut,
    DailyCyclesOut,
    DeviceLocationIn,
    DeviceNameOut,
    DeviceOut,
    DeviceSettingsImportOut,
    DeviceSettingsIn,
    DeviceSettingsOut,
    HiddenDeviceOut,
    IntervalOut,
    LocationImportOut,
    LocationIn,
    LocationOrderIn,
    LocationOut,
    LocationPatchIn,
    MeOut,
    MessageOut,
    Page,
    PanelIn,
    PanelOrderIn,
    PanelOut,
    PanelPutIn,
    PermitJoinIn,
    PermitJoinOut,
    PointOut,
    PrefsIn,
    PropertyOut,
    PushSubscriptionIn,
    PushSubscriptionOut,
    RenameIn,
    RenameOut,
    SeriesOut,
    SiteOut,
)

router = APIRouter(prefix="/api/v1", responses=PROBLEM_RESPONSES)


# ---------------------------------------------------------------- dependencies
def svc(request: Request) -> Any:
    return request.app.state.svc


async def principal(request: Request) -> Principal:
    s = request.app.state.svc
    ident = await s.verifier.verify(request)
    p = authorize(ident, s.cfg)
    user = await s.storage.ensure_user(p.email, p.subject)
    request.state.user = user
    return p


def require(role: Role) -> Any:
    async def dep(p: Annotated[Principal, Depends(principal)]) -> Principal:
        if not p.has(role):
            raise ApiError(403, f"requires role {role.value}")
        return p

    return dep


Viewer = Annotated[Principal, Depends(require(Role.viewer))]
Operator = Annotated[Principal, Depends(require(Role.operator))]
Admin = Annotated[Principal, Depends(require(Role.admin))]


def enc_cursor(v: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(v).encode()).rstrip(b"=").decode()


def dec_cursor(c: str | None) -> dict[str, Any]:
    if not c:
        return {}
    try:
        pad = "=" * (-len(c) % 4)
        out = json.loads(base64.urlsafe_b64decode(c + pad))
        if not isinstance(out, dict):
            raise ValueError
        return out
    except ValueError as exc:
        raise ApiError(400, "invalid cursor") from exc


# ---------------------------------------------------------------- serializers
def device_out(s: Any, d: Device) -> DeviceOut:
    ov = d.override(s.cfg)
    e = s.device_settings.of(d)
    loc = s.layout.find(s.layout.location_of(d))
    info = d.info
    return DeviceOut(
        id=d.id,
        friendly_name=d.friendly_name,
        label=ov.label or d.friendly_name,
        location=LocationOut(**loc.model_dump()) if loc else None,
        type=info.type if info else None,
        model=info.model if info else None,
        vendor=info.vendor if info else None,
        description=info.description if info else None,
        power_source=info.power_source if info else None,
        battery_powered=d.battery_powered,
        in_catalog=d.in_catalog,
        availability=d.availability if d.availability in ("online", "offline") else None,
        last_seen=d.last_seen,
        properties=[PropertyOut(**p.as_dict()) for p in d.properties.values()],
        state=d.state,
        stale_after=fmt_duration(e.stale_after) if e.stale_after else None,
    )


def panel_out(s: Any, p: Panel, *, admin: bool) -> PanelOut:
    """``settings`` is withheld from all but admins while the device is unavailable."""
    st = p.settings
    dev = s.panels.available(st.device)
    settings = None
    if dev is not None or admin:
        known = s.registry.get(st.device)
        other = s.panels.available(st.compare.device) if st.compare else None
        settings = CyclesSettingsOut(
            device=known.id if known else st.device,
            property=st.property,
            above=st.above,
            compare=CyclesCompareOut(device=other.id, property=st.compare.property)
            if other and st.compare
            else None,
        )
    return PanelOut(
        kind=p.kind,
        id=p.id,
        location_id=p.location,
        title=p.title,
        available=dev is not None,
        placed=s.panels.placed(p),
        settings=settings,
    )


def get_panel(s: Any, panel_id: str) -> Panel:
    p = s.panels.get(panel_id)
    if p is None:
        raise ApiError(404, "panel not found")
    return p


def panel_device(s: Any, p: Panel, kind: str) -> Device:
    """The device a panel of ``kind`` reads; 404 for another kind or an unavailable device."""
    if p.kind != kind:
        raise ApiError(404, f"not a {kind} panel")
    dev = s.panels.available(p.settings.device)
    if dev is None:
        raise ApiError(404, "panel's device is unavailable")
    return dev


def get_device(s: Any, device_id: str, *, hidden: bool = False) -> Device:
    """The device, or 404; a hidden device is 404 too unless ``hidden`` allows it."""
    d = s.registry.get(device_id)
    if d is None or (not hidden and s.device_settings.hidden(d)):
        raise ApiError(404, "device not found")
    return d


# ---------------------------------------------------------------- site
@router.get("/site", response_model=SiteOut, tags=["site"])
async def get_site(_: Viewer, s: Annotated[Any, Depends(svc)]) -> SiteOut:
    b = s.registry.bridge
    info = b.get("info") or {}
    return SiteOut(
        name=s.cfg.site.name,
        timezone=s.cfg.site.timezone,
        units={"temperature": s.cfg.units.temperature},
        features={
            "control": s.cfg.features.control,
            "pairing": s.cfg.features.pairing,
            "push": s.notifier.enabled,
        },
        locations=[LocationOut(**x.model_dump()) for x in s.layout.locations],
        locations_source=s.layout.source,
        device_settings_source=s.device_settings.source,
        stale_after_default=fmt_duration(d) if (d := s.cfg.alerts.defaults.stale_after) else None,
        bridge=BridgeOut(state=b.get("state"), mqtt_connected=s.ingest.connected, **info),
        version=__version__,
    )


# ---------------------------------------------------------------- devices
@router.get("/devices", response_model=Page[DeviceOut], tags=["devices"])
async def list_devices(
    _: Viewer,
    s: Annotated[Any, Depends(svc)],
    location: Annotated[str | None, Query(description="Filter by location id.")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    cursor: str | None = None,
) -> Page[DeviceOut]:
    devs = s.registry.visible()
    if location:
        devs = [d for d in devs if s.layout.location_of(d) == location]
    start = int(dec_cursor(cursor).get("offset", 0))
    chunk = devs[start : start + limit]
    nxt = enc_cursor({"offset": start + limit}) if start + limit < len(devs) else None
    return Page[DeviceOut](items=[device_out(s, d) for d in chunk], next_cursor=nxt)


@router.get("/devices/{device_id}", response_model=DeviceOut, tags=["devices"])
async def get_device_route(device_id: str, _: Viewer, s: Annotated[Any, Depends(svc)]) -> DeviceOut:
    return device_out(s, get_device(s, device_id))


@router.get(
    "/devices/{device_id}/name",
    response_model=DeviceNameOut,
    tags=["devices"],
    description="The device's friendly name and the config that refers to it by that name. "
    "Requires the admin role.",
)
async def get_device_name(
    device_id: str, _: Admin, s: Annotated[Any, Depends(svc)]
) -> DeviceNameOut:
    d = get_device(s, device_id)
    by_id = s.cfg.devices.get(d.id)
    return DeviceNameOut(
        name=d.friendly_name,
        name_refs=name_refs(s.cfg, d, s.device_settings, s.layout),
        id_label=by_id.label if by_id else None,
    )


@router.put(
    "/devices/{device_id}/name",
    response_model=RenameOut,
    tags=["devices"],
    description="Rename the device in Zigbee2MQTT (ADR-0016). Answers once Zigbee2MQTT confirms; "
    "409 when it refuses, 504 when it does not answer. Requires the admin role.",
)
async def rename_device(
    device_id: str, body: RenameIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> RenameOut:
    d = get_device(s, device_id)
    if not d.in_catalog:
        raise ApiError(409, "device is not in Zigbee2MQTT's device list")
    try:
        name = clean_name(body.name)
    except ValueError as exc:
        raise ApiError(422, str(exc)) from exc
    if name == d.friendly_name:
        raise ApiError(422, "name is the device's current name")
    if name_taken(s.registry, d, name):
        raise ApiError(409, f"another device already uses {name!r}")
    old = d.friendly_name

    async def audit(result: str) -> None:
        await s.storage.audit(
            p.email, "device.rename", d.id, {"from": old, "to": name, "result": result}
        )

    try:
        async with asyncio.timeout(s.ingest.rename_timeout):
            resp = await s.ingest.bridge_request("device/rename", {"from": d.id, "to": name})
    except RuntimeError as exc:
        raise ApiError(503, str(exc)) from exc
    except TimeoutError as exc:
        await audit("timeout")
        raise ApiError(
            504,
            f"Zigbee2MQTT did not answer within {s.ingest.rename_timeout:g} s; the rename may "
            "still have been applied. After upgrading zbui, run `./zbui build` then `./zbui up` "
            "so the broker allows the request.",
        ) from exc
    if resp.get("status") != "ok":
        await audit("error")
        raise ApiError(409, f"Zigbee2MQTT refused the rename: {resp.get('error')}")
    await audit("ok")
    return RenameOut(from_=old, to=name)


# ---------------------------------------------------------------- locations (ADR-0017)
def location_error(exc: LocationError) -> ApiError:
    return ApiError(exc.status, exc.detail)


@router.get(
    "/locations/import",
    response_model=LocationImportOut,
    tags=["locations"],
    description="What `POST /locations/import` would copy; writes nothing. Requires the admin role.",
)
async def preview_location_import(_: Admin, s: Annotated[Any, Depends(svc)]) -> LocationImportOut:
    try:
        return LocationImportOut(**s.locations.plan_import()[2])
    except LocationError as exc:
        raise location_error(exc) from None


@router.post(
    "/locations/import",
    response_model=LocationImportOut,
    tags=["locations"],
    description="Copy the config's locations and device locations into the database, which "
    "sets them from then on. One-way. Requires the admin role.",
)
async def import_locations(p: Admin, s: Annotated[Any, Depends(svc)]) -> LocationImportOut:
    try:
        return LocationImportOut(**await s.locations.import_(p.email))
    except LocationError as exc:
        raise location_error(exc) from None


@router.post(
    "/locations",
    response_model=LocationOut,
    status_code=201,
    tags=["locations"],
    description="Add a location at the end of the order; its id derives from the name. "
    "Requires the admin role and locations managed in zbui.",
)
async def create_location(
    body: LocationIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> LocationOut:
    try:
        loc = await s.locations.create(p.email, body.name, body.parent)
    except LocationError as exc:
        raise location_error(exc) from None
    return LocationOut(**loc.model_dump())


@router.patch(
    "/locations/{location_id}",
    response_model=LocationOut,
    tags=["locations"],
    description="Rename or re-parent a location; an omitted field is left as is. Requires the "
    "admin role and locations managed in zbui.",
)
async def update_location(
    location_id: str, body: LocationPatchIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> LocationOut:
    fields = body.model_dump(include=body.model_fields_set)
    if "name" in fields and fields["name"] is None:
        raise ApiError(422, "name must not be null")
    try:
        loc = await s.locations.update(p.email, location_id, fields)
    except LocationError as exc:
        raise location_error(exc) from None
    return LocationOut(**loc.model_dump())


@router.put(
    "/locations/order",
    status_code=204,
    tags=["locations"],
    description="Set the order of every location. Requires the admin role and locations "
    "managed in zbui.",
)
async def order_locations(
    body: LocationOrderIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> Response:
    try:
        await s.locations.reorder(p.email, body.ids)
    except LocationError as exc:
        raise location_error(exc) from None
    return Response(status_code=204)


@router.delete(
    "/locations/{location_id}",
    status_code=204,
    tags=["locations"],
    description="Delete a location and unassign its devices; 409 while it has child locations "
    "or a config alert rule matches it. Requires the admin role and locations managed in zbui.",
)
async def delete_location(location_id: str, p: Admin, s: Annotated[Any, Depends(svc)]) -> Response:
    try:
        await s.locations.delete(p.email, location_id)
    except LocationError as exc:
        raise location_error(exc) from None
    return Response(status_code=204)


@router.put(
    "/devices/{device_id}/location",
    response_model=DeviceOut,
    tags=["devices"],
    description="Set or clear the device's location. Requires the admin role and locations "
    "managed in zbui.",
)
async def set_device_location(
    device_id: str, body: DeviceLocationIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> DeviceOut:
    d = get_device(s, device_id)
    try:
        await s.locations.move(p.email, d, body.location)
    except LocationError as exc:
        raise location_error(exc) from None
    return device_out(s, d)


def settings_error(exc: DeviceSettingsError) -> ApiError:
    return ApiError(exc.status, exc.detail, exc.body)


def settings_out(e: Any) -> DeviceSettingsOut:
    return DeviceSettingsOut(
        hidden=e.hidden, stale_after=fmt_duration(e.stale_after) if e.stale_after else None
    )


@router.get(
    "/device-settings/import",
    response_model=DeviceSettingsImportOut,
    tags=["devices"],
    description="What `POST /device-settings/import` would copy, and what it would refuse; "
    "writes nothing. Requires the admin role.",
)
async def preview_device_settings_import(
    _: Admin, s: Annotated[Any, Depends(svc)]
) -> DeviceSettingsImportOut:
    try:
        return DeviceSettingsImportOut(**s.device_settings_admin.plan_import()[2])
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None


@router.post(
    "/device-settings/import",
    response_model=DeviceSettingsImportOut,
    tags=["devices"],
    description="Copy the config's per-device hidden and stale_after, and its panels, into the "
    "database, which sets them from then on. One-way; 422 with the preview's body, writing nothing, while "
    "`invalid` lists anything. Requires the admin role.",
)
async def import_device_settings(
    p: Admin, s: Annotated[Any, Depends(svc)]
) -> DeviceSettingsImportOut:
    try:
        return DeviceSettingsImportOut(**await s.device_settings_admin.import_(p.email))
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None


@router.get(
    "/device-settings/hidden",
    response_model=list[HiddenDeviceOut],
    tags=["devices"],
    description="Hidden devices in Zigbee2MQTT's device list. Requires the admin role.",
)
async def list_hidden_devices(_: Admin, s: Annotated[Any, Depends(svc)]) -> list[HiddenDeviceOut]:
    devs = [d for d in s.registry.by_id.values() if d.in_catalog and s.device_settings.hidden(d)]
    out = [HiddenDeviceOut(id=d.id, label=d.override(s.cfg).label or d.friendly_name) for d in devs]
    return sorted(out, key=lambda x: x.label.lower())


@router.patch(
    "/devices/{device_id}/settings",
    response_model=DeviceSettingsOut,
    tags=["devices"],
    description="Hide or unhide the device, or set or clear its stale-after; an omitted field is "
    "left as is. Works on a hidden device. Requires the admin role and device settings managed "
    "in zbui.",
)
async def update_device_settings(
    device_id: str, body: DeviceSettingsIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> DeviceSettingsOut:
    d = get_device(s, device_id, hidden=True)
    fields = body.model_dump(include=body.model_fields_set)
    try:
        e = await s.device_settings_admin.update_settings(p.email, d, fields)
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None
    return settings_out(e)


def query_window(
    from_: datetime | None, to: datetime | None, now: datetime
) -> tuple[datetime, datetime]:
    """``[from, to)`` from query values: ``to`` defaults to now, ``from`` to 24 hours before it.

    Raises 422 for a timestamp without a UTC offset or a ``from`` not before ``to``.
    """
    end = to or now
    start = from_ or end - timedelta(hours=24)
    if start.tzinfo is None or end.tzinfo is None:
        raise ApiError(422, "timestamps must include a UTC offset (RFC 3339)")
    if start >= end:
        raise ApiError(422, "'from' must be before 'to'")
    return start, end


@router.get(
    "/devices/{device_id}/properties/{prop}/readings", response_model=SeriesOut, tags=["devices"]
)
async def readings(
    device_id: str,
    prop: str,
    _: Viewer,
    s: Annotated[Any, Depends(svc)],
    from_: Annotated[datetime | None, Query(alias="from", description="RFC 3339.")] = None,
    to: Annotated[datetime | None, Query(description="RFC 3339; default now.")] = None,
    resolution: Annotated[str, Query(pattern="^(auto|raw|hour)$")] = "auto",
    limit: Annotated[int, Query(ge=1, le=20000)] = 5000,
) -> SeriesOut:
    d = get_device(s, device_id)
    start, end = query_window(from_, to, utcnow())
    res = resolution
    if res == "auto":
        res = "raw" if end - start <= timedelta(days=2) else "hour"
    if res == "raw":
        pts = await s.storage.readings_raw(d.id, prop, start, end, limit)
    else:
        pts = (await s.storage.readings_hourly(d.id, prop, start, end))[-limit:]
    spec = d.properties.get(prop)
    return SeriesOut(
        device_id=d.id,
        property=prop,
        unit=spec.unit if spec else None,
        resolution=res,
        from_=start,
        to=end,
        items=[PointOut(ts=p.ts, value=p.value, min=p.min, max=p.max, count=p.count) for p in pts],
    )


# ---------------------------------------------------------------- panels
@router.get(
    "/panels",
    response_model=list[PanelOut],
    tags=["panels"],
    description="Panels in order: location by location as the layout orders them, then those "
    "whose location does not exist, by id. `location` limits it to one location's.",
)
async def list_panels(
    p: Viewer,
    s: Annotated[Any, Depends(svc)],
    location: Annotated[str | None, Query(description="A location id.")] = None,
) -> list[PanelOut]:
    if location is None:
        found = s.panels.all()
    elif s.layout.find(location) is None:
        raise ApiError(404, "location not found")
    else:
        found = s.panels.of(location)
    admin = p.has(Role.admin)
    return [panel_out(s, x, admin=admin) for x in found]


@router.get("/panels/{panel_id}", response_model=PanelOut, tags=["panels"])
async def read_panel(panel_id: str, p: Viewer, s: Annotated[Any, Depends(svc)]) -> PanelOut:
    return panel_out(s, get_panel(s, panel_id), admin=p.has(Role.admin))


@router.get(
    "/panels/{panel_id}/summary",
    response_model=CyclesSummaryOut,
    tags=["panels"],
    description="The panel's headline figures, by kind. 404 for an unavailable panel.",
)
async def panel_summary(
    panel_id: str, _: Viewer, s: Annotated[Any, Depends(svc)]
) -> CyclesSummaryOut:
    cfg = get_panel(s, panel_id)
    d = panel_device(s, cfg, "cycles")
    st = cfg.settings
    now = utcnow()
    stale = (
        s.device_settings.of(d).stale_after or s.cfg.alerts.defaults.stale_after or cyc.STATE_WINDOW
    )
    on, since = await cyc.state_now(s.storage, d.id, st.property, st.above, now, stale)
    _today, start, end = cyc.local_days(ZoneInfo(s.cfg.site.timezone), now, 1)[0]
    found = await cyc.load(s.storage, d.id, st.property, st.above, start, now)
    sm = cyc.summarize(found, start, end, now)
    return CyclesSummaryOut(
        kind="cycles",
        on=on,
        since=since,
        today_starts=sm.starts,
        today_on_seconds=sm.on_seconds,
    )


@router.get(
    "/panels/{panel_id}/cycles",
    response_model=CyclesOut,
    tags=["panels"],
    response_model_exclude_unset=True,
    description="Cycles of a cycles panel's device in a window. 404 for an unavailable panel.",
)
async def panel_cycles(
    panel_id: str,
    _: Viewer,
    s: Annotated[Any, Depends(svc)],
    from_: Annotated[datetime | None, Query(alias="from", description="RFC 3339.")] = None,
    to: Annotated[datetime | None, Query(description="RFC 3339; default now.")] = None,
    intervals: Annotated[
        bool, Query(description="Include the on-periods; the window may then span 31 days.")
    ] = False,
) -> CyclesOut:
    cfg = get_panel(s, panel_id)
    d = panel_device(s, cfg, "cycles")
    st = cfg.settings
    now = utcnow()
    start, end = query_window(from_, to, now)
    cap = timedelta(days=31 if intervals else 366)
    if end - start > cap:
        raise ApiError(422, f"window is longer than {cap.days} days")
    found = await cyc.load(s.storage, d.id, st.property, st.above, start, min(end, now))
    sm = cyc.summarize(found, start, end, now)
    out = CyclesOut(
        device_id=d.id,
        panel_id=cfg.id,
        property=st.property,
        above=st.above,
        from_=start,
        to=end,
        starts=sm.starts,
        completed=sm.completed,
        avg_on_seconds=sm.avg_on_seconds,
        on_seconds=sm.on_seconds,
    )
    if intervals:
        out.intervals = [IntervalOut(start=a, end=b, ongoing=o) for a, b, o in sm.intervals]
    return out


@router.get(
    "/panels/{panel_id}/cycles/daily",
    response_model=DailyCyclesOut,
    tags=["panels"],
    description="Cycles of a cycles panel's device per local day, with the compare series' "
    "daily range. 404 for an unavailable panel.",
)
async def panel_cycles_daily(
    panel_id: str,
    _: Viewer,
    s: Annotated[Any, Depends(svc)],
    days: Annotated[int, Query(ge=1, le=366, description="Local days ending today.")] = 30,
) -> DailyCyclesOut:
    cfg = get_panel(s, panel_id)
    d = panel_device(s, cfg, "cycles")
    st = cfg.settings
    now = utcnow()
    tz = s.cfg.site.timezone
    spans = cyc.local_days(ZoneInfo(tz), now, days)
    first = spans[0][1]
    found = await cyc.load(s.storage, d.id, st.property, st.above, first, now)
    cdev = s.panels.available(st.compare.device) if st.compare else None
    hours = []
    compare = None
    if cdev and st.compare:
        prop = st.compare.property
        hours = await s.storage.readings_hourly(cdev.id, prop, first, now)
        spec = cdev.properties.get(prop)
        compare = CompareSeriesOut(
            device_id=cdev.id, property=prop, unit=spec.unit if spec else None
        )
    items = []
    for day, a, b in spans:
        sm = cyc.summarize(found, a, b, now)
        lo, avg, hi = cyc.day_stats(hours, a, b)
        items.append(
            DailyCyclesItemOut(
                date=day.isoformat(),
                starts=sm.starts,
                completed=sm.completed,
                avg_on_seconds=sm.avg_on_seconds,
                on_seconds=sm.on_seconds,
                compare_min=lo,
                compare_avg=avg,
                compare_max=hi,
            )
        )
    return DailyCyclesOut(
        device_id=d.id,
        panel_id=cfg.id,
        property=st.property,
        timezone=tz,
        compare=compare,
        items=items,
    )


@router.post(
    "/panels",
    response_model=PanelOut,
    status_code=201,
    tags=["panels"],
    description="Add a panel at the end of its location; its id derives from the title and is "
    "unique across the site. Requires the admin role and device settings managed in zbui.",
)
async def create_panel(body: PanelIn, p: Admin, s: Annotated[Any, Depends(svc)]) -> PanelOut:
    try:
        panel = await s.device_settings_admin.add_panel(p.email, body.model_dump())
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None
    return panel_out(s, panel, admin=True)


@router.put(
    "/panels/{panel_id}",
    response_model=PanelOut,
    tags=["panels"],
    description="Replace a panel's location, title and settings, keeping its id and kind; an "
    "omitted `settings.compare` removes it, and a new `location_id` moves it to the end of that "
    "location. Requires the admin role and device settings managed in zbui.",
)
async def update_panel(
    panel_id: str, body: PanelPutIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> PanelOut:
    try:
        panel = await s.device_settings_admin.update_panel(p.email, panel_id, body.model_dump())
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None
    return panel_out(s, panel, admin=True)


@router.delete(
    "/panels/{panel_id}",
    status_code=204,
    tags=["panels"],
    description="Remove a panel. Requires the admin role and device settings managed in zbui.",
)
async def delete_panel(panel_id: str, p: Admin, s: Annotated[Any, Depends(svc)]) -> Response:
    try:
        await s.device_settings_admin.delete_panel(p.email, panel_id)
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None
    return Response(status_code=204)


@router.put(
    "/locations/{location_id}/panel-order",
    status_code=204,
    tags=["panels"],
    description="Set the order of every panel of the location. Requires the admin role and "
    "device settings managed in zbui.",
)
async def order_panels(
    location_id: str, body: PanelOrderIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> Response:
    try:
        await s.device_settings_admin.order_panels(p.email, location_id, body.ids)
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None
    return Response(status_code=204)


@router.get(
    "/devices/{device_id}/messages",
    response_model=Page[MessageOut],
    tags=["devices"],
    description="Raw Zigbee2MQTT payloads (admin only).",
)
async def messages(
    device_id: str,
    _: Admin,
    s: Annotated[Any, Depends(svc)],
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    cursor: str | None = None,
) -> Page[MessageOut]:
    d = get_device(s, device_id)
    c = dec_cursor(cursor)
    before = datetime.fromisoformat(c["before"]) if "before" in c else None
    rows = await s.storage.list_messages(d.id, limit, before)
    nxt = enc_cursor({"before": rows[-1]["ts"].isoformat()}) if len(rows) == limit else None
    return Page[MessageOut](items=[MessageOut(**r) for r in rows], next_cursor=nxt)


def _validate_command(d: Device, cmd: CommandIn) -> None:
    spec = d.properties.get(cmd.property)
    if spec is None or not spec.writable:
        raise ApiError(422, f"property {cmd.property!r} is not writable on this device")
    v = cmd.value
    if spec.type == "binary":
        allowed = [x for x in (spec.value_on, spec.value_off) if x is not None]
        if v not in [*allowed, "TOGGLE"]:
            raise ApiError(422, f"value must be one of {allowed}")
    elif spec.type == "enum":
        if v not in (spec.values or []):
            raise ApiError(422, f"value must be one of {spec.values}")
    elif spec.type == "numeric":
        if isinstance(v, bool) or not isinstance(v, int | float):
            raise ApiError(422, "value must be a number")
        if (spec.value_min is not None and v < spec.value_min) or (
            spec.value_max is not None and v > spec.value_max
        ):
            raise ApiError(422, f"value out of range [{spec.value_min}, {spec.value_max}]")
    else:
        raise ApiError(422, f"commands for {spec.type} properties are not supported yet")


@router.post(
    "/devices/{device_id}/commands",
    response_model=CommandOut,
    status_code=202,
    tags=["devices"],
    description="Send a value to a writable property. Requires `features.control` "
    "and the operator role.",
)
async def command(
    device_id: str, body: CommandIn, p: Operator, s: Annotated[Any, Depends(svc)]
) -> CommandOut:
    if not s.cfg.features.control:
        raise ApiError(403, "device control is disabled (features.control)")
    d = get_device(s, device_id)
    _validate_command(d, body)
    payload = {body.property: body.value}
    try:
        await s.ingest.publish_set(d.friendly_name, payload)
    except RuntimeError as exc:
        raise ApiError(503, str(exc)) from exc
    await s.storage.audit(p.email, "device.command", d.id, payload)
    return CommandOut(
        status="sent", topic=f"{s.ingest.base}/{d.friendly_name}/set", payload=payload
    )


# ---------------------------------------------------------------- pairing (ADR-0015)
def require_pairing(s: Any) -> None:
    if not s.cfg.features.pairing:
        raise ApiError(403, "pairing is disabled (features.pairing)")


async def bridge_call(
    s: Any,
    p: Principal,
    action: str,
    target: str | None,
    request: str,
    payload: dict[str, Any],
    detail: dict[str, Any],
) -> None:
    """Send a bridge request and audit its outcome; raise ApiError unless it succeeded."""
    try:
        async with asyncio.timeout(s.ingest.request_timeout):
            resp = await s.ingest.bridge_request(request, payload)
    except RuntimeError as exc:
        raise ApiError(503, str(exc)) from exc
    except TimeoutError as exc:
        await s.storage.audit(p.email, action, target, {**detail, "result": "timeout"})
        raise ApiError(504, "Zigbee2MQTT did not answer in time") from exc
    ok = resp.get("status") == "ok"
    await s.storage.audit(p.email, action, target, {**detail, "result": "ok" if ok else "error"})
    if not ok:
        raise ApiError(502, f"Zigbee2MQTT: {resp.get('error') or 'request failed'}")


@router.post(
    "/bridge/permit-join",
    response_model=PermitJoinOut,
    tags=["pairing"],
    description="Let new devices join, network-wide or through one router. Requires "
    "`features.pairing` and the admin role.",
)
async def open_permit_join(
    body: PermitJoinIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> PermitJoinOut:
    require_pairing(s)
    payload: dict[str, Any] = {"time": body.time}
    router_id = None
    if body.device is not None:
        d = s.registry.get(body.device)
        if d is None or not d.in_catalog or d.info is None or d.info.type != "Router":
            raise ApiError(422, f"{body.device!r} is not a router in the device list")
        payload["device"] = d.friendly_name
        router_id = d.id
    await bridge_call(
        s, p, "bridge.permit_join", router_id, "permit_join", payload, {"time": body.time}
    )
    return PermitJoinOut(time=body.time, device=router_id)


@router.delete(
    "/bridge/permit-join",
    status_code=204,
    tags=["pairing"],
    description="Close permit join now. Requires `features.pairing` and the admin role.",
)
async def close_permit_join(p: Admin, s: Annotated[Any, Depends(svc)]) -> Response:
    require_pairing(s)
    await bridge_call(s, p, "bridge.permit_join", None, "permit_join", {"time": 0}, {"time": 0})
    return Response(status_code=204)


@router.delete(
    "/devices/{device_id}",
    status_code=204,
    tags=["pairing"],
    description="Remove a device from the Zigbee network. A forced remove only deletes it "
    "from Zigbee2MQTT's database: the device keeps the network key until it is factory reset. "
    "Requires `features.pairing` and the admin role.",
)
async def remove_device(
    device_id: str,
    p: Admin,
    s: Annotated[Any, Depends(svc)],
    force: Annotated[bool, Query(description="Use when a normal remove fails.")] = False,
) -> Response:
    require_pairing(s)
    d = get_device(s, device_id)
    if not d.in_catalog:
        raise ApiError(404, "device not found")
    await bridge_call(
        s, p, "device.remove", d.id, "device/remove", {"id": d.id, "force": force}, {"force": force}
    )
    return Response(status_code=204)


# ---------------------------------------------------------------- alerts
@router.get(
    "/alerts",
    response_model=list[AlertOut],
    tags=["alerts"],
    description="Alerts currently pending or firing.",
)
async def active_alerts(_: Viewer, s: Annotated[Any, Depends(svc)]) -> list[AlertOut]:
    return [AlertOut(**a) for a in s.alerts.active()]


@router.get("/alert-events", response_model=Page[AlertEventOut], tags=["alerts"])
async def alert_events(
    _: Viewer,
    s: Annotated[Any, Depends(svc)],
    device_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    cursor: str | None = None,
) -> Page[AlertEventOut]:
    before = dec_cursor(cursor).get("before_id")
    rows = await s.storage.list_alert_events(limit, before, device_id)
    nxt = enc_cursor({"before_id": rows[-1]["id"]}) if len(rows) == limit else None
    return Page[AlertEventOut](items=[AlertEventOut(**r) for r in rows], next_cursor=nxt)


# ---------------------------------------------------------------- me
def _sub_out(r: dict[str, Any]) -> PushSubscriptionOut:
    return PushSubscriptionOut(
        id=r["id"],
        endpoint_host=urlparse(r["endpoint"]).hostname or "",
        user_agent=r.get("user_agent"),
        created_at=r["created_at"],
        last_success_at=r.get("last_success_at"),
    )


@router.get("/me", response_model=MeOut, tags=["me"])
async def me(p: Viewer, request: Request, s: Annotated[Any, Depends(svc)]) -> MeOut:
    user = request.state.user
    subs = await s.storage.list_push_subscriptions(user["id"])
    return MeOut(
        email=p.email,
        roles=sorted(r.value for r in p.roles),
        prefs=PrefsIn(**merged_prefs(user.get("prefs"))),
        vapid_public_key=s.notifier.public_key,
        push_subscriptions=[_sub_out(r) for r in subs],
    )


@router.put("/me/preferences", response_model=PrefsIn, tags=["me"])
async def put_prefs(
    body: PrefsIn, _: Viewer, request: Request, s: Annotated[Any, Depends(svc)]
) -> PrefsIn:
    await s.storage.set_prefs(request.state.user["id"], body.model_dump())
    return body


@router.post(
    "/me/push-subscriptions", response_model=PushSubscriptionOut, status_code=201, tags=["me"]
)
async def add_sub(
    body: PushSubscriptionIn, _: Viewer, request: Request, s: Annotated[Any, Depends(svc)]
) -> PushSubscriptionOut:
    if not s.notifier.enabled:
        raise ApiError(409, "push is not configured on this server (no VAPID key)")
    if urlparse(str(body.endpoint)).scheme != "https":
        raise ApiError(422, "push endpoint must be https")
    row = await s.storage.add_push_subscription(
        request.state.user["id"],
        str(body.endpoint),
        body.keys.p256dh,
        body.keys.auth,
        (request.headers.get("User-Agent") or "")[:512] or None,
    )
    return _sub_out(row)


@router.delete("/me/push-subscriptions/{sub_id}", status_code=204, tags=["me"])
async def del_sub(
    sub_id: str, _: Viewer, request: Request, s: Annotated[Any, Depends(svc)]
) -> Response:
    if not await s.storage.delete_push_subscription(sub_id, request.state.user["id"]):
        raise ApiError(404, "subscription not found")
    return Response(status_code=204)


@router.post(
    "/me/push-subscriptions/{sub_id}/test",
    status_code=202,
    tags=["me"],
    description="Send a test notification to one of your subscriptions.",
)
async def test_sub(
    sub_id: str, _: Viewer, request: Request, s: Annotated[Any, Depends(svc)]
) -> dict[str, bool]:
    subs = await s.storage.list_push_subscriptions(request.state.user["id"])
    sub = next((x for x in subs if x["id"] == sub_id), None)
    if sub is None:
        raise ApiError(404, "subscription not found")
    ok = await s.notifier.send(
        sub,
        {
            "title": f"{s.cfg.site.name}: test notification",
            "body": "Push notifications are working.",
            "tag": "test",
            "url": "/settings",
            "kind": "test",
        },
    )
    if not ok:
        raise ApiError(502, "push service rejected the notification")
    return {"delivered": True}


# ---------------------------------------------------------------- live events (SSE)
@router.get(
    "/events",
    tags=["live"],
    response_class=StreamingResponse,
    description="Server-Sent Events: `state`, `availability`, `alert`, `catalog`, "
    "`bridge`, `pairing`, and `site` when locations, device settings or panels change (refetch "
    "`/site`, `/devices` and `/panels`). "
    "Clients refetch on reconnect.",
)
async def events(_: Viewer, request: Request, s: Annotated[Any, Depends(svc)]) -> StreamingResponse:
    async def stream() -> AsyncIterator[bytes]:
        async with s.bus.subscribe() as q:
            yield b"retry: 5000\n\n"
            while not await request.is_disconnected():
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15)
                except TimeoutError:
                    yield b": keepalive\n\n"
                    continue
                data = json.dumps(msg["data"], default=str)
                yield f"event: {msg['event']}\ndata: {data}\n\n".encode()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
