# SPDX-License-Identifier: Apache-2.0
"""Development simulator that publishes Zigbee2MQTT-shaped MQTT traffic.

Topics and payloads follow Zigbee2MQTT 2.x exactly, so the app behaves the same against
real hardware. Device definitions (``models.json``) are copied from zigbee-herdsman-converters.

Configure with environment variables:

  SENSABLE_SIM_DEVICES   comma list of name:MODEL[:profile], profile = indoor | outdoor
                  default: greenhouse_th:SNZB-02WD:indoor,outdoor_th:SNZB-02WD:outdoor,
                           greenhouse_plug:3RSP02028BZ
  SENSABLE_SIM_SPEED     simulated-time multiplier for the daily temperature cycle (default 1)
  SENSABLE_SIM_TICK      seconds between simulation steps (default 5)
  MQTT_HOST/MQTT_PORT/MQTT_USERNAME/MQTT_PASSWORD_FILE, MQTT_BASE_TOPIC (zigbee2mqtt)

Fault injection: publish to ``sensable-sim/control`` (see ``sensable_sim ctl --help``).
"""

__version__ = "0.1.0"
