# Set up the Google OAuth client

The service reads Drive with an OAuth client of your own. This page makes a **Web application** client, enables the
Drive API, and stores the client on the Worker. Nothing here passes a secret through drive2disk: the client secret
goes only into `wrangler secret put`, which reads it from your terminal. Never print, log, paste or commit it.

The redirect URI must be exactly your service's address followed by `/oauth/google/callback`:

```text
https://drive2disk.example.workers.dev/oauth/google/callback
```

The scope the service asks for is `https://www.googleapis.com/auth/drive.readonly`. The write-back beta (see the
[settings reference](../reference/settings.md)) asks separately for `drive.file`; add it only if you use that beta.

## Choose a project type

- **Personal** (try this first): one Google account only, no 7-day limit. Google's documentation
  (<https://support.google.com/cloud/answer/15549945>, read 9 Dec 2026) says it limits authorization "exclusively to
  the single Google Account that created the application"; that Personal mode apps "do not require OAuth app
  verification, are not subject to the OAuth user cap or 7-day test user token expiration"; and that it is "a
  one-time selection": a Personal project cannot later become External or Internal. So use a fresh project for it.
- **External, in Testing**: any test user you list, but Google ends the consent after 7 days, and you must connect
  Google again each week. Users beyond test users need Google's verification of a restricted scope.

## 1. Make the project and enable the Drive API

For an External project, from a terminal with `gcloud`:

```sh
gcloud auth login
PROJECT=drive2disk-$(date +%m%d)               # any unused ID
gcloud projects create "$PROJECT" --name="drive2disk"
gcloud config set project "$PROJECT"
gcloud services enable drive.googleapis.com
gcloud services list --enabled | grep drive     # expect drive.googleapis.com
```

A project with no billing account is fine; the Drive API does not need billing.

## 2a. Personal project

1. Open <https://console.cloud.google.com/auth/overview/personal>, the Personal mode onboarding page. It creates the
   project and an OAuth client in one step.
2. If it asks for the client type, choose **Web application**, with the redirect URI above.
3. If it creates a different client type (for example Desktop), go to **Clients → Create client** in the same
   project and make a **Web application** client with that redirect URI.
4. Enable the Drive API in that project: `gcloud services enable drive.googleapis.com --project <its id>`.
5. Under **Data access**, add `drive.readonly`. Also add `drive.file` if you leave `DS_BETA_WRITEBACK=1` (the
   committed setting), so the write-back beta's consent matches.
6. Go on to step 3 with this client's ID and secret.

`[untested]` The deployed service used an External project in Testing (2b), with a personal Google account;
Workspace accounts were not tried. The Personal route was not run with this service, so two questions about it are
open: whether `drive.readonly` is granted without a warning screen, and whether the refresh token outlives 7 days.

## 2b. External project, in Testing

The OAuth consent screen and a Web application client cannot be created with `gcloud` for an external app
(`gcloud iap oauth-brands` makes internal-only brands, and Google says the IAP OAuth Admin APIs are being turned down
in 2026: `gcloud iap oauth-clients create --help`). In the browser, in the project from step 1:

1. <https://console.cloud.google.com/auth/overview?project=$PROJECT> → **Get started**.
   - App name: `drive2disk`. User support email: yours.
   - Audience: **External**.
   - Contact email: yours. Agree, **Create**.
2. **Audience** page: publishing status stays **Testing**. Under **Test users**, add the Google account whose Drive
   you will share.
3. **Data access** page → **Add or remove scopes** → add `https://www.googleapis.com/auth/drive.readonly` (and
   `https://www.googleapis.com/auth/drive.file` if you leave `DS_BETA_WRITEBACK=1`), then **Save**.
4. **Clients** page → **Create client**:
   - Application type: **Web application**. Name: `drive2disk`.
   - Authorized redirect URIs, exactly the redirect URI above.
   - **Create**. Keep the dialog open for step 3; do not download the JSON into a synced folder.

## 3. Store the client on the Worker

In `app/worker`, `wrangler` prompts for each value; paste the client ID, then the secret. Nothing is echoed.

```sh
npx wrangler secret put GOOGLE_CLIENT_ID
```

```sh
npx wrangler secret put GOOGLE_CLIENT_SECRET
```

```sh
npx wrangler secret list     # expect both names (values are never shown)
```

## 4. Connect Google

After the next deploy, press **Connect Google** on the admin page ([Add folders and
spaces](add-folders-and-spaces.md#connect-google)). Approving Google's consent stores the refresh token in the
Durable Object's storage, and nowhere else.

To make a Drive folder that exercises the sync's edge cases, see
[Make a Drive test folder](make-a-drive-test-folder.md).
