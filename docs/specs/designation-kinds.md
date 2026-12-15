# Spec: device kinds an admin makes in Sensable

Status: draft (issue [#312](https://github.com/sjlxndr/sensable/issues/312)).

Builds on [kind-add-ons.md](kind-add-ons.md) (the designation type contract),
[designation-applies.md](designation-applies.md) (which devices a type applies to),
[chart-panel.md](chart-panel.md) (running periods and shading) and
[admin-page.md](admin-page.md) (the Admin page's sections).

## Requirements as stated by the owner

* "I want to assign new kinds in the UI. This means adding things like lights, arbitrarily, vs
  'powered appliance' which is the only kind available now" (2026-12-14).
* Asked what a kind made in the UI does beyond its name, the owner chose: it "shows in
  Designation, shades on/off periods on charts, bulbs included" (2026-12-14).

## Audience

The owner, who makes kinds on the Admin page and gives them to devices on each device's page;
whoever builds this, who takes the behavior, contracts and acceptance criteria from here; the
gate reviewer.

Conflicts among the stated constraints, and how this spec settles each:

* **Kinds made at runtime against ADR-0014.** [kind-add-ons.md](kind-add-ons.md) decisions 1
  and 2 make designation types code, compiled into the image. A kind an admin makes is data, not
  code: a name, whose behavior is an installed type's. Nothing an admin sends chooses or loads
  code, so the decisions stand.
* **Bulbs included, against designation-applies.md.** That spec limits the powered-appliance
  type to devices that supply power (a switch), because the type says what the device powers.
  A bulb does not power a light; it is one. So kinds an admin makes use a new installed type,
  `running`, which applies to any device with a stored numeric or binary property, and the
  appliance's rule stays as it is.
* **Core names no type, but core must store kinds and check them.** A type's contract says
  whether it is **kinded**: offered once per kind an admin made, its designations carrying
  `device_kind`, the kind's id. Core stores the kinds, checks `device_kind` and counts its uses;
  the type declares the field and copies it, and otherwise knows nothing of kinds. Core's tests
  use a throwaway kinded type, so they pass with every type folder deleted (kind-add-ons.md
  decision 3).
* **Shared running rule, against "removing a type is deleting its folder".** The `running` type
  runs on the appliance's rule. Rather than one type folder importing the other, the rule's code
  moves into core's designation packages, which name no type, and both types use it.
* **Device settings in the config file.** Kinds live in the database only, so they are managed
  only while device settings are managed in Sensable, as designations set on a device's page
  already are, and a kinded designation cannot be written in the config file.

## Terms

* A **device kind** (on the pages, a **kind**) is an admin-made name such as `Light`, with an id
  derived from it (`light`), stored in the database.
* A **kinded type** is a designation type whose contract sets `kinded`. The only one installed
  is `running`; `powered_appliance` is not kinded.
* A **kinded designation** is a designation of a kinded type. It carries `device_kind`.
* A device's **stored properties** are its numeric and binary properties that are not derived
  (`PropertySpec.derived`): derived properties are computed for display and never stored, so
  they have no readings to run on.

## Behavior

### The running rule moves to core

1. The appliance's running rule moves out of its folder: `cycles.py` and `queries.py` in
   `app/src/sensable/designations/types/powered_appliance/` become
   `app/src/sensable/designations/running.py` and `app/src/sensable/designations/queries.py`;
   the web helpers the two types share (the property-and-threshold fields and the row text) move
   to `web/src/designations/threshold.ts` and `web/src/designations/ThresholdFields.svelte`,
   whose field labels and property choices are props (the appliance passes its
   `designationProperties`, the `running` type its stored ones). The powered-appliance type uses
   them and behaves exactly as before; `appliance.ts` keeps exporting what its tests import, so
   they pass unchanged.

### The `running` designation type

2. A new installed designation type, folder `running` on both sides
   (`app/src/sensable/designations/types/running/`, `web/src/designations/types/running/`),
   kinded. Its designation is `{kind: "running", device_kind, name, property, above}`: running
   while `property` reads strictly above `above`, with the appliance's periods
   (chart-panel.md, "Running periods"). Its web `label` and `term` are `Kind` (shown only where
   no kind's name is at hand); its server `check_config` refuses nothing, since core refuses the
   type in the config file first (Behavior 17).
3. It applies to a device with at least one stored numeric or binary property, on both sides
   (designation-applies.md: the two sides agree). Its server `check` refuses another device with
   422 "designation: a kind needs a device that reports a number or an on/off value"; refuses a
   `property` that is not a numeric or binary property of the device with the appliance's
   `designation.property` refusal (`check_property`); and refuses a derived one with
   "designation.property: <property> is computed by Sensable and has no readings". The
   appliance's own choices and checks are unchanged.
4. Its fields are **Name** (what the device is called on charts, for example `Porch light`;
   trimmed, 1 to 60 characters, the appliance's rule), **Property** (the device's stored numeric
   and binary properties) and **Running above** (with the property's unit, and the hint "On is 1
   and off is 0." for a binary property). For a device without a designation the working value
   is: name empty; the first non-diagnostic binary property, else the first non-diagnostic
   numeric one, else the first choice; and `above` 0.
5. Its device page row is the appliance's text (`describe` in its `appliance.ts`): the name,
   then "running while", the property's label in lower case, "is above" and the threshold with
   its unit, as in "Grow light, running while temperature is above 0 °C"; the row's heading is
   the kind's name (Behavior 13).

### Device kinds

6. Device kinds are kept in a new table, `device_kinds` (`id` primary key, `name`), added by
   migration `0020_device_kinds`, which only adds a table (expand-contract, ADR-0032).
7. `GET /device-kinds` answers every kind, `{id, name, used_by}`, sorted by name ignoring case.
   `used_by` is how many devices in their transports' device lists carry a designation of that
   kind, counted from the device settings held in memory. Any signed-in user may read it.
8. `POST /device-kinds` with `{name}` adds a kind, 201. The name, trimmed, must be 1 to 40
   characters (422 "name: must be 1 to 40 characters", checked first), have no control
   characters (`clean_text`'s refusal), and be unlike every other kind's name ignoring case (409
   "a kind named <name> exists"). The id is `slug(name, "kind")` (`app/src/sensable/slug.py`),
   with `-2`, `-3` and so on added while taken. At most 100 kinds: the 101st answers 409 "at
   most 100 kinds".
9. `PATCH /device-kinds/{id}` with `{name}` renames a kind under the same rules, the kind
   itself excluded from the repeat check, so a change of case alone is a rename. The id stays,
   so every designation of the kind shows the new name.
10. `DELETE /device-kinds/{id}` removes a kind, 204. While a device in its transport's device
    list carries a designation of the kind, it answers 409 "<name> is the kind of <labels>:
    remove their designation first", naming those devices by label. A designation of the kind on
    a device no longer in any device list, which cannot be edited, is removed with the kind and
    counted in the audit row.
11. An unknown id answers 404 "no such kind" to `PATCH` and `DELETE`. Writes need the admin role
    and device settings managed in Sensable, else 409 "device kinds are managed in Sensable once
    device settings are". Writes hold `DeviceSettingsAdmin`'s lock, the one device settings
    writes hold, so a kind cannot be removed while a designation of it is being saved. Each write
    adds an audit row (`device_kind.add`, `device_kind.rename`, `device_kind.remove`) naming the
    admin, the id and the name, and publishes the `site` event, on which open pages reload the
    kinds with the site (`web/src/lib/state.svelte.ts`, `reloadSite`).

### Designations of a kind

12. The web keeps the kinds in its app state, loaded with the site and reloaded on the `site`
    event. The `Designation` type (`web/src/lib/types.ts`) gains an optional `device_kind`.
13. On a device's page, the Designation form's kind list
    (`web/src/components/DeviceSettings.svelte`) offers each installed type that applies to the
    device, as today, except that a kinded type is offered once per kind, labeled with the
    kind's name, sorted by name, after the other types. Each option's value is the type, or
    `<type>:<kind id>` for a kinded one. A stored kinded designation preselects its own option;
    one whose kind is not in the list (removed meanwhile) is offered under its kind's id. A kinded
    option's hint is its type's `hint`, which for `running` is "What this device is, named on
    charts that shade the periods it is on." The device page's row heading for a kinded
    designation is its kind's name, or its id when the kind is not in the list.
14. Saving a kinded designation sends `PATCH /devices/{id}/settings` with the type's `write`
    result and `device_kind`, which core adds. The server refuses with 422:
    * `device_kind` on a type that is not kinded: "designation.device_kind: only a kind made in
      Sensable takes one", raised by core's `validate` (`app/src/sensable/designations/kind.py`)
      before the type's model, whatever that model does with extra fields;
    * a kinded type's designation without `device_kind`: pydantic's missing-field error at
      `designation.device_kind`;
    * one naming no kind: "designation.device_kind: no such kind", raised by core after the
      type's `check`.
15. A device a kinded type applies to, while no kind exists and no other type applies, shows "Add
    a device kind on the Admin page to give this device one." in the Designation form's place. A
    device no type applies to shows no Designation form, as today.
16. A chart shades a kinded designation's running periods under its `name`; the chart kind reads
    only a designation's `name` and `periods` (kind-add-ons.md). Its editor's line for a site
    with no designations, "No device carries a designation. Give one to a plug on its device
    page.", becomes "No device carries a designation. Give one on a device's page.", since more
    than plugs can carry one now.
17. A kinded designation in `config/sensable.yaml` fails config validation, at startup as today
    for an uninstalled type, with "devices.<key>.designation.kind: a kind made in Sensable cannot
    be set in the config file": core's `validate`, called for a config designation with the
    config's `Model`, refuses a kinded type at `kind`, as it refuses an uninstalled one. The
    config file's JSON Schema (`config/sensable.schema.json`) leaves kinded types' models out of
    the designation's `oneOf` and its `$defs`.

### The Admin page

18. While device settings are managed in Sensable, the Admin page has a **Device kinds** section
    after Locations (admin-page.md's order gains it). It shows the line "Built in: <labels>.",
    listing the labels of the installed types that are not kinded (omitted when there are
    none), then each kind with its name and how many devices use it, a **Rename** form and a
    **Remove** button, and an **Add a kind** form. Remove is disabled while the kind is in use,
    with the reason beside it ("Used by 2 devices"). Errors show in the section's alert banner;
    a status line announces "Kind added.", "Kind renamed." and "Kind removed.". The section
    meets CONTRIBUTING's UI rules (WCAG 2.2 AA, 44 px targets, no box overflow).

## Contracts

* `DesignationType` (server, `app/src/sensable/designations/kind.py`) gains
  `kinded: bool = False`. A kinded type's `Model` and `ModelIn` declare `device_kind: str`, and
  its `check` copies it into the `Model`. `installed()` in that file refuses, at startup, a kinded
  type whose models lack the field.
* The web `DesignationTypeOf` (`web/src/designations/kind.ts`) gains `kinded?: true`. For a
  kinded type, core adds the picked option's kind id to the `PATCH` body as `device_kind`; the
  type's `write` does not return it.
* kind-add-ons.md's "Backend designation type" and "Web designation type" each carry a line for
  `kinded`.

## Scope

### In scope

Acceptance criteria, each with a test:

1. The running rule's move: the powered-appliance tests pass unchanged on both sides.
2. The `running` type, in its folders: applies to a device with a stored numeric or binary
   property and not to one without (a derived-only device included), on both sides with the
   same device shapes; refuses others (Behavior 3); its working value's default property
   (Behavior 4); its periods for a binary property going 1, 0, 1.
3. Core, with a throwaway kinded type in `app/tests/kinds/` and `web/src/testing/probes.ts`, so
   `.github/kind-removal` stays green:
   * `GET /device-kinds` sorted by name with `used_by`, for a viewer too;
   * `POST`, `PATCH`, `DELETE`: add, rename (a case-only rename included), remove; slug ids with
     a suffix when taken; trimmed names; audit rows; the `site` event;
   * `PATCH /devices/{id}/settings` with a kinded designation, valid and each refusal in
     Behavior 14;
   * removal with a designation on a device off the device lists (Behavior 10);
   * `installed()` refusing a kinded type without `device_kind` (the test patches `discover`,
     since the throwaway type reaches the app through `create_app(types=...)`);
   * the web app state reloading the kinds on the `site` event;
   * a kinded designation in the config file refused (Behavior 17), and the config schema
     without kinded types.
4. Refusals, each shown failing first: a viewer's write (403) and a request without an identity
   (401), both before body validation; an empty, 41-character, 61-character or
   control-character name (422); a
   repeated name ignoring case (409); the 101st kind (409); removing a kind in use (409, naming
   the devices); an unknown id (404); any write while device settings are in the config file
   (409).
5. The Designation form (component tests, with the throwaway type): one option per kind, labeled
   by name; preselection of a stored kind; a removed kind offered by id; the hint with no kinds
   (Behavior 15); saving sends the picked kind's `device_kind`, on a new designation and on a
   change of kind; the device page row's heading. The chart editor's new line for a site with no
   designations (Behavior 16).
6. The Admin section (component tests): the built-in line from installed types, kinds with
   counts, add, rename, remove, Remove disabled in use, each announcement.
7. e2e, after `test_manage_device_settings` has moved device settings into Sensable: an admin
   adds the kind **Light**, designates `greenhouse_th` (which carries no designation) a **Light**
   named `Grow light` following its temperature, sees the row headed **Light**, sees **Light**'s
   Remove disabled while in use, removes the designation, then removes the kind.
8. `docs/api/openapi.json` and `config/sensable.schema.json` regenerated; the migration tested
   in `app/tests/test_migrations.py`; the new core storage test file in the TimescaleDB list in
   `.github/local-suite` and AGENTS.md; CHANGELOG's next section, admin-page.md's section
   order and docs/architecture.md's designation lines updated.

### Out of scope

* A kind choosing a behavior other than `running`, or a behavior per kind.
* Icons, colors or a hand-set order for kinds.
* Grouping or filtering devices by kind on the Devices page.
* Kinds in `config/sensable.yaml`.
* Any change to what the powered-appliance type does or which devices it applies to.

### Deferred

None.

### Assumptions

* A kind's behavior is the appliance's running rule on any stored numeric or binary property,
  so a bulb's `state` above 0 shades the periods it is on.
* Kind names are 1 to 40 characters (shorter than a location's 60, since they label an option)
  and unique among kinds ignoring case. A kind may share a built-in type's label; nothing
  refuses it.
* Kinds sort by name; nothing orders them by hand. At most 100.
* Removing a kind in use is refused rather than removing its designations, except on devices no
  longer listed, whose designations cannot be edited.
* The kind list is readable by viewers, since the device page row's heading needs a kind's name.
* A designation's own name stays required, so a chart still says which light, not only that it
  is one.
* A kinded designation in the config file fails startup whatever the settings source, as an
  uninstalled type's does today, so a file error never hides.
* The two sides' `kinded` flags agree by review and by the e2e; no test compares them.
* A kinded option's hint is the type's own `hint`, as for every type, so core holds no wording
  of a kinded type's.
* Kind writes check, in order: the role (401, 403), the body (422, `{name}` only, a string),
  device settings in Sensable (409), the id (404), the name's length and characters (422), the
  repeat (409, naming the existing kind's stored name), the cap (409), and for `DELETE` the
  devices using it (409, their labels sorted ignoring case and joined with ", ").
* `GET /device-kinds` answers `[]` while device settings are in the config file.
* The web reads the kinds apart from the rest of the site, and a failed read keeps the list it
  had, so a page still on this release after a `cutover` back, whose server has no
  `/device-kinds`, loads (ADR-0032).
* In the Designation form, the option picked holds while kinds are added or removed elsewhere,
  until the stored designation changes or its kind goes; another kind of the same type keeps the
  fields typed.
* `used_by` and the in-use refusal also count a stored designation whose type is not installed
  but whose JSON names the kind, and hidden devices, which are still listed.
* Removing a kind clears the designations on unlisted devices, deletes the kind and writes the
  audit row (`designations_removed`) in one transaction; a rename's audit row carries `from`.
* The lock is `DeviceKinds`' (`app/src/sensable/device_kinds.py`), which `DeviceSettingsAdmin`
  takes as its own, so both write under one lock.
* `validate` is told by its caller that a designation comes from the config file, rather than
  inferring it from the model's name.
* That a kind is not removed while a designation of it is being saved holds by the shared lock
  and by review; no test races the two.
* No ADR: ADR-0014 stands, and this spec records how kinds made at runtime fit it.
* During a blue/green switch the older color knows no `running` type: it keeps such a
  designation as stored and answers `designation: null` (kind-add-ons.md, "A kind that is not
  installed"), and ignores the new table.
* A Zigbee2MQTT bulb exposes `state` as a binary property with `value_on` and `value_off`, so it
  is stored as 1 and 0 (`PropertySpec.to_value`). No bulb is in the fixtures; a bulb whose
  `state` arrives typed otherwise would store nothing for it, so only its numeric properties
  could be followed.

## Threat model

Admins write kinds; every signed-in user reads them. What crosses: kind names an admin types,
which other users then see on device pages and charts, and `device_kind` in a settings `PATCH`.
What must be refused, each an acceptance criterion (3, 4):

* A write by a viewer or without an identity: refused by the admin dependency before the body is
  validated (401, 403).
* A name that is empty, too long, carries control characters, repeats another kind's ignoring
  case, or would make a 101st kind. Names render as text (Svelte escapes them), so markup in a
  name shows as typed.
* A designation naming no kind, `device_kind` missing on a kinded type, or present on another.
* Removing a kind in use; an unknown id.
* A kinded designation in the config file, where no kind can be checked.

The repository's local suite already runs gitleaks, `pip-audit` and `npm audit`.
