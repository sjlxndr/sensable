# Spec: device labels set in zbui

Status: implemented (PR #174).

**Audience:** whoever implements or reviews item S8 of
[the configurability plan](../plans/configurability.md) (decision D11,
[ADR-0024](../adr/0024-device-labels-in-zbui.md)). It says where a device's label is stored, how
existing labels get there, what the API refuses, and where the label shows.

**Where the constraints conflict:**

* The names shown must not change, but an install whose device settings are already in the
  database never copied its labels. Copying them takes a one-time step at start, with no admin
  present (Behavior 4).
* A label and the Zigbee2MQTT friendly name can disagree. Renaming (ADR-0016) stays as it is;
  the rename form says which name zbui shows (Behavior 7).

## Problem

A device's display name is `devices.<key>.label` in `config/zbui.yaml`, or else its Zigbee2MQTT
friendly name. Four places read it: `device_label` in `app/src/zbui/api/routes.py`, the alert
event's label in `app/src/zbui/alerts.py`, the device list's sort in `Registry` and the panel
context's `label` in `app/src/zbui/panels/kind.py`, each through `dev.override(cfg).label`.
Changing it means editing the file and restarting. A label keyed by friendly name is lost when
the device is renamed.

## Behavior

1. **The setting.** A device's settings (docs/specs/device-settings.md) gain `label`: null, which
   shows the friendly name, or text trimmed to 1 to 60 characters with no control characters
   (`clean_text` in `app/src/zbui/text.py`, as location names are). Stored per device, keyed by
   IEEE address, so a rename keeps it.
2. **Before and after the switch.** Before the device-settings switch, the file's label applies
   as today. After it, the stored label applies and the file's labels are ignored; the start
   warning that counts the file's ignored per-device entries counts labels too.
3. **The switch** copies `devices.<key>.label` with the device's other settings, resolving the
   key as it does today. A file label empty after trimming is no label: not copied, not
   refused, and not a setting (`""` shows the friendly name today; a blank label, which shows
   nothing today, shows the friendly name once copied). Any other label that `clean_text`
   refuses (over 60 characters, a control character) is listed in `invalid` as
   `devices.<key>.label: <reason>`, which refuses the switch as other invalid entries do. An
   entry with a label that is not blank counts as holding a setting, so an unresolved one is
   listed in `unresolved`.
4. **An install already switched** gets its labels copied once, at start, when device settings
   are in the database and the `kv` row `device_settings.labels` is absent. It resolves keys
   as the switch does, against the devices zbui has stored as in Zigbee2MQTT's device list
   (restored before this step): each device takes the entry `Device.override` picks (friendly
   name first, then IEEE address), and any other key with a label is unresolved. A label is
   copied where the switch would copy it (an empty one is no label), into the device's existing
   settings, keeping its other fields. Unresolved keys and refused labels are named in one
   warning and not copied, and are not tried again: an admin sets those labels on the device's
   page. The copies, the `kv` row and one audit row (actor `zbui`, action
   `device_settings.labels`, detail `{"copied": n, "unresolved": [...], "invalid": [...]}`) are
   written in one transaction. The switch (Behavior 3) writes the same `kv` row, so a switched
   install never copies twice, and a later edit of the file's labels changes nothing.
5. **Changing.** `PATCH /api/v1/devices/{id}/settings` takes `label` (`StrictStr`, or null to
   show the friendly name). It is stored, audited (`device.settings`, `label` in its detail) and
   published (`site`) as the device's other settings are, in the route's existing refusal
   order. `PATCH` answers the stored value as `DeviceSettingsOut.label`, and `GET /devices` and
   `GET /devices/{id}` as `DeviceOut.stored_label` (null when none, and always null before the
   switch). `DeviceOut.label` stays the name shown: the label in force, or else the friendly
   name.
6. **Where it shows.** The four readers in Problem read the label through `DeviceSettings`, so
   once the switch is made the stored label is what the API, the device list's order and panels
   show. Active alerts (`AlertOut.device_label`) read it live, so a relabel shows on them at
   once; alert events already stored and push notifications already sent keep the label they
   were written with.
7. **Renaming.** After the switch, a file entry no longer counts toward a rename's `name_refs`
   for its label (it still counts for its location while locations come from the file).
   `id_label` in `GET /devices/{id}/name` is the device's stored label after the switch, and
   `devices.<IEEE>.label` before it, as today. The rename form says "After the rename, zbui
   shows this device as <label>." when it is set.
8. **The UI.** On a device's page, the admin's device settings (`DeviceSettings.svelte`) gain a
   "Label" field first: an input showing `stored_label`, empty for none, with the hint
   "Blank shows its Zigbee2MQTT name, <friendly name>.", and a **Save label** button. Saving
   sends the trimmed text, or null when blank, and announces "Label saved."; a refusal shows
   under the field. An edit is kept across reloads of the device list, as the stale-after
   field's is.

## Threat model

**What crosses the boundary:** requests from signed-in browsers to `PATCH
/devices/{id}/settings`. A label an admin sets is shown to every user and in push
notifications; the page renders it as text.

**Refused:**

1. A viewer or operator setting `label`: 403, nothing written (the route's existing admin
   check).
2. An unknown device: 404. Before the switch, or for a device not in Zigbee2MQTT's device list:
   409. Nothing written (existing).
3. A label empty after trimming, over 60 characters, holding a control character, or not a
   string: 422, nothing written.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so there is no scanning finding to file.

## In scope

Behaviors 1 to 8, done when the acceptance criteria pass.

## Acceptance criteria

Backend tests go in `app/tests/test_device_settings.py` (on the TimescaleDB list) and
`app/tests/test_rename.py`. Before the change `DeviceSettingsIn` forbids unknown keys, so each
refusal test asserts the reason, not only the status.

1. `PATCH` stores a label and null, each with one `device.settings` audit row, answers it and
   publishes `site`; `GET /devices` and `GET /devices/{id}` answer it as `label` and
   `stored_label`, and after null the friendly name and null; before the switch `stored_label`
   is null; it survives a restart and a rename.
2. Each refusal of the Threat model, with a test that fails when its check is removed; 60
   characters accepted and 61 refused; surrounding spaces trimmed.
3. The switch copies a label keyed by friendly name and one keyed by IEEE address, lists a
   refused label in `invalid` and refuses, and lists an unresolved label-only entry in
   `unresolved`.
4. Start on an install already switched copies the file's labels once: the audit row and `kv`
   row are written; an unresolved key and a refused label are warned about and not copied; a
   second start, and a start after editing the file's labels, copy nothing. An install not yet
   switched copies nothing at start. A device with settings already stored keeps them; a
   shadowed IEEE-keyed label is unresolved; an empty file label is not copied and not refused.
5. After the switch, an alert raised for a labelled device, the device list's order and a
   panel's line read the stored label, and the file's label is ignored. A relabel shows at once
   on an active alert (`AlertOut.device_label`), while its stored event keeps the old label.
6. Rename: after the switch `id_label` is the stored label and a file entry holding only a label
   is not in `name_refs`; before it, as today.
7. The migration adds the column; its downgrade drops it and deletes the `kv` row
   `device_settings.labels`, so an upgrade after a downgrade copies the file's labels again;
   `test_migrations.py` covers both.
8. The "Label" field: shows the stored label, saves trimmed text and null, announces, shows a
   refusal, keeps an edit across reloads. The rename form's sentence. Component tests.
9. e2e, after the device-settings switch: the labels from the e2e config still show; an admin
   relabels a device and the dashboard shows the new label, clears it and the friendly name
   shows, then sets the original label back for the tests after it.
10. Docs and code text: CHANGELOG; the plan's S8 row; a superseding note in
    docs/specs/device-settings.md, whose text says `label` keeps working from the file after the
    switch and that `name_refs` counts a label, and which covers every such passage (its Behavior's
    "Source", Out of scope, Assumptions and criterion 15); docs/architecture.md's sentence that
    `label` is unaffected by the switch; README's config row; ADR-0018's header (amended by
    ADR-0024), whose "Per device" bullet says `label` is covered by ADR-0016;
    `config/zbui.example.yaml`'s comment on `label`; the module docstring of
    `app/src/zbui/device_settings.py`; the PATCH route's description; `DeviceSettingsIn`,
    `DeviceSettingsOut`, `DeviceOut.stored_label` and `DeviceNameOut.id_label`; the "nothing to
    change" message; `docs/api/openapi.json`; the web `Device` type's required `stored_label` and
    every test fixture building a `Device`; and this spec's Status.

## Out of scope

* Renaming in Zigbee2MQTT (ADR-0016), and the adoption flow's naming of a new device.
* Per-user labels, and labels for anything but devices.
* `location` under `devices.<key>`, which the location switch already moves.

## Deferred

None.

## Assumptions

* Stored in a nullable `label` column (60 characters) on `device_settings`, migration 0014,
  after U7's 0013 (PR #173, which this PR is stacked on).
* Labels the one-time copy cannot resolve are dropped with a warning rather than retried: a
  retry at each start would overwrite labels set in zbui since.
* The one-time copy at start is recorded with actor `zbui`, as no admin made it.
* A label equal to the friendly name is stored as given, not folded into null.
