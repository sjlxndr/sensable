# Spec: changing device controls on conditions

Status: draft.

## Requirements as stated by the owner

* "enable conditional changes to the controls. Example: Lower thermometer goes below 55, heater
  plug turns on. Upper thermometer goes over 65, heater plug turns off. There would have to be
  some kind of contention resolver" (2026-12-06).
* "when someone switches a rule-controlled device by hand, the pause will be overruled if any
  control commands are sent to the device from the app" (2026-12-06).

## Audience

The owner, who decided the questions below; whoever builds it; the gate reviewer.

Conflicts among the stated constraints, and how this spec settles each:

* Rules act while their condition holds (decision 1), so a rule that holds would undo any
  change at once. Decision 2 pauses rules after a hand switch; decision 4 makes an app command
  end that pause, so while a rule holds, an app command is undone at the next evaluation. The
  device page says so where the control sits.
* A quiet sensor sends the plug to its fallback (decision 3) while another rule may still hold.
  The fallback wins: a plug with any rule on a quiet sensor is at its fallback.
* A pause (decision 2) and the fallback (decision 3) can both apply. The pause wins: nothing is
  sent while paused.
* The owner's example is in °F; readings are stored in the sensor's own unit (°C for these
  thermometers). A rule's value is stored in the sensor property's unit, and the device page
  shows and takes it in the viewer's temperature unit, as charts and cards do.

## Decisions

1. Rules act while their condition holds, not once when it becomes true (owner, 2026-12-06).
   Each controlled plug names which state wins when its rules disagree; when no rule holds,
   the plug stays as it is. Rejected: firing once on crossing with the latest winning (can
   leave a heater off while it is cold); an admin-ordered priority per plug (the same result
   for an on/off plug, with more interface).
2. A hand switch pauses that plug's rules for a time, an hour by default, then they resume
   (owner, 2026-12-06). The device page shows the pause and its end, with a Resume button. A
   change zbui did not make (the plug's own button, the Zigbee2MQTT frontend) is a hand switch.
   Rejected: rules always winning (no way to override); pausing until someone resumes (easy to
   forget, leaving the heater unmanaged).
3. When any of a plug's rules reads a sensor that has gone quiet (stale or offline, as the
   alerts define them), the plug goes to a fallback state chosen per plug, until the sensor
   reports again (owner, 2026-12-06). Rejected: leaving the plug as it is (it can sit in the
   wrong state); acting on the last reading (stale data with no limit).
4. A command sent from the app ends a pause and starts none: only a hand switch pauses, and the
   rules resume at once (owner, 2026-12-06). Rejected: an app command starting its own pause.

## Terms

* An **output** is a writable `binary` property of a device, such as a plug's `state`, that has
  rules. Its two values are **on** (the property's `value_on`) and **off** (`value_off`).
* A **rule** belongs to one output: a **sensor** device and one of its `numeric` properties
  (derived ones included, such as dew point), `below` or `above`, a **value** in that
  property's unit, a **hold** from 0 to 24 hours, and the output value it asks for, on or off.
* A sensor is **quiet** while Zigbee2MQTT reports it offline, or while it has sent no report
  within its stale-after time (`DeviceSettings.of(dev).stale_after`, else the site's
  `stale_after_default`), the same tests the `offline` and `stale` alerts use. A sensor with
  neither time set is quiet only while offline. A republished state does not count as a
  report ([republished-state.md](republished-state.md)).

## Behavior

### Evaluation

1. A rule **holds** when its sensor is not quiet, its latest reading of the property is
   strictly past the value, and every reading since the first one past it has been past it
   for at least the hold. A reading not past the value resets the hold.
2. Each output's **wanted** value, in this order:
   1. none while device control is off (`features.control`), or while the output is paused;
   2. the output's **fallback** while any of its rules reads a quiet sensor;
   3. the value its holding rules ask for, when they agree;
   4. the output's **winner** value, when they disagree;
   5. none when no rule holds: the output stays as it is.
3. When the wanted value is not none, differs from the output's last reported value, the output
   device is not quiet, and zbui has no command pending for that property, zbui sends it as
   the command route does: `Ingest.publish_set`, tracked by `CommandTracker` and resent as any
   command is. It is audited first as `automation.set`, actor `zbui`, target the output
   device, detail `{"property", "value", "reason"}`, where `reason` is the rule's id,
   `"fallback"` or `"winner"`.
4. Outputs are evaluated on every real report from a sensor any rule reads or from an output
   device, on every availability change of either, on every alert-engine tick (30 s), and at
   once after an output's rules or settings change, after a resume and at startup.

### Pause

5. A **hand switch** is a real report from the output device carrying the output's property
   with a value different from its previous reported value, that applies no command zbui sent
   (`CommandTracker`), and is not the device's first report after being quiet (a plug coming
   back from a power cut reports its power-on state; that is not a person).
