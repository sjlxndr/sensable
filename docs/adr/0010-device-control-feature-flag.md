---
status: accepted
date: 2026-11-26
---

# Device control built in v1, disabled by default

Amended by [docs/plans/configurability.md](../plans/configurability.md), decision D5: control
stays off by default, but an admin turns it on from the zbui UI rather than in
`config/zbui.yaml`, so turning it on no longer takes host access.

Amended by [ADR-0026](0026-remote-settings-behind-a-transport-interface.md): device control
also changes the settings stored on a device.

Its "state verification after commands" is designed in
[ADR-0023](0023-track-what-zbui-asked-for.md).

## Context and Problem Statement

Writable devices (plugs, valves) can be commanded via `<base>/<name>/set`. Control increases the impact of a bug or stolen session.

## Considered Options

* Read-only, design only
* Built, off by default
* Built and enabled

## Decision Outcome

Chosen option: "Built, off by default (`features.control: true` enables it)". Gets the command path, role model and audit trail built and tested without exposing control until the operator opts in.

### Consequences

* `operator` role; confirmation for risky actions; audit log; CSRF protection; state verification after commands.
* Mosquitto ACL grants the app write to device commands only: `<base>/+/set`, `<base>/+/+/set` and `<base>/+/+/+/set`, which cover names with up to two `/`. [ADR-0015](0015-pairing-from-the-zbui-ui.md) adds two bridge request topics, [ADR-0016](0016-rename-devices-from-the-zbui-ui.md) a third and [ADR-0022](0022-device-administration-from-the-zbui-ui.md) two more.
