# SPDX-License-Identifier: Apache-2.0
"""REST API, versioned under /api/v1."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, Literal, cast
from urllib.parse import urlparse

from fastapi import APIRouter, Body, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ValidationError

from .. import __version__
from ..alert_config import AlertConfigError, Override, Rule, RuleSpec
from ..auth import Principal
from ..automations import Output, can_be_output
from ..config import Panel, Role, fmt_duration, parse_duration
from ..device_settings import SWITCH_FIRST, DeviceSettingsError, not_installed
from ..features import FeaturesError
from ..firmware import status_out
from ..layout import LocationError
from ..naming import name_refs
from ..properties import apply_override
from ..push import merged_prefs, patched_prefs, push_service
from ..registry import Device
from ..remote import RemoteError
from ..site_settings import SiteSettingsError
from ..storage.repo import utcnow
from ..transports import Capability, Removes, Renames, TransportError, Updates
from ..users import UsersError
from . import series
from .deps import Admin, Operator, Viewer, query_window, svc
from .problems import PROBLEM_RESPONSES, ApiError
from .schemas import (
    AlertAckIn,
    AlertEventOut,
    AlertOut,
    AlertRuleConfigOut,
    AlertRuleOut,
    AlertSettingsIn,
    AlertsImportOut,
    AlertsOut,
    AlertUnackIn,
    AutomationIn,
    AutomationOut,
    CommandIn,
    CommandIntent,
    CommandOut,
    DeviceAlertsIn,
    DeviceAlertsOut,
    DeviceKindIn,
    DeviceKindOut,
    DeviceLocationIn,
    DeviceNameOut,
    DeviceOut,
    DeviceSettingsImportOut,
    DeviceSettingsIn,
    DeviceSettingsOut,
    FeaturesIn,
    FeaturesOut,
    FeaturesValues,
    FirmwareRequestOut,
    HiddenDeviceOut,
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
    PointOut,
    PrefsIn,
    PropertyOut,
    PropertyOverrideIn,
    PushSubscriptionIn,
    PushSubscriptionOut,
    RemoteRequest,
    RemoteSettingIn,
    RemoteSettingOut,
    RenameIn,
    RenameOut,
    RetentionImpactOut,
    SeriesOut,
    SiteIconsIn,
    SiteIconsOut,
    SiteOut,
    SiteSettingsIn,
    SiteSettingsOut,
    SiteValues,
    TransportOut,
    UnitsRetentionValues,
    UserIn,
    UserOut,
    UserRoleIn,
    UsersImportOut,
    UsersOut,
    check_period,
)

router = APIRouter(prefix="/api/v1", responses=PROBLEM_RESPONSES)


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
    e = s.device_settings.of(d)
    loc = s.layout.find(s.layout.location_of(d))
    info = d.info
    return DeviceOut(
        id=d.id,
        friendly_name=d.friendly_name,
        label=device_label(s, d),
        location=LocationOut(**loc.model_dump()) if loc else None,
        type=info.type if info else None,
        model=info.model if info else None,
        vendor=info.vendor if info else None,
        description=info.description if info else None,
        power_source=info.power_source if info else None,
        battery_powered=d.battery_powered,
        in_catalog=d.in_catalog,
        transport=d.transport,
        availability=d.availability if d.availability in ("online", "offline") else None,
        last_seen=d.last_seen,
        properties=[property_out(d, k) for k in d.properties],
        state=d.state,
        stale_after=fmt_duration(e.stale_after) if e.stale_after else None,
        designation=designation_out(e.designation),
        card_properties=list(e.card_properties) if e.card_properties is not None else None,
        stored_label=s.device_settings.stored_label(d),
        firmware=status_out(s.firmware.status(d)),
    )


def designation_out(d: Any) -> BaseModel | None:
    """The designation as its type's model; None when its type is not installed."""
    return d if isinstance(d, BaseModel) else None


def device_label(s: Any, d: Device) -> str:
    return str(s.device_settings.label(d))


def panel_out(s: Any, p: Panel, *, admin: bool) -> PanelOut:
    """Unavailable entries are shown only to admins, and an unavailable panel's settings too; a
    panel whose kind is not installed is listed with no settings."""
    kind = s.panels.kind(p)
    available, settings = False, None
    if kind is not None:
        view = kind.resolve(s.panel_context, p.settings)
        available = view.available
        if available or admin:
            settings = kind.out(s.panel_context, view, admin)
    return PanelOut(
        kind=p.kind,
        installed=kind is not None,
        id=p.id,
        location_id=p.location,
        title=p.title,
        available=available,
        placed=s.panels.placed(p),
        settings=settings,
    )


# ---------------------------------------------------------------- request bodies
# Validated by hand, with the installed kinds, before the handler runs and after the admin check
# (docs/specs/kind-add-ons.md, "Validation"); each route declares its schema in ``openapi_extra``.
def _validated(model: Any, body: Any, context: Any, at: tuple[Any, ...] = ("body",)) -> Any:
    try:
        return model.model_validate(body, from_attributes=True, context=context)
    except ValidationError as exc:
        errors = [{**e, "loc": (*at, *e["loc"])} for e in exc.errors()]
        raise RequestValidationError(errors) from None


def _body(model: type[BaseModel]) -> dict[str, Any]:
    schema = {"$ref": f"#/components/schemas/{model.__name__}"}
    return {"requestBody": {"content": {"application/json": {"schema": schema}}}}


async def panel_in(
    _: Admin, s: Annotated[Any, Depends(svc)], body: Annotated[Any, Body()]
) -> PanelIn:
    v: PanelIn = _validated(PanelIn, body, {"kinds": list(s.panels.kinds.values())})
    return v


async def panel_put_in(
    panel_id: str, _: Admin, s: Annotated[Any, Depends(svc)], body: Annotated[Any, Body()]
) -> PanelPutIn:
    """Common fields, then config mode, the panel, its kind, and last its settings."""
    v: PanelPutIn = _validated(PanelPutIn, body, None)
    if not s.device_settings.database:
        raise ApiError(409, SWITCH_FIRST)
    p = get_panel(s, panel_id)
    kind = s.panels.kind(p)
    if kind is None:
        raise ApiError(409, not_installed(p.kind))
    settings = _validated(kind.SettingsIn, v.settings, None, ("body", "settings"))
    return v.model_copy(update={"settings": settings})


async def device_settings_in(
    _: Admin, s: Annotated[Any, Depends(svc)], body: Annotated[Any, Body()]
) -> DeviceSettingsIn:
    types = list(s.panel_context.types.values())
    v: DeviceSettingsIn = _validated(DeviceSettingsIn, body, {"types": types})
    return v


def get_panel(s: Any, panel_id: str) -> Panel:
    p = s.panels.get(panel_id)
    if p is None:
        raise ApiError(404, "panel not found")
    return p


def get_device(s: Any, device_id: str, *, hidden: bool = False) -> Device:
    """The device, or 404; a hidden device is 404 too unless ``hidden`` allows it."""
    d = s.registry.get(device_id)
    if d is None or (not hidden and s.device_settings.hidden(d)):
        raise ApiError(404, "device not found")
    return d


