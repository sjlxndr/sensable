# Spec: changing device controls on conditions

Status: draft (requirements being gathered).

## Requirements as stated by the owner

* "enable conditional changes to the controls. Example: Lower thermometer goes below 55, heater
  plug turns on. Upper thermometer goes over 65, heater plug turns off. There would have to be
  some kind of contention resolver" (2026-12-06).
* "when someone switches a rule-controlled device by hand, the pause will be overruled if any
  control commands are sent to the device from the app" (2026-12-06).

## Audience

The owner, who decides the open questions below, then whoever builds it and the gate reviewer.

## Decisions

1. Rules act while their condition holds, not once when it becomes true (owner, 2026-12-06).
   Each controlled plug names which state wins when its rules disagree; when no rule holds,
   the plug stays as it is. Rejected: firing once on crossing with the latest winning (can
   leave a heater off while it is cold); an admin-ordered priority per plug (the same result
   for an on/off plug, with more interface).

2. A manual change pauses that plug's rules for a time, an hour by default, then they resume
   (owner, 2026-12-06). The device page shows the pause and its end, with a Resume button. A
   change zbui did not make (the plug's own button, the Zigbee2MQTT frontend) counts as manual.
   Rejected: rules always winning (no way to override); pausing until someone resumes (easy to
   forget, leaving the heater unmanaged).

3. When any of a plug's rules reads a sensor that has gone quiet (stale or offline, as the
   alerts define them), the rules on that sensor stop counting and the plug goes to a fallback
   state chosen per plug, until the sensor reports again (owner, 2026-12-06). Rejected: leaving
   the plug as it is (it can sit in the wrong state); acting on the last reading (stale data
   with no limit).
