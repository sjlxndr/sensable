---
status: accepted
date: 2026-11-26
---

# Frontend: Svelte 5 + Vite SPA

## Context and Problem Statement

The UI must be an installable, mobile-first PWA with live readings, history charts and push opt-in, meeting WCAG 2.2 AA.

## Considered Options

* Svelte 5 + Vite
* Vue 3
* Preact
* React
* htmx + server templates
* SolidJS, Lit, Angular

## Decision Outcome

Chosen option: "Svelte 5 + Vite". Small bundles, simple component model, good PWA tooling. Built as static files served by the app.

### Consequences

* `vite-plugin-pwa` (Workbox) for the service worker, uPlot for time-series charts.
* ESLint + Prettier enforced in CI.
