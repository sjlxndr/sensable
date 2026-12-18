<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: each panel kind's routes under its own path

Status: implemented (PR #349)

Amends [kind-add-ons.md](kind-add-ons.md): the `router` contract, and the shadowing it deferred
(#105).

## Audience

Whoever adds a panel kind with a route of its own, and whoever next changes how `create_app` in
`app/src/sensable/api/app.py` mounts kind routers. They use it to know where a kind's paths land
and why two kinds can define the same one.

## Problem

`create_app` mounts every installed kind's router at `/api/v1/panels/{panel_id}`, each behind
`_panel_of(kind)`, which answers 404 "panel not found" for a panel of another kind. When two
kinds define the same path, Starlette matches the router mounted first, so the other kind's
panels answer 404 on that path. With the chart as the only installed kind it cannot happen; a
second kind with a route makes it reachable.

## Behavior

1. Core mounts a kind's router at `/api/v1/panels/{panel_id}/<kind>`, where `<kind>` is the
   kind's name, with the viewer dependency and panel resolution as before. Kind names are
   distinct folder names, so no two kinds' routes share a path.
2. A kind's route paths are relative to that prefix. A route at `""` answers at the prefix
   itself: the chart's route moves from `"/chart"` to `""`, so `GET /api/v1/panels/{id}/chart`
   keeps its URL, query parameters, responses, OpenAPI entry and the redirect a trailing slash
   gets.
3. Resolution is unchanged: 404 "panel not found" for an unknown id, a panel of another kind, or
   one of a kind not installed, before the kind's route runs.

## Scope

### In scope

1. **No shadowing.** Two kinds whose routers define the same relative path each answer for
   their own panels on that path, and each answers 404 "panel not found" for the other's
   panel. A test in `app/tests/test_panels.py` gives the throwaway `probe` and `probe_other`
   kinds each a router defining `/same` (`dataclasses.replace`), leaving the shared throwaway
   kinds as they are.
2. **The chart keeps its URL.** The chart's route in
   `app/src/sensable/panels/kinds/chart/route.py` and the throwaway `probe` kind's route in
   `app/tests/kinds/probe/__init__.py` move to `""`. The chart's existing route tests and the
   core tests reaching `/api/v1/panels/{id}/probe`, the viewer and identity checks among them,
   pass unchanged, and `make openapi` leaves `docs/api/openapi.json` unchanged.
3. **Contract text.** The `router` entry in kind-add-ons.md "Contracts" and the comment on
   `PanelKind.router` in `app/src/sensable/panels/kind.py` state the new mount, and the
   shadowing entry leaves kind-add-ons.md's Deferred list.

### Out of scope

- A kind route that is not under a panel (a kind-wide route with no `{panel_id}`).
- Changing the web client: the chart's URL is the same.

### Deferred

None.

### Assumptions

- Prefixing beats refusing two kinds with a shared path at startup: it makes the collision
  impossible rather than detected, matches how transports mount at
  `/api/v1/transports/<kind>`, and costs no URL change because a route at `""` keeps the
  chart's path.
- The throwaway `probe` kind's route moves to `""` the same way, so its URL in the core tests
  stays `/panels/{id}/probe`.
- No new trust boundary: the same viewer dependency and panel resolution guard every kind
  route, and kind-add-ons.md's viewer criteria keep holding at the same URLs.
