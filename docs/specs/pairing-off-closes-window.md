# Spec: turning pairing off closes an open join window

Status: implemented (PR #191).

Issue [#156](https://github.com/sjlxndr/zbui/issues/156), deferred from
[features-switch.md](features-switch.md). Today, turning pairing off under Admin → Features
refuses the pairing routes from the next request, but a permit-join window already open stays
open until Zigbee2MQTT's own time limit, up to 254 seconds (`PermitJoinIn` in
`app/src/zbui/api/schemas.py`). For that time a device can still join a network whose admin has
just switched joining off.

## Audience

Whoever builds the change and the gate reviewer. Conflicts among the stated constraints: the
listeners `Features.update` calls receive only the new values, so none can tell pairing turned
off from another feature changed while pairing was already off. Behavior 1 resolves it by
passing the changed keys too.

## Behavior

1. `Features.update` (`app/src/zbui/features.py`) calls each listener with the new values and
   the keys this update changed, with their new values: `listener(values, changed)`.
   `remote.on_features`, the one listener today, takes and ignores `changed`.
2. A new listener, `PairingCloser.on_features` in `app/src/zbui/pairing.py`, built as
   `PairingCloser(ingest, registry, storage, features)`, acts when `changed` holds `pairing`
   set to off and `Features.pairing` still reads off when it runs. A second update that turned
   pairing back on first, since listeners run outside the features lock, means nothing is
   sent. It is appended to `features.listeners` in `app/src/zbui/api/app.py`
   after `remote.on_features`. `Services` holds no reference to it.
3. It sends Zigbee2MQTT the request `DELETE /api/v1/bridge/permit-join` sends: `permit_join`
   with `{"time": 0}` on `<base>/bridge/request/permit_join`, through `Ingest.bridge_request`,
   bounded by `Ingest.request_timeout`. It is sent whether or not the bridge's info reports a
   window open, since that can lag a window opened a moment before. It is not sent when
   `registry.bridge["state"]` is `offline`, since nothing would answer; it is sent when the
   state is `online` or not yet reported (`None`).
4. Nothing is sent for any other change: pairing turned on, or another feature changed while
   pairing stays as it was.
5. The listener is awaited, so the PATCH answers after the close has been answered or timed out.
   The outcome is audited as action `bridge.permit_join`, target none, actor `zbui`, detail
   `{"time": 0, "reason": "pairing turned off", "result": ...}`, the result `ok`, `error`
   (Zigbee2MQTT answered with an error), `timeout`, or `unreachable` (`bridge_request` raised
   `RuntimeError`: MQTT not connected, or the publish failed). Unlike the route's
   `bridge_call`, which audits nothing when the request cannot be sent, every outcome gets a
   row, so the switch's effect on the window is on record; the listener therefore does not
   reuse `bridge_call`, whose errors are API errors.
6. Those outcomes never fail the update: pairing is off and saved, the pairing routes refuse from
   then on as today, and any result but `ok` is logged as a warning. The window then closes at
   Zigbee2MQTT's own limit, as it does today. Other exceptions, such as the audit write
   failing, propagate as any storage failure does.

## Scope

### In scope

Acceptance criteria, each a test in `app/tests/test_pairing.py` against its `FakeZ2M`. Each
starts from the `paired` fixture, switches features into zbui with `POST
/api/v1/features/import`, then changes them with `PATCH /api/v1/features`.

Bodies in `FakeZ2M.sent` are compared without their `transaction`, and audit rows are those
with action `bridge.permit_join`. A step that first needs pairing off clears `fake.sent`
afterwards, so only the step under test is counted.

1. With the bridge reporting `online`, turning pairing off sends one `permit_join` request
   `{"time": 0}` before the PATCH answers 200, and writes the one `bridge.permit_join` row in
   Behavior 5 with result `ok`.
2. With no bridge state reported yet, the same is sent.
3. With the bridge reporting `offline`, nothing is sent and no `bridge.permit_join` row is
   written; the PATCH answers 200 and pairing reads off.
4. Turning pairing on, or changing `control` while pairing stays on, or while it stays off,
   sends nothing.
5. In each failure the PATCH answers 200, pairing reads off, one warning is logged, and the
   `bridge.permit_join` row's result is:
   * `error` when Zigbee2MQTT answers with an error (a new `FakeZ2M` field, `refuse`, naming
     the requests it answers with `status` `error`);
   * `timeout` when it stays silent (`FakeZ2M.silent`) past `request_timeout`, lowered in the
     test as `test_no_response_times_out` does;
   * `unreachable` with MQTT not connected (as `test_mqtt_disconnected` sets up), and with the
     publish failing (`FakeZ2M.broken`).
6. With pairing turned back on before the listener runs, nothing is sent: after turning
   pairing back on, a test builds a `PairingCloser` from the app's `ingest`, `registry`,
   `storage` and `features` and calls `on_features` with `changed` holding pairing off.
7. Device control's own tests still pass with the new listener signature
   (`app/tests/test_remote_settings.py`).
8. CHANGELOG has a line under *Unreleased*, and features-switch.md's Deferred bullet says it is
   done, linking here.

### Out of scope

* Closing a window at startup when pairing is off. A window opened before a restart closes at
  Zigbee2MQTT's limit, at most 254 seconds, before or soon after zbui is back.
* A `POST /api/v1/bridge/permit-join` that passed its pairing check just before the switch and
  is published after the close, which needs its publish still in flight when the close goes
  out. Its window opens after pairing is off, until Zigbee2MQTT's limit. It needs the admin
  racing their own switch.
* Closing a window opened through the Zigbee2MQTT frontend or `./zbui pair` while pairing stays
  on.
* Any change to the pairing routes, the Features page or the API's shapes.

### Deferred

None yet.

### Assumptions

* The update awaits the close rather than starting it in the background, so the admin's save
  answers once the window is closed; Zigbee2MQTT usually answers in milliseconds, and a silent
  one is bounded by `request_timeout` (30 s).
* Actor `zbui` rather than the admin's address: the system closes the window as a consequence,
  and the admin's `features.update` row is written just before it.
* The listener is appended after `remote.on_features`, so a silent Zigbee2MQTT or a failing
  audit write never delays or skips cancelling device-control requests when one update turns
  both off; cancelling is local and quick, so the close waits on nothing that matters.
* Zigbee2MQTT answers `ok` to `permit_join` `{"time": 0}` with no window open, and `time` 0
  without `device` closes a window opened through one router too. Nothing in the tree shows
  either, and the close route rests on both; a run against real hardware would falsify them.
* The bridge reporting `offline` does not prove the coordinator's window is shut, since a
  crashed Zigbee2MQTT leaves the coordinator's own timer running; zbui has nothing to send it to
  either way.
* No trust boundary is touched beyond what pairing already crosses: the request is the one the
  close route sends, triggered by an admin's own action, and the only input is Zigbee2MQTT's
  answer, which sets the audit result. There is no threat model.