# ---------------------------------------------------------------- site
@router.get("/site", response_model=SiteOut, tags=["site"])
async def get_site(_: Viewer, s: Annotated[Any, Depends(svc)]) -> SiteOut:
    return SiteOut(
        app_name=s.site_settings.app_name,
        name=s.site_name,
        timezone=s.site_settings.site["timezone"],
        has_location=s.site_settings.has_location,
        units=dict(s.site_settings.units),
        features={
            "control": s.features.control,
            "pairing": s.features.pairing,
            "firmware": s.features.firmware,
            "push": s.notifier.enabled,
        },
        locations=[LocationOut(**x.model_dump()) for x in s.layout.locations],
        locations_source=s.layout.source,
        device_settings_source=s.device_settings.source,
        features_source=s.features.source,
        users_source=s.users.source,
        alerts_source=s.alerts.conf.source,
        stale_after_default=fmt_duration(d) if (d := s.alerts.conf.stale_after_default) else None,
        transports=[TransportOut(**t) for t in s.transports.entries()],
        version=__version__,
        branding=s.site_settings.branding,
        apple_touch_icon=s.site_settings.icon_urls()["apple_180"],
    )


# ---------------------------------------------------------------- alerts area
def alerts_out(s: Any) -> AlertsOut:
    conf = s.alerts.conf

    def found(r: Rule) -> bool:
        if r.device is None:
            return True
        dev = s.registry.get(r.device)
        return dev is not None and not dev.removed

    # Each rule is built unvalidated: before the switch the file's values may lie outside the
    # limits the switch clamps them to.
    return AlertsOut(
        source=conf.source,
        settings=conf.settings,
        not_followed=conf.not_followed,
        rules=[
            AlertRuleConfigOut.model_construct(**dict(r), device_found=found(r)) for r in conf.rules
        ],
    )


def _alerts_call(exc: AlertConfigError) -> ApiError:
    return ApiError(exc.status, exc.detail)


@router.get(
    "/alerts/settings",
    response_model=AlertsOut,
    tags=["alerts"],
    description="The built-in alerts' settings, the default repeat, the notification cap and "
    "every rule, and where they come from. Requires the admin role.",
)
async def get_alert_settings(_: Admin, s: Annotated[Any, Depends(svc)]) -> AlertsOut:
    return alerts_out(s)


