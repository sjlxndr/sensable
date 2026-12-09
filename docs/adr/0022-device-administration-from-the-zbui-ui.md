---
status: accepted
date: 2026-12-03
---

# Device administration from the zbui UI, on an Administration page

Amends [ADR-0015](0015-pairing-from-the-zbui-ui.md) and [ADR-0007](0007-z2m-frontend-lan-only.md)
in phase 3, which brings re-interview and reconfigure into the zbui UI; phases 1 and 2 amend
neither.

Amended by [ADR-0023](0023-track-what-zbui-asked-for.md): phase 3's re-interview and reconfigure
answer at once and are tracked in the background
([docs/specs/maintenance-tracking.md](../specs/maintenance-tracking.md)).

Amended by [ADR-0031](0031-firmware-updates-as-a-transport-capability.md): OTA firmware
is also available in the Sensable UI, as a transport capability behind its own flag.

## Audience

The owner, who settled the decisions below, and whoever writes each phase's spec, who takes
the goal, the phase order and the conflicts from here.

## Context and Problem Statement

The requirement as stated by the owner (2026-12-03): the device functions an admin otherwise
reaches from the command line should be available in the web UI for admins, on a new
administration page. "Command line" here means device work, such as adopting a device; it does
not mean the `./zbui` script's Docker commands (`up`, `down`, `logs`, `backup` and the rest),
which stay on the host. A second requirement from the same day: panel configuration moves to
the administration page and off the location page.

"Adopting a device" covers both of:

* **Setting up a device that has joined**: its name, location and device settings, which today
  sit in separate places on the device page, while the pairing card only lists what joined.
* **Zigbee2MQTT's network functions**, which today need its frontend or a `mosquitto_pub` to
  `bridge/request/...`: re-interview, reconfigure, OTA firmware, bindings, groups, block.
  ADR-0015 kept these out of the zbui UI.

Admin-only work is scattered today: pairing, locations, the device settings switch with the
hidden devices list, and panels without a location sit on Settings among each user's own
preferences; the panel editor sits at the end of each location page.

## Phases

Each phase gets its own spec, branch and PR, in this order:

1. **The Administration page**: a new page for admins holding pairing, locations, device
   settings and panels without a location, moved from Settings, and the panel editor, moved
   from the location page ([docs/specs/admin-page.md](../specs/admin-page.md)).
2. **Adoption**: set up a joined device (name, location, device settings) in one place on the
   Administration page ([docs/specs/device-adoption.md](../specs/device-adoption.md)). The
   owner chose one place, with the device page's controls each saving on its own, over one form
   with one Save (2026-12-03).
3. **Zigbee2MQTT network functions**: re-interview and reconfigure, with no feature flag
   (Decided, below), and the two `bridge/request/` grants they need
   ([docs/specs/z2m-maintenance.md](../specs/z2m-maintenance.md)).

## Where these conflict

* **Phase 3 against ADR-0015 and ADR-0007.** Before phase 3, ADR-0015 and ADR-0016 together
  granted the `zbui` MQTT user exactly three `bridge/request/` topics, and ADR-0015 kept OTA,
  bindings, groups, reconfigure and re-interview in the Zigbee2MQTT frontend, which ADR-0007
  keeps LAN-only by default. Each function phase 3 adds widens that grant and puts it behind the
  public route. Settled per function in phase 3's spec, with its own threat model
  ([docs/specs/z2m-maintenance.md](../specs/z2m-maintenance.md)): two more grants,
  `device/interview` and `device/configure`, making five; OTA, bindings and groups stay in the
  Zigbee2MQTT frontend.
* **Editing a panel away from where it is drawn.** On the location page an admin sees the
  panel change as they save it. On the Administration page they do not, so the editor needs a
  way to the location page that draws it.
* **Bottom navigation on a phone.** A fourth item for admins narrows every item on a small
  screen; viewers and operators keep three.
* **Docs that give a path to a section.** `docs/hardware-day.md` and `docs/architecture.md`
  send operators to **Settings → Pair devices**, **Settings → Locations** and **Settings →
  Device settings**; each path changes with phase 1.

## Decided

* One page, `/admin`, for every admin-only function, so Settings holds only what each user
  sets for themselves and what the site reports about itself (About).
* The API's role checks do not change: the page is a place in the UI, not a new permission.
* A device is not yet adopted while its friendly name is still its IEEE address, or while it has
  no location and locations are managed in zbui; hidden devices are not counted, and nothing
  is stored (owner, 2026-12-03; phase 2's spec).
* Phase 3 brings two Zigbee2MQTT functions into zbui: re-interview and reconfigure. OTA
  firmware, bindings, groups and blocking on remove stay in the Zigbee2MQTT frontend (owner,
  2026-12-03).
* Neither has a feature flag: like rename (ADR-0016), they need only the `admin` role, and the
  `zbui` user's grant for them does not depend on the config (owner, 2026-12-03).

## Open decisions

None.
