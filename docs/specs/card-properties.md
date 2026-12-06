# Spec: choose what a device's card shows

Status: implemented (PR #173).

**Audience:** whoever implements or reviews item U7 of
[the configurability plan](../plans/configurability.md). It says what an admin chooses, where it
is stored, what the API refuses, and what the card shows.

**Where the constraints conflict:**

* U7 lets an admin pick which readings a card shows, while this change keeps their number at
  four (Out of scope). The choice is of up to four, in order; the cap does not move.
* The automatic choice (`primaryProperties` in `web/src/lib/format.ts`) leaves out diagnostic,
  config and derived properties. A chosen list may name them: choosing is the point.

## Problem

A device's card on the dashboard and location pages shows up to four readings, picked by
`primaryProperties` in `web/src/lib/format.ts`: properties the device publishes that are not
diagnostic, config or derived, of type numeric, binary or enum, with a value, ordered by
`PRIMARY_ORDER` and then by name, the first four kept (`DeviceCard.svelte`). An admin cannot
change which, or their order: a plug's card may show `state` and `power` when `energy` matters,
and a sensor's dew point never shows on its card.

## Behavior

1. **The setting.** A device's settings (docs/specs/device-settings.md) gain `card_properties`:
   null, the automatic choice as today, or a list of one to four property names in the order
   the card shows them. It is under the device-settings switch: before the switch it cannot be
   set, as with the device's other settings, and `config/zbui.yaml` has no key for it, so the
   switch copies null.
2. **Changing.** `PATCH /api/v1/devices/{id}/settings` takes `card_properties`: a list, or null
   to go back to automatic. A name is **eligible** when the device lists it (`properties` in
   `GET /devices`, including a property zbui inferred from a payload key while it is listed),
   publishes it (`access` includes 1), and its type is numeric, binary or enum. The list holds
   one to four names, none twice, each eligible or already in the device's stored list (so a
   name kept by Behavior 5 survives a save, as an entry a panel already holds does in
   `PanelPutIn`). The write is stored, audited and published as the device's other settings
   are (`device.settings` audit row with `card_properties` in its detail; `site` event).
   Refusals come in the route's existing order: the admin check (403); the body's shape (422:
   not a list of strings, empty, more than four, a name twice); an unknown device (404); the
   switch, then the catalog (409); an empty body (422, "nothing to change"); then each field's
   own check, `card_properties`' eligibility among them (422). Any refusal writes nothing.
