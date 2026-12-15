# Spec: a designation type says which devices it applies to

Status: implemented (PR #199).

Builds on [kind-add-ons.md](kind-add-ons.md) (the designation type contract) and
[chart-panel.md](chart-panel.md) (the powered-appliance type).

## Requirements as stated by the owner

* On the Designation form's hint, "What this device powers, named on charts that shade its
  running periods": "this makes no sense for devices that can't supply power. so the presence of
  this should be predicated on whether power can be supplied" (2026-12-06).
* Rules, and by extension the rest of zbui, are "a general purpose framework for monitoring and
  managing zigbee infrastructure, regardless of my specific use case" (2026-12-06,
  [automations.md](automations.md)): the test for supplying power names no device model.

## Audience

The owner, who sets designations on a device's page; whoever writes a designation type; the gate
reviewer.

Conflicts among the stated constraints, and how this spec settles each:

* "Whether power can be supplied" is about the powered-appliance type, but core code names no
  type ([kind-add-ons.md](kind-add-ons.md)). Each type therefore answers for itself which
  devices it applies to, and core only asks.
* Hiding the form would strand a designation already stored on a device the type no longer
  applies to: the admin could not remove it. The form stays for such a device, offering only the
  stored type, so it can be removed or kept.
* [chart-panel.md](chart-panel.md), "A designation", calls a designation "a statement about what
  it supplies or measures". For the powered-appliance type this spec supersedes "or measures": a
  device that only measures, such as a power meter that switches nothing, cannot carry one. A
  later type may still be about what a device measures.
* The rule is written twice, as the web type's `applies` and the server type's `check`, since
  the contract is per side ([kind-add-ons.md](kind-add-ons.md)). The two must agree, and the
  tests on both sides use the same two device shapes (In scope, criterion 4).

## Terms

* A device **supplies power** when Zigbee2MQTT exposes a `switch` for it: at least one of its
  properties has `group` `switch` (the expose's specific type, `PropertySpec.group` in
  `app/src/zbui/catalog.py`). Plugs, relays and wall switches expose one; sensors, bulbs
  (`light`), locks and thermostats do not.

## Behavior

1. A web designation type has `applies(device): boolean` (`web/src/designations/kind.ts`),
   required, saying whether the type can be set on that device.
2. On a device's page, the Designation form (`web/src/components/DeviceSettings.svelte`) offers
   the installed types that apply to the device. A device with a stored designation is also
   offered that designation's type, whether or not it applies. With nothing to offer, the page
   shows no Designation form.
3. The powered-appliance type applies to a device that supplies power. The `running` type, which
   kinds an admin makes use of, applies to a device with a numeric or binary property that is not
   derived ([designation-kinds.md](designation-kinds.md)).
4. The server refuses a powered-appliance designation for a device that does not supply power.
   `PATCH /devices/{id}/settings` answers 422 with the detail "designation: a powered appliance
   needs a device that supplies power (a switch)", raised by the type's `check`. The switch to
   managing device settings in zbui refuses such a designation in `config/zbui.yaml`: the type's
   `check_config` returns "kind: a powered appliance needs a device that supplies power (a
   switch)", which core lists in the switch's `invalid` as
   `devices.<key>.designation.kind: ...`. Core does not change on the server.
5. A designation already stored on a device that does not supply power keeps working: its
   running periods are still shaded and its row is still shown. Only setting a new one, or saving
   it again, is refused.
6. While device settings come from `config/zbui.yaml`, loading a powered-appliance designation
   does not change: one on a device without a switch is loaded and shaded as today. It blocks the
   switch to managing device settings in zbui (Behavior 4) until it is removed from the file or
   moved to a device with a switch. That is intended: the switch is where the file's settings
   meet the API's rules.
7. The Designation form also appears in setup (`web/src/components/SetupDevices.svelte`, which
   renders `DeviceSettings.svelte`), and Behavior 2 holds there too.

## Scope

### In scope

Acceptance criteria:

1. vitest (`web/src/components/DeviceSettings.test.ts`), with the throwaway types in
   `web/src/testing/probes.ts`: `probeType` applies to every device, and `probeTypeOther` only to
   a device with a property named `other`. A device no installed type applies to shows no
   Designation form; a device only `probeType` applies to is offered only that type; a device
   with a stored `probeTypeOther` designation, which does not apply to it, is offered that type,
   with Remove designation.
2. vitest beside the type (`web/src/designations/types/powered_appliance/appliance.test.ts`):
   `applies` is true for a device with a `switch`-group property and false for one without.
3. pytest beside the type (`app/src/zbui/designations/types/powered_appliance/tests/`): the
   `PATCH` with a powered-appliance designation on a device with no `switch` property answers
   422 with the detail above; on a device with one it is stored; `check_config` returns the
   refusal for a device with no `switch` property and nothing for one with.
4. The tests in criteria 2 and 3 use the same two device shapes: a `state` binary in the
   `switch` group with a `power` numeric, and a `temperature` numeric with no group.
5. A designation stored in the database on a device with no `switch` property still loads and
   is answered on the device (pytest), and one in `config/zbui.yaml` on such a device still
   loads and answers its running periods (the chart's existing
   `test_each_shade_entry_answers_its_own_periods_in_order`, whose Mister is on a sensor, passes
   unchanged). Both reach the chart through the same `periods`, which calls no `check`.
6. The powered-appliance type's existing editor test (`DeviceSettings.test.ts` in its folder)
   gives its plug a `switch`-group `state`, as the backend fixture's `greenhouse_plug` already
   has. Its device-page test (`Device.test.ts`) is unchanged: it shows a designation's row on a
   sensor, which Behavior 5 keeps. The core editor test that picks `probeTypeOther` gives its
   device a property named `other`.
7. kind-add-ons.md's "Web designation type" lists `applies`, and says it and the server type's
   `check` must agree. chart-panel.md's "A designation" points here for "or measures".
   CHANGELOG has a line under *Unreleased*.

### Out of scope

* What a powered appliance's property may be (any numeric or binary property of the device, as
  today).
* Other ways to tell that a device supplies power (power metering, the device's power source).
* A server-side `applies` in the core contract.

### Deferred

Nothing.

## Assumptions

* "Supplies power" is the `switch` expose group: it is what Zigbee2MQTT calls a load switch, it
  covers relays that do not meter power, and it leaves out a power meter that switches nothing.
  On the owner's instance it holds for the five plugs and none of the six thermometers.
* The server refuses as well as the page hiding, so the API and the page agree.
* A relay that Zigbee2MQTT exposes as a `light`, such as a dimmer, is left out: it powers a
  lamp, not an appliance whose running periods are worth shading. A plug or relay that exposes a
  bare `state` with no `switch` around it would be left out too; none in the tree's fixtures or
  the simulator does.
* The form starts on the first type it offers, as it starts on the first installed type today.
* The only stored designation on the owner's instance is on a plug, so no stored designation
  becomes one that Behavior 5 covers.
* No threat model: the change narrows what an admin may write and adds no route.
