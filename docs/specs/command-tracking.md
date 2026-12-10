# Spec: track device commands until applied

Status: implemented (PR #138). Phase 1 of
[ADR-0023](../adr/0023-track-what-zbui-asked-for.md), which settled the behavior's shape: an
intent per command, resent when no state matches it, three sends 15 s apart, ended once
applied, held in memory only (owner, 2026-12-03), and the assumptions listed there. This spec
fills in what ADR-0023 left to it.

Amended by [reads-and-live-events.md](reads-and-live-events.md): a read keeps an intent the page
changed while the read was in flight (Behavior 17).

Amended by [remote-settings.md](remote-settings.md): the commands route refuses a property a
transport lists as a setting of the device, which is changed and tracked as a remote setting.

## Audience

Whoever builds the change, who takes the behavior and the acceptance criteria from here, and the
gate reviewer. Operators land here to learn what "pending", "applied" and "not confirmed" mean on
a device page.

## Constraints and where they conflict

* **A match may be Zigbee2MQTT's own assumption.** With `optimistic` on (the default),
  Zigbee2MQTT publishes the value it sent as soon as the device accepts the command, so
  "applied" means accepted, not reported. With it off, only the device's own report can match,
  and a value the device rounds never matches, so a command that worked ends as not confirmed.
  ADR-0023 accepts both; the page says "applied", never "confirmed by the device".
* **A republish is not news, but it can be the answer.** `is_republish` marks a message whose
  every value zbui already holds, and `Ingest._state` skips it
  ([republished-state.md](republished-state.md)). When a command asks for the value the device
  already has, Zigbee2MQTT's optimistic answer is exactly such a message, and skipping it would
  end a command that worked as not confirmed. Republishes are therefore checked against intents.
  A republish can match only a value zbui already held, so it applies an intent only when zbui
  already believed the device was in that state; the retained message the broker replays on each
  subscribe and Zigbee2MQTT's cached state on its start are republishes of that kind.
* **Availability is a hint, not a fact.** A device Zigbee2MQTT reports offline may still take a
  command, and one reported online may not. zbui does not refuse a command to an offline device;
  the device page already disables its controls while the device is offline
  (`web/src/routes/Device.svelte`), and an API client that sends one gets the same tracking as any
  other.
* **The first send is the route's; the rest are zbui's.** The `command` route answers 403, 404,
  422 or 503 for a first send that cannot go out, and the caller sees why. A resend has no caller
  to answer, so a resend that cannot go out ends the intent as not confirmed.
* **Every client sees every intent's device.** The `events` stream has no per-user filter, and
  `Ingest._state` publishes every device's `state` events to every signed-in user, a hidden
  device's included. An intent says no more than the state it is waiting for, and carries no
  requester (ADR-0023). `GET /commands` leaves out what `GET /devices` leaves out; the stream does
  not filter intents, as it does not filter state.

## Terms

* **Intent**: what zbui asked one property of one device to become, from the first send until it
  ends. At most one is pending per device and property.
* **Pending**: sent, no state message has matched it yet, and it has sends or time left.
* **Applied**: a state message for the device, processed after the intent was recorded, carried
  the property with a matching value.
* **Not confirmed**: the last send's wait passed with no match, or a resend could not go out.
* **Replaced**: a newer command for the same device and property ended it.
* **Gone**: the device is no longer in Zigbee2MQTT's device list (`Device.removed` in
  `app/src/zbui/registry.py`).
* **Matching value**: where the property's `to_value` (`PropertySpec.to_value` in
  `app/src/zbui/catalog.py`) gives a number for both values, the numbers are equal; where it gives
  a number for only one, no match; where it gives none for either, their JSON encodings are equal.

## Behavior

### Tracking

1. The `command` route publishes the first send, then, once the publish has succeeded and with
   no await in between, records the intent for an absolute value and announces it
   (Behavior 12). If the publish fails (503), nothing is recorded and nothing is replaced. The
   intent records the device id, never its friendly name.
