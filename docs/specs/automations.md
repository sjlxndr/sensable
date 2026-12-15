# Spec: changing device controls on conditions

Status: implemented (PR #192).

Amended by [scheduled-events.md](scheduled-events.md): an output takes scheduled events beside its
rules, and Behavior 3's one try per report becomes a back-off (#193). The PR that implements it
lists the passages here it edited.

## Requirements as stated by the owner

* "enable conditional changes to the controls. Example: Lower thermometer goes below 55, heater
  plug turns on. Upper thermometer goes over 65, heater plug turns off. There would have to be
  some kind of contention resolver" (2026-12-06).
* "when someone switches a rule-controlled device by hand, the pause will be overruled if any
  control commands are sent to the device from the app" (2026-12-06).
* "If there's a state change without our having sent a state change command, that's a manual
  action" (2026-12-06), with the two exceptions in decision 5 kept.
* "this is meant to be a general purpose framework for monitoring and managing zigbee
  infrastructure, regardless of my specific use case" (2026-12-06), on whether a plug's
  metering-only mode should be offered as an output. It is: any property the Terms allow is an
  output, and none is left out for seeming unlikely at one site.
* "rename it as automation rules" (2026-12-06): the device page's and a location page's section
  is **Automation rules**, since the alert settings already have a **Rules** heading.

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
5. Any change in the output's reported state that no zbui command asked for is a hand switch,
   whatever made it, except the first report after the device was quiet and the first after
   zbui starts (owner, 2026-12-06). Rejected: no exceptions, which would pause the heater's
   rules for the pause length after every power cut, when the plug returns in its power-on
   state, and after every restart.

## Terms

* An **output** is a property of a device that has rules (or events,
  [scheduled-events.md](scheduled-events.md)). It must be a writable `binary` property with both
  `value_on` and `value_off`, and not a setting on the device (`RemoteSettings.is_setting`), so it
  is one the command route would send. Its two values are **on** (`value_on`) and **off**
  (`value_off`).
* A **rule** belongs to one output: a **sensor** device and one of its `numeric` properties
  (derived ones included, such as dew point, and the output device's own, such as a plug's
  `power`), `below` or `above`, a **value** in that property's unit, a **hold** from 0 to 24
  hours, and the output value it asks for, on or off. Rules are ordered by their position.
* A device is **quiet** while it is removed from Zigbee2MQTT's list (`Device.removed`), while
  Zigbee2MQTT reports it offline, while its last report (`Device.last_seen`) is older than its
  stale-after time (`DeviceSettings.of(dev).stale_after`, else the site's
  `stale_after_default`), and from any of those until its next real report. Each is computed
  from the device at the moment it is asked, not from a tick. Availability coming back is not
  enough: a rule acts only on a reading taken since. A device with neither stale-after time is
  never stale. A republished state is not a real report
  ([republished-state.md](republished-state.md)). The engine keeps a per-device **awaiting
  report** flag, in memory, for the "until its next real report" part: set whenever the device
  is found removed, offline or stale, and cleared by its next real report.
* The awaiting flag starts clear at startup: a device whose stored last report is within its
  stale-after time counts as not quiet, and its stored reading is its latest one. Separately,
  each output device starts with a **baseline** flag, cleared by its first real report, which
  only stops that report from counting as a hand switch, so a change made while zbui was down
  sets a baseline. The baseline flag does not make the device quiet.

## Behavior

### Evaluation

1. A rule **holds** when its sensor is not quiet, its latest reading of the property is
   strictly past the value, and every reading since the first one past it has been past it
   for at least the hold. A reading not past the value, the sensor going quiet, a save of the
   output's rules and a restart each reset the hold, which starts again from the next reading
   past the value.
2. Each output's **wanted** value, in this order:
   1. none while device control is off (`features.control`), or while the output is paused;
   2. the output's **fallback** while any of its rules reads a quiet sensor;
   3. the value its holding rules ask for, when they agree;
   4. the output's **winner** value, when they disagree;
   5. none when no rule holds: the output stays as it is (amended by
      [scheduled-events.md](scheduled-events.md), Behavior 8: the scheduled value comes first).
3. Evaluation of one output is serialized by a lock per output. When the wanted value is not none,
   differs from the output's last reported value, the output device is not quiet and not hidden,
   zbui has no pending command for that device and property (`CommandTracker.pending`, a new
   lookup), and zbui has not already tried this wanted value since the output device's last real
   report, zbui sends it as the command route does: audited first as `automation.set`, actor `zbui`,
   target the output device, detail `{"property", "value", "reason"}`; then `Ingest.publish_set`;
   then `CommandTracker.record`, with no await between the two. After the audit and again after the
   publish, the output's pause is checked in memory: a pause that began meanwhile stops the send
   before the publish, or, after it, the new command is recorded and at once ended as replaced, so
   it is not resent and its value, still on the wire, is not taken for a hand switch when the device
   reports it. One try is one tracked command, with `CommandTracker`'s own resends; no new one
   follows until the device reports or the wanted value changes. A publish that fails is logged as a
   warning and counts as the try. `reason` is the id of the first holding rule, by position, that
   asks for the value, `"winner"` when the holding rules disagree, or `"fallback"`. Amended by
   [scheduled-events.md](scheduled-events.md), Behavior 9: a try no longer waits for a report; the
   same value is tried again on a back-off, and `reason` may be `"event"`.
4. Outputs are evaluated after every real report from a sensor any rule reads or from an output
   device, after every availability change of either, on the engine's own tick (`run`, every
   30 s, calling `tick(now)`, which tests call directly), and at once after an output's rules
   or settings change, after a resume, and at startup. A change to `features.control` takes
   effect at the next tick.
