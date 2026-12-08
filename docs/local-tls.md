# Local HTTPS for testing (SENSABLE_TLS=local)

Service workers, Web Push and secure cookies only work over trusted HTTPS. Before you have a real
domain, `./sensable setup` creates a small private certificate authority (CA) and issues a
certificate for `SENSABLE_DOMAIN` (default `sensable.localhost`), `auth.<domain>`, `z2m.<domain>`
and any names in `SENSABLE_LOCAL_CERT_EXTRA_NAMES`.

- The CA certificate is `data/certs/ca.crt` (`./sensable ca` prints the path).
- Its key is `secrets/local-ca.key`. It never leaves this machine.
- The CA is **name-constrained** to the names it was created for (`SENSABLE_DOMAIN` and any
  certificate name outside it) and everything under them, so even if its key leaked it couldn't
  impersonate other sites. A broad name in `SENSABLE_LOCAL_CERT_EXTRA_NAMES`, such as `home.arpa`,
  widens that to everything under it.
- Changing `SENSABLE_DOMAIN` to, or adding, a name the CA does not cover makes setup replace the CA
  and say so. Trust the new `data/certs/ca.crt` on each device, then run `./sensable restart`.
  Removing a name keeps the CA.

Trust the CA once on each device you test with:

| Device | How |
|---|---|
| Linux (Chrome/Firefox) | `certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n sensable-local -i data/certs/ca.crt`; Firefox: Settings → Certificates → Import |
| macOS | Open `ca.crt` → Keychain Access → System → double-click it → Trust: *Always Trust* |
| Windows | Double-click `ca.crt` → Install → Local Machine → *Trusted Root Certification Authorities* |
| iPhone/iPad | AirDrop or email the file → Settings → *Profile Downloaded* → Install, then Settings → General → About → Certificate Trust Settings → enable it |
| Android | Settings → Security → Encryption & credentials → Install a certificate → CA certificate |

`*.localhost` resolves to the same machine only, so to test from a phone use a LAN-resolvable name
in `SENSABLE_DOMAIN` (e.g. `sensable.home.arpa` in your router's DNS), then apply it as the README's
[Configuration](../README.md#configuration) section says.

Switching to the real domain: set `SENSABLE_DOMAIN`, `SENSABLE_TLS=acme` (or `tunnel` or `proxy`,
each with the extra steps in [exposure.md](exposure.md)), register the IdP redirect URI for the real
auth hostname, then run `./sensable up` and `./sensable restart pomerium`
([why](../README.md#configuration)). You can remove the local CA from your devices afterwards.
