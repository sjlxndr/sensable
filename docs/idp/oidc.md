# Any OpenID Connect provider (Keycloak, Authentik, Zitadel, …)

Use this when you already run an IdP, or to federate several social logins behind one broker.

```bash
SENSABLE_IDP_PROVIDER=oidc
SENSABLE_IDP_PROVIDER_URL=<issuer URL, i.e. what /.well-known/openid-configuration lives under>
SENSABLE_IDP_CLIENT_ID=sensable
SENSABLE_IDP_CLIENT_SECRET=...
```

Client settings on the provider side:
- A confidential client using the authorization code flow, with redirect URI
  `https://auth.<your-domain>/oauth2/callback`.
- The ID token or userinfo must include `email`, and the provider should only release
  **verified** emails.

Examples:
- **Keycloak:** issuer `https://keycloak.example.com/realms/<realm>`. Create a client with
  *Client authentication* on and *Standard flow* on.
- **Authentik:** create an OAuth2/OpenID Provider and an Application. Issuer
  `https://authentik.example.com/application/o/<slug>/`.

The IdP must be reachable from the Sensable host (Pomerium fetches its discovery document and keys)
and from users' browsers.
