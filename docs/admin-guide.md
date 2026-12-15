# Admin guide

For the person who deploys drive2disk, connects Google, adds folders and decides who gets them. Each task has its own
page; this one lists them in the order you meet them. The service address in these pages is
`https://drive2disk.example.workers.dev`. Use your own.

| Task | Page |
|---|---|
| Deploy the service: Cloudflare, Archil, the admin token | [Deploy](how-to/deploy.md) |
| Make the Google OAuth client | [Set up the Google OAuth client](how-to/set-up-google-oauth.md) |
| Connect Google, add Drive folders, create shared spaces | [Add folders and spaces](how-to/add-folders-and-spaces.md) |
| Give a person or an agent access: reader tokens, grants, environment tokens, the admin token on your own machine | [Give access](how-to/give-access.md) |
| Let people sign in with their email (Access, `/me`, the MCP server, admins who sign in with Google) | [Set up sign-in](how-to/set-up-sign-in.md) |
| End a machine, revoke a token, remove a folder, disconnect Google, a lost laptop | [End access](how-to/end-access.md) |
| **Alerts**: email and signed webhooks, checking a delivery, rotating a secret | [Set up alerts](how-to/set-up-alerts.md); what is sent: [alerts reference](reference/alerts.md) |
| A leaked credential, an Archil outage, a stuck sync, a deleted space | [`app/worker/RUNBOOKS.md`](../app/worker/RUNBOOKS.md), starting with "First five minutes, whatever broke" |
| A message on a machine you do not understand | [Troubleshooting](how-to/troubleshooting.md) |

What the admin page shows (folder states, tokens, machines) is in the [admin page reference](reference/admin-page.md),
and every setting by name in the [settings reference](reference/settings.md).
