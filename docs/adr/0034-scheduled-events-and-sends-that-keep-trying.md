---
status: proposed
date: 2026-12-14
---

# Scheduled events set an output once, and every automation send keeps trying on a back-off

Builds on [ADR-0027](0027-rules-act-while-true-with-a-winner-a-fallback-and-a-pause.md), whose
rules act while true. The behavior is specified in
[docs/specs/scheduled-events.md](../specs/scheduled-events.md).

## Audience

Whoever changes how Sensable decides what to send a controlled device and when to send it again,
and whoever reviews why a light did, or did not, switch at its time.

## Context and Problem Statement

The owner (2026-12-14) asked to turn a light on or off at a time, and at sunrise or sunset, and
for those commands to be "state aware": a command a device does not honor is sent again, with an
alert if it keeps failing. ADR-0027's rules read sensors and act while their condition holds;
nothing acts on the clock. A rule's command is tried once per wanted value until the device
reports, so a silent device is never tried again and a chatty one that ignores `/set` is tried
every 45 s with no end (#193).

## Considered Options

* Events that set the output once at their time, beside the rules; one back-off for every
  automation send; later, an alert after a set time without the device following (#317).
* Windows that hold the output for a period, as rules do.
* Events only retried, leaving rules as they are.

## Decision Outcome

Chosen option: the first (owner, 2026-12-14, in two answers). An event that acts once lets a hand
switch stand until the next event, which is what a person expects of a light; a window would undo
the hand switch when the pause ends, and "off at 11:00 pm" would need a second window. Rules keep
coming first: an event's value is wanted only while no rule, fallback or winner asks for one,
so ADR-0027's guarantees for a heater hold.

Every send uses one back-off (1, 2, 4, 8, 16, then every 30 minutes), whatever the device
reports, so a silent device is still tried and a chatty one is not flooded. Each output records
when it started trying and how many tries it has made. An alert on that, fired when a device has
not followed for a set time rather than after a count of tries (the count in a given time depends
on the back-off and the device), follows in #317.

### Consequences

* Good: a missed event (a bulb without power, Sensable down) is put right when the device returns
  or at startup: the value an event set is stored until the device follows it, and the latest
  event missed while Sensable was down acts at startup.
* Good: `automation.set` rows are bounded, about 50 a day for a device that never follows.
* Bad: sunrise and sunset need the site's latitude and longitude, a setting the site did not have
  and which only admins see.
* Bad: a device that follows slowly is tried less often than before: the second try starts a
  minute after the first did, about 15 s after the tracker's three sends end.
* Bad: until #317, a device that does not follow is visible only on its device page.