2. A new command for a device and property with a pending intent ends that intent as replaced
   when the new one is recorded. The replaced intent is announced before the new one.
3. A `TOGGLE` is published once and records no intent. Once its publish succeeds it ends any
   pending intent for that device and property as replaced (Behavior 2).
4. Every state message `Ingest._state` handles for a device is checked against that device's
   pending intents, including one it then skips as a republish (`is_republish`). The check runs
   before the republish return. A message processed after the intent was recorded counts
   (Assumptions).
5. When no state has matched it `resend_after` after a send, zbui sends it again, up to
   `max_sends` sends in all. `resend_after` after the last send, it ends as not confirmed.
6. Before each resend, zbui checks what can change while it runs: the device is not gone and not
   hidden, and MQTT is connected. A resend that fails a check, or whose publish raises, ends the
   intent as not confirmed. A resend publishes to the device's current friendly name, so a rename
   while pending does not lose it.
7. Resends are not audited; the route's one `device.command` audit entry covers the intent.
   The route writes it before the first send, so a command whose entry cannot be written is not
   sent, and a first send whose publish then fails (503) is still audited (issue #142; owner,
   2026-12-03). A rename differs: ADR-0016 audits only a published request, with its result. A
   command is audited first because one that cannot be audited must not go out, and a publish
   that fails partway may still have reached the broker.
8. An ended intent stays readable for `keep_ended` after it ends, then is dropped.
9. Nothing is stored. A restart of zbui drops every intent; nothing is resent after one. No
   criterion tests this: it is the absence of a table, and the change adds none.
10. One tracker lives in the app's services. It owns one asyncio task per pending intent,
    cancelled when the intent ends and when the app shuts down. Ended intents older than
    `keep_ended` are dropped whenever the list is read or an intent changes.
11. `resend_after` (seconds, default 15) and `max_sends` (default 3) are environment settings,
    `ZBUI_COMMAND_RESEND_AFTER` and `ZBUI_COMMAND_MAX_SENDS`, in `Settings`
    (`app/src/zbui/config.py`), as ADR-0023 asks. They reach the app only through its
    environment, which `.env` reaches through `./zbui setup`
    ([env-passthrough.md](env-passthrough.md)). `keep_ended` (5 minutes) is an attribute of the
    tracker, set in tests.

### The API

12. Every change to an intent (recorded, resent, ended) publishes a `command` event on the
    `events` stream carrying that intent.
13. `POST /devices/{id}/commands` answers 202 with `status` `"pending"` and the intent
    (`intent`) for an absolute value, or `status` `"sent"` and `intent: null` for a `TOGGLE`. Its
    refusals (403, 404, 422, 503) are unchanged, and a refused command leaves no intent and
    publishes no event.
14. `GET /commands` lists every intent zbui holds, pending and recently ended, for the viewer
    role and above, newest `created` first, leaving out intents for devices that are hidden or
    gone. Each intent: `id` (a random UUID), `device`, `property`, `value`, `status` (`pending`,
    `applied`, `not_confirmed` or `replaced`), `sends`, `max_sends`, `created` (when it was
    recorded),
    `deadline` (when the current wait ends, while pending, else `null`), `ended` (when it ended,
    or `null`). No requester and no friendly name. The `command` event carries the same shape.
15. The artifacts that describe the API change with it: `CommandOut` (whose `status` is
    `"sent"` only today), `docs/api/openapi.json` (`make openapi`), the event list in the `events`
    route's description, and a CHANGELOG line under Unreleased.

### The device page

16. Each control on the device page (binary properties only, as `controls` in
    `web/src/routes/Device.svelte` lists them) shows the intent with the latest `created` for its
    property, if any, in a status line beside the control (`role="status"`):
    * pending: "Turning on, waiting for the device (send 2 of 3)." (or "off");
    * applied: "Applied.";
    * not confirmed: "Not confirmed: the device did not report the new state. Check that it is
      powered and in range, then try again.";
    * replaced: nothing; the newer intent shows instead;
    * pending, 5 s or more past its deadline: the "No word from zbui" line (Behavior 18).
