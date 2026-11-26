# SPDX-License-Identifier: Apache-2.0
"""zbui: self-hosted Zigbee2MQTT monitoring, alerting and PWA dashboard."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("zbui")
except PackageNotFoundError:  # running from a source tree
    __version__ = "0.0.0+local"