3. **Reading.** `GET /devices` and `GET /devices/{id}` answer `card_properties` for every
   device, null when automatic, so every user's card follows it. `PATCH
   /devices/{id}/settings` answers it too.
4. **The card.** With a list, the card shows the list's names that are eligible now, in
   that order, each with its value, or "—" when the device has not reported it yet; nothing
   else. With null, as today.
5. **A property no longer eligible** (the device stops listing it after a re-interview or a
   restart, as an inferred property does, or its access or type changes) is left out of the
   card and kept in the stored list, so it shows again if it becomes eligible again. A list
   with none eligible shows "No readings yet." as a card with no readings does today.
6. **The UI.** On a device's page, the admin's device settings (`DeviceSettings.svelte`) gain a
   "Card" group (a `fieldset` with that legend): two radio buttons, "Automatic" and "Choose",
   and with "Choose" four lists, "Reading 1" to "Reading 4", each offering "None" and the
   device's eligible properties, by `label()` from `web/src/lib/format.ts`, ordered by that
   label and then by property name, with the property name added in parentheses where two
   share a label.
   * "Choose" starts from the stored list, or, when the stored value is null, from the readings
     the card shows at the moment "Choose" is picked (`primaryProperties`, the first four), so
     switching to it changes nothing until a list is changed. The start is taken then, or when
     the stored list differs in value from the one before, not on each new reading, so a
     half-made choice survives the device list's reloads. A device with no readings yet starts
     with every list on "None".
   * A stored name no longer eligible appears in its list as "<name> (not available now)",
     selected, so saving keeps it (Behavior 2) unless the admin picks another.
   * **Save card** sends the chosen properties in order, skipping "None", or null for
     "Automatic". Saving "Choose" with every list on "None" is refused in the form ("Choose at
     least one reading, or Automatic."), and so is a property chosen twice ("Each reading can be
     chosen once.").
   * Refusals, the save announcement and an edit kept across reloads of the device work as the
     group's other fields do. The group meets WCAG 2.2 AA like the rest of the page: each list
     and radio has its visible label.

## Threat model

**What crosses the boundary:** requests from signed-in browsers to `PATCH
/devices/{id}/settings`.

**Refused:**

1. A viewer or operator setting `card_properties`: 403, nothing written (the route's existing
   admin check).
2. An unknown device: 404. Before the device-settings switch, or for a device not in
   Zigbee2MQTT's device list: 409. Nothing written (existing).
3. A name that is not eligible for the device and not already in its stored list; a name
   twice; an empty list or more than four; a value that is not a list of strings: 422, nothing
   written.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so there is no scanning finding to file.

## In scope

Behaviors 1 to 6, done when the acceptance criteria pass.

## Acceptance criteria

The backend tests go in `app/tests/test_device_settings.py`, already on the TimescaleDB list.
Before the change `DeviceSettingsIn` forbids unknown keys, so any body holding
`card_properties` answers 422; each refusal test therefore asserts the reason (the error's
`loc` or detail), not only the status. The 403 test and a null list's card pin behavior that
already holds, and the 403 is shown to discriminate by removing the admin check.

1. `PATCH` stores a list and null, each with one `device.settings` audit row, answers the
   value, and publishes `site`; `GET /devices` and `GET /devices/{id}` answer it; it survives a
   restart; a stored name no longer eligible is accepted when sent again.
2. Each refusal of the Threat model, with a test that fails when its check is removed. The
   edges: four names accepted and five refused; a diagnostic, a config and a derived property
   accepted; a `text` property, a property whose `access` lacks 1, a name the device does not
   list (none of them in the stored list), a name twice, an empty list and a number refused; a
   stored ineligible name sent with a new ineligible one refused. The order: before the switch
   a malformed body answers 422 and a well-formed one naming an ineligible property 409; an
   unknown device answers 404 to a well-formed body.
3. The migration adds the column; `test_migrations.py` upgrades and downgrades it.
4. The card: the chosen eligible properties in order with "—" for one not reported; null as
   today; a property no longer eligible is left out. Component tests.
5. The "Card" group: Automatic and Choose; "Choose" from null starts at the card's current
   readings; a stored name no longer eligible is kept on save; save sends the list in order, or
   null; the two in-form refusals; a server refusal shown; the announcement. Component tests.
6. e2e, after the device-settings switch: an admin chooses two readings for a device and the
   dashboard's card for it shows those two in that order, then sets it back to Automatic. With
   a screenshot.
7. Docs and code text: CHANGELOG, the plan's U7 row, docs/specs/device-settings.md's list of
   settings, docs/architecture.md's `device_settings` line, the module docstring of
   `app/src/zbui/device_settings.py`, the PATCH route's description, `DeviceSettingsIn`,
   `DeviceSettingsOut` and `DeviceOut` and the code that fills them (`settings_out` and the
   device mapper in `routes.py`), the 422 "nothing to change" message in
   `DeviceSettingsAdmin.update_settings`, `docs/api/openapi.json`, and this spec's Status.
8. The web `Device` type gains a required `card_properties`, and every test fixture building a
   `Device` sets it, so `npm run check` passes.

## Out of scope

* The number of readings on a card (four; C6).
* Choosing what the device page's "Current values" or History show.
* Per-user card choices.
* S8 (labels), decided separately (D11).

## Deferred

None.

## Assumptions

* Stored in a nullable JSON column `card_properties` on `device_settings`, migration 0013.
* Validation reads the device's properties as `GET /devices` lists them (catalog, inferred and
  derived) at write time; the card re-checks at read time (Behavior 5), so a stale entry needs
  no cleanup.
* "Eligible" is one rule, applied by the server at write time and by the card and the form at
  read time; only the write also admits a name the stored list already holds.
