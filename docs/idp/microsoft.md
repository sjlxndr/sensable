# Microsoft (Entra ID or personal accounts)

1. <https://entra.microsoft.com> → **App registrations → New registration**.
   - Supported account types: your tenant only, or "Personal Microsoft accounts" for outlook.com
     and hotmail.com addresses.
   - Redirect URI (Web): `https://auth.<your-domain>/oauth2/callback`.
2. **Certificates & secrets → New client secret**.
3. **Token configuration → Add optional claim → ID → email**.
4. Set:

   ```bash
   SENSABLE_IDP_PROVIDER=azure
   SENSABLE_IDP_CLIENT_ID=<Application (client) ID>
   SENSABLE_IDP_CLIENT_SECRET=<secret value>
   SENSABLE_IDP_PROVIDER_URL=https://login.microsoftonline.com/<tenant-id or "consumers">/v2.0
   ```