5. The engine keeps each output's last published status and publishes `automation` on the bus, with
   the device id, when the status or pause changes, and once when its rules are saved or deleted.
   The events stream (`/api/v1/events`) carries it, and its route description names it; the device
   page fetches the output again on it.

### Pause

6. A **hand switch** is a real report from an output device, while device control is on,
   carrying the output's property with a value different from the device's stored value for it,
   when no zbui command for that property asks for the reported value (one pending, or one that
   ended not confirmed or replaced within `CommandTracker`'s keep time of 5 minutes, judged from
   its end time by the lookup itself rather than by when the tracker sweeps; compared with
   `matches`), the device is not quiet before the report (Terms, with `last_seen` read before
   the merge), and it is not the device's baseline report (Terms). `Ingest` computes
   `is_republish` first (it reads only the stored state and the payload) and asks the engine to
   decide before `CommandTracker.observe` and before merging the report into the device's state,
   so the previous value, the commands and the previous `last_seen` are still there; a republish
   is never a hand switch and clears neither flag. The decision is made in memory, with no await
   and no lock of the engine's. A device that has never reported the property has no stored
   value and cannot be hand switched.
7. A hand switch pauses the output at once in memory: `paused_until` becomes now plus its
   **pause length** (default 1 hour, 1 minute to 24 hours), replacing any pause it had, and the
   zbui command for the property, if any, is ended as replaced (`CommandTracker.replace`), so it
   is not resent over the person's choice. Last in `Ingest`'s handling of the report, after
   `alerts.on_values`, the engine writes the pause and its audit row, `automation.pause`, actor
   `zbui`, detail `{"property", "value", "until"}`, in one transaction; a failure there
   propagates as any storage failure does, with the report already stored and its alerts
   evaluated. A pause that is in memory but not yet written, because the report's handling
   failed before that point, is written at the next tick. The output is then evaluated, which
   sends nothing while paused.
8. A command sent through `POST /api/v1/devices/{id}/commands` for an output's property ends its
   pause once it is published and recorded, the pause cleared and `automation.resume` by the
   operator who sent it written in one transaction, and starts none; the output is then
   evaluated, and a rule that holds the other way may undo the command. A command that fails to
   publish (503) leaves the pause in place. A `TOGGLE` for an output's property is refused with
   422 ("send on or off"): it cannot be told apart from a hand switch. The web never sends one.
9. `POST /api/v1/devices/{id}/automation/{property}/resume` (operator) ends the pause, audited
   as `automation.resume`, and evaluates the output; it needs no device control. Resuming an
   output with no pause is a no-op answering 204.
