# Glossary

Words used across these pages, in the code and on the admin page.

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
- **Session**: one machine's access, for at most 3 days, named by 8 characters such as `2e901d56`. The admin page
  lists machines by it. The machine renews it with its **machine key**.
- **Machine key**: a secret the machine makes for itself and keeps in root's folder. It renews the session with no
  token. Nobody types it or sees it.
- **Lineage**: a machine's identity across renewals. A machine that renews keeps its lineage; End ends the whole
  lineage.
- **View key**: the person's key on the machine (`dsv_…`). It can only ask the service about this machine's session.
- **Guard**: a background check, run as root, that asks the service about this machine every 15 seconds and takes
  away writable spaces the machine has lost.
- **Pairing ID**: 8 characters a machine with no token shows, for a signed-in person to approve at `/me`. Not a
  secret.
- **One-time code**: a code starting `dse_`, made at `/me`, that connects one machine within 15 minutes.
- **Environment token**: a token made at `/me` from a grant, for machines with nobody there; kept in the
  environment's own secret settings.
- **The one command**: `curl -fsSL https://drive2disk.example.workers.dev/get | sh`, with or without a token in front of
  `sh`.
- **Working disk**: the Archil disk set by `ARCHIL_DISK_ID`, where syncs and text extraction run before each folder
  is published to its own disk.
- **Ledger**: the Durable Object's table of every Archil credential the service made. A credential the rows no
  longer justify is deleted by the reconcile step.

## Names kept from the first spike

| Name | Where | Why it is kept |
|---|---|---|
| `archil-spike-d` | The Worker's name (`wrangler.jsonc`), and so its `workers.dev` address | Deployed state is bound to it. |
| `SpikeD` | The Durable Object class, exported by `src/index.ts` | The Durable Object's storage belongs to this class (`migrations` in `wrangler.jsonc`). |
| `SPIKE` | The Durable Object binding | Bound to the class above. |
| `drivesearch` | The product's earlier name, in some state paths and storage keys | Renaming would mean migrating that state. |
