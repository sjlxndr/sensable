# Sign-in providers

zbui never handles passwords. Pomerium sends users to an identity provider (IdP) you choose,
then checks their email against `auth.users` in `config/zbui.yaml`. The app checks it again on
every request.

Every provider needs the same three things in `.env`:

```bash
ZBUI_IDP_PROVIDER=google            # see the table
ZBUI_IDP_CLIENT_ID=...
ZBUI_IDP_CLIENT_SECRET=...
# ZBUI_IDP_PROVIDER_URL=...         # only where the table says so
```

At the provider, register a **web application** with this **redirect URI**:

```
https://<ZBUI_AUTH_DOMAIN>/oauth2/callback      # default auth.<ZBUI_DOMAIN>
```

After changing any of these, run `./zbui up`: it re-runs setup, and the running Pomerium picks
up the new settings (a new client secret recreates it).

| Provider | `ZBUI_IDP_PROVIDER` | `ZBUI_IDP_PROVIDER_URL` | Guide |
|---|---|---|---|
| Google | `google` | — | [google.md](google.md) |
| GitHub | `github` | — | [github.md](github.md) |
| Microsoft Entra ID / personal accounts | `azure` | `https://login.microsoftonline.com/<tenant>/v2.0` | [microsoft.md](microsoft.md) |
| Keycloak, Authentik, Zitadel, any OIDC | `oidc` | issuer URL | [oidc.md](oidc.md) |
| Okta / Auth0 / Cognito | `okta` / `auth0` / `cognito` | issuer URL | Pomerium docs: identity providers |

## One provider at a time

Pomerium (open-source) uses one IdP per instance (ADR-0005). To offer several logins (say Google
**and** GitHub), point zbui at a broker that federates them: a hosted one (Auth0, Okta) or one you
already run (Keycloak, Authentik). Then configure that broker here as `oidc`.

## Emails must match exactly

The allowlist compares email addresses case-insensitively. Use the address the provider reports:
the primary Google address, or the primary *verified* GitHub email.
