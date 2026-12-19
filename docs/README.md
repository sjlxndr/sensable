# Sensable documentation

Most of this folder is design history. The five documents under Start here cover running
Sensable; the rest is for contributors and for anyone who wants to know why something is the
way it is.

## Start here

Read them in this order:

1. [The top-level README](../README.md): what Sensable is, and the quick start, including the
   demo with simulated devices.
2. [Hardware day runbook](hardware-day.md): when the Zigbee coordinator and devices arrive,
   from the day before you unbox them to real readings on your phone.
3. [Sign-in providers](idp/README.md): set up Google, GitHub, Microsoft or any OpenID Connect
   provider before you put Sensable on the Internet.
4. [Putting Sensable on the Internet](exposure.md): choose port forwarding, a Cloudflare Tunnel
   or your own reverse proxy, or keep Sensable on your own network without sign-in (lan-only).
5. [Local HTTPS for testing](local-tls.md): trust the private certificate authority setup
   creates, when you test with `SENSABLE_TLS=local` before you have a domain.

## Reference

- [Architecture](architecture.md): the components, data flow, configuration, storage, alerting,
  auth and security baseline.
- [Generic devices](transports/generic.md): the JSON schema ESPHome, Tasmota and homemade
  gateways publish for the generic transport, and how they reach the broker on your network.
- [API description](api/openapi.json): OpenAPI 3.1, the same document the app serves at
  `/api/v1/openapi.json`.
- [Security policy](../SECURITY.md): how to report a vulnerability.
- [Contributing](../CONTRIBUTING.md) and [AGENTS.md](../AGENTS.md): setting up a checkout,
  which checks prove a change, and the repository's rules.
- [Changelog](../CHANGELOG.md).

## Design history

A newcomer can skip these. They record how Sensable came to be the way it is.

- [adr/](adr/): one decision record per significant design choice (MADR format). A superseded
  record names the one that replaced it.
- [specs/](specs/): one spec per change, with a `Status:` line under its title. A section or
  paragraph headed "Requirements as stated by the owner" is the owner's request as given, kept
  as a working note; the rest of the spec is the agreed design.
- [plans/](plans/): working plans for work done in several steps.