10. A pause ends by itself at `paused_until`; any evaluation after that time, a tick or a
    report, clears it. Pauses are stored and survive a restart.

### Managing rules

11. `GET /api/v1/devices/{id}/automation` (viewer) lists the device's outputs, an empty list for a
    device with none: for each, its property, winner, fallback, pause length, `paused_until`, its
    rules with their ids in position order, and its **status**: the wanted value and why (`rule` and
    the rule's id, `fallback` and the quiet sensor, `winner`, `idle` when no rule holds, `paused`,
    `control_off`; `event` and its events, [scheduled-events.md](scheduled-events.md)).
12. `PUT /api/v1/devices/{id}/automation/{property}` (admin) creates or replaces the output's
    settings and rules in one request: `{"winner", "fallback", "pause_for", "rules": [{"sensor",
    "property", "op", "value", "hold", "set"}]}`, values `on`/`off`, `op` `below`/`above`, durations
    in seconds. `pause_for` defaults to 3600 and `hold` to 0; every other field is required, and an
    unknown field is refused. `rules` holds 1 to 20 rules (0 to 20 beside 0 to 20 events, at least
    one of either: [scheduled-events.md](scheduled-events.md), Behavior 4). Rules get new ids on
    every save; a pause the output has is kept. Audited as `automation.update` with the body as
    detail. It answers the output as `GET` shows it, and evaluates the output.
13. `DELETE /api/v1/devices/{id}/automation/{property}` (admin) removes the output and its rules
    (and events, [scheduled-events.md](scheduled-events.md)), audited as `automation.delete`. The
    device keeps whatever value it has. Once the delete completes, an evaluation of the output
    already under way sends nothing more, and one that starts after it does nothing.
