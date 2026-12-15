# Spec: device kinds an admin makes in Sensable

Status: draft (issue [#312](https://github.com/sjlxndr/sensable/issues/312)).

Builds on [kind-add-ons.md](kind-add-ons.md) (the designation type contract),
[designation-applies.md](designation-applies.md) (which devices a type applies to) and
[chart-panel.md](chart-panel.md) (running periods and shading).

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
  code: it is a name, and the behavior it uses is an installed type's. No code is chosen or
  loaded by what an admin sends, so the decisions stand.
* **Bulbs included, against designation-applies.md.** That spec limits the powered-appliance
  type to devices that supply power (a switch), because the type says what the device powers.
  A bulb does not power a light; it is one. So kinds an admin makes do not use the
  powered-appliance type, whose rule stays as it is. They use a new installed type, `running`,
  which applies to any device with a numeric or binary property.
* **Core names no type, but core must store kinds and check them.** Core learns from a type's
  contract whether the type is **kinded**: offered once per kind an admin made, with the kind
  recorded on each designation in a field core owns, `device_kind`. Core stores the kinds,
  checks `device_kind` and refuses removing a kind in use; the type knows nothing of kinds.
* **Device settings in the config file.** Kinds live in the database only, so they are managed
  only while device settings are managed in Sensable, as designations made on a device's page
  already are.

## Terms

* A **device kind** (or **kind**, on the pages) is an admin-made name such as `Light`, with an
  id derived from it (`light`). Stored in the database.
* A **kinded type** is a designation type whose contract says `kinded: true`. The only one is
  `running`. `powered_appliance` is not kinded.
* A **kinded designation** is a designation of a kinded type. It carries `device_kind`, the id of
  a device kind.

## Behavior

### The `running` designation type

1. A new installed designation type, folder `running` on both sides
   (`app/src/sensable/designations/types/running/`, `web/src/designations/types/running/`).
   Its designation is `{kind: "running", device_kind, name, property, above}`: running while
   `property` reads strictly above `above`, as the powered-appliance type's is, with the same
   periods (chart-panel.md, "Running periods").
2. It applies to a device with at least one numeric or binary property, on both sides
   (designation-applies.md's rule that the two sides agree holds). Its server `check` refuses
   another device with 422 and the detail "designation: a kind needs a device that reports a
   number or an on/off value", and refuses a `property` that is not one of the device's numeric
   or binary properties, as the powered-appliance type does.
3. Its fields are **Name** (what the device is called on charts, for example `Porch light`;
   trimmed, 1 to 60 characters, the appliance's rule), **Property** (the device's numeric and
   binary properties) and **Running above** (with the property's unit, and the hint "On is 1 and
   off is 0." for a binary property). For a device without a designation the working value is:
   name empty, the device's first binary property, else its first numeric one, and `above` 0.
4. Its device page row reads `<name>: <property> above <value>`, as the appliance's does; the
   row's heading is the kind's name (Behavior 11).

### Device kinds

5. Device kinds are kept in a new table, `device_kinds` (`id`, `name`), added by migration
   `0020_device_kinds`, which only adds a table (expand-contract, ADR-0032).
6. `GET /device-kinds` answers every kind, `{id, name, used_by}`, sorted by name
   (case-insensitive), where `used_by` is how many devices carry a designation of that kind.
   Any signed-in user may read it.
7. `POST /device-kinds` with `{name}` adds a kind; `name` is trimmed, 1 to 40 characters with no
   control characters (`clean_text`), and unique ignoring case: a repeat answers 409 "a kind
   named <name> exists". The id is `slug(name, "kind")` (`app/src/sensable/slug.py`), with
   `-2`, `-3` and so on added when taken. It answers 201 with the kind.
8. `PATCH /device-kinds/{id}` with `{name}` renames it, under the same rules; the id stays, so
   every designation of the kind shows the new name.
9. `DELETE /device-kinds/{id}` removes a kind no designation uses, 204. While one does, it
   answers 409 with the detail "<name> is the kind of <n> device(s): remove their designation
   first", naming none of the devices (Threat model).
10. Writes need the admin role, and device settings managed in Sensable: otherwise 409 "device
    kinds are managed in Sensable once device settings are", as locations do. Each write adds an
    audit row (`device_kind.add`, `device_kind.rename`, `device_kind.remove`) naming the admin,
    the id and the name.

### Designations of a kind

11. On a device's page, the Designation form's kind list
    (`web/src/components/DeviceSettings.svelte`) offers each installed type that applies to the
    device, as today, except that a kinded type is offered once per device kind, labeled with the
    kind's name, sorted by name, after the other types. The heading's hint for a kinded type is
    "What this device is, named on charts that shade the periods it is on." The device page's row
    heading for a kinded designation is its kind's name.
12. Saving a kinded designation sends `PATCH /devices/{id}/settings` with the type's `write`
    result and `device_kind`, which core adds. The server refuses with 422:
    * a kinded type's designation without `device_kind`: the field's missing error at
      `designation.device_kind`;
    * one naming no device kind: "designation.device_kind: no such kind";
    * `device_kind` on a type that is not kinded: "designation.device_kind: not allowed for this
      kind" (the type's model forbids the field).
13. A device the `running` type applies to, while no kind exists and no other type applies,
    shows "Add a device kind on the Admin page to give this device one." in the Designation
    form's place. A device no type applies to shows no Designation form, as today.
14. A chart shades a kinded designation's running periods under its `name`: the chart kind reads
    only a designation's `name` and `periods` (kind-add-ons.md). Its editor's line for a site
    with no designations, "No device carries a designation. Give one to a plug on its device
    page.", becomes "No device carries a designation. Give one on a device's page.", since any
    device a kind applies to can carry one now.
15. A designation of the `running` type in `config/sensable.yaml` fails the switch to managing
    device settings in Sensable, and config validation at startup, with
    "devices.<key>.designation.kind: a kind made in Sensable cannot be set in the config file".

### The Admin page

16. While device settings are managed in Sensable, the Admin page has a **Device kinds** section
    (after Locations): the line "Built in: Powered appliance, for devices with a switch.", then
    each kind with its name, how many devices use it, a **Rename** form and a **Remove**
    button, and an **Add a kind** form. Remove is disabled while the kind is in use, with the
    reason beside it ("Used by 2 devices"). Errors show in the section's alert banner; a status
    line announces "Kind added.", "Kind renamed." and "Kind removed.". The section meets the
    UI rules in CONTRIBUTING (WCAG 2.2 AA, 44 px targets, no box overflow).

## Contracts

* `DesignationType` (server, `app/src/sensable/designations/kind.py`) gains
  `kinded: bool = False`. A kinded type's `Model` and `ModelIn` declare `device_kind: str`; a
  type that is not kinded keeps forbidding extra fields, so `device_kind` fails there.
* The web `DesignationTypeOf` (`web/src/designations/kind.ts`) gains `kinded?: true`. For a
  kinded type, core reads `device_kind` from the stored designation and adds it to the `PATCH`
  body; the type's `write` does not return it.
* Core checks `device_kind` against `device_kinds` in `PATCH /devices/{id}/settings`, after the
  type's `check`, and counts uses for `used_by` and the delete refusal from the stored
  designations.

## Scope

### In scope

Acceptance criteria, each with a test:

1. The `running` type: applies to a device with a numeric or binary property, on both sides, with
   the same device shapes; refuses others with the detail in Behavior 2; its periods match the
   appliance's for the same readings (server tests, `running/tests/`; web tests in its folder).
2. `GET /device-kinds` lists kinds sorted by name with `used_by`, for a viewer too.
3. `POST`, `PATCH`, `DELETE /device-kinds`: add, rename, remove; the id is a slug with a suffix
   when taken; trimmed names; each write's audit row.
4. Refusals, each shown failing first: a viewer's write (403) and a request without an identity
   (401), both before body validation; an empty, too long or control-character name (422); a
   duplicate name ignoring case (409); removing a kind in use (409, with the count, no device
   named); any write while device settings are in the config file (409).
5. `PATCH /devices/{id}/settings`: a kinded designation saves with a valid `device_kind`;
   refused without one, with an unknown one, and with `device_kind` on a powered appliance
   (422, Behavior 12).
6. A config-file designation of the `running` type is refused at startup and by the switch
   (Behavior 15).
7. The Designation form offers one option per kind, labeled by name, for a device the `running`
   type applies to; none for a device it does not; the hint for no kinds (Behavior 13); saving
   sends `device_kind`; the device page row's heading is the kind's name (component tests).
8. The Admin section: lists kinds with counts, adds, renames, removes, disables Remove in use,
   announces each result (component tests).
9. e2e: an admin adds the kind **Light**, designates the simulated plug a **Light** named
   `Porch light`, sees the row, then sees **Light** refused removal while in use, removes the
   designation, removes the kind.
10. `docs/api/openapi.json` and `config/sensable.schema.json` are regenerated; the migration has a
    test in `app/tests/test_migrations.py`, and the new storage test file is in the TimescaleDB
    list (AGENTS.md, `.github/local-suite`).

### Out of scope

* A kind choosing a behavior other than `running`, or a behavior per kind.
* Icons, colors or ordering for kinds; reordering them.
* Grouping or filtering devices by kind on the Devices page.
* Kinds in `config/sensable.yaml`.
* Any change to the powered-appliance type or to which devices it applies to.

### Deferred

None.

### Assumptions

* A kind's behavior is the appliance's running rule on any numeric or binary property, so a
  bulb's `state` above 0 shades the periods it is on.
* Kind names are 1 to 40 characters (shorter than a location's 60, since they label an option)
  and unique ignoring case; ids are slugs, as locations' are.
* Kinds sort by name; nothing orders them by hand.
* Removing a kind in use is refused rather than removing its designations, so nothing an admin
  set is lost by one click.
* The kind list is readable by viewers, since the device page row's heading needs a kind's name.
* A designation's own name stays required, so a chart still says which light, not only that it
  is one.
* No ADR: ADR-0014 stands, and this spec records how kinds made at runtime fit it.
* During a blue/green switch the older color knows no `running` type: it keeps such a
  designation as stored and answers `designation: null` (kind-add-ons.md, "A kind that is not
  installed"), and ignores the new table.

## Threat model

Admins write kinds; every signed-in user reads them. What crosses: kind names an admin types,
which other users then see on device pages and charts, and `device_kind` in a settings `PATCH`.
What must be refused, each an acceptance criterion (4, 5, 6):

* A write by a viewer or without an identity: refused by the admin dependency before the body is
  validated (401, 403).
* A name that is empty, too long, carries control characters or repeats another ignoring case.
  Names render as text (Svelte escapes them), so markup in a name shows as typed.
* A designation naming a kind that does not exist, or `device_kind` where it does not belong.
* Removing a kind in use: refused, and the refusal gives a count rather than device names.
* A `running` designation in the config file, where no kind can be checked.

The repository's local suite already runs gitleaks, `pip-audit` and `npm audit`.