17. The page reads `GET /commands` on load, when the stream first opens, and on every reconnect,
    since an event published before the stream opened is missed, and applies `command` events
    as they arrive, keeping one copy of each intent by `id`. Where a read and an event disagree,
    an ended status wins over pending, and otherwise the copy with more `sends` wins. A read
    keeps the intents it lists and any the page changed, by `command` event or `POST` answer,
    while it was in flight ([reads-and-live-events.md](reads-and-live-events.md)).
18. For each pending intent, the page reads `GET /commands` once more 5 s after its `deadline`
    by the page's own clock, using a timer of its own, cancelled when the intent ends or the page
    closes. It does this at most once for each `deadline` value an intent carries. If that read
    returns the intent still pending with the same deadline, the page stops showing it as pending
    and shows "No word from zbui on this command; reload the page to check." It shows that line,
    not pending, for any copy of a pending intent whose deadline is 5 s or more past, from a
    read or a reconnect alike, so only a newer event or deadline brings back the pending line.
19. "Command sent; waiting for the device to confirm." goes; the status line replaces it. A
    failed POST still shows the API's error, as now.

## Scope

### In scope

Acceptance criteria; each is shown by a test that fails without the behavior.

1. An absolute command records a pending intent, and a later state message with a matching
   value ends it as applied (Behavior 1, 4; Terms, Matching value). A binary `ON` matches a
   published `ON`; a numeric `21` matches a published `21.0`; a numeric `21` does not match a
   published `"21"`.
2. A state message processed before the intent was recorded does not apply it, and recording
   an intent for the value zbui already holds does not apply it until a message arrives
   (Behavior 1, 4).
3. A republished state message (`is_republish` true) with a matching value applies the intent
   (Behavior 4; Constraints).
4. With no match, zbui resends after `resend_after`, `max_sends` sends in all, and ends the
   intent as not confirmed `resend_after` after the last (Behavior 5).
5. A resend while the device is hidden or gone, or MQTT is down, or whose publish raises, ends
   the intent as not confirmed (Behavior 6); in the first three cases nothing is published.
6. A resend after a rename publishes to the new friendly name (Behavior 6).
7. A new command for the same device and property ends the pending one as replaced, announced
   before the new one; a `TOGGLE` does too, and records no intent of its own (Behavior 2, 3).
8. A first send whose publish fails, MQTT being down or the broker failing mid-publish, answers
   503, leaves no intent, publishes no event and leaves the pending intent it would have
   replaced pending (Behavior 1, 2, 13).
9. Ended intents stay in `GET /commands` for `keep_ended`, then are gone (Behavior 8, 10).
10. `POST /commands` answers `pending` with the intent, or `sent` with `intent: null` for a
    `TOGGLE`; its 403, 404 and 422 refusals leave no intent (Behavior 13).
11. `GET /commands` is open to a viewer, refuses an unauthenticated request, lists newest
    `created` first, leaves out a hidden or gone device's intents, and carries no requester and
    no friendly name (Behavior 14; Threat model).
12. Each recorded, resent and ended intent publishes a `command` event (Behavior 12).
13. Only one `device.command` audit entry is written per command, however many sends
    (Behavior 7).
14. `ZBUI_COMMAND_RESEND_AFTER` and `ZBUI_COMMAND_MAX_SENDS` set the tracker's numbers
    (Behavior 11).
15. The device page shows the pending line with the intent's `sends` and `max_sends` ("send 2
    of 3", and "of 5" for an intent whose `max_sends` is 5), and the applied and not confirmed
    lines for a control; it shows the newer intent's line when one is replaced, and drops the old
    "Command sent" message (Behavior 14, 16, 19).
