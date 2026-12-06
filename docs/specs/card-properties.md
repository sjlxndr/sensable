# Spec: choose what a device's card shows

Status: draft.

**Audience:** whoever implements or reviews item U7 of
[the configurability plan](../plans/configurability.md). It says what an admin chooses, where it
is stored, what the API refuses, and what the card shows.

**Where the constraints conflict:**

* The plan keeps the number of readings on a card fixed at four (U7's row; C6), while U7 lets
  an admin pick which. The choice is of up to four, in order; the cap does not move.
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
   to go back to automatic. Each name is a property the device lists (`properties` in
   `GET /devices`) that it publishes (`access` includes 1) and whose type is numeric, binary or
   enum; no name twice; one to four names. Anything else is 422 and writes nothing. The write
   is stored, audited and published as the device's other settings are (`device.settings`
   audit row with `card_properties` in its detail; `site` event).
3. **Reading.** `GET /devices` and `GET /devices/{id}` answer `card_properties` for every
   device, null when automatic, so every user's card follows it. `GET`/`PATCH
   /devices/{id}/settings` answer it too.
4. **The card.** With a list, the card shows those properties in that order, each with its value,
   or "—" when the device has not reported it yet; nothing else. With null, as today.
5. **A property the device stops listing** (after a firmware change re-interviews it) is left
   out of the card and kept in the stored list, so it shows again if the device lists it again.
   A list with none of its properties listed shows "No readings yet." as a card with no
   readings does today.
6. **The UI.** On a device's page, the admin's device settings (`DeviceSettings.svelte`) gain a
   "Card" group: "Automatic" or "Choose", and with "Choose" four lists, "Reading 1" to
   "Reading 4", each offering the device's eligible properties by their labels and "None".
   **Save card** sends the chosen properties in order, skipping "None"; saving "Choose" with
   every list on "None" is refused in the form ("Choose at least one reading, or Automatic.").
   A name chosen twice is refused in the form likewise. Refusals, the save announcement and an
   edit kept across reloads of the device work as the group's other fields do.

## Threat model

**What crosses the boundary:** requests from signed-in browsers to `PATCH
/devices/{id}/settings`.

**Refused:**

1. A viewer or operator setting `card_properties`: 403, nothing written (the route's existing
   admin check).
2. Before the device-settings switch: 409, nothing written (existing).
3. A name the device does not list, does not publish, or of another type; a name twice; an
   empty list or more than four; a name that is not a string: 422, nothing written.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so there is no scanning finding to file.

## Acceptance criteria

Criteria 1 to 4 are tests that fail before the change.

1. `PATCH` stores a list and null, each with one `device.settings` audit row; `GET /devices`
   and `GET /devices/{id}` answer it; it survives a restart.
2. Each refusal of the Threat model, with a test that fails when its check is removed; the
   edges: four names accepted, five refused; a diagnostic, config or derived property accepted;
   a `text` property and a property published by none refused.
3. The migration adds the column; `test_migrations.py` upgrades and downgrades it.
4. The card: the chosen properties in order with "—" for one not reported; null as today; a
   property no longer listed is left out. Component tests.
5. The "Card" group: Automatic and Choose; save sends the list in order; the two in-form
   refusals; a server refusal shown; the announcement. Component tests.
6. e2e: an admin chooses two readings for a device and the dashboard's card for it shows those
   two in that order, then sets it back to Automatic. With a screenshot.
7. Docs: CHANGELOG, the plan's U7 row, docs/specs/device-settings.md's list of settings,
   `docs/api/openapi.json`, and this spec's Status.

## Out of scope

* The number of readings on a card (four; C6).
* Choosing what the device page's "Current values" or History show.
* Per-user card choices.
* S8 (labels), decided separately.

## Assumptions

* Stored in a nullable JSON column `card_properties` on `device_settings`, migration 0013.
* Validation reads the device's catalog properties at write time; the card re-checks what the
  device lists at read time (Behavior 5), so a stale entry needs no cleanup.
* "Eligible" on the server is published and numeric, binary or enum; the UI offers exactly the
  same set, ordered by label.
