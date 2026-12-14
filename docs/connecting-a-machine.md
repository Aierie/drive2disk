# Connecting a machine

For anyone who puts the folders on a Linux machine: their own laptop, a server, or an agent's sandbox.

The service address in these pages is `https://drive2disk.example.workers.dev`. Use the one your admin gives you.

Contents:

1. [Before you start](#1-before-you-start)
2. [With a reader token](#2-with-a-reader-token)
3. [With no token: pairing](#3-with-no-token-pairing)
4. [A one-time command for your own computer](#4-a-one-time-command-for-your-own-computer)
5. [Environment tokens: machines with nobody there](#5-environment-tokens-machines-with-nobody-there)
6. [What lands on the machine, and what never does](#6-what-lands-on-the-machine-and-what-never-does)
7. [Renewal and expiry](#7-renewal-and-expiry)
8. [After a restart or a crashed mount](#8-after-a-restart-or-a-crashed-mount)
9. [Disconnecting](#9-disconnecting)

---

## 1. Before you start

Every way in ends with the same program, **the one command**:

```text
curl -fsSL https://drive2disk.example.workers.dev/get | sh
```

It differs only in what proves you may have the folders: a token in the command, a pairing someone approves, or a token
the environment adds by itself.

The machine needs:

- **Linux** with **root**, or a user who may run `sudo`. Mounting needs root. Tested on Ubuntu 24.04 only.
- **FUSE** (`/dev/fuse`). Most Linux VMs have it. A Docker container needs `--device /dev/fuse --cap-add SYS_ADMIN`.
- **HTTPS** to the service and to `*.archil.com`. Archil's own client also needs **TCP port 8100** to Archil's mount
  servers. Where that port is closed (many sandboxes), the program mounts over HTTPS with rclone instead.
- `python3` and `curl`. The command installs them if they are missing (`apt-get`, `dnf` or `apk`). It also installs
  Archil's client, or rclone and FUSE 3, as the route needs.

Words used here:

- **Session**: one machine's access, named by 8 characters such as `2e901d56`. The admin page lists machines by it.
- **Machine key**: a secret the machine makes for itself and keeps in root's folder. It renews the session with no
  token. Nobody types it or sees it.
- **Guard**: a background check, run as root, that asks the service about this machine every 15 seconds.

---

## 2. With a reader token

The admin gives you a command that holds a **reader token** (a secret starting `dsr_`):

```text
curl -fsSL https://drive2disk.example.workers.dev/get | DRIVE2DISK_TOKEN='dsr_…' sh
```

1. Paste it into a terminal on the machine, as yourself. It asks for your `sudo` password. Only the token passes through
   `sudo`; nothing else from your environment does.
2. It prints which token and folders it found, then mounts them. For example:

   ```text
   Access: reader token "Maya". Folders: Reports, team-notes.
   Mounted 2 folders under /home/maya/drive (rclone over S3):
     /home/maya/drive/Reports  (read-only)
     /home/maya/drive/team-notes  (shared space: you can write here)
   Search: drive2disk search <words>    Status: drive2disk status    Notes: /home/maya/drive/README.md
   ```

3. Check it: `drive2disk status`.

Measured: both folders mounted in 9.8 s on a laptop, and 9.5 s on a second machine ([`demo/README.md`](../demo/README.md)).

Good to know:

- The token stays in your **shell history** inside that command. The program keeps no copy of it.
- **Running it again on the same machine** replaces that machine's session; it does not take a second place of the 25
  machines a token may hold.
- A Drive folder whose first sync is not done yet mounts empty, marked "(read-only; first sync not finished yet: empty
  for now)". It fills in by itself.

---

## 3. With no token: pairing

For people who sign in with their email (the admin made them a **grant**, see the
[admin guide](admin-guide.md#7-sign-in-by-identity-access-mcp-and-me)). Nothing secret is copied anywhere: the machine
makes its own secret and sends only a hash of it.

```mermaid
sequenceDiagram
  participant M as Machine
  participant S as Service
  participant P as Maya, in her browser
  M->>M: make a pairing secret, keep it in root's folder
  M->>S: the secret's hash, the host name
  S-->>M: pairing ID K7QX-2M4P (approve within 10 minutes)
  M-->>P: prints the ID
  loop every 3 seconds, until approved
    M->>S: approved yet?
  end
  P->>S: approve K7QX-2M4P at /me?pair=K7QX-2M4P, signed in
  S-->>M: one session, with only the approved folders
  M->>M: mount, start the guard, delete the pairing secret
```

### Step 1: run the command with no token

```text
curl -fsSL https://drive2disk.example.workers.dev/get | sh
```

It prints:

```text
No drive2disk token reached the service, so this machine asks to be paired.

  Pairing ID: K7QX-2M4P   (this machine: agent-sandbox; approve it within 10 minutes)

Approve it in your browser:
  https://drive2disk.example.workers.dev/me?pair=K7QX-2M4P
(an agent with the drive2disk MCP server can give you this link; only you can approve it). There you choose the
folders and whether this machine stays connected. It connects by itself once you approve it.
The ID is not a secret: only this machine, which holds its own secret, can use it.
```

Then it waits for you. A **waiter** on the machine asks the service every 3 seconds and connects as soon as you approve
the pairing; nobody has to run anything again.
- **At a terminal** the command stays open, shows `Waiting for the approval...`, then `Approved. Connecting...` and the
  folders as they mount, and ends with exit code 0. Ctrl-C stops watching; the machine still connects by itself.
- **Not at a terminal** (an agent's tool, a script) the command ends at once with exit code 3, so the agent can pass on
  the link. The waiter stays behind and connects the machine; `ls ~/drive` or `drive2disk status` shows when.

Running the command again while the waiter waits shows the same pairing ID and starts nothing new, even when two runs
start at the same moment: one run at a time decides whether to pair (it holds `pairing.lock` in root's folder, and hands
it to the waiter it starts), and any other run sends nothing. If the service is busy or unreachable for a while, the
waiter keeps asking until the 10 minutes are up. What the waiter says is in `pairing.log` in root's folder for this home
(`sudo drive2disk store` shows where).

The **pairing ID** is 8 characters from a set with no look-alikes (no `0`, `O`, `1`, `I`, `L`). It is safe to show in a
chat: without the secret in root's folder on that machine, nobody can use it.

### Step 2: you approve it in your browser

**Only a person approves a machine, in their own browser.** An agent cannot: the MCP tool `connect_this_machine`, given
a pairing ID, answers with the approval link and approves nothing:

```text
Not approved yet: only the person can approve a machine, in their own browser. Ask them to open this link:
https://drive2disk.example.workers.dev/me?pair=K7QX-2M4P&f=…
```

(`folders`, if the agent passed some, come out pre-ticked on the page. The person can change them.)

1. Open the link and sign in if asked. Sign-in brings you back to the same link. It lasts 8 hours.
2. The page shows the pairing ID, the machine's host name, how long ago it asked, and the network and country it asked
   from. **Only approve a machine you just started yourself.** If any of these is not what you expect, close the page.
3. Untick folders the machine should not have.
4. Choose how long it stays connected:
   - **Keep this machine connected** ticked: it renews itself until you or the admin end it. Use this for your own
     computer.
   - Unticked (the default): **one session of at most 24 hours**, never renewed. Then it must be paired again.
5. Press **Approve K7QX-2M4P**. The card changes to "Approved".

Anything running as root on that machine, an agent included, can read the folders you choose (and write to the
writable spaces) for as long as it stays connected. The page says so too.

Your machines are listed at `/me`, under each grant, with an **End** button. Ending one cuts it within about a minute,
and the machine says `the person this machine was approved for ended its access on their drive2disk page`.

### Step 3: the machine connects by itself

Within a few seconds of the approval the waiter connects, mounts the approved folders, starts the guard and deletes the
pairing secret. The folders appear under `~/drive`.

If the waiter was stopped (the machine restarted, say), run the same command again within **15 minutes** of the
approval: it finds the pairing secret and connects the same way. If the pairing is not approved within its 10 minutes,
the waiter ends and says to run the command again for a new ID.

If something went wrong, the run says so and, where it can, starts a new pairing with a new ID:

| Message | What to do |
|---|---|
| `Pairing K7QX-2M4P expired before it was approved.` | Approve the new ID it prints, within 10 minutes. |
| `Pairing K7QX-2M4P was approved, but this machine did not finish connecting within 15 minutes.` | Approve the new ID, then run the command sooner. |
| `5 machines on this network are already waiting to be paired.` | Approve the IDs they showed, or wait 10 minutes for them to expire. |
| `Too many machines are waiting to be paired right now.` | Run the command again in a few minutes. |

The last two limits (5 waiting pairings per network, 500 in all) are new in the working tree and `[untested]` on the
deployed service.

---

## 4. A one-time command for your own computer

At `/me`, under **Your own computer**, **One-time command** shows a command once:

```text
curl -fsSL https://drive2disk.example.workers.dev/get | DRIVE2DISK_TOKEN='dse_…' sh
```

- It holds a **one-time code** (starting `dse_`), not a token. It connects **one** machine and works for **15
  minutes**. Run it in your own terminal; never paste it into a chat.
- Once used, the code is spent. The machine then renews itself with its own key, like a browser approval with "keep
  this machine connected".
- If the run stopped after the code was spent but before the machine finished, running the command again says `This
  code was already used here; renewing with this machine's own keys instead.` and carries on.

The MCP tool `connect_this_machine` does **not** hand out one-time codes. Without a pairing ID it returns the pairing
steps above; with one, it returns the approval link (it never approves).

---

## 5. Environment tokens: machines with nobody there

A setup script, a scheduled job or an agent's sandbox may connect with nobody there to approve a pairing. For these the
person makes an **environment token** at `/me` (section **Environment tokens**, **Create environment token**) and puts
it in the environment's own settings:

- **Claude Code cloud environment**: a network secret for host `drive2disk.example.workers.dev`, header
  `Authorization`, prefix `Bearer`. The environment's proxy adds it to each request; the sandbox never holds it.
- **Amp orb or another sandbox**: a secret environment variable `DRIVE2DISK_TOKEN`.

Then, on the machine, the command with no token connects at once, with no pairing:

```text
curl -fsSL https://drive2disk.example.workers.dev/get | sh
```

The token has the grant's folders and write rights. The person can **Refresh** it at `/me` (a new value; the old one
stops at once, and machines already connected keep their sessions) or **Revoke** it (every machine it connected loses
access). Revoking the grant stops it too.

---

## 6. What lands on the machine, and what never does

### In root's folder

Each home that connects gets one folder, owned by root:

```text
/var/lib/drive2disk/<uid>-<10 characters of a hash of the home's path>/
```

`drive2disk store` prints it. It is closed to everyone (mode 0700) except the person, who may pass through it but not
list it (an ACL entry). On a filesystem without ACLs it is left passable by everyone (0711), and the run says so:
other users could then reach the read-only Drive folders if they guessed the names; writable spaces over rclone admit
only the person.

| File | Owner and mode | What it is |
|---|---|---|
| `sessions-held.json` | root, 0600 | The machine keys of this machine's sessions. They renew access. |
| `view-key` | the person, 0600 | The person's key. It can only ask the service about this machine's session. |
| `state.json` | root, 0644 | What is mounted, where, which session, until when. No secret. |
| `rclone.conf` | root, 0600 | The session's Archil S3 keys, when mounted with rclone. |
| `mnt/<session>/<folder>/` | root | The mount points. |
| `connect.py`, `drive2disk` | root | Root's copies of the program, used by `sudo drive2disk reconnect` and the guard. |
| `guard.log`, `guard.status`, `logs/` | root | What the guard did, and the mount programs' logs. |
| `pairing.json` | root, 0600 | Only while a pairing waits: the pairing secret. Deleted once connected. |
| `remount.json`, `renew.last` | root, 0600 | When the guard last tried to mount again or to renew. |

Also `/usr/local/bin/drive2disk` (root, 0755): the `drive2disk` command.

### In your home

| Path | What it is |
|---|---|
| `~/drive/<Folder>` | A link to the folder's mount point. Delete it and the next run puts it back. |
| `~/drive/README.md` | Notes on the folders, written at each connect. |
| `~/drive/RENEW-SOON.txt` | Only when the session ends within 12 hours (section 7). |
| `~/drive/ACCESS-ENDED.txt` | Only after a writable space was taken away (section 9). |
| `~/drive-unsaved/<space>-<time>/` | Only if files saved in a space were not confirmed as uploaded when it was taken away. |

All of these are written as you, never as root. Root reads nothing from your home.

### Who can read what

- **Drive folders** are read-only for everyone on the machine who can reach them.
- **Spaces mounted with rclone** show every file as yours (`--uid`, `--umask 077`); other users cannot open them.
- **Spaces mounted with Archil's client** keep each file's owner from the disk. A space's top folder belongs to root
  there, so only root could save into it. A writer who is not root therefore gets rclone first, and the run says so if
  it fell back to Archil's client.

### What never lands on the machine

- **The Google grant.** It stays in the service. A machine holds only Archil credentials for one session, which expire
  on Archil's own clock after 3 days.
- **A reusable token**, with pairing, a one-time code or a proxy-injected environment token. With a reader token, the
  program keeps no copy; only your shell history has it.
- **Another machine's access.** Each machine has its own session and its own credentials.

---

## 7. Renewal and expiry

Every session lasts **3 days**. Archil's credentials end then by themselves, even if the service is down. A machine
renews by trading its **machine key** for a new session, with no token:

```text
sudo drive2disk reconnect
```

Running the one command again with no token does the same on a machine that already holds keys.

```mermaid
flowchart TD
  A[Session starts: 3 days] --> B{12 h left?}
  B -- no --> A
  B -- yes --> C[~/drive/RENEW-SOON.txt appears]
  C --> D{A writable space on this machine?}
  D -- no --> E[The guard renews by itself, at most once an hour]
  D -- yes --> F[You save your work, then run sudo drive2disk reconnect]
  F --> G{Done before the last 10 minutes?}
  G -- no --> H[The guard takes the writable space away 10 minutes before the end]
  G -- yes --> A
  E --> A
```

The rules, as the code has them:

- **12 hours before the end**, `~/drive/RENEW-SOON.txt` says when access runs out and what to run.
- **With no writable space on the machine**, the guard renews by itself, at most once an hour. A renewal remounts
  everything, so it never does this while you may be saving into a space.
- **With a writable space**, you renew: save your work, then `sudo drive2disk reconnect`. If you do not, the guard
  takes the space away **10 minutes before the end**, so that no save is accepted that cannot reach the space.
  Measured with 3-minute sessions: the space was cut 59 s before the end and 303 writes were all kept (M3); with the
  cut turned off, writes stopped 0.5–2.5 s before Archil's expiry (M2) (`results/tear.md`).
- **A key renews only within 30 days** of its session's start, and never past the token's or grant's end date. A
  machine left off for longer says `This machine's access expired too long ago to be renewed by its key.`: run the one
  command again.
- **Sessions approved for once** ("keep this machine connected" unticked) are **never renewed**. `RENEW-SOON.txt` then says to run the one command again and approve the new pairing ID. While such a
  session lasts, running the command again re-keys it (it mounts again, with the same end); once it is over, the
  command asks for a new pairing.
- If a renewal fails for a passing reason (the service unreachable), the machine says `This machine keeps its access
  and tries again by itself every hour`, and `drive2disk status` shows `Renewal: the last one failed (…)`.

`drive2disk status` always says which case you are in:

```text
Renewal: by `sudo drive2disk reconnect`; this machine's access runs out in 2 d 23 h (automatic renewal: on).
```

```text
Renewal: none; this machine was approved for one session, which runs out in 23 h 54 min. Then run the one command again to pair.
```

`[untested]` A real 3-day expiry on production (P18 in `results/tear.md`); the 72-hour values were checked at connect
only (P17). A once-approved session running out after 24 hours on production is also untested (`results/pairing.md`).

---

## 8. After a restart or a crashed mount

A machine that restarts loses its mounts. So does a folder whose mount program died ("Transport endpoint is not
connected"). The links under `~/drive` then lead to empty folders, which must never read as "no files". So:

- `drive2disk status` prints, for each such folder,

  ```text
  Reports: NOT MOUNTED on this machine (it restarted, or the program serving it stopped). Nothing is lost.
  ```

  followed by what happens next, and exits 4;
- `drive2disk search` does not search it, and ends with `ABSENCE NOT ESTABLISHED: … not mounted on this machine. Run
  `sudo drive2disk reconnect`, then search again. Exit code 3.`

### The guard mounts it again

While the guard runs, it mounts lost folders again with the machine's keys:

- the first try at once (the guard checks every 15 seconds);
- after a try that did not end mounted, it waits 15 s, then 30 s, 60 s … doubling up to **5 minutes** between tries.
  `drive2disk status` shows `The guard tries again at <time>`.

Measured: a read-only folder unmounted by hand at 16:17:36 was mounted again by 16:17:50 (`results/reboot-remount.md`).
Mounting again reconnects every folder of the machine and gives it a new session ID.

`sudo drive2disk reconnect` does it at once, whatever the guard is doing.

### When it does NOT mount again by itself

`drive2disk status` names the reason:

| Reason shown | What to do |
|---|---|
| the guard is not running (`Run sudo drive2disk reconnect to mount it again (the guard that would is not running).`) | Run `sudo drive2disk reconnect`. |
| `the service cannot be reached just now; the guard tries again once it can` | Check the network; it carries on by itself. |
| `this machine's access ended` | See `drive2disk status` for why; run the one command again if you should still have access. |
| `this machine's one session has ended; run the one command again and approve the new pairing ID` | Pair again. |
| `a space you write to is still mounted here, and mounting again would interrupt saving there; save your work, then run sudo drive2disk reconnect` | Save, then run it. |

**After a reboot, nothing starts the guard by itself.** There is no system service or boot hook. The guard starts
again when root runs `sudo drive2disk status`, `sudo drive2disk search …`, `sudo drive2disk reconnect` or the one
command. As yourself, `drive2disk status` only reports whether the guard checked in recently (and, if you have a
writable space, says `Guard for writable spaces: NOT running … Run sudo drive2disk status to start it`). So after a
reboot, run:

```text
sudo drive2disk reconnect
```

`[untested]` Remounting over Archil's own client (the live test mounted over rclone), and a crashed mount program on a
live machine (covered by the reader's tests only).

---

## 9. Disconnecting

There is **no `drive2disk disconnect` command**. Ways to take a machine off:

1. **The admin presses End** on the machine's line on the admin page. Its credentials are deleted at once and its key
   can never renew it again. A writable space on it is replaced by a notice within about 10 s (9.5–10.5 s on
   production, `results/tear.md` P12). The person with the grant can also End it at `/me` (2.).
2. **The person presses End** on the machine's line at `/me`, for machines of their own grants and environment
   tokens. The machine is told `the person this machine was approved for ended its access`.
3. **Revoke the token that connected it**: the admin for a reader token or grant, or the person at `/me` for an
   environment token. Every machine of that token loses access.
4. **Let it run out.** A session that is not renewed ends after 3 days; one approved for once (keep unticked), after at most 24 hours.
   A machine with no writable space renews itself, so this only works if it is switched off or the guard is stopped.

When access to a writable space ends, the guard unmounts it and leaves, in its place, a file that starts `Your access to
the shared space` and says why; it also appends the reason to `~/drive/ACCESS-ENDED.txt`. Files whose upload was not
confirmed are copied to `~/drive-unsaved/` first: some may have reached the space after all, so compare before copying
any back. Read-only folders stay mounted but fail with "Permission denied" or "Input/output error".

To remove the mounts by hand afterwards (as root): `drive2disk store` shows the store folder; the mount points are under
its `mnt/`. Unmount each with `fusermount3 -u <mount point>` (or `umount -l <mount point>`), then delete the links under
`~/drive`. The program's own teardown uses the same commands. A later run of the one command starts again from scratch.
