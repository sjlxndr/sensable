# Spec: turning pairing off closes an open join window

Status: draft.

Issue [#156](https://github.com/sjlxndr/zbui/issues/156), deferred from
[features-switch.md](features-switch.md). Today, turning pairing off under Admin → Features
refuses the pairing routes from the next request, but a permit-join window already open stays
open until Zigbee2MQTT's own time limit, up to 254 seconds (`PermitJoinIn` in
`app/src/zbui/api/schemas.py`). For that time a device can still join a network whose admin has
just switched joining off.

## Audience

Whoever builds the change and the gate reviewer. Conflicts among the stated constraints: none
found.

## Behavior

1. When `Features.update` (`app/src/zbui/features.py`) changes `pairing` from on to off, zbui
   sends Zigbee2MQTT the request `DELETE /api/v1/bridge/permit-join` sends: `permit_join` with
   `{"time": 0}` on `<base>/bridge/request/permit_join`, through `Ingest.bridge_request`.
2. It is sent whether or not the bridge reports a window open: `permit_join` in the bridge's
   info can lag a window opened a moment before, and closing a closed window is harmless. It is
   not sent when the bridge reports itself `offline` (`registry.bridge["state"]`), since an
   offline Zigbee2MQTT has no window and would not answer.
3. It is not sent for any other change: pairing turned on, or another feature changed while
   pairing stays as it was.
4. The request is awaited before the update returns, bounded by `Ingest.request_timeout`, as the
   pairing routes bound theirs. Its outcome is audited as action `bridge.permit_join` with
   actor `zbui` and detail `{"time": 0, "reason": "pairing turned off", "result": ...}`, the
   result `ok`, `error` (Zigbee2MQTT answered with an error), `timeout`, or `unreachable` (the
   publish failed, as when MQTT is down).
5. A failed close never fails the update: pairing is off and saved whatever the outcome, the
   pairing routes refuse from then on as today, and the failure is logged as a warning. The
   window then closes at Zigbee2MQTT's own limit, as it does today.

## Scope

### In scope

Acceptance criteria, each a test in `app/tests/test_pairing.py` against its `FakeZ2M`, with
pairing managed in zbui and turned off through `PATCH /api/v1/features`:

1. Turning pairing off sends one `permit_join` request with `time` 0, answers the PATCH with 200,
   and writes the audit row in Behavior 4 with result `ok`.
2. With the bridge reporting `offline`, nothing is sent and nothing is audited.
3. Turning pairing on, or changing control while pairing stays on or off, sends nothing.
4. With Zigbee2MQTT answering an error, or not answering within `request_timeout`, or the
   publish failing, the PATCH still answers 200, pairing reads off, and the audit row's result
   is `error`, `timeout` or `unreachable`.
5. CHANGELOG has a line under *Unreleased*, and features-switch.md's Deferred bullet says it is
   done, linking here.

### Out of scope

* Closing a window at startup when pairing is off. A window opened before a restart closes at
  Zigbee2MQTT's limit, at most 254 seconds, before or soon after zbui is back.
* Closing a window opened through the Zigbee2MQTT frontend or `./zbui pair` while pairing stays
  on.
* Any change to the pairing routes, the Features page or the API's shapes.

### Deferred

None yet.

### Assumptions

* The update awaits the close rather than starting it in the background, so the admin's save
  answers once the window is closed; in the common case Zigbee2MQTT answers in milliseconds, and
  a silent one is bounded by `request_timeout` (30 s).
* Actor `zbui` rather than the admin's address: the listeners `Features.update` calls receive
  the new values, not the actor, and the admin's `features.update` row sits just before it.
* The listener lives in a new `app/src/zbui/pairing.py`, beside nothing else yet, rather than in
  the routes module, whose `bridge_call` raises API errors this must not.
* No trust boundary is touched beyond what pairing already crosses: the request is the one the
  close route sends, triggered by an admin's own action. There is no threat model.
