# Spec: the local CA covers every name its certificate carries

Status: proposed (issue #44).

**Audience:** whoever implements or reviews the fix for #44, and later whoever changes
`render_local_ca` in `app/src/zbui/setup.py`. It says which names the local CA may sign for, and
when setup replaces the CA instead of reusing it.

## Problem

In `ZBUI_TLS=local` mode, `render_local_ca` creates a CA whose `NameConstraints` permit one DNS
subtree, `ZBUI_DOMAIN`, as it was when the CA was made. Later runs reuse the CA whenever
`secrets/local-ca.key` and `data/certs/ca.crt` exist and the CA has a `SubjectKeyIdentifier`. The
leaf it issues carries `ZBUI_DOMAIN`, `ZBUI_AUTH_DOMAIN` (default `auth.<domain>`),
`ZBUI_Z2M_DOMAIN` (default `z2m.<domain>`) and every name in `ZBUI_LOCAL_CERT_EXTRA_NAMES`.

A verifier that enforces name constraints rejects a leaf with any name outside the CA's permitted
subtrees. Two ways to get there, both reproduced with `cryptography`'s own verifier
(`cryptography.x509.verification.PolicyBuilder`), which fails with "no permitted name constraints
matched SAN":

1. **The domain changes.** Setup with `ZBUI_DOMAIN=zbui.localhost`, then again with
   `ZBUI_DOMAIN=zbui.home.arpa` (as `docs/local-tls.md` suggests for testing from a phone): the CA
   still permits only `zbui.localhost`.
2. **A name sits outside the domain.** A fresh setup with `ZBUI_AUTH_DOMAIN=login.localhost`: the
   CA permits only `zbui.localhost`, and the leaf also carries `login.localhost`.

Neither setup nor the docs say the CA has to be replaced.

## Behavior

1. **What the CA permits.** The leaf's names are the set setup already builds: `ZBUI_DOMAIN`,
   the auth and Zigbee2MQTT names, and the extra names. A new CA's `NameConstraints` permit one DNS
   subtree per name in that set that is not under another name in it. "Under" follows RFC 5280's
   DNS constraint rule: `b` is under `a` when `b` equals `a` or ends with `.` followed by `a`. With
   the default names this is `ZBUI_DOMAIN` alone, as today.
2. **When an existing CA is replaced.** Setup reuses the existing CA only when every leaf name is
   under one of the CA's permitted subtrees (and the CA has a `SubjectKeyIdentifier`, as today).
   Otherwise it makes a new CA by rule 1, and prints a note naming the names the old CA did not
   cover and saying to trust the new `data/certs/ca.crt` again on each device.
3. **The leaf.** A replaced CA means a new leaf: the existing check, which reissues the leaf when
   its issuer key differs from the CA's, already does this.
4. **Fewer names.** Removing a name, or changing it to one the CA already covers, keeps the CA.
5. **Docs.** `docs/local-tls.md` says the CA is constrained to the names zbui serves, and that
   changing `ZBUI_DOMAIN`, or adding a name outside the names the CA covers, makes setup replace
   the CA and the devices must trust the new one.

## Scope

### In scope (acceptance criteria)

Each is a test in `app/tests/test_setup.py` that runs `run` on a scratch repo and verifies the
issued leaf against `data/certs/ca.crt` with `cryptography`'s verifier, for every leaf name.

1. Changing `ZBUI_DOMAIN` on an existing CA replaces it: the CA's key and certificate change,
   setup's output names the uncovered names and says to trust the new CA, and the leaf verifies
   for every name. Fails today.
2. A fresh setup with `ZBUI_AUTH_DOMAIN` outside `ZBUI_DOMAIN` makes a CA permitting both, and the
   leaf verifies for every name. Fails today.
3. With the default names, the CA permits exactly `ZBUI_DOMAIN`.
4. Adding an extra name under `ZBUI_DOMAIN` on an existing CA keeps the CA and reissues the leaf,
   which verifies for every name.
5. Removing an extra name that sat outside `ZBUI_DOMAIN` keeps the CA.
6. A rerun with nothing changed changes nothing (`test_setup_is_idempotent`, unchanged).
7. `docs/local-tls.md` describes rules 1 and 2; `CHANGELOG.md` has a *Fixed* line.

### Out of scope

- The `acme`, `tunnel` and `proxy` modes, which render no local CA (`tests/e2e/proxy.sh` calls
  `render_local_ca` itself, with names all under `zbui.localhost`; unaffected).
- IP addresses in the certificate: extra names are DNS names only, as today.
- Removing the old CA from devices: the operator does that, as `docs/local-tls.md` already says
  when switching to a real domain.
- Validating that extra names are well-formed hostnames.

### Deferred

None yet.

### Assumptions

- Fewer names keep the CA (rule 4): replacing it would make every device trust a new CA for no
  change in what works, and the old CA permits only names the operator configured.
- The verifier used by the tests (`cryptography` 50) enforces DNS name constraints the way
  browsers do: the reproduction above matched the issue's reading of the code.
