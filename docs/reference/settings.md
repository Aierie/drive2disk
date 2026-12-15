# Settings reference

The Worker's variables, bindings and secrets, by name. Variables and bindings go in `app/worker/wrangler.jsonc` (or a
copy, `wrangler.local.jsonc`, that git ignores). How to set them up in order is in [Deploy](../how-to/deploy.md).

Never put a value in chat, a ticket or a commit. Secrets go in with `npx wrangler secret put <NAME>`, which reads the
value from your terminal.

| Name | Kind | What it is |
|---|---|---|
| `PUBLIC_BASE` | variable (`wrangler.jsonc`) | The service's address. It goes into every command and every sign-in redirect. |
| `ARCHIL_REGION` | variable | The Archil region, for example `aws-us-east-1`. |
| `ARCHIL_DISK_ID` | variable | The working disk, where syncs and text extraction run before each folder is copied to its own disk. |
| `OAUTH_KV` | KV binding | Storage for sign-ins and MCP clients. |
| `ARCHIL_API_KEY` | secret | Archil's API key. It opens every disk: guard it like a root password. |
| `DS_ADMIN_TOKEN` | secret | The admin token: opens the admin page and every folder. At least 20 characters. |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | secrets | The Google OAuth client. |
| `ACCESS_TEAM_DOMAIN`, `ACCESS_CLIENT_ID`, `ACCESS_CLIENT_SECRET` | secrets | The Access for SaaS app. All three and `OAUTH_KV` must be set, or sign-in stays off. |
| `ALERT_EMAIL` | `send_email` binding | Optional: alert emails through Cloudflare Email Service. No API key. See [Alerts](alerts.md). |
| `DS_ALERT_FROM` | variable | Optional: the alert sender, on your onboarded Email Service domain. |
| `DS_BETA_WRITEBACK` | variable | `1` shows "Write back to Drive (beta)" on each space (`src/writeback.ts`). Nothing is copied until the admin turns it on for a space and allows `drive.file` on Google's consent screen. The committed `wrangler.jsonc` sets it to `1`. The live path is untested ([`results/writeback-beta.md`](../../results/writeback-beta.md)). |

The production Worker (`src/index.ts`) has no test switches. Fault injection, demo seeding, QA sign-in and the
evaluation routes are in a separate test build (`src/dev/index.ts`) that local tests run with `wrangler dev`; deploy it,
if ever, only as a separate Worker. The full list of routes is in the [HTTP routes reference](http-routes.md),
and the test build's extra routes in [dev-routes.md](dev-routes.md).

## Names that look odd

The Worker is named `archil-spike-d`, its Durable Object class `SpikeD` and the binding `SPIKE`; some state paths
and storage keys contain `drivesearch`. These names come from the project's first spike and are kept because
deployed state is bound to them. See the [glossary](glossary.md).
