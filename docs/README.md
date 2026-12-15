# drive2disk documentation

drive2disk copies Google Drive folders onto an Archil disk, with the text of every file extracted (OCR included), and
keeps them in sync. It also offers shared writable folders, called **spaces**. Any Linux machine mounts them under
`~/drive` with one command and searches them with `drive2disk search`. The admin hands out access and can end any one
machine.

The service is a Cloudflare Worker. In these pages its address is `https://drive2disk.example.workers.dev`; use your
own deployment's address instead. Words used throughout are in the [glossary](reference/glossary.md).

The pages are in four parts: a tutorial to learn by doing, how-to guides for a task you already have in mind,
reference to look things up, and explanation for the why.

## Tutorial

| Page | For whom |
|---|---|
| [Your first folder on your first machine](tutorials/first-folder-first-machine.md) | An admin with a deployed service: add a folder, connect a machine, search, share a note, end the machine. |

## How-to guides

Running the service (the admin; [`admin-guide.md`](admin-guide.md) lists these in order):

| Page | Task |
|---|---|
| [Deploy](how-to/deploy.md) | Deploy the Worker with your Cloudflare, Archil and Google accounts. |
| [Set up the Google OAuth client](how-to/set-up-google-oauth.md) | Make the OAuth client and store it on the Worker. |
| [Make a Drive test folder](how-to/make-a-drive-test-folder.md) | Build a Drive folder with the cases a sync must handle. |
| [Add folders and spaces](how-to/add-folders-and-spaces.md) | Connect Google, add a Drive folder, create a shared space. |
| [Give access](how-to/give-access.md) | Reader tokens, grants, environment tokens, the admin token on your own machine. |
| [Set up sign-in](how-to/set-up-sign-in.md) | Cloudflare Access, Google sign-in, admins by email, the MCP server. |
| [End access](how-to/end-access.md) | End a machine, revoke, remove a folder, disconnect Google, a lost laptop. |
| [Set up alerts](how-to/set-up-alerts.md) | Email and signed webhooks; checking a delivery; rotating a secret. |
| [`app/worker/RUNBOOKS.md`](../app/worker/RUNBOOKS.md) | Incidents: leaked credentials, outages, stuck syncs, a deleted space. |
| [Run the checks](how-to/run-the-checks.md) | The tests and checks, and regenerating the reference pages. |

On a machine (people, and agents working for them):

| Page | Task |
|---|---|
| [Connect a machine](how-to/connect-a-machine.md) | With a token, by pairing, a one-time command, or an environment token; renewing; after a restart. |
| [Search and read the folders](how-to/search-and-read.md) | Status, search, the folder tool, writing in a space, working from an agent. |
| [Troubleshooting](how-to/troubleshooting.md) | Each message drive2disk prints, and what to do. |

## Reference

Written by hand:

| Page | What it lists |
|---|---|
| [Settings](reference/settings.md) | The Worker's variables, bindings and secrets. |
| [Admin page](reference/admin-page.md) | Folder states, what tokens and grants carry, the machines list. |
| [Alerts](reference/alerts.md) | Each alert and when it is sent; webhook rules; a delivery's form. |
| [Status and search output](reference/status-and-search-output.md) | Every line of `drive2disk status` and `search`, and the exit codes. |
| [Files and folders](reference/files-and-folders.md) | What lands on a machine; what a Drive folder contains. |
| [Glossary](reference/glossary.md) | The words used here, and the names kept from the first spike. |

Generated from the code by `npm run docs` in `app/worker` (do not edit by hand; see [Run the checks](how-to/run-the-checks.md#regenerate-the-reference-pages)):

| Page | What it lists |
|---|---|
| [`drive2disk` command](reference/cli.md) | The command's own help text: subcommands and exit codes. |
| [Folder tool](reference/folder-tool.md) | The options of `drive2disk.py search`, `ls`, `show` and `status` inside each Drive folder. |
| [MCP tools](reference/mcp-tools.md) | The MCP server's tools, their descriptions and input schemas. |
| [HTTP routes](reference/http-routes.md) | Every route the Worker serves, and who may call it. |
| [Test-build routes](reference/dev-routes.md) | The routes only the test build serves (faults, demo seeding, QA sign-in, evaluation). |

Elsewhere: [`SPEC.md`](../SPEC.md), the behaviour contract, each promise with the check behind it;
[`drive2disk/AGENT.md`](../drive2disk/AGENT.md), the guide every synced Drive folder carries as `AGENT.md`;
[`drive2disk/README.md`](../drive2disk/README.md), the pipeline on its own.

## Explanation

| Page | What it explains |
|---|---|
| [Why drive2disk exists](explanation/why-drive2disk.md) | The premise, what was measured, and what it is not. |
| [How it works](explanation/how-it-works.md) | The parts; sync, mount, renewal and taking access back; production and test builds. |
| [Security model](explanation/security-model.md) | Who holds what, what an agent can see, how fast access ends, known limits. |
| [Architecture review](explanation/architecture-review.md) | A reviewer's reading of the code: data model, flows, where the complexity is, weak points. |

Design records (not descriptions of the current code):

| Page | Status |
|---|---|
| [A simpler architecture for a rewrite](design/simpler-rewrite-proposal.md) | A proposal; nothing in it is built. |
| [`drive2disk/HANDLERS.md`](../drive2disk/HANDLERS.md) | The design of the file-type handlers; partly built (its own header says which steps). |

The evidence behind every measured figure in these pages is in [`EVIDENCE.md`](../EVIDENCE.md) and the dated
write-ups in [`results/`](../results/README.md).
