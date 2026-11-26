---
status: accepted
date: 2026-11-26
---

# Use Markdown Architecture Decision Records

## Context and Problem Statement

We need a durable record of significant choices for an open-source project with future contributors.

## Considered Options

* MADR 4.0
* Free-form docs
* No records

## Decision Outcome

Chosen option: "MADR 4.0". It is a recognized, lightweight standard that renders on GitHub and keeps the reasoning next to the code.

### Consequences

* Every significant choice gets an ADR in `docs/adr/NNNN-title.md`.
* Superseded ADRs are kept and marked, not deleted.