16. The page applies `command` events, reads `GET /commands` on load, first open and reconnect,
    prefers an ended status and more sends when copies disagree, reads it once more after a
    pending intent's deadline, once per deadline, and then shows the "No word from zbui" line in
    place of pending (Behavior 17, 18).
17. End to end: `tests/e2e/run.sh` turns on `features.control` as it turns on pairing; an admin
    turns the simulator's plug off, accepting the page's confirmation dialog, and the page shows
    "Applied." (Behavior 1, 4, 16).

### Out of scope

* Re-interview and reconfigure in the background (ADR-0023 phase 2).
* Holding a device in a state after it is applied (ADR-0023, Decided).
* Storing intents, or resending after a restart (ADR-0023, Decided).
* Withdrawing a command zigbee-herdsman has queued for a sleeping device (ADR-0023: zbui cannot).
* Refusing a first send to a gone device; the route does not today, and this spec does not
  change its refusals.
* Group commands; zbui sends none.

### Deferred

None yet.

### Assumptions

* A resend does not check `features.control`: the site config cannot change while zbui runs
  (nothing reassigns `cfg`), and changing it means a restart, which drops every intent.
  ADR-0023's Assumptions were corrected to say the same in this PR.
* A command to a device reported offline is sent and tracked like any other (Constraints).
* `GET /commands` is open to viewers, as device state is; it is not gated on `features.control`,
  and is empty while control is off.
* `keep_ended` is 5 minutes, ADR-0023's "a few minutes"; it is not an environment setting,
  because ADR-0023 asks for settings only for the two resend numbers.
* Recording after the publish loses no answer: on zbui's own connection the broker's
  acknowledgement arrives before any answer, which needs a round trip through Zigbee2MQTT and the
  device, and the route records the intent as soon as the acknowledgement resumes it, with no
  await in between, while `Ingest.run` reads the answer on its own task afterwards.
* "Processed after the intent was recorded" stands in for "published after the send": zbui
  handles MQTT messages one at a time (`Ingest.run`), but a message Zigbee2MQTT published just
  before the send can still be processed after the intent is recorded. It matches only if it
  already carries the asked-for value, the case the republish constraint accepts.
* The page's deadline timer trusts the server and browser clocks to agree within a few seconds;
  a larger skew makes the one extra read early or late, never repeated.
* Superseded by [reads-and-live-events.md](reads-and-live-events.md): a `GET /commands` read sent
  before a command's POST and answered after it keeps the intent its POST answer or event brought
  meanwhile. The page still drops an unlisted intent nothing changed during the read.
* ADR-0023 has the page stop showing pending once the deadline passes; the page waits 5 s past
  it, so a resend the server makes on time is not shown as "No word" first.

## Threat model

* **What crosses the boundary.** Commands come from signed-in operators through Pomerium; state
  messages come from Zigbee2MQTT and, beneath it, from devices. Intents go out to every signed-in
  user over `GET /commands` and the `events` stream.
* **Who controls it.** Operators control what is asked; devices and Zigbee2MQTT control what is
  reported, and so whether an intent matches.
* **What must be refused.**
  * A command from anyone without the operator role, or while `features.control` is off: the
    route's existing 403s, unchanged, and no intent recorded (criterion 10).
  * A resend once the device is hidden or gone: not published (criterion 5).
  * `GET /commands` without a signed-in user (criterion 11).
  * A hidden or gone device's intents in `GET /commands` (criterion 11), as `GET /devices` leaves
    the device out. The `events` stream already carries such a device's state, and its intents
    with it (Constraints).
* **What a device can do.** A device or a forged state message can end an intent as applied
  when it was not; the cost is a missing resend, which a person sees as the device not
  changing. It cannot make zbui send anything zbui was not asked to send.
* **Scanning.** The repository has no pull request CI (ADR-0019); the local suite runs gitleaks
  and `pip-audit`, and `npm audit` for the web dependencies, so the dependency and secret
  scanning is in place.
