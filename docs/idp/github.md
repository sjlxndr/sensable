# GitHub

1. GitHub → **Settings → Developer settings → OAuth Apps → New OAuth App**.
2. Fill in:
   - Homepage URL: `https://<your-domain>`
   - Authorization callback URL: `https://auth.<your-domain>/oauth2/callback`
3. Generate a client secret, then set:

   ```bash
   ZBUI_IDP_PROVIDER=github
   ZBUI_IDP_CLIENT_ID=Iv1....
   ZBUI_IDP_CLIENT_SECRET=...
   ```

GitHub is OAuth 2.0, not OpenID Connect. Pomerium looks up the account's primary **verified**
email, and that's the address the allowlist must contain.