@router.patch(
    "/alerts/settings",
    response_model=AlertsOut,
    tags=["alerts"],
    description="Change any of the settings; a key left out keeps its value. Applies at once. "
    "409 until `POST /alerts/import`. Requires the admin role.",
)
async def patch_alert_settings(
    body: AlertSettingsIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> AlertsOut:
    fields = {k: getattr(body, k) for k in body.model_fields_set}
    try:
        await s.alert_admin.update_settings(p.email, fields)
    except AlertConfigError as exc:
        raise _alerts_call(exc) from None
    return alerts_out(s)


@router.get(
    "/alerts/import",
    response_model=AlertsImportOut,
    tags=["alerts"],
    description="What `POST /alerts/import` would copy from config/sensable.yaml, what it would "
    "change and what it would leave out; writes nothing. Requires the admin role.",
)
async def preview_alerts_import(_: Admin, s: Annotated[Any, Depends(svc)]) -> AlertsImportOut:
    try:
        return AlertsImportOut(**s.alert_admin.plan_import().as_dict())
    except AlertConfigError as exc:
        raise _alerts_call(exc) from None


@router.post(
    "/alerts/import",
    response_model=AlertsOut,
    tags=["alerts"],
    description="Copy the alerts section of config/sensable.yaml into the database, which sets "
    "rules and alert settings from then on. One-way. Requires the admin role.",
)
async def import_alerts(p: Admin, s: Annotated[Any, Depends(svc)]) -> AlertsOut:
    try:
        await s.alert_admin.import_(p.email)
    except AlertConfigError as exc:
        raise _alerts_call(exc) from None
    return alerts_out(s)


@router.post(
    "/alert-rules",
    response_model=AlertRuleConfigOut,
    status_code=201,
    tags=["alerts"],
    description="Add a rule. Its id is a slug of its name and never changes. 409 until "
    "`POST /alerts/import`. Requires the admin role.",
)
async def add_alert_rule(
    body: RuleSpec, p: Admin, s: Annotated[Any, Depends(svc)]
) -> AlertRuleConfigOut:
    try:
        rule = await s.alert_admin.add_rule(p.email, body)
    except AlertConfigError as exc:
        raise _alerts_call(exc) from None
    return AlertRuleConfigOut(**rule.model_dump(), device_found=True)


@router.put(
    "/alert-rules/{rule_id}",
    response_model=AlertRuleConfigOut,
    tags=["alerts"],
    description="Replace a rule. Requires the admin role.",
)
async def put_alert_rule(
    rule_id: str, body: RuleSpec, p: Admin, s: Annotated[Any, Depends(svc)]
) -> AlertRuleConfigOut:
    try:
        rule = await s.alert_admin.update_rule(p.email, rule_id, body)
    except AlertConfigError as exc:
        raise _alerts_call(exc) from None
    return next(r for r in alerts_out(s).rules if r.id == rule.id)


@router.delete(
    "/alert-rules/{rule_id}",
    status_code=204,
    tags=["alerts"],
    description="Delete a rule; its active alerts resolve. Requires the admin role.",
)
async def delete_alert_rule(rule_id: str, p: Admin, s: Annotated[Any, Depends(svc)]) -> None:
    try:
        await s.alert_admin.delete_rule(p.email, rule_id)
    except AlertConfigError as exc:
        raise _alerts_call(exc) from None


@router.post(
    "/alerts/ack",
    response_model=AlertOut,
    tags=["alerts"],
    description="Acknowledge a firing alert for the whole site, for `for` or until it clears: "
    "no reminders, and no push for an escalation below critical, until it escalates to "
    "critical, ends or its time runs out. Requires the operator role. 404 when no such alert "
    "fires.",
)
async def ack_alert(body: AlertAckIn, p: Operator, s: Annotated[Any, Depends(svc)]) -> AlertOut:
    listed = await s.alerts.acknowledge(body.rule_id, body.device_id, p.email, body.for_)
    if listed is None:
        raise ApiError(404, "no such alert is firing")
    return _alert_out(s, listed)


@router.post(
    "/alerts/unack",
    status_code=204,
    tags=["alerts"],
    description="Withdraw an alert's acknowledgement. Requires the operator role. 404 when it "
    "is not acknowledged.",
)
async def unack_alert(body: AlertUnackIn, p: Operator, s: Annotated[Any, Depends(svc)]) -> None:
    if not await s.alerts.unacknowledge(body.rule_id, body.device_id, p.email):
        raise ApiError(404, "the alert is not acknowledged")


# ---------------------------------------------------------------- features
def features_error(exc: FeaturesError) -> ApiError:
    return ApiError(exc.status, exc.detail)


async def features_out(s: Any) -> FeaturesOut:
    f = s.features
    return FeaturesOut(source=f.source, changed=await f.changed(), **f.values)


@router.put(
    "/site/icons",
    response_model=SiteIconsOut,
    tags=["site"],
    description="Replace the installed app's four icons as one set, each a PNG of its size, at "
    "most 512 KiB, in standard base64. The icons are served without a session. Audited. "
    "Requires the admin role (docs/specs/app-icons.md).",
)
async def put_site_icons(
    body: SiteIconsIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> SiteIconsOut:
    try:
        await s.site_settings.set_icons(p.email, body.decoded())
    except SiteSettingsError as exc:
        raise ApiError(exc.status, exc.detail) from None
    return SiteIconsOut(**s.site_settings.icons_in_force())


@router.delete(
    "/site/icons",
    response_model=SiteIconsOut,
    tags=["site"],
    description="Put the built-in icons back. Audited. Requires the admin role "
    "(docs/specs/app-icons.md).",
)
async def delete_site_icons(p: Admin, s: Annotated[Any, Depends(svc)]) -> SiteIconsOut:
    await s.site_settings.reset_icons(p.email)
    return SiteIconsOut(**s.site_settings.icons_in_force())


@router.get(
    "/site/settings",
    response_model=SiteSettingsOut,
    tags=["site"],
    description="The site's default preferences, how the installed app presents itself, and "
    "the site's name, time zone and location with where they come from (docs/specs/site-settings.md, "
    "docs/specs/site-area.md). Requires the admin role.",
)
async def get_site_settings(_: Admin, s: Annotated[Any, Depends(svc)]) -> SiteSettingsOut:
    return SiteSettingsOut(**s.site_settings.values())


@router.patch(
    "/site/settings",
    response_model=SiteSettingsOut,
    tags=["site"],
    description="Change any of the site's default preferences, the app's description or its "
    "theme color, the site's name or time zone, its temperature unit or its retention; a key "
    "left out keeps its value. Applies at once and is audited. A user's own saved preference "
    "still wins over a default. `site` answers 409 until `POST /site/import`, `units` and "
    "`retention` until `POST /site/units-retention/import`. Requires the admin role.",
)
async def patch_site_settings(
    body: SiteSettingsIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> SiteSettingsOut:
    try:
        await s.site_settings.update(p.email, body.model_dump(exclude_unset=True))
    except SiteSettingsError as exc:
        raise ApiError(exc.status, exc.detail) from None
    return SiteSettingsOut(**s.site_settings.values())


@router.get(
    "/site/import",
    response_model=SiteValues,
    tags=["site"],
    description="What `POST /site/import` would copy; writes nothing. Requires the admin role.",
)
async def preview_site_import(_: Admin, s: Annotated[Any, Depends(svc)]) -> SiteValues:
    try:
        return SiteValues(**s.site_settings.plan_import())
    except SiteSettingsError as exc:
        raise ApiError(exc.status, exc.detail) from None


@router.post(
    "/site/import",
    response_model=SiteValues,
    tags=["site"],
    description="Copy the site's name, time zone and location from config/sensable.yaml into the database, "
    "which sets them from then on. One-way. Requires the admin role.",
)
async def import_site(p: Admin, s: Annotated[Any, Depends(svc)]) -> SiteValues:
    try:
        return SiteValues(**await s.site_settings.import_(p.email))
    except SiteSettingsError as exc:
        raise ApiError(exc.status, exc.detail) from None


@router.get(
    "/site/units-retention/import",
    response_model=UnitsRetentionValues,
    tags=["site"],
    description="What `POST /site/units-retention/import` would copy; writes nothing. "
    "Requires the admin role.",
)
async def preview_units_retention_import(
    _: Admin, s: Annotated[Any, Depends(svc)]
) -> UnitsRetentionValues:
    try:
        return UnitsRetentionValues(**s.site_settings.plan_units_retention_import())
    except SiteSettingsError as exc:
        raise ApiError(exc.status, exc.detail) from None


@router.post(
    "/site/units-retention/import",
    response_model=UnitsRetentionValues,
    tags=["site"],
    description="Copy the temperature unit and retention from config/sensable.yaml into the "
    "database, which sets them from then on. One-way. Requires the admin role.",
)
async def import_units_retention(p: Admin, s: Annotated[Any, Depends(svc)]) -> UnitsRetentionValues:
    try:
        return UnitsRetentionValues(**await s.site_settings.import_units_retention(p.email))
    except SiteSettingsError as exc:
        raise ApiError(exc.status, exc.detail) from None


@router.get(
    "/site/units-retention/impact",
    response_model=RetentionImpactOut,
    tags=["site"],
    description="How many raw messages and readings the next prune would delete with these "
    "periods, each defaulting to the one in force; writes nothing. Requires the admin role.",
)
async def retention_impact(
    _: Admin,
    s: Annotated[Any, Depends(svc)],
    raw_messages: str | None = None,
    readings: str | None = None,
) -> RetentionImpactOut:
    given = {"raw_messages": raw_messages, "readings": readings}
    for key, value in given.items():
        if value is not None:
            try:
                check_period(key, value)
            except ValueError as exc:
                raise ApiError(422, f"{key}: {exc}") from None
    raw_in_force, readings_in_force = s.site_settings.retention_periods()
    counts = await s.storage.prune_counts(
        parse_duration(raw_messages) if raw_messages is not None else raw_in_force,
        parse_duration(readings) if readings is not None else readings_in_force,
    )
    return RetentionImpactOut(**counts)


@router.get(
    "/features",
    response_model=FeaturesOut,
    tags=["site"],
    description="Device control, pairing, metrics and firmware updates: the values in force, "
    "where they come from, and who last changed each in Sensable. Requires the admin role.",
)
async def get_features(_: Admin, s: Annotated[Any, Depends(svc)]) -> FeaturesOut:
    return await features_out(s)


@router.patch(
    "/features",
    response_model=FeaturesOut,
    tags=["site"],
    description="Turn device control, pairing or metrics on or off; a key left out keeps its "
    "value. Applies at once. 409 until `POST /features/import`. Requires the admin role.",
)
async def patch_features(
    body: FeaturesIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> FeaturesOut:
    try:
        await s.features.update(p.email, body.model_dump(include=body.model_fields_set))
    except FeaturesError as exc:
        raise features_error(exc) from None
    return await features_out(s)


@router.get(
    "/features/import",
    response_model=FeaturesValues,
    tags=["site"],
    description="What `POST /features/import` would copy; writes nothing. Requires the admin role.",
)
async def preview_features_import(_: Admin, s: Annotated[Any, Depends(svc)]) -> FeaturesValues:
    try:
        return FeaturesValues(**s.features.plan_import())
    except FeaturesError as exc:
        raise features_error(exc) from None


@router.post(
    "/features/import",
    response_model=FeaturesValues,
    tags=["site"],
    description="Copy control, pairing and firmware updates from config/sensable.yaml, and "
    "metrics from `SENSABLE_METRICS_ENABLED`, into the database, which sets them from then on. "
    "One-way. Requires the admin role.",
)
async def import_features(p: Admin, s: Annotated[Any, Depends(svc)]) -> FeaturesValues:
    try:
        return FeaturesValues(**await s.features.import_(p.email))
    except FeaturesError as exc:
        raise features_error(exc) from None


# ---------------------------------------------------------------- users (docs/specs/users-in-zbui.md)
def users_error(exc: UsersError) -> ApiError:
    return ApiError(exc.status, exc.detail)


@router.get(
    "/users",
    response_model=UsersOut,
    tags=["site"],
    description="Who may sign in: the file's admins, then the viewers and operators, with who "
    "added and last changed each in Sensable. Requires the admin role.",
)
async def get_users(_: Admin, s: Annotated[Any, Depends(svc)]) -> UsersOut:
    u = s.users
    return UsersOut(source=u.source, list_written=u.list_written, users=u.listing())


@router.get(
    "/users/import",
    response_model=UsersImportOut,
    tags=["site"],
    description="What `POST /users/import` would copy; writes nothing. Requires the admin role.",
)
async def preview_users_import(_: Admin, s: Annotated[Any, Depends(svc)]) -> UsersImportOut:
    try:
        return UsersImportOut(**s.users.plan_import())
    except UsersError as exc:
        raise users_error(exc) from None


@router.post(
    "/users/import",
    response_model=UsersImportOut,
    tags=["site"],
    description="Copy config/sensable.yaml's users without admin into the database, which sets "
    "viewers and operators from then on; admins stay in the file. One-way. 503 when saved but "
    "the sign-in proxy's list could not be written. Requires the admin role.",
)
async def import_users(p: Admin, s: Annotated[Any, Depends(svc)]) -> UsersImportOut:
    try:
        return UsersImportOut(**await s.users.import_(p.email))
    except UsersError as exc:
        raise users_error(exc) from None


@router.post(
    "/users",
    response_model=UserOut,
    status_code=201,
    tags=["site"],
    description="Let someone sign in as a viewer or operator. Applies at once at the app, and "
    "at the sign-in proxy within seconds. 409 until `POST /users/import`, and for an address "
    "already in force. 503 when saved but the proxy's list could not be written. Requires the "
    "admin role.",
)
async def add_user(body: UserIn, p: Admin, s: Annotated[Any, Depends(svc)]) -> UserOut:
    try:
        return UserOut(**await s.users.add(p.email, body.email, Role(body.role)))
    except UsersError as exc:
        raise users_error(exc) from None


@router.patch(
    "/users",
    response_model=UserOut,
    tags=["site"],
    description="Change the role of the user `email` (the address, percent-encoded). 409 for "
    "an admin, 404 for an address not added in Sensable. Requires the admin role.",
)
async def change_user(
    email: str, body: UserRoleIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> UserOut:
    try:
        return UserOut(**await s.users.update(p.email, email, Role(body.role)))
    except UsersError as exc:
        raise users_error(exc) from None


@router.delete(
    "/users",
    status_code=204,
    tags=["site"],
    description="Stop the user `email` (the address, percent-encoded) from signing in: their "
    "next request is refused. 409 for an admin, 404 for an address not added in Sensable. "
    "Requires the admin role.",
)
async def remove_user(email: str, p: Admin, s: Annotated[Any, Depends(svc)]) -> Response:
    try:
        await s.users.remove(p.email, email)
    except UsersError as exc:
        raise users_error(exc) from None
    return Response(status_code=204)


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
    if s.device_settings.database:
        id_label = s.device_settings.stored_label(d)
    else:
        id_label = by_id.label if by_id else None
    return DeviceNameOut(
        name=d.friendly_name,
        name_refs=name_refs(s.cfg, d, s.device_settings, s.layout, s.panels.kinds, s.alerts.conf),
        id_label=id_label,
    )


@router.put(
    "/devices/{device_id}/name",
    response_model=RenameOut,
    tags=["devices"],
    description="Rename the device at its transport (ADR-0016). Answers once the transport "
    "confirms; 409 when it refuses or does not rename, 504 when it does not answer. Requires the "
    "admin role.",
)
async def rename_device(
    device_id: str, body: RenameIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> RenameOut:
    d = get_device(s, device_id)
    conn = require_transport(s, d, Capability.rename)
    old = d.friendly_name
    try:
        name = await cast(Renames, conn.running).rename(d, body.name, p.email)
    except TransportError as exc:
        raise ApiError(exc.status, exc.detail) from exc
    return RenameOut(from_=old, to=name)


def property_out(d: Device, prop: str) -> PropertyOut:
    fields = d.overrides.get(prop)
    spec = d.below[prop]
    below = (
        None
        if fields is None
        else {k: spec.writable if k == "settable" else getattr(spec, k) for k in fields}
    )
    return PropertyOut(
        **d.properties[prop].as_dict(), source=d.sources[prop], override=fields, below=below
    )


def _overridable(s: Any, device_id: str) -> Device:
    d = get_device(s, device_id)
    if not d.in_catalog:
        raise ApiError(409, "device is not in its transport's device list")
    return d


def _invalid(field: str, msg: str) -> ApiError:
    return ApiError(
        422,
        "request validation failed",
        extra={"errors": [{"loc": ["body", field], "msg": msg, "type": "value_error"}]},
    )


def _check_produced(fields: dict[str, Any], spec: Any) -> None:
    """422 when the override, merged, leaves a spec its named fields make invalid."""
    if (
        spec.value_min is not None
        and spec.value_max is not None
        and spec.value_min > spec.value_max
    ):
        raise _invalid("value_max", "is below value_min")
    if spec.type == "binary" and (spec.value_on is None or spec.value_off is None):
        named = [f for f in ("value_on", "value_off", "type") if f in fields]
        if named:
            raise _invalid(named[0], "a binary property needs value_on and value_off")
    if spec.type == "enum" and not spec.values:
        enum_named = [f for f in ("values", "type") if f in fields]
        if enum_named:
            raise _invalid(enum_named[0], "an enum property needs values")


@router.put(
    "/devices/{device_id}/properties/{prop}/override",
    response_model=PropertyOut,
    tags=["devices"],
    summary="Override a property's spec",
    description="Replace the property's override: each field named replaces that field of the "
    "spec below it, `null` overrides it to none, and a field left out comes from the layer "
    "below. 404 for a property the device does not have, 409 for a derived one or a device not "
    "in its transport's device list, 422 naming the field. Requires the admin role "
    "(docs/specs/transports.md).",
)
async def put_property_override(
    device_id: str,
    prop: str,
    body: PropertyOverrideIn,
    p: Admin,
    s: Annotated[Any, Depends(svc)],
) -> PropertyOut:
    d = _overridable(s, device_id)
    below = d.below.get(prop)
    if below is None:
        raise ApiError(404, "property not found")
    if below.derived:
        raise ApiError(409, "a derived property cannot be overridden")
    fields = body.fields()
    _check_produced(fields, apply_override(below, fields))
    async with s.registry.lock:
        await s.storage.set_override(d.id, prop, fields, utcnow())
        d.overrides[prop] = fields
        d.resolve()
    await s.storage.audit(p.email, "property_override.set", f"{d.id}|{prop}", fields)
    s.bus.publish("catalog", {"count": 1})
    return property_out(d, prop)


@router.delete(
    "/devices/{device_id}/properties/{prop}/override",
    status_code=204,
    tags=["devices"],
    summary="Clear a property's override",
    description="The property's spec comes from the layers below again. 404 when no override is "
    "stored, 409 for a device not in its transport's device list. Requires the admin role.",
)
async def delete_property_override(
    device_id: str, prop: str, p: Admin, s: Annotated[Any, Depends(svc)]
) -> Response:
    d = _overridable(s, device_id)
    if prop not in d.overrides:
        raise ApiError(404, "no override is stored for the property")
    async with s.registry.lock:
        await s.storage.delete_override(d.id, prop)
        del d.overrides[prop]
        d.resolve()
    await s.storage.audit(p.email, "property_override.delete", f"{d.id}|{prop}", None)
    s.bus.publish("catalog", {"count": 1})
    return Response(status_code=204)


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
    "Requires the admin role and locations managed in Sensable.",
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
    "admin role and locations managed in Sensable.",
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
    "managed in Sensable.",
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
    "or a config alert rule matches it. Requires the admin role and locations managed in Sensable.",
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
    "managed in Sensable.",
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
        hidden=e.hidden,
        stale_after=fmt_duration(e.stale_after) if e.stale_after else None,
        designation=designation_out(e.designation),
        card_properties=list(e.card_properties) if e.card_properties is not None else None,
        label=e.label,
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
    description="Copy the config's per-device hidden, stale_after and designation, and its "
    "panels, into the "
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
    description="Hidden devices their transports list. Requires the admin role.",
)
async def list_hidden_devices(_: Admin, s: Annotated[Any, Depends(svc)]) -> list[HiddenDeviceOut]:
    devs = [d for d in s.registry.by_id.values() if d.in_catalog and s.device_settings.hidden(d)]
    out = [HiddenDeviceOut(id=d.id, label=device_label(s, d)) for d in devs]
    return sorted(out, key=lambda x: x.label.lower())


# ---------------------------------------------------------------- device kinds
def kind_out(k: Any) -> DeviceKindOut:
    return DeviceKindOut(id=k.id, name=k.name, used_by=k.used_by)


@router.get(
    "/device-kinds",
    response_model=list[DeviceKindOut],
    tags=["devices"],
    description="Every device kind made in Sensable, sorted by name ignoring case "
    "(docs/specs/designation-kinds.md).",
)
async def list_device_kinds(_: Viewer, s: Annotated[Any, Depends(svc)]) -> list[DeviceKindOut]:
    return [kind_out(k) for k in s.device_kinds.all()]


@router.post(
    "/device-kinds",
    response_model=DeviceKindOut,
    status_code=201,
    tags=["devices"],
    description="Add a device kind; its id derives from the name. 409 for a name another kind "
    "has, ignoring case, or a 101st kind. Requires the admin role and device settings managed in "
    "Sensable.",
)
async def add_device_kind(
    body: DeviceKindIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> DeviceKindOut:
    try:
        return kind_out(await s.device_kinds.add(p.email, body.name))
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None


@router.patch(
    "/device-kinds/{kind_id}",
    response_model=DeviceKindOut,
    tags=["devices"],
    description="Rename a device kind; its id stays. Requires the admin role and device settings "
    "managed in Sensable.",
)
async def rename_device_kind(
    kind_id: str, body: DeviceKindIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> DeviceKindOut:
    try:
        return kind_out(await s.device_kinds.rename(p.email, kind_id, body.name))
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None


@router.delete(
    "/device-kinds/{kind_id}",
    status_code=204,
    tags=["devices"],
    description="Remove a device kind; 409 while a device in its transport's device list carries "
    "a designation of it. One on a device no longer listed is removed with the kind. Requires the "
    "admin role and device settings managed in Sensable.",
)
async def remove_device_kind(kind_id: str, p: Admin, s: Annotated[Any, Depends(svc)]) -> Response:
    try:
        await s.device_kinds.remove(p.email, kind_id)
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None
    return Response(status_code=204)


@router.patch(
    "/devices/{device_id}/settings",
    response_model=DeviceSettingsOut,
    tags=["devices"],
    description="Hide or unhide the device, set or clear its stale-after, set or remove its "
    "designation, choose the readings its card shows, or set or clear its label; an omitted "
    "field is left as is. Works "
    "on a hidden device. Requires the admin role and device settings managed in Sensable.",
    openapi_extra=_body(DeviceSettingsIn),
)
async def update_device_settings(
    device_id: str,
    body: Annotated[DeviceSettingsIn, Depends(device_settings_in)],
    p: Admin,
    s: Annotated[Any, Depends(svc)],
) -> DeviceSettingsOut:
    d = get_device(s, device_id, hidden=True)
    fields = {k: getattr(body, k) for k in body.model_fields_set}
    try:
        e = await s.device_settings_admin.update_settings(p.email, d, fields)
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None
    return settings_out(e)


def _device_alerts(s: Any, device_id: str) -> Device:
    """The device for a per-device alert route: 409 before the switch, then 404 for an unknown
    or hidden device (docs/specs/alerts-per-device.md, Threat model)."""
    try:
        s.alert_admin.need_database()
    except AlertConfigError as exc:
        raise _alerts_call(exc) from None
    return get_device(s, device_id)


def _device_alerts_out(s: Any, d: Device) -> DeviceAlertsOut:
    try:
        return DeviceAlertsOut.model_validate(s.alert_admin.device_view(d))
    except AlertConfigError as exc:
        raise _alerts_call(exc) from None


@router.get(
    "/devices/{device_id}/alerts",
    response_model=DeviceAlertsOut,
    tags=["alerts"],
    description="The device's own alert settings: whether its alerts are off, and each "
    "built-in and rule that applies to it, or that it overrides, with the site's values and "
    "the device's override. Requires the admin role and alerts managed in Sensable.",
)
async def get_device_alerts(
    device_id: str, _: Admin, s: Annotated[Any, Depends(svc)]
) -> DeviceAlertsOut:
    return _device_alerts_out(s, _device_alerts(s, device_id))


@router.patch(
    "/devices/{device_id}/alerts",
    response_model=DeviceAlertsOut,
    tags=["alerts"],
    description="Turn every alert off or on for the device, which stays visible. Applies at "
    "once. Requires the admin role and alerts managed in Sensable.",
)
async def patch_device_alerts(
    device_id: str, body: DeviceAlertsIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> DeviceAlertsOut:
    d = _device_alerts(s, device_id)
    try:
        await s.alert_admin.set_off(p.email, d, body.off)
    except AlertConfigError as exc:
        raise _alerts_call(exc) from None
    return _device_alerts_out(s, d)


@router.put(
    "/devices/{device_id}/alerts/{rule_id}",
    response_model=DeviceAlertsOut,
    tags=["alerts"],
    description="Set the device's own setting of a built-in alert (`on`, `severity`, and "
    "`percent` for `battery-low`) or of a rule that matches it (`on`, `levels`); a null field "
    "uses the site's. Applies at once. Requires the admin role and alerts managed in Sensable.",
)
async def put_device_alert(
    device_id: str, rule_id: str, body: Override, p: Admin, s: Annotated[Any, Depends(svc)]
) -> DeviceAlertsOut:
    d = _device_alerts(s, device_id)
    try:
        await s.alert_admin.set_override(p.email, d, rule_id, body)
    except AlertConfigError as exc:
        raise _alerts_call(exc) from None
    return _device_alerts_out(s, d)


@router.delete(
    "/devices/{device_id}/alerts/{rule_id}",
    status_code=204,
    tags=["alerts"],
    description="Remove the device's own setting of the rule, so it uses the site's. Requires "
    "the admin role and alerts managed in Sensable.",
)
async def delete_device_alert(
    device_id: str, rule_id: str, p: Admin, s: Annotated[Any, Depends(svc)]
) -> None:
    d = _device_alerts(s, device_id)
    try:
        await s.alert_admin.delete_override(p.email, d, rule_id)
    except AlertConfigError as exc:
        raise _alerts_call(exc) from None


@router.get(
    "/devices/{device_id}/properties/{prop}/readings",
    response_model=SeriesOut,
    tags=["devices"],
    description="`auto` answers raw readings for a window of up to 2 days, and hourly for a "
    "longer one, for a window holding more than `limit` raw readings, or for one whose raw "
    "readings were pruned (older than the readings period) while their hourly averages remain. "
    "`raw` answers the first `limit` readings of the window; `hour` the last `limit` hours.",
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
    res: series.Resolution
    if resolution == "auto":
        res, pts = await series.auto(s.storage, d.id, prop, start, end, limit)
    elif resolution == "raw":
        res, pts = "raw", await s.storage.readings_raw(d.id, prop, start, end, limit)
    else:
        res, pts = "hour", await s.storage.readings_hourly(d.id, prop, start, end)
    if res == "hour":
        pts = pts[-limit:]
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
    description="Panels in order: those with no location (the home page's), then location by "
    "location as the layout orders them, then those whose location does not exist, by id. "
    "`location` limits it to one location's.",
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


@router.post(
    "/panels",
    response_model=PanelOut,
    status_code=201,
    tags=["panels"],
    description="Add a panel at the end of its location, or of the home page for a null "
    "`location_id`; its id derives from the title and is unique across the site. Requires the "
    "admin role and device settings managed in Sensable.",
    openapi_extra=_body(PanelIn),
)
async def create_panel(
    body: Annotated[PanelIn, Depends(panel_in)], p: Admin, s: Annotated[Any, Depends(svc)]
) -> PanelOut:
    try:
        panel = await s.device_settings_admin.add_panel(p.email, dict(body))
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None
    return panel_out(s, panel, admin=True)


@router.put(
    "/panels/{panel_id}",
    response_model=PanelOut,
    tags=["panels"],
    description="Replace a panel's location, title and settings, keeping its id and kind; a "
    "new `location_id` moves it to the end of that location, or of the home page for null; an "
    "entry equal to one the panel "
    "holds is kept even while it is unavailable. Requires the admin role and device settings "
    "managed in Sensable. 409 for a panel whose kind is not installed.",
    openapi_extra=_body(PanelPutIn),
)
async def update_panel(
    panel_id: str,
    body: Annotated[PanelPutIn, Depends(panel_put_in)],
    p: Admin,
    s: Annotated[Any, Depends(svc)],
) -> PanelOut:
    try:
        panel = await s.device_settings_admin.update_panel(p.email, panel_id, dict(body))
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None
    return panel_out(s, panel, admin=True)


@router.delete(
    "/panels/{panel_id}",
    status_code=204,
    tags=["panels"],
    description="Remove a panel. Requires the admin role and device settings managed in Sensable.",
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
    description="Set the order of every panel of the location. Panels with no location are "
    "ordered with `PUT /panel-order`. Requires the admin role and device settings managed in "
    "Sensable.",
)
async def order_panels(
    location_id: str, body: PanelOrderIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> Response:
    try:
        await s.device_settings_admin.order_panels(p.email, location_id, body.ids)
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None
    return Response(status_code=204)


@router.put(
    "/panel-order",
    status_code=204,
    tags=["panels"],
    description="Set the order of every panel with no location, the top of the home page. "
    "Requires the admin role and device settings managed in Sensable.",
)
async def order_home_panels(
    body: PanelOrderIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> Response:
    try:
        await s.device_settings_admin.order_panels(p.email, None, body.ids)
    except DeviceSettingsError as exc:
        raise settings_error(exc) from None
    return Response(status_code=204)


@router.get(
    "/devices/{device_id}/messages",
    response_model=Page[MessageOut],
    tags=["devices"],
    description="The raw payloads the device reported (admin only). 409 when its transport is "
    "not enabled or keeps no raw messages.",
)
async def messages(
    device_id: str,
    _: Admin,
    s: Annotated[Any, Depends(svc)],
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    cursor: str | None = None,
) -> Page[MessageOut]:
    d = get_device(s, device_id)
    require_transport(s, d, Capability.raw_messages)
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
    "and the operator role. An absolute value is tracked until a state message shows it "
    "applied, and resent if none does (`GET /commands`); a `TOGGLE` is sent once, untracked.",
)
async def command(
    device_id: str, body: CommandIn, p: Operator, s: Annotated[Any, Depends(svc)]
) -> CommandOut:
    if not s.features.control:
        raise ApiError(403, "device control is disabled (features.control)")
    d = get_device(s, device_id)
    require_transport(s, d, Capability.commands)
    if s.remote.is_setting(d, body.property):
        raise ApiError(
            422,
            f"{body.property!r} is a setting: change it with "
            f"PUT /devices/{{id}}/remote-settings/{body.property}",
        )
    _validate_command(d, body)
    output = s.automations.outputs.get((d.id, body.property))
    if output is not None and body.value == "TOGGLE":
        raise ApiError(422, f"rules control {body.property!r}: send on or off, not TOGGLE")
    payload = {body.property: body.value}
    # Audited before the publish, so a command that cannot be audited is not sent.
    await s.storage.audit(p.email, "device.command", d.id, payload)
    try:
        await s.transports.write(d, body.property, body.value)
    except RuntimeError as exc:
        raise ApiError(503, str(exc)) from exc
    # No await between the publish and this, so no state message is handled in between.
    if body.value == "TOGGLE":
        s.commands.replace(d.id, body.property)
        intent = None
    else:
        intent = CommandIntent.model_validate(
            s.commands.record(d.id, body.property, body.value).out()
        )
    if output is not None:
        # A command from the app ends a pause and starts none (docs/specs/automations.md), and
        # stands until the next event (docs/specs/scheduled-events.md, Behavior 7).
        await s.automations.commanded(output, p.email)
    if intent is None:
        return CommandOut(status="sent", payload=payload, intent=None)
    return CommandOut(status="pending", payload=payload, intent=intent)


# ---------------------------------------------------------------- automations
def _output(s: Any, p: Principal, device_id: str, prop: str) -> Output:
    # A hidden device is found for an admin only, as every other route leaves it out.
    d = get_device(s, device_id, hidden=p.has(Role.admin))
    out: Output | None = s.automations.outputs.get((d.id, prop))
    if out is None:
        raise ApiError(404, f"{prop!r} has no rules")
    return out


@router.get(
    "/devices/{device_id}/automation",
    response_model=list[AutomationOut],
    tags=["automations"],
    description="The device's outputs: its on/off properties that rules or events set, each "
    "with its rules, events and status. Empty for a device with none. A hidden device is 404 "
    "but for an admin.",
)
async def list_automation(
    device_id: str, p: Viewer, s: Annotated[Any, Depends(svc)]
) -> list[AutomationOut]:
    d = get_device(s, device_id, hidden=p.has(Role.admin))
    return [AutomationOut.model_validate(o.out()) for o in s.automations.for_device(d.id)]


@router.put(
    "/devices/{device_id}/automation/{prop}",
    response_model=AutomationOut,
    tags=["automations"],
    description="Create or replace an output's settings, rules and events; a pause it has is "
    "kept. The property must be a writable on/off property that is not a setting on the device; "
    "each rule's sensor must be a device Sensable has, not removed, and its property numeric. "
    "An event added for a time already past today first occurs tomorrow. Requires the admin "
    "role.",
)
async def put_automation(
    device_id: str, prop: str, body: AutomationIn, p: Admin, s: Annotated[Any, Depends(svc)]
) -> AutomationOut:
    d = get_device(s, device_id, hidden=True)
    if not can_be_output(d, prop, s.remote.is_setting(d, prop)):
        raise ApiError(422, f"{prop!r} is not a writable on/off property of the device")
    rules = []
    for i, r in enumerate(body.rules):
        sensor = s.registry.get(r.sensor)
        if sensor is None or sensor.removed:
            raise ApiError(422, f"rules[{i}]: no device {r.sensor!r}")
        spec = sensor.properties.get(r.property)
        if spec is None or spec.type != "numeric":
            raise ApiError(422, f"rules[{i}]: {r.property!r} is not a numeric property")
        rules.append({**r.model_dump(), "sensor": sensor.id})
    out = await s.automations.save(
        d.id,
        prop,
        body.winner,
        body.fallback,
        body.pause_for,
        rules,
        [e.model_dump() for e in body.events],
        p.email,
        {"property": prop, **body.model_dump()},
    )
    return AutomationOut.model_validate(out.out())


@router.delete(
    "/devices/{device_id}/automation/{prop}",
    status_code=204,
    tags=["automations"],
    description="Remove an output's rules and events; the device keeps whatever value it has. "
    "Requires the admin role.",
)
async def delete_automation(
    device_id: str, prop: str, p: Admin, s: Annotated[Any, Depends(svc)]
) -> None:
    await s.automations.delete(_output(s, p, device_id, prop), p.email)


@router.post(
    "/devices/{device_id}/automation/{prop}/resume",
    status_code=204,
    tags=["automations"],
    description="End an output's pause, so its rules act again; a no-op when it has none. "
    "Requires the operator role, not device control.",
)
async def resume_automation(
    device_id: str, prop: str, p: Operator, s: Annotated[Any, Depends(svc)]
) -> None:
    await s.automations.resume(_output(s, p, device_id, prop), p.email)


def _remote_out(s: Any, d: Device) -> list[RemoteSettingOut]:
    out = []
    for st in s.remote.settings(d):
        req = s.remote.get(d.id, st.key)
        out.append(
            RemoteSettingOut(
                **st.out(),
                request=RemoteRequest.model_validate(req.out()) if req is not None else None,
            )
        )
    return out


@router.get(
    "/devices/{device_id}/remote-settings",
    response_model=list[RemoteSettingOut],
    tags=["devices"],
    description="The settings stored on the device that Sensable can change, each with the device's "
    "last reported value and its latest request. Empty when no transport writes the device's "
    "settings.",
)
async def list_remote_settings(
    device_id: str, _: Viewer, s: Annotated[Any, Depends(svc)]
) -> list[RemoteSettingOut]:
    return _remote_out(s, get_device(s, device_id))


@router.put(
    "/devices/{device_id}/remote-settings/{key}",
    response_model=RemoteRequest,
    status_code=202,
    tags=["devices"],
    description="Change a setting stored on the device. Requires `features.control` and the "
    "operator role. The request is tracked until a report from the device carries the value, "
    "resent when the device next reports, and ends not confirmed after the limit "
    "(`remote-setting` events).",
)
async def put_remote_setting(
    device_id: str,
    key: str,
    body: RemoteSettingIn,
    p: Operator,
    s: Annotated[Any, Depends(svc)],
) -> RemoteRequest:
    if not s.features.control:
        raise ApiError(403, "device control is disabled (features.control)")
    d = get_device(s, device_id)
    try:
        req = await s.remote.request(d, key, body.value, p.email)
    except RemoteError as exc:
        raise ApiError(exc.status, exc.detail) from exc
    return RemoteRequest.model_validate(req.out())


@router.get(
    "/commands",
    response_model=list[CommandIntent],
    tags=["devices"],
    description="Device commands Sensable is tracking, pending and recently ended, newest first. "
    "Leaves out devices that are hidden or no longer listed by their transport.",
)
async def list_commands(_: Viewer, s: Annotated[Any, Depends(svc)]) -> list[CommandIntent]:
    shown = {d.id for d in s.registry.visible()}
    return [CommandIntent.model_validate(i.out()) for i in s.commands.list() if i.device in shown]


# ---------------------------------------------------------------- pairing (ADR-0015)
def require_pairing(s: Any) -> None:
    if not s.features.pairing:
        raise ApiError(403, "pairing is disabled (features.pairing)")


def require_transport(s: Any, d: Device, capability: Capability) -> Any:
    """The device's transport connection, or 409: not enabled, or without ``capability``."""
    try:
        return s.transports.require(d, capability)
    except TransportError as exc:
        raise ApiError(exc.status, exc.detail) from exc


@router.delete(
    "/devices/{device_id}",
    status_code=204,
    tags=["pairing"],
    description="Remove a device at its transport. For Zigbee2MQTT, a forced remove only "
    "deletes it from Zigbee2MQTT's database: the device keeps the network key until it is factory "
    "reset. Requires `features.pairing` and the admin role.",
)
async def remove_device(
    device_id: str,
    p: Admin,
    s: Annotated[Any, Depends(svc)],
    force: Annotated[bool, Query(description="Use when a normal remove fails.")] = False,
) -> Response:
    require_pairing(s)
    d = get_device(s, device_id)
    conn = require_transport(s, d, Capability.remove)
    if not d.in_catalog:
        raise ApiError(404, "device not found")
    try:
        await cast(Removes, conn.running).remove(d, force, p.email)
    except TransportError as exc:
        raise ApiError(exc.status, exc.detail) from exc
    return Response(status_code=204)


# ---------------------------------------------------------------- firmware (ADR-0031)
FIRMWARE_REFUSALS = {
    "updating": "This device is already updating",
    "scheduled": "An update is already scheduled for this device",
}
NO_UPDATE = "No update is available for this device: check first"


async def firmware_request(
    s: Any, p: Principal, device_id: str, action: Literal["check", "update"]
) -> FirmwareRequestOut:
    """Send a check or an update for the device and track it until its transport answers
    (docs/specs/firmware-updates.md, Behaviors 7 and 8)."""
    if not s.features.firmware:
        raise ApiError(403, "firmware updates are disabled (features.firmware)")
    d = get_device(s, device_id)
    conn = require_transport(s, d, Capability.firmware)
    if not d.in_catalog:
        raise ApiError(409, "This device is not in its transport's device list")
    held = s.firmware.status(d)
    detail: dict[str, Any] = {}
    if action == "update":
        if held is None or held.state == "current":
            raise ApiError(409, NO_UPDATE)
        if held.state in FIRMWARE_REFUSALS:
            raise ApiError(409, FIRMWARE_REFUSALS[held.state])
        detail = {"from": held.installed, "to": held.available}
    tracker = s.firmware
    if not tracker.reserve(d.id):
        raise ApiError(
            409, "A firmware check or update of this device is still running: wait for it to finish"
        )
    try:
        await s.storage.audit(p.email, f"device.firmware_{action}", d.id, detail)
        updates = cast(Updates, conn.running)
        try:
            answer = await (updates.check(d) if action == "check" else updates.update(d))
        except RuntimeError as exc:
            raise ApiError(503, str(exc)) from exc
        req = tracker.record(d.id, action, answer)
    finally:
        tracker.release(d.id)
    return FirmwareRequestOut.model_validate(req.out())


@router.post(
    "/devices/{device_id}/firmware/check",
    response_model=FirmwareRequestOut,
    status_code=202,
    tags=["firmware"],
    description="Ask the device's transport whether a firmware update is available. Answers at "
    "once with the request, pending; `GET /firmware/requests` and the `firmware-request` event "
    "show how it ends. Refused with 409 while a check or update of the device is pending. "
    "Requires `features.firmware` and the admin role.",
)
async def check_firmware(
    device_id: str, p: Admin, s: Annotated[Any, Depends(svc)]
) -> FirmwareRequestOut:
    return await firmware_request(s, p, device_id, "check")


@router.post(
    "/devices/{device_id}/firmware/update",
    response_model=FirmwareRequestOut,
    status_code=202,
    tags=["firmware"],
    description="Ask the device's transport to install the available firmware update, which "
    "can take up to 100 minutes. Answers at once with the request, pending. Refused with 409 "
    "unless the device's status is `available`, and while a check or update of the device is "
    "pending. Requires `features.firmware` and the admin role.",
)
async def update_firmware(
    device_id: str, p: Admin, s: Annotated[Any, Depends(svc)]
) -> FirmwareRequestOut:
    return await firmware_request(s, p, device_id, "update")


@router.get(
    "/firmware/requests",
    response_model=list[FirmwareRequestOut],
    tags=["firmware"],
    description="Firmware checks and updates Sensable is tracking, pending and ended within the "
    "last hour, newest first, leaving out hidden and removed devices. Requires the admin role.",
)
async def list_firmware_requests(
    _: Admin, s: Annotated[Any, Depends(svc)]
) -> list[FirmwareRequestOut]:
    shown = {d.id for d in s.registry.visible()}
    return [
        FirmwareRequestOut.model_validate(r.out()) for r in s.firmware.list() if r.device in shown
    ]


# ---------------------------------------------------------------- alerts
@router.get(
    "/alerts",
    response_model=list[AlertOut],
    tags=["alerts"],
    description="Alerts currently pending or firing.",
)
async def active_alerts(_: Viewer, s: Annotated[Any, Depends(svc)]) -> list[AlertOut]:
    return [_alert_out(s, a) for a in s.alerts.active()]


def _alert_out(s: Any, listed: dict[str, Any]) -> AlertOut:
    """The alert, naming who acknowledged it only when more than one user can see alerts."""
    ack = listed["acknowledged"]
    if ack is not None and len(s.users) <= 1:
        ack = {**ack, "by": None}
    return AlertOut(**{**listed, "acknowledged": ack})


@router.get(
    "/alert-rules",
    response_model=list[AlertRuleOut],
    tags=["alerts"],
    description="The rules a user can mute (`push.muted_rules`): the built-in alerts that are "
    "on for the site or for any device, then the rules with a level on, each with its highest "
    "level as `severity`.",
)
async def alert_rules(_: Viewer, s: Annotated[Any, Depends(svc)]) -> list[AlertRuleOut]:
    return [
        AlertRuleOut(id=r.id, name=r.name, kind=r.kind, severity=r.severity)
        for r in s.alerts.listed_rules()
    ]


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
        prefs=PrefsIn(**merged_prefs(user.get("prefs"), s.site_settings.user_defaults)),
        vapid_public_key=s.notifier.public_key,
        push_subscriptions=[_sub_out(r) for r in subs],
    )


@router.put(
    "/me/preferences",
    response_model=PrefsIn,
    tags=["me"],
    description="Replace your preferences with the keys sent; a key left out takes the site's "
    "default. Returns all of them.",
)
async def put_prefs(
    body: PrefsIn, _: Viewer, request: Request, s: Annotated[Any, Depends(svc)]
) -> PrefsIn:
    own = body.model_dump(exclude_unset=True)
    await s.storage.set_prefs(request.state.user["id"], own)
    return PrefsIn(**merged_prefs(own, s.site_settings.user_defaults))


@router.patch(
    "/me/preferences",
    response_model=PrefsIn,
    tags=["me"],
    description="Change some of your preferences: only the keys sent, at any level, change. "
    "Returns all of them.",
)
async def patch_prefs(
    body: PrefsIn, _: Viewer, request: Request, s: Annotated[Any, Depends(svc)]
) -> PrefsIn:
    user = request.state.user
    own = patched_prefs(user.get("prefs"), body.model_dump(exclude_unset=True))
    prefs = PrefsIn(**merged_prefs(own, s.site_settings.user_defaults))
    await s.storage.set_prefs(user["id"], own)
    return prefs


@router.post(
    "/me/push-subscriptions", response_model=PushSubscriptionOut, status_code=201, tags=["me"]
)
async def add_sub(
    body: PushSubscriptionIn, _: Viewer, request: Request, s: Annotated[Any, Depends(svc)]
) -> PushSubscriptionOut:
    if not s.notifier.enabled:
        raise ApiError(409, "push is not configured on this server (no VAPID key)")
    endpoint = str(body.endpoint)
    if not push_service(endpoint):
        raise ApiError(422, "push endpoint is not a known browser push service")
    row = await s.storage.add_push_subscription(
        request.state.user["id"],
        endpoint,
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
            "title": f"{s.site_name}: test notification",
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
    description="Server-Sent Events: `state`, `availability`, `alert`, `alert-ack` when an "
    "alert is acknowledged or its acknowledgement withdrawn (refetch `/alerts`), `catalog` "
    "when the device list or a property override changes (refetch `/devices`), "
    "`transport` when a transport's connection or health changes (its `/site` `transports` "
    "entry), `pairing`, `command` when a tracked device command changes (the `/commands` "
    "item), `remote-setting` when a request to change a setting on a device changes (the "
    "request as `GET /devices/{id}/remote-settings` gives it), `maintenance` when a re-interview or reconfigure changes (the `/transports/zigbee2mqtt/maintenance` item "
    "without `error`), `firmware` when a device's firmware status changes (`{device, firmware}`, "
    "the status as `DeviceOut.firmware` gives it), `firmware-request` when a firmware check or "
    "update changes (the `/firmware/requests` item without `error`), `automation` when an output's status or pause changes or its rules are saved or "
    "deleted (refetch `GET /devices/{device}/automation`), and `site` when locations, device settings, panels, features, alert "
    "rules and settings or site settings change (refetch `/site`, `/devices`, `/panels` and "
    "`/me`). "
    "Clients refetch on reconnect.",
)
async def events(p: Viewer, request: Request, s: Annotated[Any, Depends(svc)]) -> StreamingResponse:
    def allowed() -> bool:
        """Whether the user is still in force; a stream ends once they are removed
        (docs/specs/users-in-zbui.md, Behavior 8)."""
        return bool(s.users.lan_only or s.users.roles_of(p.email))

    async def stream() -> AsyncIterator[bytes]:
        async with s.bus.subscribe() as q:
            yield b"retry: 5000\n\n"
            while not await request.is_disconnected():
                if s.bus.closed or not allowed():
                    return  # the color is demoting, or the user was removed
                get = asyncio.ensure_future(q.get())
                closing = asyncio.ensure_future(s.bus.wait_closed())
                try:
                    done, _ = await asyncio.wait(
                        {get, closing}, timeout=15, return_when=asyncio.FIRST_COMPLETED
                    )
                finally:
                    for t in (get, closing):
                        if not t.done():
                            t.cancel()
                if closing in done or s.bus.closed:
                    return  # a demotion ended the stream at once, not on the next keepalive
                if get not in done:
                    if not allowed():
                        return
                    yield b": keepalive\n\n"
                    continue
                if not allowed():
                    return
                msg = get.result()
                data = json.dumps(msg["data"], default=str)
                yield f"event: {msg['event']}\ndata: {data}\n\n".encode()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
