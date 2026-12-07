---
status: accepted
date: 2026-12-06
---

# Rules switch on/off controls while true, with a winner, a fallback and a pause

Builds on [ADR-0010](0010-device-control-feature-flag.md): rules send commands only while device
control is on. Uses [ADR-0023](0023-track-what-zbui-asked-for.md)'s tracker for what they send.
The behavior is specified in [docs/specs/automations.md](../specs/automations.md).

## Audience

Whoever changes how zbui decides what to send a controlled device, and whoever reviews why a
heater did, or did not, switch.

## Context and Problem Statement

The owner (2026-12-06) asked for "conditional changes to the controls. Example: Lower
thermometer goes below 55, heater plug turns on. Upper thermometer goes over 65, heater plug
turns off. There would have to be some kind of contention resolver". Two rules on one plug can
ask for opposite values at once; a sensor can go quiet; a person can switch the plug by hand at
the plug or in Zigbee2MQTT; and an app command and a rule can disagree. Each needs one answer,
and the plug drives a heater, so an answer that leaves it in the wrong state for long matters.

## Considered Options

* Rules act while their condition holds; each output names the value that wins a
  disagreement, and a fallback for while any of its sensors is quiet; a hand switch pauses the
  output's rules for a time; an app command ends the pause.
* Rules fire once when their condition becomes true, the latest winning.
* Rules act while true, ordered by an admin-set priority per output.

## Decision Outcome

Chosen option: the first (owner, 2026-12-06, in four answers). A rule acting while true keeps
correcting the plug, so a missed command or a change made while zbui was down is put right at
the next evaluation; firing once on a crossing can leave a heater off while it is cold. For an
on/off output a priority order gives the same results as a winner value with more to set up.

Quiet means what it means for alerts: removed, offline, or no report within the stale-after
time, and then until the next real report. While any of an output's rules reads a quiet
sensor, the output goes to its fallback, because acting on the other rules alone, or leaving
the plug as it is, can hold the heater in the wrong state with no limit.

A hand switch is a report of a value no zbui command asked for. It pauses the output's rules,
for an hour by default, so a person can override them, and the pause ends by itself because a
forgotten override would leave the heater unmanaged. A command from the app ends the pause and
starts none (owner, 2026-12-06): it is a request to the system that runs the rules, so a rule
that holds the other way may undo it, and the device page says so beside the control.

### Consequences

* Good: what the output should be is a function of the latest readings, its settings and its
  pause, evaluated on every report, every availability change and every 30 s, so it recovers
  from lost commands and restarts without a history.
* Good: an output never toggles; a `TOGGLE` command for one is refused, since it cannot be
  told apart from a hand switch.
* Bad: an app command is undone while a rule holds the other way; turning device control off
  is the way to stop every rule at once.
* Bad: a change the plug makes itself, such as its power-on behavior after a power cut too
  short for Zigbee2MQTT to mark it offline, counts as a hand switch and pauses the rules until
  the pause ends.
* Neutral: nothing acts while zbui is down; the heater's own thermostat is the backstop.
