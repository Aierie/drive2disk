# drive2disk documentation

drive2disk turns Google Drive folders into folders on an Archil disk, with the text of every file extracted (OCR
included), and keeps them in sync. It also offers shared writable folders, called **spaces**. Any Linux machine
mounts them under `~/drive` with one command and searches them with `drive2disk search`. The admin hands out access
and can end any one machine.

The service is a Cloudflare Worker. In these pages its address is `https://drive2disk.example.workers.dev`; use your
own deployment's address instead.

## Guides

| Page | For whom |
|---|---|
| [Admin guide](admin-guide.md) | The person who deploys the service, connects Google, adds folders and gives people access. |
| [Connecting a machine](connecting-a-machine.md) | Anyone putting the folders on a Linux machine: a laptop, a server, a cloud sandbox, an agent's environment. |
| [Using the folders](using-the-folders.md) | People and agents who read, search and write the folders once they are mounted. |
| [Security model](security-model.md) | Anyone deciding whether to trust it: who holds what, what an agent can see, how fast access ends, what is not tested. |
| [Troubleshooting](troubleshooting.md) | Anyone who got a message they do not understand. Each real message, and what to do. |

## Reference (generated from the code)

These pages are written by `npm run docs` in `app/worker`. Do not edit them by hand.

| Page | What it lists |
|---|---|
| [`drive2disk` command](reference/cli.md) | The command's own help text: subcommands and exit codes. |
| [Folder tool](reference/folder-tool.md) | The options of `drive2disk.py search`, `ls`, `show` and `status` inside each Drive folder. |
| [MCP tools](reference/mcp-tools.md) | The MCP server's tools, their descriptions and input schemas. |
| [HTTP routes](reference/http-routes.md) | Every route the Worker serves, and who may call it. |
| [Test-build routes](reference/dev-routes.md) | The routes only the test build serves (faults, demo seeding, QA sign-in, evaluation). |

To regenerate, or to check that the committed pages still match the code (for CI or a pre-commit step):

```bash
cd app/worker
```

```bash
npm run docs
```

```bash
npm run docs -- --check
```

`--check` writes nothing. It exits 1 when a reference page differs from what the code gives, or when a route is
matched in `src/service.ts` or `src/mcp.ts` but has no row in `src/routes.ts` (or the other way round). The test
build's routes (`src/dev/`) are checked the same way against `src/dev/routes.ts` and listed in `dev-routes.md`.

## Other pages in the repository

These already exist. The guides above link to them rather than repeat them.

| Page | What it is |
|---|---|
| [`SPEC.md`](../SPEC.md) | The behaviour contract, with the check behind each promise. |
| [`app/worker/RUNBOOKS.md`](../app/worker/RUNBOOKS.md) | Crisis runbooks: leaked credentials, outages, stuck syncs. |
| [`app/worker/SETUP-google.md`](../app/worker/SETUP-google.md) | Making the Google OAuth client, step by step. |
| [`ARCHITECTURE.md`](../ARCHITECTURE.md) | How the code delivers the spec, and what looks fragile. |
| [`demo/README.md`](../demo/README.md) | The demo video and the measured figures behind it. |
| [`drive2disk/AGENT.md`](../drive2disk/AGENT.md) | The guide every Drive folder carries for agents (`AGENT.md` in the folder). |
| `results/` | The write-ups behind every measured figure quoted in these pages. |

## Words used in these pages

- **Admin**: the person who holds the admin token and runs the admin page.
- **Drive folder**: a Google Drive folder the admin added. It is copied onto its own Archil disk and is read-only for
  everyone.
- **Space** (shared space): a folder that lives only on an Archil disk, with no Drive behind it. A token may be allowed
  to write it.
- **Reader token**: a secret starting `dsr_` that names some folders and spaces. The admin gives it to a person as one
  command.
- **Grant** (identity grant): the same set of folders, given to an email address instead of a token. The person signs
  in to use it.
- **Machine**: one Linux computer where the command ran, for one home folder. The service knows it as a **session**.
- **Session**: one machine's access, for at most 3 days. The machine renews it with its **key**.
- **The one command**: `curl -fsSL https://drive2disk.example.workers.dev/get | sh`, with or without a token in front of
  `sh`.
