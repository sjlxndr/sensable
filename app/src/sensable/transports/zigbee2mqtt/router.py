# SPDX-License-Identifier: Apache-2.0
"""Zigbee2MQTT's own routes, under ``/api/v1/transports/zigbee2mqtt/``: permit join
(ADR-0015), and re-interview and reconfigure (ADR-0022, docs/specs/maintenance-tracking.md)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from ...api.deps import Admin, svc
from ...api.problems import ApiError
from ...api.routes import get_device, require_pairing
from ...auth import Principal
from ...transports import TransportError
from .bridge import KIND, Zigbee2MQTT
from .catalog import ieee_of

router = APIRouter()


class PermitJoinIn(BaseModel):
    time: int = Field(ge=1, le=254, description="Seconds to keep joining open.")
    device: str | None = Field(
        None, description="Id or friendly name of a router to join through; default: any."
    )


class PermitJoinOut(BaseModel):
    time: int
    device: str | None = Field(description="Id of the router joining is open through.")


class MaintenanceRequestOut(BaseModel):
    """A re-interview or reconfigure Sensable sent (docs/specs/maintenance-tracking.md)."""

    id: str = Field(description="A random UUID.")
    device: str
    action: Literal["interview", "configure"]
    status: Literal["pending", "ok", "error", "unknown"] = Field(
        description="`unknown` when Zigbee2MQTT did not answer within the limit."
    )
    created: datetime
    deadline: datetime | None = Field(
        description="When Sensable stops waiting for the answer, while pending; otherwise null."
    )
    ended: datetime | None
    error: str | None = Field(description="Zigbee2MQTT's error text for an `error`.")


def running(s: Any) -> Zigbee2MQTT:
    z: Zigbee2MQTT = s.transports.running(KIND)
    return z


async def call(z: Zigbee2MQTT, *args: Any) -> None:
    try:
        await z.call(*args)
    except TransportError as exc:
        raise ApiError(exc.status, exc.detail) from exc


@router.post(
    "/permit-join",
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
        if (
            d is None
            or d.transport != KIND
            or not d.in_catalog
            or d.info is None
            or d.info.type != "Router"
        ):
            raise ApiError(422, f"{body.device!r} is not a router in the device list")
        payload["device"] = d.friendly_name
        router_id = d.id
    await call(
        running(s),
        p.email,
        "bridge.permit_join",
        router_id,
        "permit_join",
        payload,
        {"time": body.time},
    )
    return PermitJoinOut(time=body.time, device=router_id)


@router.delete(
    "/permit-join",
    status_code=204,
    tags=["pairing"],
    description="Close permit join now. Requires `features.pairing` and the admin role.",
)
async def close_permit_join(p: Admin, s: Annotated[Any, Depends(svc)]) -> Response:
    require_pairing(s)
    await call(
        running(s), p.email, "bridge.permit_join", None, "permit_join", {"time": 0}, {"time": 0}
    )
    return Response(status_code=204)


async def maintain(
    s: Any, p: Principal, device_id: str, what: Literal["interview", "configure"]
) -> MaintenanceRequestOut:
    """Send `device/<what>` for the device and track it until Zigbee2MQTT answers."""
    d = get_device(s, device_id)
    if d.transport != KIND:
        raise ApiError(404, "device not found")
    if not d.in_catalog:
        raise ApiError(409, "the device is not in Zigbee2MQTT's device list")
    z = running(s)
    tracker = z.maintenance
    if not tracker.reserve(d.id):
        raise ApiError(
            409,
            "Zigbee2MQTT is still working on a re-interview or reconfigure of this device: wait "
            "for it to finish.",
        )
    try:
        await s.storage.audit(p.email, f"device.{what}", d.id, {})
        try:
            answer = await z.bridge_send(f"device/{what}", {"id": ieee_of(d.id)})
        except RuntimeError as exc:
            raise ApiError(503, str(exc)) from exc
        req = tracker.record(d.id, what, answer)
    finally:
        tracker.release(d.id)
    return MaintenanceRequestOut.model_validate(req.out())


@router.post(
    "/devices/{device_id}/interview",
    status_code=202,
    response_model=MaintenanceRequestOut,
    tags=["devices"],
    description="Ask Zigbee2MQTT to interview the device again, as when it joined. Answers at "
    "once with the request, pending; `GET /transports/zigbee2mqtt/maintenance` and the "
    "`maintenance` event show how it ends. Refused with 409 while a re-interview or reconfigure "
    "of the device is pending. Requires the admin role.",
)
async def interview_device(
    device_id: str, p: Admin, s: Annotated[Any, Depends(svc)]
) -> MaintenanceRequestOut:
    return await maintain(s, p, device_id, "interview")


@router.post(
    "/devices/{device_id}/configure",
    status_code=202,
    response_model=MaintenanceRequestOut,
    tags=["devices"],
    description="Ask Zigbee2MQTT to configure the device again: its reporting and bindings, as "
    "when it joined. Answers at once with the request, pending, like the interview. Requires "
    "the admin role.",
)
async def configure_device(
    device_id: str, p: Admin, s: Annotated[Any, Depends(svc)]
) -> MaintenanceRequestOut:
    return await maintain(s, p, device_id, "configure")


@router.get(
    "/maintenance",
    response_model=list[MaintenanceRequestOut],
    tags=["devices"],
    description="Re-interviews and reconfigures Sensable is tracking, pending and recently ended, "
    "newest first. Leaves out devices that are hidden or no longer in Zigbee2MQTT. Requires the "
    "admin role.",
)
async def list_maintenance(
    _: Admin, s: Annotated[Any, Depends(svc)]
) -> list[MaintenanceRequestOut]:
    shown = {d.id for d in s.registry.visible()}
    return [
        MaintenanceRequestOut.model_validate(r.out())
        for r in running(s).maintenance.list()
        if r.device in shown
    ]
