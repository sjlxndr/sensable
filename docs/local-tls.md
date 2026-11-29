# Local HTTPS for testing (ZBUI_TLS=local)

Service workers, Web Push and secure cookies only work over trusted HTTPS. Before you have a real
domain, `./zbui setup` creates a small private certificate authority (CA) and issues a certificate
for `ZBUI_DOMAIN` (default `zbui.localhost`), `auth.<domain>`, `z2m.<domain>` and any names in
`ZBUI_LOCAL_CERT_EXTRA_NAMES`.

- The CA certificate is `data/certs/ca.crt` (`./zbui ca` prints the path).
- Its key is `secrets/local-ca.key`. It never leaves this machine.
- The CA is **name-constrained** to the names it was created for (`ZBUI_DOMAIN` and any
  certificate name outside it) and everything under them, so even if its key leaked it couldn't
  impersonate other sites. A broad name in `ZBUI_LOCAL_CERT_EXTRA_NAMES`, such as `home.arpa`,
  widens that to everything under it.
- Changing `ZBUI_DOMAIN` to, or adding, a name the CA does not cover makes setup replace the CA
  and say so. Trust the new `data/certs/ca.crt` on each device, then run `./zbui restart`.
  Removing a name keeps the CA.

Trust the CA once on each device you test with:

| Device | How |
|---|---|
| Linux (Chrome/Firefox) | `certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n zbui-local -i data/certs/ca.crt`; Firefox: Settings → Certificates → Import |
| macOS | Open `ca.crt` → Keychain Access → System → double-click it → Trust: *Always Trust* |
| Windows | Double-click `ca.crt` → Install → Local Machine → *Trusted Root Certification Authorities* |
| iPhone/iPad | AirDrop or email the file → Settings → *Profile Downloaded* → Install, then Settings → General → About → Certificate Trust Settings → enable it |
| Android | Settings → Security → Encryption & credentials → Install a certificate → CA certificate |

`*.localhost` resolves to the same machine only, so to test from a phone use a LAN-resolvable name
in `ZBUI_DOMAIN` (e.g. `zbui.home.arpa` in your router's DNS), then apply it as the README's
[Configuration](../README.md#configuration) section says.

Switching to the real domain: set `ZBUI_DOMAIN`, `ZBUI_TLS=acme` (or `tunnel` or `proxy`, each
with the extra steps in [exposure.md](exposure.md)), register the IdP redirect URI for the real
auth hostname, then run `./zbui up` and `./zbui restart pomerium`
([why](../README.md#configuration)). You can remove the local CA from your devices afterwards.