6. A hand switch pauses the output: `paused_until` becomes now plus its **pause length**
   (default 1 hour, 1 minute to 24 hours), replacing any pause it had. It is audited as
   `automation.pause`, actor `zbui`, detail `{"property", "value", "until"}`.
7. A command sent through `POST /api/v1/devices/{id}/commands` for an output's property ends
   its pause, audited as `automation.resume` by the operator who sent it, and starts none.
   The command is sent as today; a rule that holds may undo it at the next evaluation.
8. `POST /api/v1/devices/{id}/automation/{property}/resume` (operator) ends the pause, audited
   as `automation.resume`. Ending a pause that has none is a no-op answering 204.
9. A pause ends by itself at `paused_until`, evaluated at the next tick. Pauses are stored and
   survive a restart.

### Managing rules

10. `GET /api/v1/devices/{id}/automation` (viewer) lists the device's outputs: for each, its
    property, winner, fallback, pause length, `paused_until`, its rules with their ids, and
    its **status**: the wanted value and why (`rule` and the rule's id, `fallback` and the
    quiet sensor, `winner`, `idle` when no rule holds, `paused`, `control off`).
11. `PUT /api/v1/devices/{id}/automation/{property}` (admin) replaces the output's settings and
    rules in one request: `{"winner", "fallback", "pause_for", "rules": [{"sensor",
    "property", "op", "value", "hold", "set"}]}`, values `on`/`off`, `op` `below`/`above`,
    durations in seconds. Rules get new ids on every save. Audited as `automation.update` with
    the body as detail. It answers the output as `GET` shows it, and evaluates the output.
12. `DELETE /api/v1/devices/{id}/automation/{property}` (admin) removes the output and its
    rules, audited as `automation.delete`. The device keeps whatever value it has.
13. Rules are stored whether or not device control is on, and keyed by device id, so a rename
    keeps them. A device removed from Zigbee2MQTT's list keeps its rules; as a sensor it is
    quiet (its availability stops), and as an output nothing is sent to it.

### Device page

