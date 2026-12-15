# Give a person or an agent access

Three ways, from the admin page's **People & access** section:

- a **reader token**: a secret the person pastes as one command;
- a **grant**: folders given to an email address; the person signs in and approves their own machines (needs
  [sign-in](set-up-sign-in.md) set up);
- the **admin token** itself, on a machine you trust.

What each kind carries, and the 25-machine limit, are in the [admin page reference](../reference/admin-page.md#tokens-and-grants).
How the person then connects is in [Connect a machine](connect-a-machine.md).

## Make a reader token

A **reader token** is a secret starting `dsr_` that names some folders and spaces. Its holder can connect up to 25
machines with it.

1. Under **People & access**, type a **Name** that says who or what it is for, for example `Maya`.
2. Under **Can use**, tick each folder and space. For a space, also tick **can write** if they may change it. Drive
   folders are always read-only: the service refuses write access to them ("Drive folders are read-only.").
3. Optional: set **Expires**. The token stops working then, and the end date is also written onto the Archil
   credentials, so Archil ends access even if the service is down.
4. Press **Give access**. The page shows the command **once**:

   ```text
   curl -fsSL https://drive2disk.example.workers.dev/get | DRIVE2DISK_TOKEN='dsr_…' sh
   ```

5. Press **Copy command** and send it to the person by a private channel. Then press **Done**. The page cannot show it
   again; if it is lost, revoke the token and make a new one.

The token's rules (at most 25 machines; running the command again on the same machine reuses its place; the token
stays in shell history) are in the [admin page reference](../reference/admin-page.md#tokens-and-grants). To let
people connect without holding a token at all, make a grant (below).

## Create a grant

On the admin page, **People & access**: type a name, **their email** (the address they sign in with, for example
their Gmail), tick what they can use, and press **Give access**. No command is shown: nothing exists that a person
could paste. They open `https://drive2disk.example.workers.dev/me`, sign in, and approve their own machines.

The same through the admin API (folder keys are in `GET /admin/api/state`, under `folders`):

```bash
read -rs ADMIN && export ADMIN
```

```bash
curl -fsS -X POST -H "x-drive2disk-token: $ADMIN" -H "content-type: application/json" \
  -d '{"name": "Maya (signed in)", "owner": "maya@example.com", "folders": ["<key of Reports>", "<key of team-notes>"], "write": ["<key of team-notes>"]}' \
  https://drive2disk.example.workers.dev/admin/api/tokens
```

- `folders` are the folders and spaces it may read; `write` lists spaces it may write (only spaces; a Drive folder in
  `write` is refused).
- Add `"ends": "2027-01-31T18:00:00Z"` for an end date.
- The email is stored in lower case. One email may have several grants; the person then picks one (the MCP tool's
  `grant` argument, or the section of `/me`).

The grant then appears on the admin page under **People & access** like any token, with its machines, **Revoke** and
**End**.

## Let a grant's owner make environment tokens for unattended machines

Some machines connect with nobody there: a cloud agent's setup script, a scheduled job. For these, **the person who
owns a grant** makes an **environment token** at `/me`:

1. They sign in at `https://drive2disk.example.workers.dev/me`.
2. In the grant's section, under **Environment tokens**, they type which environment it is for (for example
   `claude-cloud`) and press **Create environment token**. The value is shown once.
3. They put it in the environment's own settings, never in a chat:
   - a **Claude Code cloud environment**: a network secret for host `drive2disk.example.workers.dev`, header
     `Authorization`, prefix `Bearer`. The environment's proxy adds it to requests, and the sandbox never holds it;
   - an **Amp orb** or another sandbox: a secret environment variable `DRIVE2DISK_TOKEN`.
4. In that environment, `curl -fsSL https://drive2disk.example.workers.dev/get | sh` connects with no pairing. Nothing
   in that command is secret.

What you, the admin, see and control:

- The environment token is a token of its own, named `<grant name> · <label>`, with the grant's folders, write rights
  and end date. It is listed under **People & access** with its machines.
- It is refused whenever its grant is: revoking the grant also stops every environment token made from it.
- The owner can **Refresh** it at `/me` (a new value; the old one stops at once, and machines already connected keep
  their sessions until those run out or are ended) or **Revoke** it (every machine it connected loses access).

## Use the admin token on your own machine

The admin token also works in the one command:

```text
curl -fsSL https://drive2disk.example.workers.dev/get | DRIVE2DISK_TOKEN='<admin token>' sh
```

It mounts every Drive folder (read-only) and every space (writable). Machines connected this way are listed on the
admin page under **Admin token**, and replacing the admin token ends them all. Use it to look after spaces, for example
to check a space's files from a machine you trust after a writer's access was taken back.
