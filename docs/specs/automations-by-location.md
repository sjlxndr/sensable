# Spec: rules shown by location

Status: implemented (PR #195).

Amended by [scheduled-events.md](scheduled-events.md): an output is a property with rules or events
(Behaviors 1 and 2), and its summary lists its events after its rules (scheduled-events.md,
Behaviors 14 to 17).

Builds on [automations.md](automations.md), whose rules stay per device: this changes only where
they are shown.

## Requirements as stated by the owner

* Asked whether rules should be tied to locations, the owner chose the middle ground offered:
  keep rules per device, and show them by location, so that "the greenhouse's page lists the
  rules acting on devices there" ("take the cheap middle ground", 2026-12-06).

## Audience

The owner, who reads a location's page to see what is switching what there; whoever builds it;
the gate reviewer.

Conflicts among the stated constraints, and how this spec settles each:

* "Rules acting on devices there" could mean rules whose output is there or rules whose sensor
  is there. In the owner's greenhouse the heater plug and both thermometers share the location,
  so both readings give the same list there. This spec takes the output: a rule acts on the
  device it switches.
* A location page lists only the devices placed directly in it, not in locations inside it.
  Rules follow the same list, so the two sections never disagree.

## Behavior

1. A location's page shows an **Automation rules** section when at least one device placed directly
   in that location has an output (a property with rules or events,
   [automations.md](automations.md), Terms, and [scheduled-events.md](scheduled-events.md)), and no
   section otherwise. It sits between the location's panels and its **Devices** section.
2. For each such output, in the order of the devices' labels and then the property's label, the
   section shows the device's label as a link to its page, followed by the property's label when the
   device has more than one property that could be an output, and then the output's **summary**: its
   status in a sentence, each of its rules and events in a sentence, and, while it has rules, the
   line naming its winner, its fallback and its pause length
   ([scheduled-events.md](scheduled-events.md), Behaviors 14 to 17). The summary is the one the
   device page shows (its status and rule sentences are [automations.md](automations.md), Behavior
   16's), in the viewer's temperature unit. A property with no rules and no events is not listed
   (the device page's "No rules." is not shown here).
3. The section is read-only, for every role: no Resume, no form. Those stay on the device page,
   which the link reaches.
4. The page reads each device's outputs with `GET /api/v1/devices/{id}/automation`, only for
   the location's devices with a property that could be an output (`outputCandidates` in
   `web/src/lib/automations.ts`), and reads a device's again on an `automation` event for it
   and when the event stream reconnects (`app.resyncs`). A read that fails leaves that
   device's outputs out of the section until its next read succeeds, as the device page shows
   none.
5. The summary is one component, `web/src/components/RuleSummary.svelte`, taking one output. The
   device page's Automation rules section (`Rules.svelte`) shows each output's summary through it
   and keeps its own fetch, Resume and form, and its region and `role="status"` element, so its
   behavior does not change.

## Scope

### In scope

Acceptance criteria, as vitest tests in `web/src/routes/Location.test.ts` and
`web/src/components/RuleSummary.test.ts`:

1. A location whose devices have outputs shows the section between its panels and its
   Devices section, with each output's device link and summary; a property label appears
   only for a device with more than one possible output.
2. Outputs are listed by device label, then property label.
3. The summary: each status sentence, "Device control is off" included; rule sentences with
   the value in °F for a viewer who wants it; the winner, fallback and pause line.
4. A location with no outputs shows no section; a device in a location inside this one is not
   listed, and its outputs are not read.
5. On first render, only devices with a possible output are read, each once.
6. With device control on and an output paused, a viewer, an operator and an admin each see
   no Resume and no form.
7. An `automation` event for one of the location's devices reads that device's outputs again,
   and one for another device reads nothing; a reconnect reads them all again.
8. A failed read leaves that device's outputs out and the rest shown.
9. The device page's existing tests (`web/src/components/Rules.test.ts`) pass.
10. CHANGELOG has a line under *Unreleased*.

### Out of scope

* Rules whose sensor is in the location but whose output is elsewhere.
* Rules on devices in locations inside this one.
* Resuming or editing from the location page.
* Any change to the API or to how rules act.

### Deferred

Nothing.

## Assumptions

* The page reads per device rather than through a new list route: one request per device that
  could be an output, per page view, with no cap. This is a deliberate limit, fine for a
  location with a handful of plugs; a location with many would want a list route.
* Hidden and removed devices never reach the section: the page's device list comes from
  `GET /devices`, which leaves them out for every role (`Registry.visible`).
* The section does not depend on device control: with control off, each output's status reads
  "Device control is off", as on the device page.
* No threat model: the change adds no route and reads only what the device page already reads.
