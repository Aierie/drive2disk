# Security model

For admins deciding whether to trust drive2disk with a folder, and for anyone giving it to an agent.

Every claim here comes from the code as it is now. Figures carry the `results/` file they were measured in. Things not
tested are marked `[untested]`.

Contents:

1. [Who holds what](#who-holds-what)
2. [What travels where](#what-travels-where)
3. [What an agent's transcript can and cannot see](#what-an-agents-transcript-can-and-cannot-see)
4. [Ending access, and how fast](#ending-access-and-how-fast)
5. [How the access rules are checked](#how-the-access-rules-are-checked)
6. [Known limits](#known-limits)

---

## Who holds what

| Who | Holds | Can do with it |
|---|---|---|
| **The service** (a Cloudflare Worker and one Durable Object) | Google's refresh token (in the Durable Object's storage); the Archil API key, the admin token, the Google and Access client secrets (Worker secrets); the **hashes** of every reader token, environment token, one-time code, pairing secret and machine key; grants by email | Everything. It is the only place that can make Archil credentials. |
| **The admin** | The admin token | Opens the admin page and, in the one command, mounts every folder and space. |
| **A person with a reader token** | The token (`dsr_…`), and the pasted command in their shell history | Connect up to 25 machines to the token's folders, until it is revoked or reaches its end date. |
| **A person with a grant** | Nothing reusable. A `/me` sign-in cookie for 8 hours; an MCP client's sign-in | Approve pairings, make one-time codes and environment tokens for their own grants. |
| **An environment** (cloud agent settings) | An environment token, in the environment's secret settings | Connect machines of that environment with no pairing. With a Claude Code network secret, the proxy adds it and the sandbox never holds it. |
| **Root on a connected machine** | The machine keys (`dsk_…`, `sessions-held.json`); the session's Archil credentials (a mount token, or S3 keys in `rclone.conf`); while pairing, the pairing secret | Mount the session's folders; renew the session (within 30 days of its start); nothing else. |
| **The person on that machine** | A view key (`dsv_…`, `view-key`), the mounts (through root's folder) | Read the folders; write the spaces they may write; ask the service about **this machine's session only**. |
| **Archil** | The disks (one per Drive folder, one per space, one working disk) and a user per session and folder, each with an end time | Enforces read-only, write, and the end time itself, even if the service is down. |
| **Google** | The Drive folders | Nothing of drive2disk except the grant the admin gave (`drive.readonly`). |

What **never** reaches a machine: the Google grant, the Archil API key, the admin token (unless the admin runs the
admin command there), another machine's keys, and any reusable token when the machine was paired, used a one-time
code, or had its environment token added by a proxy.

The program never stores a reader token. The command itself, with the token in it, stays in the shell history of
whoever pasted it.

---

## What travels where

- **Tokens travel in a header, never in a URL**: `x-drive2disk-token`, or `Authorization: Bearer`. Some proxies drop
  `Authorization`, so the program uses the custom header (`results/access.md`, A4).
- **Pairing** sends only the SHA-256 hash of a secret the machine made. The pairing ID it shows is not a secret: it
  opens nothing without that secret. The secret is kept in root's folder (mode 600) and is never shown to the person
  or agent who approves; the machine sends it only to the service, in a header, to collect what was approved (once).
- **Machine keys** are made on the machine; the service keeps only their hashes.
- **The one command** is fetched over HTTPS from the service and run as root. Under `sudo`, only the token passes
  through; root's environment is rebuilt, Python runs isolated (`-I`), and nothing is read from the person's home.
- **Archil credentials** go from the service to root on the machine, over HTTPS, once per session.

---

## What an agent's transcript can and cannot see

An agent's transcript is everything it ran and read. Assume it is kept and may be read by others.

**It can see:**

- the contents of every folder it reads, and every search result;
- folder titles, file paths, Drive file IDs and live links (search hits print them);
- the machine's session (8 characters), host name, and when access ends;
- a pairing ID (not a secret);
- with the MCP server: the person's email, their grants' folder titles, the machines holding them, and the names
  (never the values) of their environment tokens.

**It cannot see, as long as nobody pastes them in:**

- a token: pairing, environment tokens and one-time codes are all designed so no token passes through the agent. The
  MCP tool never returns one; it says "Never ask the person to paste a token into the chat.";
- the Google grant or the Archil API key: they are never on the machine;
- the machine keys and the session's Archil credentials, **if the agent does not run as root**: they are in root's
  folder (0600).

**Watch out:**

- **An agent that runs as root** (as many sandboxes do) can read root's folder: the machine keys and the Archil
  credentials. If it prints them, the transcript holds them. A copied key can renew this machine's access until the
  machine itself or the admin catches it (section [Ending access](#ending-access-and-how-fast)).
- **A reader-token command pasted into a chat** puts the token in the transcript. Revoke the token.
- **A one-time command** (`dse_…`) in a transcript is useless after its first use or 15 minutes, whichever comes
  first; until then it can connect one machine.

---

## Ending access, and how fast

| Action | What it does | Measured | Source |
|---|---|---|---|
| **End one machine** (admin page) | Ends that machine's session line for good; deletes its Archil credentials; its key can never renew it. The token keeps working for others. | Reply 0.1–0.2 s with 0 credentials left; writable space replaced by a notice 9.5–10.5 s after; another machine on the token still writing 10.0–10.7 s after | `results/tear.md`, P12 |
| | Reads of a read-only folder stop | 16–31 s (rclone over S3) | `results/pairing.md`; `results/tear.md` (QA run 12) |
| **Revoke a token or grant** | Every machine of it loses access; it can never connect again | Revoked 0.7 s after the click; reads stopped 0.1–44 s after | R5, in [`RUNBOOKS.md`](../../app/worker/RUNBOOKS.md) |
| **Remove a folder** | Every token loses it; machines keep their other folders | Removed in 3 s | A8, in `RUNBOOKS.md` |
| **Replace the admin token** | The old one is refused, and every machine connected with it loses its folders | 3.1 s | A10, in `RUNBOOKS.md` |
| **A machine's key copied and used elsewhere** | The service sees two renewals of one line and ends both | The original machine's space cut 11.0–11.5 s after the copy renewed | `results/tear.md`, P16 |
| **Nothing done** | Every Archil credential expires 3 days after its session started, on Archil's own clock | 72-hour end times checked at connect (P17); `[untested]` a real 3-day run (P18) | `results/tear.md` |

Underneath, Archil does the cutting:

- Deleting an Archil user cut already-open native mounts in 0.1–30.2 s, with "Permission denied" and no hang; deleted
  S3 keys stopped working in about 21 s (`results/access.md`, A2).
- Read-only is enforced by Archil's server, not by a mount flag (`results/access.md`, A1).

**Writes after a cut.** With Archil's own client, saves fail within about a second. With rclone, the machine keeps a
short write-back cache: a save made in the first seconds after a revoke may still reach the space (two runs gave
opposite results, gc3 and gc4 in `RUNBOOKS.md`). The guard on the machine exists because rclone can report a save as
done that never reached the space: it takes the space away and copies unconfirmed files to `~/drive-unsaved`.

**Before a session runs out**, the guard takes writable spaces away 10 minutes ahead, so no save is accepted that
cannot reach the space. With 3-minute test sessions: cut 59 s before the end, 303 writes, none lost (M3); with that
cut turned off, writes stopped 0.5–2.5 s before Archil's expiry (M2) (`results/tear.md`).

---

## How the access rules are checked

- **Model-based race tests** (`app/worker/test/tear/`) drive the access rules through interleavings of connects,
  renewals, revokes, Ends, pairings and lost answers, and check invariants such as "no credential outside what was
  approved". Planted bugs are used to check that the invariants catch them ([`results/tear.md`](../../results/tear.md),
  [`results/pairing.md`](../../results/pairing.md)).
- **One rule decides whether a credential may exist**, and only one process deletes at Archil; every action changes
  rows and asks it to act ([`results/tear.md`](../../results/tear.md), "What makes this class of bug impossible now").
- **On production**, the lines shown to people were checked against what was true at that moment: 730 lines, 0 false (run 5, 12 Dec; 678 of 678 true on build `14afce6`, 14 Dec),
  in the last run (`results/tear.md`, pass 10; [`results/journey.md`](../../results/journey.md)).

---

## Known limits

**The service is trusted with everything.** Whoever controls the Cloudflare account, or reads the Worker's secrets,
has the Archil API key (every disk) and Google's refresh token (the Drive). `RUNBOOKS.md` covers rotating them.

**The admin token opens everything.** The admin page keeps it only in the browser tab, but anyone who has it can read
every folder and write every space. There is one admin token, no admin accounts.

**End is not a ban.** It ends one machine. The token that connected it still works: revoke the token to stop a person.

**A reader token sits in shell history.** End does not stop someone who copies it from there. Give tokens end dates;
prefer grants (pairing, one-time codes, environment tokens) where you can.

**Drive's per-file sharing is not copied.** Anyone given a folder sees every file in it as the connected Google
account sees it.

**Spaces have no backup and no undo.** Deleting a file, or the space, deletes it for everyone. If two people save the
same file, the last save wins (Archil's behaviour; `[untested]` here).

**A revoked writer may still change a space for several seconds** over rclone (above).

**Root on the machine holds the keys.** Anyone who is root there, an agent included, can copy them. A copied key
renews only within 30 days of its session's start. Once one copy renews, the other holds an old key: when it renews,
or when the original machine's guard notices its session was renewed elsewhere, the service ends every session of
that machine (`key-stale`). Measured with the original renewing first: the copy was refused, and the original's
space was cut 11.0–11.5 s later (`results/tear.md`, P16). Until one of them renews, the copy works.

**An MCP client stays signed in.** The service uses its OAuth library's default lifetimes and has **no control to sign
a client out**. A signed-in MCP client can see what is shared and make environment tokens, but it cannot approve a
machine. If a laptop with a signed-in MCP client is lost, revoke the person's grants and make new ones.

**Only a person approves a machine, in their own browser.** An agent cannot approve a pairing: given an ID, the MCP
tool `connect_this_machine` answers with the `/me?pair=…` link and approves nothing (OWASP finding D2D-01,
`results/owasp-review.md`). A person can still be talked into approving someone else's ID, so the approval page shows
the machine's host name, how long ago it asked, and the network and country it asked from (set by the service from the
request, not by the machine), and says to approve only a machine you just started yourself. "Keep this machine
connected" is unticked by default: one session of at most 24 hours. Every machine is listed under its grant at `/me`
and on the admin page, where it can be ended.

**Root on the machine is the trust boundary.** Anything running as root on a connected machine, an agent included, can
read the folders it was given, write to its writable spaces, and copy its renewal key. A copied key is caught when
either copy next renews: the other one's key is then stale, and that session ends (`key-stale`). A machine kept
connected can be renewed until ended (by itself every 3 days, or by `sudo drive2disk reconnect` while a writable
space is mounted); ending it, revoking its grant or token, or the grant's end date stops it.

**Anyone can ask for a pairing ID.** `POST /r/pair` needs no token. The code limits it to 5 waiting pairings
per source address (an IPv4 address or IPv6 /64), 20 per network around it (IPv4 /24, IPv6 /48) and 10,000 in all (`[untested]` under load). A waiting pairing opens nothing until someone signed in approves
it.

**After a restart, nothing restarts the guard by itself.** Until root runs `drive2disk` (or the one command) again,
a writable space whose access ended is not taken away on that machine: Archil refuses the saves, but rclone's cache
may still accept them locally. See [Connect a machine](../how-to/connect-a-machine.md#after-a-restart-or-a-crashed-mount).

**Without ACLs, the store is reachable by other local users.** On a filesystem that refuses the ACL, root's folder is
left at 0711 and the run says so. Other users who guess the paths could read the read-only Drive folders; writable
spaces over rclone admit only the person.

**Signing out of `/me`** clears the sign-in and lands on a "signed out" page. The sign-in cookie is also refused by the
service from then on, even if a copy of it was kept (OWASP D2D-04).

**Disconnect Google ends every grant of the OAuth client** for that Google account, not only drive2disk's folders
(gap 46 in [`results/gaps.md`](../../results/gaps.md)). `[untested]` on the deployed service.

**Google projects in Testing** end the consent after 7 days ([Set up the Google OAuth client](../how-to/set-up-google-oauth.md)).

**Tested on Ubuntu 24.04 only.** Other distributions and macOS are not supported or not tested.

**Untested on production:** a real 3-day expiry (P18); a once-approved session running out after 24 hours; Disconnect Google; two people saving the same file; mounting again over Archil's
own client after a restart.
