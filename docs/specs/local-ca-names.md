# Spec: the local CA covers every name its certificate carries

Status: implemented (PR #68).

Amended by [transports.md](transports.md), phase 2c: the Zigbee2MQTT name is among the
certificate's names only with the `zigbee2mqtt` transport enabled, and each enabled transport's
setup hook adds its own names.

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
   DNS constraint rule: `b` is under `a` when `b` equals `a` or ends with `.` followed by `a`.
   Names are compared and written lowercased: `build_plan` lowercases the domain and the extra
   names but not `ZBUI_AUTH_DOMAIN` or `ZBUI_Z2M_DOMAIN`. With the default names this is
   `ZBUI_DOMAIN` alone, as today.
2. **When an existing CA is replaced.** Setup reuses the existing CA only when every leaf name is
   under one of the CA's permitted subtrees (and the CA has a `SubjectKeyIdentifier`, as today).
   Otherwise it makes a new CA by rule 1 and prints one note (not also the "created local CA"
   note), which names the names the old CA did not cover and says to trust the new
   `data/certs/ca.crt` again on each device and then run `./zbui restart`. The restart is needed
   because the app loads the CA only at start (`JwtHeaderVerifier` builds its SSL context in its
   constructor) and its input hash covers only `config/zbui.yaml`; Pomerium picks up the new
   certificate in place (#49). The existing replacement of a CA without a
   `SubjectKeyIdentifier` prints one note the same way.
3. **The leaf.** A replaced CA means a new leaf: the existing check, which reissues the leaf when
   its issuer key differs from the CA's, already does this.
4. **Fewer names.** Removing a name, or changing it to one the CA already covers, keeps the CA.
5. **Docs.** `docs/local-tls.md` says the CA permits the names it was created for and everything
   under them, so a broad name (say `home.arpa`) widens what it can sign for; and that changing
   `ZBUI_DOMAIN` to, or adding, a name the CA does not cover makes setup replace the CA, after which
   each device must trust the new one and `./zbui restart` applies it.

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
5. Removing an extra name that sat outside `ZBUI_DOMAIN` keeps the CA. The test first asserts
   that the CA was created permitting that name, so it cannot pass on today's code by accident.
6. A rerun with nothing changed changes nothing: `test_setup_is_idempotent` for the default
   names, and a rerun with an outside name leaves `ca.crt`, `local-ca.key` and `server.crt`
   byte-identical.
7. A replacement prints exactly one CA note, naming the uncovered names and `./zbui restart`.
8. `docs/local-tls.md` describes rules 1, 2 and 5; `CHANGELOG.md` has a *Fixed* line.

### Out of scope

- The `acme`, `tunnel` and `proxy` modes, which render no local CA (`tests/e2e/proxy.sh` calls
  `render_local_ca` itself, with names all under `zbui.localhost`; unaffected).
- IP addresses in the certificate: extra names are DNS names only, as today.
- Removing an old CA from devices, which only the operator can do.
- Validating that extra names are well-formed hostnames.

### Deferred

None yet.

### Assumptions

- Fewer names keep the CA (rule 4): replacing it would make every device trust a new CA for no
  change in what works, and the old CA permits only names the operator configured, now or earlier.
- A CA is never narrowed or merged: switching `ZBUI_DOMAIN` back and forth replaces it each
  time, and each old CA stays trusted on devices until the operator removes it.
- The verifier used by the tests (`cryptography`'s `PolicyBuilder`, 50.0.2 here; CI installs the
  latest) enforces DNS name constraints the way browsers do: the reproduction above matched the
  issue's reading of the code. No browser was tried.