14. A device with a writable binary property shows a **Rules** section to everyone while
    device control is on, or while it has rules. For each output it shows the status in a
    sentence ("On: Thermometer Lower below 55 °F since 4:02 pm", "Paused until 5:30 pm",
    "At its fallback, on: Thermometer Lower is quiet", "No rule holds", "Device control is
    off"), and each rule in a sentence.
15. Operators and admins see **Resume** while the output is paused.
16. Admins edit an output's rules in a form: winner, fallback, pause length, and a list of rules
    with add and remove, each with a sensor (devices with a numeric property, by label), a
    property, below or above, a value in the viewer's unit, a hold, and on or off. Save sends
    the `PUT`; Remove all sends the `DELETE`.
17. Next to an output's control, the page says "Rules control this; a change here lasts only
    while no rule holds."

## Storage

Migration `0017_automations`:

* `automation_outputs`: `device_id`, `property` (primary key together), `winner`, `fallback`,
  `pause_for` (seconds), `paused_until` (nullable).
* `automation_rules`: `id`, `device_id` and `property` of the output (foreign key, cascade),
  `position`, `sensor_id`, `sensor_property`, `op`, `value`, `hold` (seconds), `set`.

Hold progress lives in memory and starts over at startup, from the first reading after it.

## Scope

### In scope

Acceptance criteria. Backend tests are in a new `app/tests/test_automations.py`, which joins
the TimescaleDB list in `.github/local-suite` and AGENTS.md; web tests sit beside their
component.

1. Evaluation: each step of Behavior 2 has a test that drives readings through `Ingest` and
   asserts what is published on `<name>/set`: agreement, disagreement resolved by the winner,
   no rule holding sends nothing, a quiet sensor (offline, and stale past its time) sends the
   fallback even while another rule holds, control off sends nothing.
2. Hold: a rule with a hold sends nothing until readings stay past the value for the hold
   (driven with the tick's `now`), and a reading not past it resets the hold.
3. No resend storm: an output already at the wanted value is sent nothing; a pending command is
   not doubled; the output device quiet is sent nothing.
4. Pause: a report changing the output's value that applies no zbui command pauses it for its
   pause length and nothing is sent until it ends; the first report after the output was quiet
   does not pause it; a report applying an automation command does not pause it.
5. App command: a command through the command route ends the pause, audits
   `automation.resume`, and does not pause; with a rule holding the other way, the next
   evaluation sends the rule's value.
6. Resume route and the pause's own end both resume evaluation; a pause survives an app
   restart (the `settings` fixture's database kept between two apps).
7. API: `GET`, `PUT`, `DELETE` and resume answer as Behavior 10 to 12 say, and each write is
   audited as named.
8. Every refusal in the threat model, each its own test.
9. The Rules section in `web/src/components/` has vitest tests for: each status sentence,
   rules in sentences with the value converted to °F for a viewer who wants it and sent back
   in °C, Resume shown to operators and admins only while paused, the form shown to admins
   only, and the note beside the control.
10. `tests/e2e/test_e2e.py`: an admin adds a rule on the simulator's plug from a simulated
    thermometer; `sim set` drives the temperature past the value; the plug's state on the
    device page changes. `sim switch` on the plug shows the pause; Resume ends it. The
    simulator gains the `switch` control action: flip the device's `state` and publish it, as
    its own button would, with tests beside the simulator's other actions.
11. Docs: ADR-0027 records the model; architecture.md gets a section and a decision row (D21);
    `docs/api/openapi.json` is regenerated; CHANGELOG has a line under *Unreleased*.

### Out of scope

* Conditions combining readings (and, or), time of day and schedules.
* Outputs other than on/off: brightness, setpoints, enums.
* Actions other than setting an output, such as a notification when a rule acts.
* Rules in `config/zbui.yaml`: rules live in the database only.
* Acting while zbui is down. The heater's own thermostat is the backstop.

### Deferred

* A push notification when a rule switches an output, or when an output goes to its fallback.
* Shading periods under rule control on charts.

## Threat model

What crosses the boundary: requests from signed-in people other than the owner, who may hold
the viewer, operator or admin role, and device reports, which drive a heater.

Refused, each an acceptance criterion with its own test:

* `PUT` and `DELETE` from a viewer or operator: 403. Resume from a viewer: 403.
* Any write without the `X-Requested-With` header: 403, as every write.
* A `PUT` whose property is not a writable binary property of the device: 422.
* A rule whose sensor is not a known device, or whose property is not numeric on it: 422.
* A value that is not a finite number; a hold outside 0 to 86 400 s; a pause length outside
  60 to 86 400 s; `winner`, `fallback` or `set` not `on` or `off`; `op` not `below` or
  `above`: 422.
* More than 20 rules on one output: 422.
* An unknown device: 404.

A device's reports are trusted as they are for alerts: a faulty or tampered sensor can switch
the output, bounded by the heater's own thermostat. Protecting against that is out of scope.
The repository's CI (`.github/local-suite`) already runs dependency scanning (`pip-audit`, `npm
audit`) and secret scanning (gitleaks).

## Assumptions

* Only on/off outputs, which is what a per-plug winner implies.
* One threshold per rule, with a hold but no clear bound: when a rule stops holding the output
  stays as it is, so there is nothing to flap.
* Rules are managed in the app by admins; they act only while device control is on.
* The evaluator is its own module, `app/src/zbui/automations.py`, fed by `Ingest` beside the
  alert engine, and ticked by the alert engine's loop rather than a loop of its own.
* Quiet uses the alerts' definitions whether or not the `stale` and `offline` alerts are on for
  the sensor.
* A hand switch is recognized from reports; zbui cannot tell the plug's button from the
  Zigbee2MQTT frontend, and treats both alike.
* The rule's value is stored in the sensor property's unit; the web converts as it does for
  cards.
* `automation.set` is audited before the publish, as `device.command` is, so a command that
  cannot be audited is not sent.
