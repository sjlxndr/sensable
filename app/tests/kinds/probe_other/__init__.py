# SPDX-License-Identifier: Apache-2.0
"""A second panel kind, holding a note and no device, with no route of its own."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from sensable.config import _Strict
from sensable.panels.kind import Copied, PanelKind


class ProbeOtherSettings(_Strict):
    note: str


class ProbeOtherSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str


class ProbeOtherSettingsOut(BaseModel):
    note: str


@dataclass(frozen=True)
class View:
    note: str
    available: bool = True


KIND = PanelKind(
    kind="probe_other",
    Settings=ProbeOtherSettings,
    SettingsIn=ProbeOtherSettingsIn,
    SettingsOut=ProbeOtherSettingsOut,
    resolve=lambda ctx, s: View(s.note),
    out=lambda ctx, v, admin: ProbeOtherSettingsOut(note=v.note),
    write=lambda ctx, s, old: ProbeOtherSettings(note=s.note),
    copy=lambda ctx, s, at: Copied(s),
    refs=lambda s: [],
)
