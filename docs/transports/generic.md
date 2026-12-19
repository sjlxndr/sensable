# Generic devices over MQTT

The generic transport takes readings from any device that can publish JSON over MQTT: ESPHome and
Tasmota firmware, or a gateway you write yourself. The device publishes in the small schema
below, on Sensable's own Mosquitto broker, and Sensable lists it, stores its readings, alerts on
them and, with device control on, sends it commands and settings.

**Who this is for:** the owner of a Sensable install who has a device on the home network to
connect. It covers turning the transport on, letting devices reach the broker, and what each
device must publish. The design and its reasons are in the spec
([transports.md](../specs/transports.md), "The generic JSON schema") and
[ADR-0036](../adr/0036-mqtt-on-the-network-for-generic-gateways.md).

**What it trades off:** devices on your network need the broker reachable from the network, and
the broker's port is plain MQTT, so the password crosses the network unencrypted. Every generic
device signs in as the same user, `generic`, so anyone with that password can publish readings
for any generic device. Keep the port on a network you trust; a TLS listener is planned
([#359](https://github.com/sjlxndr/sensable/issues/359)). Never forward it from your router. Bind
it to this host's address on that network rather than `0.0.0.0`, which publishes it on every
address the host has: a port Docker publishes is opened by Docker itself, so a host firewall such
as ufw may not stand in front of it.

## Turn it on

1. In `.env`, add `generic` to the transports, and load the overlay that publishes the broker on
   your network, on this host's LAN address:

   ```bash
   SENSABLE_TRANSPORTS=zigbee2mqtt,generic
   COMPOSE_FILE=compose.yaml:compose.generic-lan.yaml
   SENSABLE_GENERIC_MQTT_BIND=192.168.1.10
   # SENSABLE_GENERIC_MQTT_PORT=1883
   ```

   With `SENSABLE_TLS=proxy`, list both overlays:
   `COMPOSE_FILE=compose.yaml:compose.proxy.yaml:compose.generic-lan.yaml`. Without Zigbee, leave
   `zigbee2mqtt` out of `SENSABLE_TRANSPORTS`.
2. Run `./sensable up`. Setup creates the Mosquitto user `generic` and writes its password to
   `secrets/mqtt_generic.txt` (readable by you only), then starts the stack.
3. Give your devices the broker's address (`SENSABLE_GENERIC_MQTT_BIND` and the port), the user
   `generic` and that password.

Setup refuses `compose.generic-lan.yaml` while `generic` is missing from `SENSABLE_TRANSPORTS`,
and Compose refuses it while `SENSABLE_GENERIC_MQTT_BIND` is unset. Two more keys are optional:
`SENSABLE_GENERIC_BASE_TOPIC` (default `sensable`), the topic every device publishes under, and
`SENSABLE_GENERIC_MAX_DEVICES` (default 500), the most devices Sensable creates from it.

Without the overlay the broker stays on the stack's internal network: only a gateway running as
a container on that network could reach it.

## The schema

Each device picks an ID: 1 to 48 characters from `A-Z`, `a-z`, `0-9`, `_` and `-`, such as
`shed`. Sensable knows it as `generic:shed`. With the default base topic `sensable`:

| Topic | Who publishes | Payload |
|---|---|---|
| `sensable/<id>/state` | the device | A JSON object of property to value: `{"temperature": 21.4, "humidity": 55}` |
| `sensable/<id>/availability` | the device | `online` or `offline`, plain text, lower case |
| `sensable/<id>/meta` | the device, retained | Optional: the device's name and what its properties are |
| `sensable/<id>/set` | Sensable | A JSON object with the one property to change: `{"interval": 120}` |

A message may be at most 64 KiB; a longer one is dropped and counted, so a meta describing many
properties with long `values` lists has to stay under that.

The broker lets the `generic` user publish only the first three and read only the last. Anything
else it publishes, such as Tasmota's own `tele/...` topics, the broker drops without telling the
device.

### State

A property name is 1 to 64 characters with no control characters. A value is a number, a string,
`true`, `false` or `null`; any other key or value is dropped and the rest of the message is read.
A device holds at most 64 properties: once Sensable holds 64 for it, new keys are dropped. When a
meta gives `temperature` in °C and `humidity` in %, Sensable adds the dew point and absolute
humidity it works out from them; they count among the 64 but are added after the reported values,
so such a device can end up holding 66.

Without a meta, Sensable works out each property's type from its values, and an admin can correct
it under the device's properties.

### Availability

`online` and `offline` mark the device up or down; anything else is ignored. Publish `online`
retained when the device connects, and set the device's MQTT last will to a retained `offline` on
the same topic, so the broker announces it when the device drops off.

### Meta

```json
{
  "name": "Shed sensor",
  "model": "ESP32-C3 + SHT41",
  "vendor": "DIY",
  "power_source": "battery",
  "properties": [
    {"property": "temperature", "type": "numeric", "unit": "°C"},
    {"property": "interval", "type": "numeric", "unit": "s", "category": "config",
     "settable": true, "value_min": 10, "value_max": 3600}
  ]
}
```

Every field is optional:

- `name`: 1 to 60 characters. Without one, the device is named by its ID. A name another device
  already has is allowed; Sensable then treats it as shared and it refers to neither.
- `model`, `vendor`: 1 to 64 characters each.
- `power_source`: `battery` or `mains`.
- `delayed_writes`: only `false` for now; `true` makes the meta invalid until Sensable supports
  devices that read their settings late.
- `properties`: at most 64 entries, each naming a different property. Each needs `property` and
  `type` (`numeric`, `binary`, `enum` or `text`), and takes any of the fields an admin's override
  takes: `label`, `unit`, `category` (`config` or `diagnostic`), `value_min`, `value_max`,
  `value_step`, `value_on`, `value_off`, `values` and `settable`. A `binary` needs `value_on` and
  `value_off`, an `enum` needs `values`, and `value_min` may not be above `value_max`. Only an
  entry with `"settable": true` can be changed from Sensable.

A field set to `null` counts as left out, except `property`, `type` and `settable`, which may not
be `null`. Any key not listed here makes the meta invalid.

**An invalid meta is ignored.** The app's log names its topic, and the device keeps its last good
description. **An empty meta clears the description**: the device's properties go back to what
Sensable works out from its values, and its name back to its ID. That is also how MQTT removes a
retained message, for example from a machine with the Mosquitto clients installed:

```bash
mosquitto_pub -h 192.168.1.10 -p 1883 -u generic -P "$(cat secrets/mqtt_generic.txt)" \
  -t sensable/shed/meta -r -n
```

Sensable sees an empty meta only while it is connected, so send it with the stack running.

### Retained state

The broker hands every retained message to Sensable again each time Sensable connects. A retained
`state` that holds nothing new, every value as Sensable already holds it, is not stored again; one
that holds a change, such as a reading published while Sensable was down, is stored as a report.
Values are compared as JSON text, so `1` and `1.0` count as different. A state sent without the
retain flag is always a report.

### Commands and settings

With **Device control** on (Admin > Features), Sensable sends a change to a settable property as
`{"<property>": <value>}` on `sensable/<id>/set`. It counts the change as made once the device's
next `state` carries the new value, so publish a `state` with it after applying the change.

## ESPHome

ESPHome's own MQTT topics are not this schema, so turn them off and publish the schema yourself.
With `topic_prefix: null`, ESPHome publishes and subscribes to nothing it is not told to:

```yaml
mqtt:
  broker: 192.168.1.10
  port: 1883
  username: generic
  password: !secret sensable_mqtt_password
  topic_prefix: null
  log_topic: null
  discovery: false
  birth_message:
    topic: sensable/shed/availability
    payload: online
    retain: true
  will_message:
    topic: sensable/shed/availability
    payload: offline
    retain: true
  on_connect:
    - mqtt.publish:
        topic: sensable/shed/meta
        retain: true
        payload: >-
          {"name":"Shed sensor","model":"ESP32-C3 + SHT41","properties":[
          {"property":"temperature","type":"numeric","unit":"°C"},
          {"property":"humidity","type":"numeric","unit":"%"}]}

sensor:
  - platform: sht4x
    temperature:
      id: shed_temperature
      on_value:
        - mqtt.publish_json:
            topic: sensable/shed/state
            payload: root["temperature"] = x;
    humidity:
      id: shed_humidity
      on_value:
        - mqtt.publish_json:
            topic: sensable/shed/state
            payload: root["humidity"] = x;
```

Each message may carry one property or several. To take a setting from Sensable, read
`sensable/shed/set` with `on_json_message` under `mqtt:`, apply the value, then publish a `state`
carrying it. Here the setting is a number held in a global, for the rest of the configuration to
use:

```yaml
globals:
  - id: report_interval
    type: int
    restore_value: true
    initial_value: "60"

mqtt:
  # ... as above, plus:
  on_json_message:
    topic: sensable/shed/set
    then:
      - lambda: |-
          if (x.containsKey("interval")) id(report_interval) = x["interval"].as<int>();
      - mqtt.publish_json:
          topic: sensable/shed/state
          payload: root["interval"] = id(report_interval);
```

## Tasmota

Point Tasmota at the broker from its console (each command restarts the device):

```text
MqttHost 192.168.1.10
MqttPort 1883
MqttUser generic
MqttPassword <the contents of secrets/mqtt_generic.txt>
```

Tasmota publishes its readings on its own topics, which the broker drops for the `generic` user,
so a rule republishes them in the schema. With an AM2301 sensor and the device ID `porch`:

```text
Rule1 ON Mqtt#Connected DO Backlog Publish2 sensable/porch/availability online; Publish2 sensable/porch/meta {"name":"Porch","properties":[{"property":"temperature","type":"numeric","unit":"°C"}]} ENDON ON Tele-AM2301#Temperature DO Publish sensable/porch/state {"temperature":%value%} ENDON
Rule1 1
```

`Publish2` publishes retained. The trigger fires each `TelePeriod` (300 seconds by default); the
sensor's name in the trigger is the one in Tasmota's `tele/<topic>/SENSOR` message. Tasmota sends
its own last will on its own topic, so Sensable gets no `offline` from it. Tasmota limits how long
a rule set may be, so keep a Tasmota meta short.

## A gateway of your own

Any program with an MQTT client works the same way: connect as `generic`, publish `online`
retained on `<id>/availability` for each device, a retained `meta` for each device you want
described, and a `state` object for each reading. A gateway bridging many devices publishes for
each under its own ID; one connection serves them all. Set the connection's last will to the
`offline` of the one device it is, or leave it out for a gateway of many.

## Trying it without hardware

With `COMPOSE_PROFILES=dev` and `generic` in `SENSABLE_TRANSPORTS`, the simulator publishes three
generic devices: `shed` with a meta, `cellar` with none, and `tank` with a settable `interval`
that answers a `set` with a `state` carrying the new value. No overlay is needed: the simulator
runs on the stack's internal network.
