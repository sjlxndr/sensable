# Spec: a designation type says which devices it applies to

Status: draft.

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
3. The powered-appliance type applies to a device that supplies power.
4. The server refuses a powered-appliance designation for a device that does not supply power:
   `PATCH /devices/{id}/settings` answers 422 with "designation: a powered appliance needs a
   device that supplies power (a switch)", and the switch to managing device settings in zbui
   refuses such a designation in `config/zbui.yaml` with the same text. Both come from the type's
   own `check` and `check_config`, so core does not change on the server.
5. A designation already stored on a device that does not supply power keeps working: its
   running periods are still shaded and its row is still shown. Only setting a new one, or saving
   it again, is refused.

## Scope

### In scope

Acceptance criteria:

1. vitest (`web/src/components/DeviceSettings.test.ts`, with the throwaway types in
   `web/src/testing/probes.ts`): a device no installed type applies to shows no Designation form;
   a device one type applies to is offered only that type; a device with a stored designation
   whose type does not apply is offered that type, with Remove designation.
2. vitest beside the type (`web/src/designations/types/powered_appliance/`): `applies` is true
   for a device with a `switch`-group property and false for one without.
3. pytest beside the type (`app/src/zbui/designations/types/powered_appliance/tests/`): the
   `PATCH` with a powered-appliance designation on a device with no `switch` property answers
   422 with the text above; on a device with one it is stored; `check_config` returns the refusal
   for a device with no `switch` property.
4. A stored designation on a device with no `switch` property still answers its running periods
   (pytest).
5. kind-add-ons.md's "Web designation type" lists `applies`. CHANGELOG has a line under
   *Unreleased*.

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
* The only stored designation on the owner's instance is on a plug, so no stored designation
  becomes one that Behavior 5 covers.
* No threat model: the change narrows what an admin may write and adds no route.
