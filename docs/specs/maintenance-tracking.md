# Spec: re-interview and reconfigure tracked in the background

Status: implemented (PR #146). Phase 2 of [ADR-0023](../adr/0023-track-what-zbui-asked-for.md),
which settled the behavior's shape. Decided there: a re-interview or reconfigure is tracked
until Zigbee2MQTT answers and nothing is sent twice; a pending request shows only in the Set up
devices panel on the Administration page, and the device page shows one only once it has ended
(owner, 2026-12-03). Its Assumptions add that a second request for a device while one is pending
is refused, that an unanswered request ends as unknown after a limit of minutes, and that
requests are held in memory only. Amends [z2m-maintenance.md](z2m-maintenance.md) (the routes'
answers, their audit entries, and the controls' status line) and
[device-adoption.md](device-adoption.md) (which devices the Set up list shows). This spec fills
in what ADR-0023 left to it.

Amended by [reads-and-live-events.md](reads-and-live-events.md): a read keeps a request the page
changed while the read was in flight (Behavior 14).

## Audience

Whoever builds the change, who takes the behavior and the acceptance criteria from here, and the
gate reviewer. Operators land here to learn where a re-interview's progress and outcome show.

## Constraints and where they conflict

* **Zigbee2MQTT answers once, when the work is done.** It answers on
  `<base>/bridge/response/device/interview` or `.../configure` with the request's `transaction`,
  only after the whole interview or configure ends, and sets no timeout of its own
  ([z2m-maintenance.md](z2m-maintenance.md), Constraints). A restart of Zigbee2MQTT mid-request
  loses the answer. zbui therefore waits up to a limit, then ends the request as unknown.
* **Nothing pending on the device page, against a button that seems to do nothing.** The owner
  ruled that the device page shows a request only once it has ended. So after an admin presses
  **Re-interview** there, the page shows nothing until the outcome, seconds or minutes later.
  Settled for the owner's rule: the device page shows no pending line. A second press while the
  request is pending is refused (409), and that refusal shows, as any failed request does.
* **The Set up list is for devices that still need setting up.** Its rows are the devices with
  a setup reason, and the one whose panel is open (`rows` in
  `web/src/components/SetupDevices.svelte`). A device already set up has no row, so a request
  for it would show nowhere. ADR-0023 settles that the panel also lists a device with a pending
  request; this spec extends that to any request zbui still holds for the device, so the outcome
  shows where the pending line was.
* **Every client receives every event; only admins may read Zigbee2MQTT's error text.** The
  `events` stream has no per-user filter. Zigbee2MQTT's error text names the device and the
  Zigbee stack's message, which today only the admin who asked sees. ADR-0023 settles that the
  stream carries no error text, and that the text is read from an admin-only endpoint.
* **A request that cannot be audited must not go out.** For device commands the owner settled
  that the audit entry is written before the publish (issue #142,
  [command-tracking.md](command-tracking.md), Behavior 7). z2m-maintenance.md instead audits
  each attempt that reached Zigbee2MQTT, with its result, after the answer. With the answer now
  arriving after the route has returned, a failed audit write would have no caller to answer.
  Settled: one entry, written before the publish, with no result; the outcome is in the tracked
  request and the server log (Assumptions).

## Terms

* **Request**: one re-interview or reconfigure zbui asked Zigbee2MQTT for, from its publish until
  it ends. At most one is pending per device, for either action.
* **Pending**: published, no answer yet, and the limit has not passed.
* **ok**: Zigbee2MQTT answered with `status` `ok`.
* **error**: Zigbee2MQTT answered with any other `status`; its `error` text is kept.
* **unknown**: the limit passed with no answer.
* **Limit**: how long zbui waits for the answer: `limit` on the tracker, 10 minutes.
* **Held**: a request zbui still keeps: pending, or ended less than `keep_ended` (5 minutes) ago.

## Behavior

### Tracking

1. The `interview` and `configure` routes, after their existing refusals (403, 404, 409 for a
   device not in Zigbee2MQTT's device list), refuse with 409 a device that has a pending
   request, for either action: "Zigbee2MQTT is still working on a re-interview or reconfigure
   of this device: wait for it to finish." An ended request does not count. The check reserves
   the device, with no await between them, so of two requests for one device at once one goes
   out and the other is refused. Any exit from the route that does not record the request (a
   failed audit write, a failed publish, a cancellation) releases the reservation.
2. They then write the audit entry (Behavior 6), publish
   `{"id": <IEEE address>, "transaction": ...}` as today, and, once the publish succeeds,
   record the request as pending and announce it (Behavior 9), with no await between the two.
   If MQTT is not connected or the publish fails, they answer 503, and nothing is recorded or
   announced.
3. The answer is matched by `transaction`, from before the publish, as `Ingest.bridge_request`
   does today, so an answer that arrives during the publish is not lost: the request is
   recorded as pending, answered with as pending, and ends once its task runs. `Ingest` gains a
   call that registers and publishes a bridge request and hands back its pending answer;
   `bridge_request` is built on it, so permit join, remove and rename are unchanged. A response
   with another request's `transaction` is ignored.
4. When the answer arrives, the request ends as `ok`, or as `error` with Zigbee2MQTT's `error`
   text when that is a string, and `request failed` otherwise. When `limit` passes first, it
   ends as `unknown`, and a later answer is ignored. Nothing is ever sent again.
5. A device renamed, hidden or removed while its request is pending does not end it: the answer
   still ends it. A hidden or removed device's requests are left out of `GET /maintenance`.
6. One audit entry per request that passed the refusals: action `device.interview` or
   `device.configure`, the IEEE address as target, detail `{}`, written before the publish, so a
   request whose entry cannot be written is not sent, and one whose publish then fails (503) is
   still audited. The outcome is not audited; zbui logs it.
7. An ended request stays held for `keep_ended`, then is dropped. Nothing is stored; a restart
   of zbui drops every request, and an answer to one sent before the restart is ignored.
8. One tracker lives in the app's services, beside the command tracker. It owns one asyncio task
   per pending request, which waits for the answer, cancelled when the app shuts down. Ended
   requests older than `keep_ended` are dropped whenever the list is read or a request changes.
   `limit` and `keep_ended` are attributes of the tracker, set in tests.

### The API

9. Every change to a request (recorded, ended) publishes a `maintenance` event on the `events`
   stream carrying that request without its `error`.
10. `POST /devices/{id}/interview` and `POST /devices/{id}/configure` answer 202 with the
    request as recorded, pending. Their 204, 502 and 504 answers go: an error or no answer now
    ends the tracked request instead.
11. `GET /maintenance` lists every held request, for the admin role only, newest `created`
    first, leaving out requests for devices that are hidden or gone. Each request: `id` (a
    random UUID), `device`, `action` (`interview` or `configure`), `status` (`pending`, `ok`,
    `error` or `unknown`), `created`, `deadline` (`created` plus `limit` while pending, else
    `null`), `ended` (or `null`), and `error` (Zigbee2MQTT's text for an `error`, else `null`).
    No requester and no friendly name. The `maintenance` event and the `POST` answer carry the
    same shape; the event leaves out `error`.
12. `Ingest.maintenance_timeout` and `MAINTENANCE_TIMEOUT` go, and so do `bridge_call`'s `wait`
    and `timeout_message` arguments, which only the two routes used. Permit join and remove keep
    their timeout and message.
13. The artifacts that describe the API change with it: the two routes' descriptions,
    `docs/api/openapi.json` (`make openapi`), the event list in the `events` route's
    description, and the CHANGELOG's Unreleased entry for the buttons, which says zbui reports
    once Zigbee2MQTT has answered or after 25 s; it is rewritten rather than joined by a second
    line.

### The pages

14. For an admin, the app reads `GET /maintenance` on load, when the stream first opens, and on
    every reconnect, and applies `maintenance` events as they arrive, keeping one copy of each
    request by `id`. Where two copies differ, an ended one is kept over a pending one, then one
    carrying `error` text over one without, and otherwise the newer replaces the held one. A
    read keeps the requests it lists and any the page changed, by `maintenance` event or `POST`
    answer, while it was in flight ([reads-and-live-events.md](reads-and-live-events.md)). A
    `maintenance` event that ends a request as `error` makes the app read `GET /maintenance`,
    which carries the error text. Nobody else reads it: the endpoint refuses them.
15. Each place shows the held request with the latest `created` for the device, if any.
16. **The Set up devices panel** lists a device in Zigbee2MQTT's device list that has a held
    request, as well as the devices it lists today, and the row shows a line under the
    device's name:
    * pending: "Re-interviewing…" or "Reconfiguring…";
    * pending, once the read 5 s past its `deadline` (below) returns it still pending, or for a
      copy from any read or reconnect that is 5 s or more past its deadline: "No word from
      zbui on this request; reload the page to check.";
    * ok: "Re-interviewed." or "Reconfigured.";
    * error: "Re-interview failed: Zigbee2MQTT: {error}" or "Reconfigure failed: …", or
      "Re-interview failed." until the read carrying the text returns;
    * unknown: "No answer from Zigbee2MQTT; it may still be working on it, so wait before
      trying again. A battery device may be asleep: press its button just before you try."

    The row stays while the request is held, including after **Done**. "Every device is set
    up." shows only when no row does. When a request the panel held as pending ends, the panel's
    status line (`role="status"`, present whether or not it holds text) announces "{label}:"
    and the row's line, once, since a row that appears or changes is not announced by itself. A
    request that arrives already ended, and error text filling in later, are not announced. For
    a pending request, the panel reads `GET /maintenance` once more 5 s after its `deadline` by
    the page's own clock, with a timer cancelled when the request ends or the panel unmounts.
17. **The device page**, in `DeviceMaintenance.svelte`, shows nothing for a pending request.
    For an ended one, its status line (`role="status"`, present whether or not it holds text,
    as today) holds:
    * ok: "Re-interviewed {label}." or "Reconfigured {label}.";
    * error: "Re-interview of {label} failed: Zigbee2MQTT: {error}" or "Reconfigure of …", or
      "Re-interview of {label} failed." until the read carrying the text returns;
    * unknown: "No answer from Zigbee2MQTT to the re-interview of {label}; it may still be
      working on it, so wait before trying again. A battery device may be asleep: press its
      button just before you try." (or "the reconfigure of").

    `{label}` is the device's label now. The component takes an `outcome` prop, true unless
    given: the Set up devices panel's open section passes `false`, and shows no outcome there,
    since the row above it carries it.
18. The buttons stay enabled whatever the request's state, and a press sends the request. While
    the `POST` runs, both are disabled and the pressed one reads **Interviewing…** or
    **Reconfiguring…**, as today; once it answers, focus returns to the pressed button. A failed
    `POST` (403, 404, 409, 503) shows the API's detail in the `role="alert"` banner, as today; a
    new press removes it. The banner is for a failed `POST` only; an ended request's error is in
    the status line. The old "Re-interviewing {label}…" status text, set while the `POST` ran,
    goes.

## Scope

### In scope

Acceptance criteria. Each of 1 to 10, 12 to 15 and 17 is shown by a test that fails without the
behavior; 11 and 16 by tests that already pass, some rewritten for the new answers, and must keep
passing; 18 by the documents it names.

1. Each route answers 202 with a pending request after publishing exactly
   `{"id": <IEEE address>, "transaction": <its own>}` on the right topic (Behavior 2, 10).
2. Zigbee2MQTT's `ok` ends the request as `ok`; its error ends it as `error` with the text; no
   answer within `limit` ends it as `unknown`, and a later answer leaves it `unknown`
   (Behavior 4).
3. A response with another request's `transaction` is ignored, so the request ends as `unknown`
   (Behavior 3).
4. A second request for a device with a pending request answers 409 and publishes nothing, for
   the same action and for the other; one after the first has ended is sent. Two sent at once
   for one device publish one request (Behavior 1).
5. MQTT down, or a publish that raises, answers 503, records no request and publishes no event,
   the request is audited, and a later request for the device is sent (Behavior 1, 2, 6).
6. One audit entry per request, before the publish, detail `{}`; an audit write that fails
   answers 500 and publishes nothing, and a later request for the device is sent
   (Behavior 1, 6).
7. Ended requests stay in `GET /maintenance` for `keep_ended`, then are gone (Behavior 7, 8).
8. `GET /maintenance` refuses a viewer, an operator and an unauthenticated request, lists newest
   `created` first, leaves out a hidden or gone device's requests, carries the error text, and
   carries no requester and no friendly name (Behavior 11; Threat model).
9. Each recorded and ended request publishes a `maintenance` event, without `error`
   (Behavior 9).
10. Closing the tracker cancels its pending tasks (Behavior 8).
11. Permit join and remove keep their timeout and timeout message (Behavior 12).
12. The app reads `GET /maintenance` for an admin on load, first open and reconnect, and not
    for anyone else; applies `maintenance` events; keeps an ended copy over a pending one and a
    copy with `error` text over one without, whichever arrives first; and reads again on an
    `error` event (Behavior 14).
13. The Set up devices panel lists a set-up device with a held request, shows each line in
    Behavior 16, announces an ended request in its status line, keeps "Every device is set up."
    for when no row shows, reads once more after a pending request's deadline and then shows
    the "No word from zbui" line, which a copy from any read 5 s or more past its deadline shows
    at once (Behavior 15, 16).
14. The device page shows nothing for a pending request, and each ended line in Behavior 17 in
    its status line, never the alert; the panel's open section shows no outcome (Behavior 17).
15. The buttons: the busy label and both disabled while the `POST` runs, enabled again after it
    whatever the request's state, focus back on the pressed button, the API's detail in the
    alert on a failed `POST` (Behavior 18).
16. The Threat model's refusals 1 to 4 and 9, each with its own test: the existing tests in
    `app/tests/test_maintenance.py` and `app/tests/test_rename.py`, kept where they assert the
    refusal and rewritten where they also assert a 204, 502 or 504.
17. End to end against the simulator, in this order: an admin re-interviews and reconfigures the
    plug on its page and sees "Re-interviewed Greenhouse outlet." and "Reconfigured Greenhouse
    outlet." (the plug's label in `config/zbui.example.yaml`), then takes it offline and sees
    the re-interview's error, then brings it back online. Then, on the Administration page, the
    plug's row shows that failed re-interview; the test starts a re-interview through the API
    from that page, so the 2 s the simulator takes is not spent opening the row's panel, and the
    row shows "Re-interviewing…", then "Re-interviewed." (Behavior 16, 17).
18. ADR-0022 (through ADR-0023), z2m-maintenance.md and device-adoption.md carry an "Amended by"
    line naming this spec; `docs/hardware-day.md`'s maintenance paragraph and its timing step
    stop naming the 25 s and say where progress and outcome show.

### Out of scope

* Sending a re-interview or reconfigure again (ADR-0023, Decided).
* Storing requests, or keeping them across a restart (ADR-0023, Assumptions).
* A pending line on the device page (owner, 2026-12-03).
* Showing an interview's progress beyond pending; the Pairing card's handling of interview
  events is unchanged.
* OTA, bindings, groups (ADR-0023, Out of scope). Firmware updates are tracked under
  [ADR-0031](../adr/0031-firmware-updates-as-a-transport-capability.md).
* Raising Pomerium's route timeout: no request waits on Zigbee2MQTT any more.

### Deferred

None yet.

### Assumptions

* `limit` is 10 minutes: ADR-0023 asks for minutes, set generously, since nothing has timed a
  real interview yet. It is a tracker attribute, not an environment setting: ADR-0023 asks for
  settings only for the command numbers. The hardware-day timing step checks it.
* `keep_ended` is 5 minutes, as for commands.
* The audit entry carries no result (Constraints). The audit log is insert-only
  (`Storage.audit`), and writing a second entry from the background would add a write with no
  caller to report its failure to.
* `GET /maintenance` is admin only as a whole rather than only its `error`: only admins see the
  controls or the panel, so nobody else needs it.
* The panel lists a device for any held request, not only a pending one, so the outcome shows
  where the pending line was; this widens ADR-0023's "while it is pending", as the ADR left how
  the panel shows an ended request to this spec.
* The unknown line names no number: the page does not know `limit`, and an ended request has no
  deadline.
* The device page's deadline is not watched: it shows no pending request, so a missed end only
  delays the outcome until the next read.
* A broker that refuses the publish under an old ACL (before `./zbui build` then `./zbui up`
  after PR #132) drops it without an error, so the request ends as unknown; the CHANGELOG entry
  for the buttons keeps that upgrade step when it is rewritten.
* A dropped `maintenance` event (the bus drops events for a client that falls behind) leaves a
  request shown as pending until the next read: a reconnect, an `error` event, or the read 5 s
  past its deadline, up to 10 minutes later. Commands accept the same with a 15 s deadline.
* No feedback on the device page between a successful press and the outcome is the owner's
  rule (Constraints). WCAG 2.2's 4.1.3 asks that a status message shown be exposed to assistive
  technology; the outcome is, through the status line, and nothing is shown before it.
* Superseded by [reads-and-live-events.md](reads-and-live-events.md): a `GET /maintenance` read
  sent before a request's `POST` and answered after it keeps the request its `POST` answer or
  event brought meanwhile.
* After **Done** on a set-up device with a held request, the panel announces "{label} is set
  up." as today and the row stays until the request is dropped.
* The claims about Zigbee2MQTT (it answers once, sets no timeout, and loses the answer on a
  restart) are z2m-maintenance.md's, read there from Zigbee2MQTT 2.14.3's source and not read
  again here; a real interview past 10 minutes, or one answered twice, would falsify them.
* The controls keep the `POST`'s answer, a pending request, as the app keeps a command's, so
  the row shows it at once rather than waiting for the event (Behavior 14 is silent on it).

## Threat model

* **What crosses the boundary.** Requests come from signed-in admins through Pomerium. Answers
  come from Zigbee2MQTT over MQTT; any client with write access to `<base>/#` could publish one,
  and their error text echoes the device's friendly name and the Zigbee stack's message.
  Requests go out to admins over `GET /maintenance`, and, without the error text, to every
  signed-in user over the `events` stream, a hidden device's included: the stream does not
  filter them, as it does not filter state or commands.
* **What must be refused**, each with its own test:
  1. A viewer or operator calling either route: 403, nothing published (criterion 16).
  2. Either `POST` without the CSRF header: 403 (criterion 16).
  3. A device not in the registry, or hidden: 404 (criterion 16).
  4. A device not in Zigbee2MQTT's device list: 409 (criterion 16).
  5. A second request for a device with one pending: 409 (criterion 4).
  6. A response with another request's `transaction`: ignored (criterion 3).
  7. `GET /maintenance` for a viewer, an operator or nobody (criterion 8), and a hidden or gone
     device's requests in it (criterion 8).
  8. Zigbee2MQTT's error text on the `events` stream (criterion 9).
  9. The error text rendered as markup: `web/src` uses no `{@html` and no `innerHTML`; the
     existing source assertion in `app/tests/test_rename.py` covers the changed components
     (criterion 16).
* **What a forged answer can do.** End a pending request as `ok` or `error` when Zigbee2MQTT
  did not; it cannot make zbui send anything.
* **Scanning.** The repository has no pull request CI (ADR-0019); the local suite runs gitleaks,
  `pip-audit` and `npm audit`, so the dependency and secret scanning is in place.
