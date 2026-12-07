# Spec: rules shown by location

Status: draft.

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
  is there. The heater plug and both thermometers are in the greenhouse, so both readings give
  the same list today. This spec takes the output: a rule acts on the device it switches.
* A location page lists only the devices placed directly in it, not in locations inside it.
  Rules follow the same list, so the two sections never disagree.

## Behavior

1. A location's page shows a **Rules** section when at least one device placed directly in that
   location has an output (a property with rules, [automations.md](automations.md), Terms), and
   no section otherwise. It sits between the location's panels and its **Devices** section.
2. For each such output, in the order of the devices' labels and then the property's label, the
   section shows: the device's label as a link to its page, followed by the property's label
   when the device has more than one property that could be an output; the output's status in
   a sentence; and each of its rules in a sentence. The sentences are the device page's
   ([automations.md](automations.md), Behavior 16), in the viewer's temperature unit.
3. The section is read-only, for every role: no Resume, no form. Those stay on the device page,
   which the link reaches.
4. The page reads each device's outputs with `GET /api/v1/devices/{id}/automation`, only for
   the location's devices with a property that could be an output, and reads a device's again
   on an `automation` event for it and when the event stream reconnects.
5. The device page's Rules section shows its status and rules through the same component, so
   the two pages word them alike. The device page's behavior does not change.

## Scope

### In scope

Acceptance criteria, as vitest tests beside the components (`web/src/routes/Location.test.ts`,
and the shared component's own file):

1. A location whose devices have outputs shows the section between its panels and its
   Devices section, with each output's device link, status sentence and rule sentences; a
   property label appears only for a device with more than one possible output.
2. A location with no outputs shows no section; a device in a location inside this one is not
   listed, and its outputs are not read.
3. Only devices with a possible output are read, once each.
4. A viewer sees no Resume and no form, also while an output is paused; an admin sees none
   either.
5. An `automation` event for one of the location's devices reads that device's outputs again,
   and one for another device reads nothing.
6. The device page's existing Rules tests pass unchanged.
7. CHANGELOG has a line under *Unreleased*.

### Out of scope

* Rules whose sensor is in the location but whose output is elsewhere.
* Rules on devices in locations inside this one.
* Resuming or editing from the location page.
* Any change to the API or to how rules act.

### Deferred

Nothing.

## Assumptions

* The page reads per device rather than through a new list route: a location holds few devices
  that could be outputs (one plug in the greenhouse today), and the route already hides a hidden
  device from everyone but an admin.
* The section does not depend on device control: with control off, each output's status reads
  "Device control is off", as on the device page.
* No threat model: the change adds no route and reads only what the device page already reads.
