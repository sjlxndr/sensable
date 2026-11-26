---
status: accepted
date: 2026-11-26
---

# Backend: Python 3.13 + FastAPI

## Context and Problem Statement

The app ingests MQTT, stores readings, evaluates alerts, sends Web Push and serves an OpenAPI 3.1 REST API.

## Considered Options

* Python + FastAPI
* Go
* TypeScript/Node (Fastify)
* Rust (Axum)
* C#, Kotlin/Java, Elixir

## Decision Outcome

Chosen option: "Python + FastAPI". Native OpenAPI 3.1 generation, mature libraries (aiomqtt, pywebpush, PyJWT, SQLAlchemy), and the most approachable language for DIY contributors.

### Consequences

* Ruff (lint + format) and mypy enforced in CI and pre-commit.
* Higher RAM than Go; acceptable on a Raspberry Pi 4/5.
