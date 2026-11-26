---
status: accepted
date: 2026-11-26
---

# Zigbee channel default 25, configurable

## Context and Problem Statement

The Zigbee channel must be final before pairing; changing it later means re-pairing devices.

## Considered Options

* 11
* 15
* 20
* 25

## Decision Outcome

Chosen option: "Default 25, configurable". Least overlap with Wi-Fi channels 1/6/11 in most homes.

### Consequences

* Setup validates the channel (11–26) and warns that changing it after pairing requires re-pairing.
* Hardware-day runbook includes a Wi-Fi check before pairing.