14. Resume and `DELETE` for a property that is not an output of the device answer 404.
15. Rules are stored whether or not device control is on, and keyed by device id, so a rename
    keeps them. A removed device keeps its rules: as a sensor it is quiet, and as an output it
    is sent nothing. A hidden device works as a sensor; as an output it is sent nothing
    (Behavior 3's "not hidden"). The automation routes find a hidden device for an admin
    (`get_device(..., hidden=True)`), so an admin can still see and delete its rules; for a
    viewer or operator it is 404, as on every other route.

### Device page

16. A device with an output-capable property shows an **Automation rules** section to everyone while
    device control is on, or while it has rules (or events:
    [scheduled-events.md](scheduled-events.md)). For each output it shows the status in a sentence
    ("On: Thermometer Lower below 55 °F since 4:02 pm", "Paused until 5:30 pm", "At its fallback,
    on: Thermometer Lower is quiet", "No rule holds", "Device control is off"), and each rule in a
    sentence.
17. Operators and admins see **Resume** while the output is paused.
18. Admins edit an output's rules (and events, [scheduled-events.md](scheduled-events.md), Behavior
    12) in a form: winner, fallback, pause length, and a list of rules with add and remove, each
    with a sensor (devices with a numeric property, by label), a property, below or above, a value
    in the viewer's unit, a hold, and on or off. Save sends the `PUT`; Remove all sends the
    `DELETE`. A new rule starts on the first sensor. Its property, and the property set when a
    sensor is picked, is that sensor's **main reading**: its first numeric measurement in the order
    an automatic card ranks them (`rankedMeasurements`: published, not config, diagnostic or
    derived; temperature, then humidity and the rest), whether or not it has reported yet, else its
    first numeric property. A thermometer then starts on Temperature rather than Battery (issue
    #197). A rule's sentence names the property only when it is not the sensor's main reading.
19. Next to an output's control, the page says "Automation rules control this; a change here lasts
    only while no rule holds." (for an output with events,
    [scheduled-events.md](scheduled-events.md), Behavior 12).

## Storage

Migration `0017_automations`:

* `automation_outputs`: `device_id`, `property` (primary key together), `winner`, `fallback`,
  `pause_for` (seconds), `paused_until` (nullable).
* `automation_rules`: `id`, `device_id` and `property` of the output (foreign key, cascade),
  `position`, `sensor_id`, `sensor_property`, `op`, `value`, `hold` (seconds), `set`.

Hold progress, awaiting-report flags and tries live in memory and start over at startup; events and
the scheduled value are stored ([scheduled-events.md](scheduled-events.md), Storage).

## Scope

### In scope

Acceptance criteria. Backend tests are in a new `app/tests/test_automations.py`, which joins
the TimescaleDB list in `.github/local-suite` and AGENTS.md; they drive `Ingest` with the
`FakeClient` pattern of `app/tests/test_commands.py`, restart with the `_stack` pattern of
`app/tests/test_alert_ack.py`, and assert what is published on `<name>/set`. Web tests sit beside
their component.

1. Wanted value: agreement; disagreement resolved by the winner; no rule holding sends nothing;
   a quiet sensor (offline, stale past its time, removed) sends the fallback even while another
   rule holds; a paused output at its fallback is sent nothing; control off sends nothing.
2. Quiet ends with a report: a sensor whose availability returns sends nothing on its old
   reading, and acts on its next report.
3. Hold: nothing is sent until readings stay past the value for the hold (driven with the
   tick's `now`); a reading not past it, the sensor going quiet, and a save each reset it.
4. Sending: an output already at the wanted value is sent nothing; a pending command is not doubled,
   also when a report and a tick evaluate at once; an output device that is quiet or hidden is sent
   nothing; a plug that ignores `/set` gets tracked commands on a back-off (amended by
   [scheduled-events.md](scheduled-events.md), criterion 5); a failed publish is not retried each
   tick; each send writes `automation.set` before the publish, with the reason Behavior 3 names; a
   hand switch arriving while a send awaits its publish leaves that command ended as replaced, not
   resent, and the device's report of its value does not pause again.
5. Startup: an output whose sensors' stored reports are fresh is sent the value its rules want
   from their stored readings, without waiting for the plug to report, and not its fallback;
   an output device's first report after startup does not pause it; a pause left unwritten by
   a failed report is written at the next tick.
6. Triggers: a sensor report, an availability change, a tick, a save, a resume and startup each
   evaluate; turning device control on acts at the next tick.
7. Hand switch: a report changing the output's value that no pending command asks for pauses it
   for its pause length, writes `automation.pause`, and ends the pending command so it is not
   resent; a report applying zbui's command does not pause; the first report after the output
   was offline or stale does not pause, whether availability returns before or after the
   report, and when the report comes after the stale time but before any tick; nothing pauses
   while device control is off; a late report matching a command that ended not confirmed does
   not pause; a hand switch replaces an existing pause; a rule on the output's own `power`
   sends nothing in answer to the report that paused it.
8. App command: a command through the command route ends the pause, audits `automation.resume`,
   and does not pause; with a rule holding the other way, the rule's value is sent next; a 503
   leaves the pause; a `TOGGLE` for an output's property answers 422.
9. Pause end: the resume route, also with device control off, and the pause's own time both
   resume evaluation; a pause survives a restart.
10. API: resume, `GET`, `PUT` and `DELETE` answer as Behavior 9 and 11 to 14 say, each write
   audited as named: `GET` lists nothing for a device with no outputs; `PUT` applies the
   defaults and keeps an existing pause; a rename keeps the rules; a removed sensor is quiet;
   a hidden output is listed, editable and sent nothing.
11. Events: a status change and a pause publish one `automation` event each; an evaluation
    that changes nothing publishes none.
12. Every refusal in the threat model, each its own test.
13. `app/tests/test_migrations.py` covers `0017` upgrading and downgrading.
14. The Automation rules section in `web/src/components/` has vitest tests for: each status
    sentence, "Device control is off" included; rules in sentences with the value converted to °F
    for a viewer who wants it; the form's `PUT` body with the value sent back in °C; Remove all
    sending the `DELETE`; Resume shown to operators and admins only while paused; the form shown to
    admins only; the note beside the control; a fetch again on an `automation` event.
15. `tests/e2e/test_e2e.py`: an admin adds a rule on the simulator's plug from a simulated
    thermometer; `sim set` drives the temperature past the value; the plug's state on the
    device page changes. `sim switch` on the plug shows the pause; Resume ends it. The
    simulator gains the `switch` control action (`zbsim ctl switch <device>`: flip the
    device's `state` and publish it, as its own button would; a device that is offline or has
    no `state` is left alone, as `on_set` leaves it), in its argparse choices, the `./zbui sim`
    usage text and an example in README.md's sim block, with tests beside the simulator's other
    actions.
16. Docs: ADR-0027 records the model; architecture.md gets a section and a decision row (D21);
    `docs/api/openapi.json` is regenerated; CHANGELOG has a line under *Unreleased*.

### Out of scope

* Conditions combining readings (and, or). Time of day and schedules are
  [scheduled-events.md](scheduled-events.md).
* Outputs other than on/off: brightness, setpoints, enums.
* Actions other than setting an output, such as a notification when a rule acts.
* Rules in `config/zbui.yaml`: rules live in the database only.
* Acting while zbui is down. The heater's own thermostat is the backstop.

### Deferred

* A push notification when a rule switches an output, or when an output goes to its fallback.
* Shading periods under rule control on charts.
* Fewer tries for a plug that ignores `/set` but keeps reporting
  ([#193](https://github.com/sjlxndr/zbui/issues/193)): done by
  [scheduled-events.md](scheduled-events.md), Behavior 9.

## Threat model

What crosses the boundary: requests from signed-in people other than the owner, who may hold
the viewer, operator or admin role, and device reports, which drive a heater.

Refused, each an acceptance criterion with its own test:

* Any request without a signed-in identity: 401, as every route.
* `PUT` and `DELETE` from a viewer or operator: 403. Resume from a viewer: 403.
* Any write without the `X-Requested-With` header: 403, as every write.
* A body with an unknown or missing required field: 422.
* A `PUT` whose property cannot be an output (Terms): not writable, not binary, missing
  `value_on` or `value_off`, or a setting on the device: 422.
* A rule whose sensor is not a known device, is removed, or whose property is not numeric on
  it: 422.
* A `TOGGLE` command for an output's property: 422.
* A value that is not a finite number; a hold outside 0 to 86 400 s; a pause length outside
  60 to 86 400 s; `winner`, `fallback` or `set` not `on` or `off`; `op` not `below` or
  `above`: 422.
* No rules, or more than 20, on one output: 422 (no rules and no events, amended by
  [scheduled-events.md](scheduled-events.md)).
* Resume or `DELETE` for a property that is not an output: 404.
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
  alert engine, with a loop of its own started beside the alert engine's, so a failing alert
  tick does not stop it.
* Quiet uses the alerts' definitions whether or not the `stale` and `offline` alerts are on for
  the sensor.
* A hand switch is recognized from reports; zbui cannot tell the plug's button from the
  Zigbee2MQTT frontend, and treats both alike.
* The rule's value is stored in the sensor property's unit; the web converts as it does for
  cards.
* `automation.set` is audited before the publish, as `device.command` is, so a command that
  cannot be audited is not sent.
* A hand-pressed plug publishes a state report with the new value, not a republish. Unverified
  on the real plug; a capture of its MQTT messages while pressing the button would show it.
* A plug that loses power for less than Zigbee2MQTT's availability timeout never shows offline,
  so if it comes back in a state other than the one it had, that counts as a hand switch and
  pauses its rules for the pause length. The heater plug's power-on behavior is set to on.
* With Zigbee2MQTT's `optimistic` echo, a command ends as applied on the echo; a later real
  report with another value then counts as a hand switch. Accepted: it is a real change zbui
  did not make.
* Hold progress resets on every save, since rules get new ids.
* MQTT is not yet connected when the engine first evaluates at startup: that evaluation works
  out each output's status and sends nothing, and the first tick after connecting, within
  30 s, sends what it wants (criterion 5).
* A save publishes one `automation` event, whether or not the status changes, so another open
  device page shows the new rules.
* A hidden device's outputs are found for an admin only; a viewer or operator gets 404, as on
  every other route (Behavior 15).
* The form takes hold and pause lengths in minutes, and the value in the viewer's temperature
  unit, rounded to two decimals; it sends seconds and the property's own unit.
* The status sentence for `winner` reads "Off: its rules disagree, and off wins since 4:02
  pm"; a rule's sentence names the sensor's property only when it is not the sensor's first
  numeric property ("Off when Thermometer Lower humidity above 90 %").
