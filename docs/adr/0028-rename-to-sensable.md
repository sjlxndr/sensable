---
status: accepted
date: 2026-12-07
---

# Rename zbui to Sensable

Supersedes [ADR-0013](0013-project-name-zbui.md). The plan is in
[docs/specs/transports.md](../specs/transports.md), phase 0.

## Audience

Whoever carries out the rename, and whoever later wonders why older records say zbui.

## Context and Problem Statement

ADR-0013 chose "zbui" because it matched the repo. The name says Zigbee, and
[ADR-0029](0029-radios-as-transport-plug-ins.md) makes Zigbee one radio among several (the owner,
2026-12-07). The name goes into the repo, the CLI, image names, the environment prefix, config
paths, the Python package, metrics and the UI's default app name.

The owner's instance is the only installation (owner, 2026-12-07), so nothing needs to keep
reading the old names.

## Considered Options

* Keep zbui.
* Rename to Sensable, with compatibility shims for the old names.
* Rename to Sensable everywhere at once, with a one-time cutover on the owner's instance.

## Decision Outcome

Chosen option: "rename everywhere at once" (owner, 2026-12-07). No code reads an old name: the
owner's instance moves over once, by the cutover steps in the spec.

| Was | Becomes |
|---|---|
| repo `sjlxndr/zbui` | `sjlxndr/sensable` |
| CLI `./zbui` | `./sensable` |
| Python package `zbui` (`app/src/zbui/`) | `sensable` (`app/src/sensable/`) |
| simulator package `zbsim` | `sensable_sim` |
| image `zbui`, `ghcr.io/<owner>/zbui` | `sensable`, `ghcr.io/<owner>/sensable` |
| environment prefix `ZBUI_` | `SENSABLE_` |
| `config/zbui.yaml`, `zbui.example.yaml`, `zbui.schema.json` | `config/sensable.yaml`, `sensable.example.yaml`, `sensable.schema.json` |
| default app name "zbui" | "Sensable" |
| metrics `zbui_*` | `sensable_*` |
| MQTT user and secret `zbui`, `secrets/mqtt_zbui.txt` | `sensable`, `secrets/mqtt_sensable.txt` |
| SQLite file `/data/zbui.db`, public URL default `https://zbui.localhost` | `/data/sensable.db`, `https://sensable.localhost` |
| simulator environment prefix `ZBSIM_` | `SENSABLE_SIM_` |
| Compose project `zbui`, backups `backups/zbui-*.tar.gz` | `sensable`, `backups/sensable-*.tar.gz` |
| default proxy network `zbui-proxy`, network alias `zbui-pomerium` | `sensable-proxy`, `sensable-pomerium` |
| simulator image `zbsim:local`, control topic `zbsim/control` | `sensable-sim:local`, `sensable-sim/control` |
| TimescaleDB role and database `zbui` | settings `SENSABLE_POSTGRES_USER` and `SENSABLE_POSTGRES_DB`, `sensable` for a new install |
| audit actor and CSRF header value `zbui` | `sensable` |

### Consequences

* Good: the name no longer contradicts what the app does.
* Good: no code path exists only to read an old name.
* Bad: the rename touches nearly every file, so any branch open across it conflicts. It runs
  first, before the transport work, so that work is written under the new names once.
* Neutral: accepted ADRs and implemented specs are records and keep saying zbui, including their
  file names; living documents (README, AGENTS, CONTRIBUTING, architecture, guides, the example
  config) are renamed.
