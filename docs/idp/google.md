# Google

1. Go to <https://console.cloud.google.com/> and create or select a project.
2. **APIs & Services → OAuth consent screen**:
   - User type **External**, and leave it in **Testing**.
   - Under *Test users*, add the Google accounts that should sign in. While in Testing, only
     those accounts can use the client. That's a useful second allowlist.
3. **APIs & Services → Credentials → Create credentials → OAuth client ID**:
   - Application type **Web application**.
   - Authorized redirect URI: `https://auth.<your-domain>/oauth2/callback`.
4. Copy the client ID and secret into `.env`:

   ```bash
   SENSABLE_IDP_PROVIDER=google
   SENSABLE_IDP_CLIENT_ID=1234-abc.apps.googleusercontent.com
   SENSABLE_IDP_CLIENT_SECRET=GOCSPX-...
   ```

Google requires a real public domain for redirect URIs. For local testing on `*.localhost`, use
the test-only mock IdP (`tests/e2e/run.sh`), or test against your real domain with
`SENSABLE_TLS=acme`.
