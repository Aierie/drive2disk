# Files and folders reference

What the one command puts on a machine, and what a mounted Drive folder contains. How to connect is in
[Connect a machine](../how-to/connect-a-machine.md).

## On the machine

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
| `~/drive/RENEW-SOON.txt` | Only when the session ends within 12 hours ([renewal](../explanation/how-it-works.md#a-machines-life-sessions-and-renewal)). |
| `~/drive/ACCESS-ENDED.txt` | Only after a writable space was taken away ([end access](../how-to/end-access.md)). |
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

## Inside a Drive folder

A Drive folder is a copy prepared for searching:

| Path | What it is |
|---|---|
| `corpus/` | The original files, with Drive's folder structure. They are the evidence: cite them by their path. |
| `text/` | The extracted text of every original, at the same path plus `.txt`: `corpus/2024/survey.pdf` → `text/2024/survey.pdf.txt`. |
| `renditions/` | The exports of Google Docs, Sheets, Slides and Drawings, by Drive ID. Their paths end `.gdoc`, `.gsheet`, `.gslides`, `.gdraw`. |
| `manifest.jsonl` | One line per Drive item: path, source and live link, how its text was got, its state and any error. |
| `drive.json` | Every item in the Drive folder. |
| `accounting.json` | The Drive items with no file here, and why. |
| `service.json` | The sync service's latest check: the "in sync as of" time. |
| `state.json` | When the copy was last synced and extracted. |
| `AGENT.md` | How to use this folder, written for an agent. |
| `drive2disk.py`, `drive2disk.pyz` | The folder tool. |

`AGENT.md` mentions `../INDEX.md`. That file exists only on the service's working disk, not on a machine's mount. How each file's text is obtained, and what each file type's text leaves out, is in the folder's `AGENT.md`
(the same text as [`drive2disk/AGENT.md`](../../drive2disk/AGENT.md)) and in `python3 drive2disk.py status`.
