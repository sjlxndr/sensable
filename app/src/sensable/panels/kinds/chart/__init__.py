# SPDX-License-Identifier: Apache-2.0
"""The chart panel kind: lines on one time axis, shaded by designations' running periods
(docs/specs/chart-panel.md)."""

from sensable.panels.kind import PanelKind

from .models import ChartSettings, ChartSettingsIn, ChartSettingsOut
from .route import router
from .settings import copy, out, refs, resolve, write

KIND = PanelKind(
    kind="chart",
    Settings=ChartSettings,
    SettingsIn=ChartSettingsIn,
    SettingsOut=ChartSettingsOut,
    resolve=resolve,
    out=out,
    write=write,
    copy=copy,
    refs=refs,
    router=router,
)
